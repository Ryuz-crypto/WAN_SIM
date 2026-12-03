# Project Structure

Version `5.0.0` turned the V1 monolith into function-based modules under `lib/`. Version `5.0.1-rc.1` added authenticated upgrades from the private repository. The `5.0.1-rc.2` candidate recovers the active topology and coordinates agent and control-plane restarts. The `5.0.1-rc.3` candidate fixes reboot start-up (hot backups, tolerant systemd dependencies, immediate topology recovery, V1 L3/NAT restore) and Bridge L2 traffic dropped by Docker's `FORWARD DROP` policy. Version `4.2.0-stable` remains the recommended production release. `v4.1.0-stable`, `v3.0.1-stable`, `v2.0.13-stable` and `v1.119-stable` remain available as previous stable releases. `WANsim2.sh` remains the V1 entrypoint and `install-v2.sh` is the all-in-one lifecycle command for V2 and later versions.

Current layout:

```text
WAN_SIM/
  WANsim2.sh              # Main simulator and installer entrypoint
  install-v2.sh           # All-in-one V2/V3 installer and lifecycle entrypoint
  installer/              # Wizard, lifecycle, platform, security, agent and systemd modules
  packaging/              # Reproducible DEB/RPM builders and bootstrap command
  VERSION                 # Single source for the released version
  README.md               # User installation and operating guide
  tests/
    test_l3_access.py     # L3 access/tagged regression tests without root
    test_installer_v2.py  # Installer structure and security contracts
  docs/
    PROJECT_STRUCTURE.md  # Notes for future modularization
  lib/
    logging.sh            # log_message setup (tmp/file) and console logging
    platform.sh           # OS detection, package manager, service names
    network.sh            # IP/WAN primitives, cleanup, port and interface restore
    config.sh             # Atomic config file read/write and reuse prompt
    persist.sh            # Boot persistence: bridges L2 + tc/netem state
    services.sh           # systemd unit generation for the dashboard
    telegram.sh           # Telegram runtime bootstrap and helpers
    tls.sh                # HTTPS certificate normalization and validation
    dashboard.sh          # Flask dashboard generation (Python template)
    flow.sh               # Orchestrated main-flow steps called by main()
  v2/
    backend/              # FastAPI control plane, SQLite state and transaction engine
    frontend/             # React + TypeScript operational interface
    deploy/               # Docker Compose and Nginx proxy definitions
    integration/          # Container and Vagrant Linux acceptance matrices
```

The V1 entrypoint sources `lib/` to preserve `./WANsim2.sh` compatibility. The V2/V3 control plane is deliberately isolated; it does not replace the stable V1 dashboard or alter the V1 installer.

V5.0.0 completes the split described below: `WANsim2.sh` is now a thin entrypoint that sources `lib/*.sh` and calls `main()`, which runs the same flow steps in the same order (preflight, interactive config, network apply, state save, runtime checks, dashboard generation, finalize). Behavior is preserved; changes are isolated per module. The install command is unchanged:


```bash
./WANsim2.sh
```

WAN_SIM V2/V3 uses FastAPI as the control plane and a separate React + TypeScript interface as the operator console. Its privileged `NetworkAgent` runs natively under `wansim-agent.service`; FastAPI reaches it through a group-restricted, HMAC-authenticated Unix socket. It defaults to `dry-run` and persists drafts, active configuration, host snapshots and deployment results in SQLite.

Run V1 regression tests with `python3 -m unittest discover -s tests -v`, V2 API tests with `PYTHONPATH=v2/backend python3 -m unittest discover -s v2/backend/tests -v`, ReactUI checks with `cd v2/frontend && npm install && npm run build`, and shell syntax checks with `for script in WANsim2.sh lib/*.sh; do bash -n "$script"; done`.
