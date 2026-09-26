from __future__ import annotations

import os
import base64
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from wansim_v2.network import CommandResult, CommandRunner, NetworkAgent
from wansim_v2.operations import OperationsService
from wansim_v2.repository import ConfigRepository


class ResilienceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL no está disponible")
    def test_tls_formats_are_normalized_and_previous_certificate_is_backed_up(self) -> None:
        class TlsRunner(CommandRunner):
            def __init__(self) -> None:
                self.mode = "host"

            def run(self, command: list[str], *, input_data: str | None = None, timeout: int = 25) -> CommandResult:
                if command[:1] == ["systemctl"]:
                    return CommandResult(True, command, "scheduled")
                process = subprocess.run(command, input=input_data, text=True, capture_output=True, timeout=timeout, check=False)
                return CommandResult(process.returncode == 0, command, (process.stdout or process.stderr).strip())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_cert, source_key = root / "source.pem", root / "source.key"
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=wansim.test",
                "-keyout", str(source_key), "-out", str(source_cert),
            ], check=True, capture_output=True)
            pfx, der_cert, der_key = root / "source.p12", root / "source.der", root / "key.der"
            subprocess.run(["openssl", "pkcs12", "-export", "-in", str(source_cert), "-inkey", str(source_key), "-out", str(pfx), "-passout", "pass:secret"], check=True)
            subprocess.run(["openssl", "x509", "-in", str(source_cert), "-outform", "DER", "-out", str(der_cert)], check=True)
            subprocess.run(["openssl", "pkey", "-in", str(source_key), "-outform", "DER", "-out", str(der_key)], check=True)
            environment = {
                "WANSIM_TLS_DIR": str(root / "installed"), "WANSIM_ENV_FILE": str(root / "wansim.env"),
                "WANSIM_TLS_BACKUP_DIR": str(root / "backups"), "WANSIM_HTTPS_MODE": "off",
            }
            encode = lambda value: base64.b64encode(value).decode()
            payloads = [
                {"mode": "pem", "certificate_data": encode(source_cert.read_bytes()), "key_data": encode(source_key.read_bytes()), "password": ""},
                {"mode": "pem-bundle", "certificate_data": encode(source_cert.read_bytes() + source_key.read_bytes()), "key_data": "", "password": ""},
                {"mode": "pfx", "certificate_data": encode(pfx.read_bytes()), "key_data": "", "password": "secret"},
                {"mode": "der", "certificate_data": encode(der_cert.read_bytes()), "key_data": encode(der_key.read_bytes()), "password": ""},
            ]
            with patch.dict(os.environ, environment):
                agent = NetworkAgent(TlsRunner())
                for payload in payloads:
                    result = agent.install_tls({**payload, "confirmation": "INSTALAR CERTIFICADO"})
                    self.assertTrue(result["ok"], result)
                    self.assertTrue((root / "installed" / "fullchain.pem").is_file())
                    self.assertTrue((root / "installed" / "privkey.pem").is_file())
                self.assertIn('WANSIM_HTTPS_MODE="pem"', (root / "wansim.env").read_text(encoding="utf-8"))
                self.assertGreaterEqual(len(list((root / "backups").iterdir())), 1)

    def test_host_backup_catalog_verifies_checksum_before_restore(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"WANSIM_BACKUP_DIR": directory}):
            archive = Path(directory) / "wansim-2.0.8-prestable.tar.gz"
            archive.write_bytes(b"verified backup")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            Path(f"{archive}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
            agent = NetworkAgent(CommandRunner("dry-run"))

            catalog = agent.backup_catalog()
            self.assertEqual(catalog[0]["name"], archive.name)
            self.assertTrue(catalog[0]["integrity"])
            self.assertTrue(agent.schedule_backup_restore(archive.name)["ok"])
            self.assertFalse(agent.schedule_backup_restore("../outside.tar.gz")["ok"])

            archive.write_bytes(b"altered backup")
            self.assertFalse(agent.backup_catalog()[0]["integrity"])
            self.assertFalse(agent.schedule_backup_restore(archive.name)["ok"])

    def test_sqlite_remains_consistent_after_abrupt_writer_stop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "state.db"
            ConfigRepository(database)
            ready = Path(directory) / "ready"
            script = """
import sys
from pathlib import Path
from wansim_v2.repository import ConfigRepository
repo = ConfigRepository(Path(sys.argv[1]))
for index in range(30):
    repo.audit('resilience', 'admin', 'write', str(index))
Path(sys.argv[2]).write_text('ready')
while True:
    repo.audit('resilience', 'admin', 'write', 'loop')
"""
            process = subprocess.Popen([sys.executable, "-c", script, str(database), str(ready)], env=os.environ.copy())
            try:
                deadline = time.time() + 10
                while not ready.exists() and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), "El escritor de prueba no inició.")
                process.kill()
                process.wait(timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
            reopened = ConfigRepository(database)
            self.assertEqual(reopened.sqlite_integrity(), "ok")
            self.assertGreater(len(reopened.list_audit_events()), 0)

    def test_doctor_blocks_on_critically_low_disk(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = ConfigRepository(Path(directory) / "state.db")
            service = OperationsService(repository, NetworkAgent(CommandRunner("dry-run")))
            with patch("wansim_v2.operations.shutil.disk_usage", return_value=SimpleNamespace(total=1024, used=1000, free=24)):
                report = service.doctor()
            storage = next(item for item in report["checks"] if item["component"] == "storage")
            self.assertEqual(storage["status"], "error")
            self.assertEqual(report["status"], "error")


if __name__ == "__main__":
    unittest.main()
