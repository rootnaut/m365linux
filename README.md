<p align="center">
  <img src="assets/m365linux-512.png" width="180" alt="M365 Linux logo: pixel-art Tux">
</p>

<h1 align="center">M365 Linux</h1>
<p align="center"><em>Microsoft 365 on Linux, in one locked-down window</em></p>

**Unofficial desktop client for Microsoft 365.** Teams, Outlook, Word, Excel, PowerPoint, OneDrive and
SharePoint in one app, for work/school and personal Microsoft accounts.

> M365Linux is an independent open-source project and is **not affiliated with, endorsed or sponsored by
> Microsoft**. Microsoft 365, Teams, Outlook, Word, Excel, PowerPoint, OneDrive and SharePoint are trademarks of
> the Microsoft group of companies.

![M365Linux welcome screen](docs/screenshots/welcome-light.png)

## Why

- **One window, app tabs on top**: switch between Teams, Outlook and Office; tabs load when you open them and
  share one sign-in.
- **Only Microsoft 365 loads inside**: every navigation, popup, permission and download passes a pure-Python
  gatekeeper; everything else opens in your browser or is blocked.
- **Sign-in stays in the app**: work/school and personal accounts, MFA (Authenticator, codes, security keys /
  FIDO2), organisation sign-in pages.
- **Private by default**: ads and Microsoft telemetry are blocked inside the app; no telemetry of our own.
- **Sandboxed engine**: Chromium renderer sandbox (namespaces + seccomp) is verified at every start.
- **Desktop integration**: tray, notifications, Teams meeting links (`msteams:`), light/dark theme.

Status: **alpha**. Known limits:

- Screen sharing works on X11 only: the Qt build from PyPI has no PipeWire ([ADR-0015](docs/decisions/ADR-0015-pypi-wheels-x11-screen-share.md)).
- OneDrive and SharePoint stay greyed out for now: the lookup of your organisation's SharePoint address is
  blocked partway through sign-in. A fix is in progress.

## Install

M365Linux will be published as a ready-to-install package — no Python or terminal needed:

| Where | Status |
|---|---|
| **Snap Store** / **Ubuntu App Center** — `sudo snap install m365linux` | coming soon |
| Other distributions (Flathub, .deb/.rpm) | planned |

After installing, open **M365 Linux** from your applications menu and sign in with your Microsoft account.
Teams meeting links (`msteams:`) open in the app automatically.

Useful commands once installed:

```sh
m365linux --check   # check whether your system supports everything (sandbox, screen sharing, security keys)
m365linux --trace   # diagnostics for bug reports: shows what was allowed/blocked (no tokens, nothing saved)
```

## For developers: build and test from source

Requires Python 3.12, a Linux desktop (X11 or Wayland) and one system library Qt needs to open windows:

```sh
sudo apt install libxcb-cursor0
```

With [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run m365linux                # start
xvfb-run -a uv run pytest       # tests (writes a JUnit report to reports/junit.xml)
uv run ruff check . && uv run mypy && uv run lint-imports
```

Or with plain pip:

```sh
python3 -m venv .venv
.venv/bin/pip install -e . pytest pytest-qt pytest-cov ruff mypy import-linter
.venv/bin/python -m m365linux   # start (add --trace to see what is allowed/blocked)
xvfb-run -a .venv/bin/python -m pytest
```

To build the snap: `snapcraft` in the project folder (recipe in [snap/snapcraft.yaml](snap/snapcraft.yaml)).

## Architecture

![M365Linux architecture](docs/architecture.png)

- **[How M365Linux works](docs/ARCHITECTURE.md)** — start here: a plain-language tour of how the app is built.
- [System architecture](docs/03-system-architecture.md): layers (pure domain core → application coordinators →
  adapters/UI → composition root), ports and adapters, the synchronous decision rule.
- [Security architecture](docs/04-security-architecture.md): gatekeeper, sandbox, sign-in, data handling.
- [Architecture decision records](docs/decisions/).

## Support the project

M365Linux is free and open source. If it helps you, you can support its development through
**[GitHub Sponsors](https://github.com/sponsors/sysn00b)** — GitHub takes no fee on sponsorships from
personal accounts, so your support goes to the developer.

## Credits

- **[sysn00b](https://github.com/sysn00b)** — creator and maintainer.

## License

[GPL-3.0](LICENSE).
