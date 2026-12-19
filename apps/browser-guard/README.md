# Gateway Guard (Browser AI desktop agent)

Desktop agent for Target Websites, Prompt Logs, and Guard Bot — **Windows + macOS**.

## One-click build (recommended)

From repo root (`gateway_product/`), after `.env` has `SERVER_DOMAIN` (+ Guard secret):

| Command | Host | Output |
|---------|------|--------|
| `make sync-guard-config` | any | Sync configs/docs from `.env` |
| `make build-guard-windows` | **Windows** + Inno Setup 6 | `release/Gateway_Guard_Setup.exe`, ZIP, portable EXE |
| `make build-guard-mac` | **Mac** | `.app`, Safari, ZIP, `.pkg`, `.dmg` |
| `make build-guard-mac-pkg` | **Mac** (after mac build) | `.pkg` installer |
| `make build-guard-mac-dmg` | **Mac** (after mac build) | `.dmg` disk image |
| `make help-guard` | any | List Guard targets |

Same targets work via `make -C apps/browser-guard …`.

**No `make` on Windows?** Use the same pipeline directly:

```bat
apps\browser-guard\installer\build_installer.bat
```

Underlying scripts are unchanged: `installer/build_installer.bat`, `installer/build_macos.sh`, `scripts/sync_config_from_env.py`.

## Windows setup

| Package | How |
|---------|-----|
| `release/Gateway_Guard_Setup.exe` | Inno installer (preferred for employees) |
| `release/Gateway_Guard.exe` | Portable / latest PyInstaller build |

Build on Windows: `make build-guard-windows` (or `installer\build_installer.bat`)

See `release/INSTALL_WINDOWS.txt`.

**Uninstall / turn OFF:** Windows Settings → Apps → Gateway Guard → Uninstall (company uninstall key).

## macOS setup

| Package | How |
|---------|-----|
| `release/mac/YP_Raksha.dmg` | World-standard download — open → drag `.app` or run `YP_Raksha_Setup.pkg` |
| `release/mac/YP_Raksha_Setup.pkg` | Full installer (LaunchAgent / extension staging; like Windows Setup.exe) |
| `release/mac/YP_Raksha_macOS.zip` | `.app` + Install / Uninstall `.command` scripts |
| `release/mac/YP_Raksha.app` | PyInstaller app bundle (after build) |

Build **on a Mac**:

```bash
make build-guard-mac
# or rebuild only:
make build-guard-mac-pkg
make build-guard-mac-dmg
```

Or: `cd apps/browser-guard && ./installer/build_macos.sh`

Then copy `release/mac/` artifacts onto the Gateway server under `apps/browser-guard/release/` and redeploy so **Download Setup ZIP** includes them.

See:

- `release/INSTALL_MACOS.txt` — install / turn ON
- `release/UNINSTALL_MACOS.txt` — turn OFF / uninstall
- `installer/EMPLOYEE_README_MAC.txt` — employee one-pager

**Uninstall / turn OFF:** double-click `Uninstall_Gateway_Guard.command` (same company uninstall key as Windows).

## Deploy to server

Copy Windows and/or macOS artifacts into `apps/browser-guard/release/` and redeploy so **Browser AI → Setup → Download Setup ZIP** ships them.

### Reverse proxy (1000+ Guards)

Guard long-polls `POST /api/browser-ai/agents/wait-command` (~25s server hold, ~35s client). Set reverse-proxy / ALB **idle or read timeout ≥ 45s** (e.g. nginx `proxy_read_timeout 60s`) so the chain stays: server 25s < client 35s < proxy 45–60s.
