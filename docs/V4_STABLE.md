# WAN_SIM v4.1.0 Stable

`v4.1.0-stable` is the recommended public release for Ubuntu.

## Highlights

- ReactUI available in Spanish, English and Portuguese with persistent browser preference.
- Telegram menu available in all three languages with a persistent preference per Chat ID.
- Telegram works with only the token through automatic polling; HTTPS webhook remains optional.
- Live telemetry, PCAP capture, configuration lifecycle, snapshots, TLS and visual customization.
- Transactional apply, connectivity verification and automatic rollback.

## Upgrade On Ubuntu

```bash
sudo wansim backup
sudo wansim upgrade v4.1.0-stable
sudo wansim doctor
```

Existing bots and configurations are retained. Use the language selector in the header, or **Idioma / Language** in Telegram.
