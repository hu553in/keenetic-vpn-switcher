# Keenetic VPN switcher

[![CI](https://github.com/hu553in/keenetic-vpn-switcher/actions/workflows/ci.yml/badge.svg)](https://github.com/hu553in/keenetic-vpn-switcher/actions/workflows/ci.yml)

Private Telegram bot that lists configured devices, applies the selected Keenetic VPN or non-VPN
routing policy by MAC address, and saves the router configuration. Only listed Telegram user IDs can
make changes.

## Requirements

- Python 3.15 or newer
- `uv`
- Make
- Telegram bot token
- Keenetic router credentials
- Existing Keenetic policies for VPN and non-VPN routing
- Optional: Docker for deployment

## Setup

Local setup:

```bash
make ensure-env
```

Published image:

```bash
docker pull ghcr.io/hu553in/keenetic-vpn-switcher:latest
```

CI publishes pushes to `main`. Manual runs only check the image unless you select `publish` on
`main`. Use `latest` for `main`, `sha-*` for a commit, or pin
`ghcr.io/hu553in/keenetic-vpn-switcher@sha256:<digest>` for an immutable deployment.

Local image:

```bash
docker build -t keenetic-vpn-switcher .
```

## Configuration

| Name                 | Required | Default              | Description                         |
| -------------------- | -------- | -------------------- | ----------------------------------- |
| `BOT_TOKEN`          | Yes      | -                    | Telegram bot token                  |
| `ROUTER_PASSWORD`    | Yes      | -                    | Keenetic router password            |
| `ALLOWED_USER_IDS`   | Yes      | -                    | Comma-separated Telegram user IDs   |
| `DEVICES_JSON`       | Yes      | -                    | JSON array of `[name, mac]` pairs   |
| `ROUTER_URL`         | No       | `http://192.168.1.1` | Keenetic web API base URL           |
| `ROUTER_USER`        | No       | `admin`              | Keenetic username                   |
| `VPN_POLICY_NAME`    | No       | `Policy0`            | Policy applied when VPN is enabled  |
| `NO_VPN_POLICY_NAME` | No       | `Policy1`            | Policy applied when VPN is disabled |

Set the four required values in `.env`.

## Usage

Run from a checkout:

```bash
uv run --locked --no-dev --env-file .env python3 main.py
```

Docker:

Copy `.env` to `.env.docker` with private permissions (`umask 077`) and remove only the outer single
quotes around `DEVICES_JSON` (keeping the original `.env` for `uv`). `docker run --env-file` passes
values literally.

```bash
docker run --rm --env-file .env.docker ghcr.io/hu553in/keenetic-vpn-switcher:latest
```

Replace the published image name with `keenetic-vpn-switcher` to run the local image.

Open `/start` in Telegram, choose a device, then choose the VPN action.

## Development

Requires Make, Bun, `lefthook`, `actionlint`, and `shellcheck`.

```bash
make install-deps
make check
```

Run `make check-static` to skip the vulnerability audit and tests. Append `-fix` to either target to
apply fixes first. For optional Git hooks, install Cocogitto (`cog`) and run `lefthook install`.

## License

[MIT](LICENSE)
