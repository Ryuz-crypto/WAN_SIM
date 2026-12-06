"""Runs only in a disposable Linux VM/container as root; it never touches physical NICs."""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from wansim_v2.agent_client import RemoteNetworkAgent
from wansim_v2.scenarios import ScenarioProfile, ScenarioConflict
from wansim_v2.models import TopologyConfig
from wansim_v2.network import CommandRunner, NetworkAgent
from wansim_v2.repository import ConfigRepository
from wansim_v2.service import DeploymentService


INTERFACES = ("wswan1", "wslan1", "wswan2", "wslan2")


# Ejecuta la orden de integración en silencio y, si se solicita, comprueba su código de salida.
def command(*args: str, check: bool = True) -> None:
    subprocess.run(args, check=check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Comprueba si el enlace de red existe en el host de prueba.
def exists(name: str) -> bool:
    return subprocess.run(("ip", "link", "show", name), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


# Indica si el comando de comprobación termina correctamente.
def succeeds(*args: str) -> bool:
    return subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


# Comprueba que la cadena de iptables exista en la tabla indicada.
def chain_exists(table: str, chain: str) -> bool:
    state = subprocess.run(("iptables-save", "-t", table), text=True, capture_output=True)
    return state.returncode == 0 and any(line.startswith(f":{chain} ") for line in state.stdout.splitlines())


# Obtiene la salida del comando de verificación.
def output(*args: str) -> str:
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout.strip()


# Comprueba si la dirección esperada está asignada a la interfaz.
def has_address(interface: str, cidr: str) -> bool:
    probe = subprocess.run(("ip", "-j", "address", "show", "dev", interface), text=True, capture_output=True)
    if probe.returncode != 0:
        return False
    expected_ip, expected_prefix = cidr.split("/", 1)
    return any(
        address.get("family") == "inet"
        and address.get("local") == expected_ip
        and str(address.get("prefixlen")) == expected_prefix
        for item in json.loads(probe.stdout or "[]")
        for address in item.get("addr_info", [])
    )


# Lee la identificación del sistema utilizada en el informe de la matriz.
def os_release() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value.strip().strip('"')
    return values


# Guarda el resultado de la ejecución de integración.
def write_report(report: dict) -> None:
    target = os.getenv("WANSIM_INTEGRATION_REPORT")
    if not target:
        return
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# Libera los recursos de red creados para la topología.
def cleanup() -> None:
    for name in INTERFACES:
        command("ip", "link", "del", name, check=False)
    for table, chain, parent in (("nat", "WANSIM_POSTROUTING", "POSTROUTING"), ("filter", "WANSIM_FORWARD", "FORWARD")):
        for _ in range(32):
            if not succeeds("iptables", "-t", table, "-C", parent, "-j", chain):
                break
            command("iptables", "-t", table, "-D", parent, "-j", chain, check=False)
        command("iptables", "-t", table, "-F", chain, check=False)
        command("iptables", "-t", table, "-X", chain, check=False)


def exercise_scenario_restart(agent: NetworkAgent, root: Path) -> dict:
    """Interrumpe un proceso del agente y verifica la recuperación de la cola real."""
    interface = "wslan2"
    assert agent.apply_netem(interface, 40, 5, 1)["ok"]
    previous = agent.netem_status(interface)
    socket = root / "scenario-agent.sock"
    token = "integration-scenario-agent-token-32"
    env = {**os.environ, "WANSIM_V2_AGENT_TOKEN": token, "STATE_DIRECTORY": str(root / "agent-state")}
    client = RemoteNetworkAgent(str(socket), token)

    def launch():
        """Espera a que el agente termine su recuperación y acepte peticiones."""
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "wansim_v2.agent_server:app", "--uds", str(socket)],
            env=env,
        )
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"El agente de prueba terminó con código {process.returncode}.")
                try:
                    if client.execution_mode == "host":
                        return process
                except RuntimeError:
                    time.sleep(0.1)
            raise RuntimeError("El agente de prueba no abrió el socket.")
        except BaseException:
            process.kill()
            process.wait(timeout=10)
            raise

    process = launch()
    try:
        profile = ScenarioProfile(name="Interrupción", interface=interface, phases=[
            # La entrada degradada obliga al agente a crear un IFB que debe retirar tras el reinicio.
            {"name": "Degradación", "duration_seconds": 120, "delay_ms": 200, "loss_percent": 5,
             "ingress": {"delay_ms": 50, "rate_kbit": 2000}},
        ])
        try:
            run = client.start_scenario_run(uuid4(), profile, "ci", None)
        except ScenarioConflict as error:
            raise AssertionError(f"No se pudo iniciar con la cola {previous['raw']!r}: {error}") from error
        assert run["status"] == "RUNNING", run
        assert "7a51:" in output("tc", "qdisc", "show", "dev", interface)
        ifb = run["ingress_resources"]["ifb"]
        assert "ingress" in output("tc", "qdisc", "show", "dev", interface)
        assert "7a51:" in output("tc", "qdisc", "show", "dev", ifb)
        try:
            client.apply_netem(interface, 10, 0, 0)
        except ScenarioConflict:
            pass
        else:
            raise AssertionError("La ejecución no reservó la cola de la interfaz.")
        process.kill()
        process.wait(timeout=10)
        socket.unlink(missing_ok=True)
        process = launch()
        restored = client.get_scenario_run(UUID(run["id"]))
        assert restored["status"] == "INTERRUPTED", restored
        current = agent.netem_status(interface)
        for key in ("delay_ms", "jitter_ms", "loss_percent"):
            assert current[key] == previous[key], (previous, current)
        qdiscs = output("tc", "qdisc", "show", "dev", interface)
        assert "7a51:" not in qdiscs and "ingress" not in qdiscs, qdiscs
        assert subprocess.run(["ip", "link", "show", "dev", ifb], capture_output=True).returncode != 0, f"{ifb} sigue presente"
        assert restored["ingress_resources"]["released"], restored
        return {"interrupted": True, "baseline_restored": True, "concurrent_netem_blocked": True, "ifb_removed": True}
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        client.client.close()
        assert agent.apply_netem(interface, 0, 0, 0)["ok"]


