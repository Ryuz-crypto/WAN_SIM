import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ModularInstallerTests(unittest.TestCase):
    # Prepara las dependencias y el estado inicial de cada caso de prueba.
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

    # Ejecuta el fragmento Bash de prueba y recoge su salida.
    def run_bash(self, *args):
        return subprocess.run(
            ["bash", *args], cwd=ROOT, env=self.environment,
            text=True, capture_output=True, check=False,
        )

    # Fuerza un fallo y verifica que la limpieza se ejecute una vez y conserve el código original.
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

    # Comprueba que el arranque de NAT reponga la emulación y preserve los puentes.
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

    # Revisa los comandos de arranque que reconstruyen la topología L3 y DHCP.
    def test_l3_nat_boot_restores_vlans_addresses_nat_forwarding_and_dhcp(self):
        (self.directory / "commands.sh").write_text(
            "sudo() { if [[ $1 != systemctl ]]; then \"$@\"; fi; }\n"
            "sleep() { :; }\n"
            "timeout() { shift; \"$@\"; }\n"
            "ip() {\n"
            "  printf 'ip %s\\n' \"$*\" >> \"$TRACE\"\n"
            "  if [[ \"$1 $2 $3\" == 'link show v1_100' || \"$1 $2 $3\" == 'link show v1_101' ]]; then return 1; fi\n"
            "  return 0\n"
            "}\n"
            "sysctl() { printf 'sysctl %s\\n' \"$*\" >> \"$TRACE\"; }\n"
            "dhclient() { printf 'dhclient %s\\n' \"$*\" >> \"$TRACE\"; }\n"
            "iptables() { printf 'iptables %s\\n' \"$*\" >> \"$TRACE\"; [[ \" $* \" != *' -C '* ]]; }\n"
            "systemctl() { printf 'systemctl %s\\n' \"$*\" >> \"$TRACE\"; }\n"
        )
        result = self.run_bash("-ec", """
            source lib/persist.sh
            log_message() { :; }
            TOPOLOGY_MODE=nat
            L3_LINKS_CSV='1:wan0:lan0:100:10:10.254:manual:198.18.1.2/24:198.18.1.1:vlan:2;2:wan1:lan1:200:20:10.254:dhcp:::access:1'
            CONFIG_DHCP=s
            DHCP_SERVICE=isc-dhcp-server
            PERSIST_SCRIPT="$HOME/persist.sh"
            PERSIST_SERVICE="$HOME/persist.service"
            NETEM_STATE_FILE="$HOME/netem.json"
            echo '{}' > "$NETEM_STATE_FILE"
            configure_boot_persistence
            sed -i "s|/var/log/wansim-persist.log|$HOME/persist.log|" "$PERSIST_SCRIPT"
            bash "$PERSIST_SCRIPT"
        """)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        trace = Path(self.environment["TRACE"]).read_text().splitlines()
        for expected in (
            "sysctl -w net.ipv4.ip_forward=1",
            "ip addr replace 198.18.1.2/24 dev wan0",
            "ip route replace default via 198.18.1.1 dev wan0 metric 201",
            "ip link add link lan0 name v1_100 type vlan id 100",
            "ip link add link lan0 name v1_101 type vlan id 101",
            "ip addr replace 10.254.10.1/24 dev v1_100",
            "ip addr replace 10.254.11.1/24 dev v1_101",
            "ip addr replace 10.254.20.1/24 dev lan1",
            "dhclient wan1",
            "iptables -w 10 -t nat -A POSTROUTING -o wan0 -s 10.254.11.0/24 -j MASQUERADE",
            "iptables -w 10 -t nat -A POSTROUTING -o wan1 -s 10.254.20.0/24 -j MASQUERADE",
            "systemctl restart isc-dhcp-server",
        ):
            self.assertIn(expected, trace)
        # La unidad del dashboard debe esperar a la restauración y no rendirse tras reinicios rápidos.
        self.assertLess(trace.index("ip link add link lan0 name v1_100 type vlan id 100"), trace.index("systemctl restart isc-dhcp-server"))

    # Verifica la política de reintentos de la unidad del panel durante el arranque.
    def test_dashboard_unit_never_gives_up_restarting_at_boot(self):
        source = (ROOT / "lib/services.sh").read_text(encoding="utf-8")
        self.assertIn("StartLimitIntervalSec=0", source)
        self.assertIn("RestartSec=5", source)
        self.assertIn("Wants=network-online.target wansim-l2-persist.service", source)  # L3/NAT
        self.assertIn("Requires=wansim-l2-persist.service", source)  # Bridge
