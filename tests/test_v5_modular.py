import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ModularInstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.environment = {
            **os.environ,
            "HOME": temp.name,
            "BASH_ENV": str(self.directory / "commands.sh"),
            "TRACE": str(self.directory / "trace"),
        }

    def run_bash(self, *args):
        return subprocess.run(
            ["bash", *args], cwd=ROOT, env=self.environment,
            text=True, capture_output=True, check=False,
        )

    def test_network_failure_runs_cleanup_once_and_preserves_status(self):
        shutil.copy(ROOT / "WANsim2.sh", self.directory)
        modules = self.directory / "lib"
        modules.mkdir()
        for source in (ROOT / "lib").glob("*.sh"):
            (modules / source.name).touch()
        (self.directory / "commands.sh").write_text(
            "ip() { :; }\n"
            "tput() { :; }\n"
        )
        (modules / "logging.sh").write_text(
            "wansim_log_setup_tmp() { :; }\n"
            "init_logfile() { :; }\n"
            "wansim_log_setup_file() { :; }\n"
        )
        (modules / "network.sh").write_text(
            "free_dashboard_port_at_start() { :; }\n"
            "cleanup_failed_run() { set +e; printf '%s\\n' \"$2\" >> \"$TRACE\"; }\n"
        )
        (modules / "flow.sh").write_text(
            "flow_preflight() { :; }\n"
            "flow_interactive_config() { :; }\n"
            "attach_port() { return 17; }\n"
            "flow_apply_network() { result=$(attach_port); }\n"
            "flow_save_state() { printf 'saved\\n' >> \"$TRACE\"; }\n"
        )
        result = self.run_bash(str(self.directory / "WANsim2.sh"))
        self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
        self.assertEqual(Path(self.environment["TRACE"]).read_text().splitlines(), ["result=$(attach_port)"])

    def test_nat_boot_replays_netem_without_touching_bridges(self):
        (self.directory / "commands.sh").write_text(
            "sudo() { if [[ $1 != systemctl ]]; then \"$@\"; fi; }\n"
            "sleep() { :; }\n"
            "ip() { printf 'ip %s\\n' \"$*\" >> \"$TRACE\"; printf '3: br_wan1: <UP>\\n'; }\n"
            "tc() { printf 'tc %s\\n' \"$*\" >> \"$TRACE\"; }\n"
        )
        result = self.run_bash("-ec", """
            source lib/persist.sh
            log_message() { :; }
            TOPOLOGY_MODE=nat
            BRIDGE_PAIRS_CSV=br_wan1:wan0:lan0
            PERSIST_SCRIPT="$HOME/persist.sh"
            PERSIST_SERVICE="$HOME/persist.service"
            NETEM_STATE_FILE="$HOME/netem.json"
            printf '%s\n' '{"lan0":{"delay":40,"jitter":5,"loss":1}}' > "$NETEM_STATE_FILE"
            configure_boot_persistence
            sed -i "s|/var/log/wansim-persist.log|$HOME/persist.log|" "$PERSIST_SCRIPT"
            bash "$PERSIST_SCRIPT"
        """)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            Path(self.environment["TRACE"]).read_text().splitlines(),
            ["tc qdisc replace dev lan0 root netem delay 40ms 5ms loss 1%"],
        )