# Ejecuta las verificaciones de aplicación y recuperación en el host de prueba.
def main() -> None:
    if os.geteuid() != 0:
        raise SystemExit("Esta prueba debe ejecutarse como root dentro de una VM descartable.")
    release = os_release()
    expected = os.getenv("WANSIM_EXPECTED_DISTRO", "")
    compatible_ids = {release.get("ID", ""), *release.get("ID_LIKE", "").split()}
    if expected and expected not in compatible_ids:
        raise SystemExit(f"Distribución inesperada: se esperaba {expected}, se obtuvo {sorted(compatible_ids)}")
    report = {
        "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "distribution": {
            "id": release.get("ID", "unknown"),
            "version_id": release.get("VERSION_ID", "unknown"),
            "pretty_name": release.get("PRETTY_NAME", "unknown"),
        },
        "kernel": platform.release(),
        "python": platform.python_version(),
        "checks": {},
    }
    cleanup()
    try:
        assert not chain_exists("nat", "WANSIM_POSTROUTING"), "No se pudo limpiar la cadena NAT antes de la prueba"
        assert not chain_exists("filter", "WANSIM_FORWARD"), "No se pudo limpiar la cadena FORWARD antes de la prueba"
        forwarding_before = output("sysctl", "-n", "net.ipv4.ip_forward")
        for name in INTERFACES:
            command("ip", "link", "add", name, "type", "dummy")
            command("ip", "link", "set", name, "up")
        os.environ["WANSIM_V2_EXECUTION_MODE"] = "host"
        os.environ["WANSIM_V2_ALLOW_HOST_APPLY"] = "1"
        agent = NetworkAgent(CommandRunner())
        config = TopologyConfig.model_validate({
            "topology": "nat", "dhcpEnabled": False,
            "l3": {"segment": "10.254", "links": [
                {"wan": "wswan1", "lan": "wslan1", "lanMode": "vlan", "vlans": 1, "startVlan": 100, "baseOctet": 10,
                 "wanMode": "manual", "wanCidr": "198.18.1.2/24", "wanGateway": "198.18.1.1"},
                {"wan": "wswan2", "lan": "wslan2", "lanMode": "access", "vlans": 1, "startVlan": 200, "baseOctet": 20,
                 "wanMode": "manual", "wanCidr": "198.18.2.2/24", "wanGateway": "198.18.2.1"},
            ]},
        })
        with tempfile.TemporaryDirectory() as state:
            repository = ConfigRepository(Path(state) / "state.db")
            configuration = repository.create_configuration("Integración dos WAN", config)
            service = DeploymentService(repository, agent)
            deployed = service.deploy(configuration, apply=True)
            assert deployed.status == "APPLIED", deployed
            assert exists("v1_100"), "No se creó la VLAN de la primera LAN"
            assert has_address("v1_100", "10.254.10.1/24"), "La VLAN no recibió su dirección LAN"
            assert has_address("wslan2", "10.254.20.1/24"), "El puerto de acceso no recibió su dirección LAN"
            assert succeeds("iptables", "-t", "nat", "-C", "WANSIM_POSTROUTING", "-s", "10.254.10.0/24", "-o", "wswan1", "-j", "MASQUERADE")
            assert succeeds("iptables", "-t", "nat", "-C", "WANSIM_POSTROUTING", "-s", "10.254.20.0/24", "-o", "wswan2", "-j", "MASQUERADE")
            assert succeeds("iptables", "-t", "filter", "-C", "WANSIM_FORWARD", "-i", "v1_100", "-o", "wswan1", "-j", "ACCEPT")
            assert succeeds("iptables", "-t", "filter", "-C", "WANSIM_FORWARD", "-i", "wslan2", "-o", "wswan2", "-j", "ACCEPT")
            report["checks"]["apply"] = {
                "status": deployed.status,
                "two_wan": True,
                "vlan_lan": "v1_100:10.254.10.1/24",
                "access_lan": "wslan2:10.254.20.1/24",
                "nat_rules": 2,
                "forward_rules": 4,
            }
            command("ip", "link", "del", "v1_100")
            command("iptables", "-t", "nat", "-D", "POSTROUTING", "-j", "WANSIM_POSTROUTING")
            service = DeploymentService(ConfigRepository(Path(state) / "state.db"), agent)
            # Un servicio recién creado equivale a un reinicio del plano de control: repara en el primer chequeo.
            recovered_nat = service.reconcile_active()
            assert recovered_nat["status"] == "recovered", recovered_nat
            assert has_address("v1_100", "10.254.10.1/24")
            assert succeeds("iptables", "-t", "nat", "-C", "POSTROUTING", "-j", "WANSIM_POSTROUTING")
            assert repository.get_deployment(deployed.id).status == "APPLIED"
            report["checks"]["reconcile_nat"] = {"status": "recovered", "vlan": True, "nat_jump": True}

            netem = agent.apply_netem("wslan2", 40, 5, 1)
            assert netem["ok"], netem
            assert "netem" in output("tc", "qdisc", "show", "dev", "wslan2")
            reset_netem = agent.apply_netem("wslan2", 0, 0, 0)
            assert reset_netem["ok"], reset_netem
            report["checks"]["netem"] = {"applied": True, "reset": True}
            report["checks"]["scenario_restart"] = exercise_scenario_restart(agent, Path(state))

            bridge_config = TopologyConfig.model_validate({
                "topology": "bridge", "dhcpEnabled": False,
                "bridge": {"pairs": [
                    {"input": "wswan1", "output": "wslan1"},
                    {"input": "wswan2", "output": "wslan2"},
                ]},
            })
            bridge_record = repository.create_configuration("Integración Bridge", bridge_config)
            bridge_deployment = service.deploy(bridge_record, apply=True)
            management_guard = bridge_deployment.status == "AWAITING_CONFIRMATION"
            if management_guard:
                bridge_deployment = service.confirm_management(bridge_deployment)
            assert bridge_deployment.status == "APPLIED", bridge_deployment
            assert exists("br_wan1") and exists("br_wan2"), "No se crearon los bridges L2"
            assert output("sysctl", "-n", "net.ipv4.ip_forward") == "1", "Bridge desactivó el forwarding requerido por Docker"
            bridged_filtering = Path("/proc/sys/net/bridge/bridge-nf-call-iptables")
            filtering_active = bridged_filtering.exists() and bridged_filtering.read_text().strip() == "1"
            for member in ("wswan1", "wslan1", "wswan2", "wslan2") if filtering_active else ():
                assert succeeds(
                    "iptables", "-t", "filter", "-C", "WANSIM_FORWARD", "-m", "physdev",
                    "--physdev-is-bridged", "--physdev-in", member, "-j", "ACCEPT",
                ), f"FORWARD (política DROP de Docker) descartaría el tráfico L2 de {member}"
            for bridge in ("br_wan1", "br_wan2"):
                details = json.loads(output("ip", "-j", "-d", "link", "show", bridge))[0]
                stp_state = ((details.get("linkinfo") or {}).get("info_data") or {}).get("stp_state")
                assert stp_state == 1, f"STP no quedó activo en {bridge}: {stp_state}"
            report["checks"]["bridge"] = {
                "status": bridge_deployment.status,
                "pairs": 2,
                "docker_forwarding_preserved": True,
                "stp_enabled": True,
                "management_guard_confirmed": management_guard,
            }
            command("ip", "link", "del", "br_wan1")
            assert service.reconcile_active()["status"] == "drift"
            recovered_bridge = service.reconcile_active()
            assert recovered_bridge["status"] == "recovered", recovered_bridge
            assert agent.verify(bridge_config)["ok"], "El bridge restaurado no coincide con la configuración"
            report["checks"]["reconcile_bridge"] = {"status": "recovered", "stp_and_ports": True}

            snapshot = next(item for item in repository.list_snapshots() if item["configuration_id"] == configuration.id)
            assert snapshot["integrity"], snapshot
            restored = service.restore_snapshot(snapshot["id"])
            assert restored.status == "RESTORED", restored
            assert exists("v1_100"), "La recuperación no restauró la VLAN"
            assert has_address("wslan2", "10.254.20.1/24"), "La recuperación no restauró la LAN de acceso"
            assert repository.active_configuration().id == configuration.id
            report["checks"]["recovery"] = {"status": restored.status, "checksum_verified": True}

            rollback = service.rollback(deployed)
            assert rollback.status == "ROLLED_BACK", rollback
            assert not exists("v1_100"), "La VLAN quedó después del rollback"
            assert not has_address("wslan2", "10.254.20.1/24"), "La dirección de acceso quedó después del rollback"
            assert not has_address("wswan1", "198.18.1.2/24"), "La dirección WAN1 quedó después del rollback"
            assert not has_address("wswan2", "198.18.2.2/24"), "La dirección WAN2 quedó después del rollback"
            assert not chain_exists("nat", "WANSIM_POSTROUTING"), "La cadena NAT administrada quedó después del rollback"
            assert not chain_exists("filter", "WANSIM_FORWARD"), "La cadena FORWARD administrada quedó después del rollback"
            assert output("sysctl", "-n", "net.ipv4.ip_forward") == forwarding_before, "IPv4 forwarding no volvió al valor inicial"
            assert repository.active_configuration() is None, "La configuración quedó activa después del rollback"
            report["checks"]["rollback"] = {
                "status": rollback.status,
                "addresses_restored": True,
                "managed_links_removed": True,
                "iptables_restored": True,
                "forwarding_restored": True,
                "active_configuration": None,
            }
        report["status"] = "passed"
        print("WAN_SIM V2 integration: two WAN, VLAN/access, Bridge, netem, recovery and rollback passed.")
    except BaseException as error:
        report["status"] = "failed"
        report["error"] = f"{type(error).__name__}: {error}"
        annotation = report["error"].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=WAN_SIM host integration::{annotation}", flush=True)
        raise
    finally:
        cleanup()
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_report(report)


if __name__ == "__main__":
    main()
