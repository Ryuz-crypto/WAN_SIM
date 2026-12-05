from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class InstallerStructureTests(unittest.TestCase):
    # Compara las versiones declaradas en los componentes de la distribución.
    def test_release_version_is_consistent(self) -> None:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        backend = (ROOT / "v2/backend/wansim_v2/__init__.py").read_text(encoding="utf-8")
        frontend = json.loads((ROOT / "v2/frontend/package.json").read_text(encoding="utf-8"))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(frontend["version"], version)
        self.assertIn(f'__version__ = "{version}"', backend)
        self.assertIn(f"v{version}", readme)

    # Verifica la compatibilidad del instalador con futuras versiones mayores.
    def test_update_nomenclature_is_open_for_future_major_versions(self) -> None:
        updater = (ROOT / "installer" / "update.sh").read_text(encoding="utf-8")
        models = (ROOT / "v2" / "backend" / "wansim_v2" / "models.py").read_text(encoding="utf-8")
        github = (ROOT / "v2" / "backend" / "wansim_v2" / "github_updates.py").read_text(encoding="utf-8")
        self.assertIn("[1-9][0-9]+", updater)
        self.assertIn("pattern=RELEASE_PATTERN", models)
        self.assertIn("[1-9][0-9]+", github)
        self.assertNotIn("v[234]", models)

    # Comprueba que el punto de entrada cargue los módulos requeridos del instalador.
    def test_entrypoint_sources_every_required_module(self) -> None:
        entrypoint = (ROOT / "install-v2.sh").read_text(encoding="utf-8")
        expected = {
            "platform.sh", "packages.sh", "docker.sh", "network.sh", "agent.sh",
            "control-plane.sh", "security.sh", "systemd.sh", "healthcheck.sh",
            "rollback.sh", "uninstall.sh", "configuration.sh", "wizard.sh",
            "migrations.sh", "backup.sh", "support.sh", "update.sh",
        }
        for module in expected:
            self.assertIn(f'installer/{module}', entrypoint)

    # Revisa que cada modo del instalador tenga una ruta de ejecución explícita.
    def test_all_installer_modes_are_explicit(self) -> None:
        entrypoint = (ROOT / "install-v2.sh").read_text(encoding="utf-8")
        for mode in ("install", "update", "repair", "doctor", "uninstall"):
            self.assertIn(mode, entrypoint)
        self.assertIn("--non-interactive", entrypoint)
        self.assertIn("--config", entrypoint)
        self.assertIn("--confirm-host-apply", entrypoint)

    # Verifica que la reversión del instalador contemple archivos, cortafuegos y servicios.
    def test_transaction_covers_files_firewall_and_service_state(self) -> None:
        transaction = (ROOT / "installer/rollback.sh").read_text(encoding="utf-8")
        self.assertIn("managed-files.tar.gz", transaction)
        self.assertIn("iptables-save", transaction)
        self.assertIn("capture_service_state", transaction)
        self.assertIn("etc/tmpfiles.d/wansim.conf", transaction)
        self.assertIn("ROLLED_BACK", transaction)

    # Comprueba los subcomandos de administración disponibles desde la consola.
    def test_admin_cli_exposes_lifecycle_commands(self) -> None:
        cli = (ROOT / "installer/bin/wansim").read_text(encoding="utf-8")
        for command in ("doctor", "backup", "restore", "update", "upgrade", "rollback-version", "support-bundle", "repair", "uninstall"):
            self.assertIn(command, cli)
        self.assertIn("enable-host-apply --confirm", cli)

    # Revisa el aislamiento de los contenedores respecto de las capacidades de red del host.
    def test_compose_does_not_grant_host_network_capabilities(self) -> None:
        compose = (ROOT / "v2/deploy/docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("NET_ADMIN", compose)
        self.assertNotIn("network_mode: host", compose)
        self.assertIn("/run/wansim", compose)
        self.assertIn("WANSIM_V2_AGENT_TOKEN", compose)

    # Comprueba el orden de arranque y la política de reinicio de las unidades.
    def test_services_have_restart_and_boot_dependencies(self) -> None:
        agent = (ROOT / "installer/systemd/wansim-agent.service").read_text(encoding="utf-8")
        control = (ROOT / "installer/systemd/wansim-control-plane.service").read_text(encoding="utf-8")
        self.assertIn("Restart=on-failure", agent)
        self.assertIn("venv/bin/python -m uvicorn", agent)
        self.assertNotIn("venv/bin/uvicorn", agent)
        self.assertIn("Wants=docker.service wansim-agent.service", control)
        self.assertNotIn("Requires=docker.service", control)
        self.assertIn("After=docker.service wansim-agent.service", control)
        self.assertIn("StartLimitIntervalSec=0", agent)
        self.assertIn("WantedBy=multi-user.target", control)

    # Revisa que la instalación RPM incluya tc para emular la red.
    def test_rpm_platform_installs_tc_for_netem(self) -> None:
        packages = (ROOT / "installer/packages.sh").read_text(encoding="utf-8")
        integration = (ROOT / "v2/integration/container-entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("iproute-tc", packages)
        self.assertIn("iproute-tc", integration)
        self.assertIn("tcpdump", packages)

    # Verifica los paquetes y los artefactos de integridad del flujo de publicación.
    def test_release_packaging_has_deb_rpm_checksums_and_attestation(self) -> None:
        builder = (ROOT / "packaging/build-packages.sh").read_text(encoding="utf-8")
        workflow = (ROOT / ".github/workflows/packages.yml").read_text(encoding="utf-8")
        self.assertIn("dpkg-deb", builder)
        self.assertIn("rpmbuild", builder)
        self.assertIn("SHA256SUMS", builder)
        self.assertIn("sed 's/-/~/g'", builder)
        self.assertNotIn('${VERSION//-/~}', builder)
        self.assertIn("attest-build-provenance", workflow)

    # Comprueba el filtrado de datos sensibles en los materiales de soporte.
    def test_support_bundle_redacts_environment_and_logs(self) -> None:
        support = (ROOT / "installer/support.sh").read_text(encoding="utf-8")
        self.assertIn("environment-redacted.txt", support)
        self.assertIn("sanitize_support_file", support)
        self.assertIn("Bearer ", support)

    # Revisa la configuración de la matriz de aceptación con Vagrant.
    def test_vagrant_matrix_runs_on_hosted_runners_with_full_acceptance(self) -> None:
        workflow = (ROOT / ".github/workflows/vagrant-matrix.yml").read_text(encoding="utf-8")
        vagrantfile = (ROOT / "v2/integration/Vagrantfile").read_text(encoding="utf-8")
        lifecycle = (ROOT / "v2/integration/installer-lifecycle.sh").read_text(encoding="utf-8")
        self.assertIn("runs-on: ubuntu-24.04", workflow)
        self.assertIn("apt.releases.hashicorp.com", workflow)
        self.assertIn("sudo chown -R", workflow)
        self.assertIn("--provider=docker", workflow)
        self.assertIn("vagrant docker-exec", workflow)
        self.assertIn('docker.has_ssh = false', vagrantfile)
        self.assertIn('inline: "bash /vagrant/v2/integration/installer-lifecycle.sh"', vagrantfile)
        dockerfile = (ROOT / "v2/integration/vagrant-docker/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("curl-minimal", dockerfile)
        self.assertNotIn("openssh-server", dockerfile)
        for evidence in (
            "control_plane_acceptance.py", 'WANSIM=/usr/local/bin/wansim',
            '"storage-driver":"vfs"', "--https pem",
            "support-bundle", "v1.119-stable",
        ):
            self.assertIn(evidence, lifecycle)

    # Verifica que el gestor de paquetes reconozca la raíz del frontend.
    def test_frontend_workspace_declares_its_root_package(self) -> None:
        workspace = (ROOT / "v2/frontend/pnpm-workspace.yaml").read_text(encoding="utf-8")
        self.assertIn('packages:\n  - "."', workspace)

    # Comprueba que el instalador RPM pueda aprovechar curl-minimal.
    def test_rpm_package_install_reuses_curl_minimal(self) -> None:
        packages = (ROOT / "installer/packages.sh").read_text(encoding="utf-8")
        self.assertIn("if ! command_exists curl", packages)
        self.assertIn('dnf -y install "${packages[@]}"', packages)

    # Comprueba el nombre alternativo utilizado al generar certificados autofirmados.
    def test_self_signed_tls_has_portable_hostname_fallback(self) -> None:
        security = (ROOT / "installer/security.sh").read_text(encoding="utf-8")
        self.assertIn("system_hostname()", security)
        self.assertIn("uname -n", security)
        self.assertIn("${name:-wansim.local}", security)

    # Verifica que el resumen de instalación funcione sin el paquete hostname.
    def test_install_summary_does_not_require_hostname_package(self) -> None:
        healthcheck = (ROOT / "installer/healthcheck.sh").read_text(encoding="utf-8")
        self.assertIn("ip -o -4 addr show scope global", healthcheck)
        self.assertNotIn("hostname -I", healthcheck)

    # Revisa la cobertura de dependencias binarias del agente en Python 3.14.
    def test_native_agent_has_python_314_binary_dependencies(self) -> None:
        agent = (ROOT / "installer/agent.sh").read_text(encoding="utf-8")
        requirements = (ROOT / "v2/agent/requirements.txt").read_text(encoding="utf-8")
        checks = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        matrix = (ROOT / ".github/workflows/linux-matrix.yml").read_text(encoding="utf-8")
        self.assertIn("v2/agent/requirements.txt", agent)
        self.assertIn("--only-binary=:all:", agent)
        self.assertIn('python_version >= "3.14"', requirements)
        self.assertIn("pydantic==2.13.5", requirements)
        self.assertIn("cryptography==50.0.1", requirements)
        self.assertIn("'3.14'", checks)
        self.assertIn("ubuntu:26.04", matrix)


if __name__ == "__main__":
    unittest.main()
