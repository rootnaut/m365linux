# M365Linux

**Unofficial desktop client for Microsoft 365 on Linux.** Teams, Outlook, Word, Excel, PowerPoint, OneDrive
and SharePoint in one locked-down window, for work/school and personal Microsoft accounts.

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

Status: **alpha**. Screen sharing works on X11 only (the Qt build from PyPI has no PipeWire).

## Run from source

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) and a Linux desktop (X11 or Wayland).

```sh
uv sync
uv run m365linux          # start
uv run m365linux --check  # check your system
uv run m365linux --trace  # diagnostics: navigation decisions (no tokens, nothing written to disk)
```

## Tests

```sh
xvfb-run -a uv run pytest      # writes a JUnit report to reports/junit.xml
uv run ruff check . && uv run mypy && uv run lint-imports
```

## Architecture

- [System architecture](docs/03-system-architecture.md): layers (pure domain core → application coordinators →
  adapters/UI → composition root), ports and adapters, the synchronous decision rule.
- [Security architecture](docs/04-security-architecture.md): gatekeeper, sandbox, sign-in, data handling.
- [Architecture decision records](docs/decisions/).

## License

[GPL-3.0](LICENSE).
