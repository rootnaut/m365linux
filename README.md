<p align="center">
  <img src="assets/m365linux-512.png" width="180" alt="M365 Linux logo: pixel-art Tux">
</p>

<h1 align="center">M365 Linux</h1>
<p align="center"><em>Microsoft 365 on Linux, in one locked-down window</em></p>

M365 Linux is an unofficial desktop client for Microsoft 365. It is not a browser with a bookmark bar: Teams,
Outlook, Word, Excel, PowerPoint, OneDrive and SharePoint run as tabs in one window, behind a gatekeeper that
decides what may load, open, ask for permissions or download. It works with work/school and personal Microsoft
accounts, and everything outside Microsoft 365 goes to your own browser or is blocked.

- **One window, one sign-in.** App tabs sit on top and load when you open them; Teams, Outlook and Office share
  a single session.
- **Private by default.** Ads and Microsoft telemetry are blocked inside the app, and the app sends no telemetry
  of its own.
- **Only Microsoft 365 loads inside.** Every navigation, popup, permission and download passes a pure-Python
  gatekeeper; anything else opens in your browser or is blocked.
- **Sign-in stays in the app.** Work/school and personal accounts, MFA (Authenticator, codes, security keys /
  FIDO2) and organisation sign-in pages all work in the window.
- **Sandboxed engine.** The Chromium renderer sandbox (namespaces + seccomp) is verified at every start.
- **Fits the desktop.** Tray icon, notifications, Teams meeting links (`msteams:`) and light/dark theme.

Status: **alpha**. Known limits:

- Screen sharing works on X11 only: the Qt build from PyPI has no PipeWire ([ADR-0015](docs/decisions/ADR-0015-pypi-wheels-x11-screen-share.md)).
- OneDrive and SharePoint stay greyed out for now: the lookup of your organisation's SharePoint address is
  blocked partway through sign-in. A fix is in progress.

## Install

M365Linux will be published as a ready-to-install package. No Python or terminal needed:

| Where | Command | Status |
|---|---|---|
| **Snap Store** / **Ubuntu App Center** | `sudo snap install m365linux` | coming soon |
| Other distributions (Flathub, .deb/.rpm) | | planned |

After installing, open **M365 Linux** from your applications menu and sign in with your Microsoft account.
Teams meeting links (`msteams:`) open in the app automatically.

Useful commands once installed:

```sh
m365linux --check   # check whether your system supports everything (sandbox, screen sharing, security keys)
m365linux --trace   # diagnostics for bug reports: shows what was allowed/blocked (no tokens, nothing saved)
```

## For developers: run from source

Requires Python 3.12, a Linux desktop (X11 or Wayland) and one system library Qt needs to open windows:

```sh
sudo apt install libxcb-cursor0
```

### With uv

```sh
uv sync
uv run m365linux                # start (add --trace to see what is allowed/blocked)
```

### With pip

Pinned versions; every download is checked against its hash.

```sh
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m m365linux   # start (add --trace to see what is allowed/blocked)
```

Dependencies are declared in `pyproject.toml`. After changing them, refresh the pinned files with
`uv export --no-dev -o requirements.txt` and `uv export --only-dev -o requirements-dev.txt`.

## Tests

The tests open real windows, so they run inside a virtual display (`xvfb-run`, package `xvfb`). Each run
writes a JUnit report to `reports/junit.xml`.

```sh
xvfb-run -a uv run pytest                    # with uv
xvfb-run -a .venv/bin/python -m pytest       # with pip
```

Code checks (style, types, layer rules):

```sh
uv run ruff check . && uv run mypy && uv run lint-imports                 # with uv
.venv/bin/ruff check . && .venv/bin/mypy && .venv/bin/lint-imports      # with pip
```

## Build the snap

`snapcraft` in the project folder (recipe in [snap/snapcraft.yaml](snap/snapcraft.yaml)).

## Architecture

![M365Linux architecture](docs/architecture.png)

- **[How M365Linux works](docs/ARCHITECTURE.md)**: start here, a plain-language tour of how the app is built.
- [System architecture](docs/03-system-architecture.md): layers (pure domain core → application coordinators →
  adapters/UI → composition root), ports and adapters, the synchronous decision rule.
- [Security architecture](docs/04-security-architecture.md): gatekeeper, sandbox, sign-in, data handling.
- [Architecture decision records](docs/decisions/).

## Support the project

M365Linux is free and open source. If it helps you, you can support its development through
**[GitHub Sponsors](https://github.com/sponsors/sysn00b)**. GitHub takes no fee on sponsorships from
personal accounts, so your support goes to the developer.

## License

[GPL-3.0](LICENSE).

## Trademarks

M365 Linux is an independent open-source project, not affiliated with, endorsed or sponsored by Microsoft.
Microsoft 365, Teams, Outlook, Word, Excel, PowerPoint, OneDrive and SharePoint are trademarks of the Microsoft
group of companies.
