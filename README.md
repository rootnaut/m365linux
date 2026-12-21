<p align="center">
  <img src="assets/m365linux-512.png" width="180" alt="M365 Linux logo: pixel-art Tux">
</p>

<h1 align="center">M365 Linux</h1>
<p align="center"><em>Microsoft 365 on Linux, in one locked-down window</em></p>
<p align="center">
  <a href="https://snapcraft.io/m365linux">
    <img src="https://snapcraft.io/en/dark/install.svg" alt="Get it from the Snap Store" height="56">
  </a>
</p>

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
- **Sandboxed engine.** The Chromium renderer sandbox (namespaces + seccomp) is verified at every start. The snap
  is the exception: there the snap's confinement takes its place ([SECURITY.md](SECURITY.md)).
- **Fits the desktop.** Tray icon, notifications, Teams meeting links (`msteams:`) and light/dark theme.
- **Keyboard shortcuts.** Ctrl+1 to Ctrl+7 open the app tabs in order, Alt+Left goes back, F5 reloads,
  Ctrl+, opens Settings, F10 shows the tab bar when it hides itself, and Ctrl+Q quits.

## Installation

### Package repositories

**Snap Store** (also in the Ubuntu App Center as M365 Linux): updates arrive by themselves.

```sh
sudo snap install m365linux
```

Coming soon: the AUR and Debian/RPM repositories.

### Manual download

Download the package for your distribution from
[GitHub Releases](https://github.com/rootnaut/m365linux/releases/latest): available as **deb**, **rpm**,
**Arch pkg.tar.zst**, **AppImage**, **snap** and **tar.gz**.

| Distribution | File | Install |
|---|---|---|
| Ubuntu, Debian, Linux Mint, Pop!_OS | `m365linux_<version>_amd64.deb` | `sudo apt install ./m365linux_<version>_amd64.deb` |
| Fedora | `m365linux-<version>.x86_64.rpm` | `sudo dnf install ./m365linux-<version>.x86_64.rpm` |
| Arch, Manjaro, EndeavourOS | `m365linux-<version>-x86_64.pkg.tar.zst` | `sudo pacman -U ./m365linux-<version>-x86_64.pkg.tar.zst` |
| Ubuntu (snap) | `m365linux_<version>_amd64.snap` | `sudo snap install --dangerous ./m365linux_<version>_amd64.snap` |
| Any other distribution (AppImage) | `m365linux-<version>-x86_64.AppImage` | `chmod +x m365linux-<version>-x86_64.AppImage`, then run it |
| Any other distribution (archive) | `m365linux-<version>-linux-x86_64.tar.gz` | unpack, then run `./m365linux-<version>/m365linux` |

> [!TIP]
> For AppImage files, use [Gear Lever](https://flathub.org/apps/it.mijorus.gearlever) or
> [AppImageLauncher](https://github.com/TheAssassin/AppImageLauncher) for menu entries and updates.

> [!IMPORTANT]
> On Ubuntu 23.10 and newer, use the deb or the snap: the AppImage and the archive cannot start the browser engine's sandbox
> there, and the app does not run without it.

> [!NOTE]
> The snap starts with camera, microphone and security keys turned off. In **Settings › Apps › M365 Linux**,
> turn on **Use your camera**, **Record audio** and **Read/write access to U2F devices exposed**, then restart
> the app. On desktops without that page, run
> `sudo snap connect m365linux:camera`, `sudo snap connect m365linux:audio-record` and
> `sudo snap connect m365linux:u2f-devices`.

> [!TIP]
> Check your download against `SHA256SUMS` from the same release: `sha256sum -c --ignore-missing SHA256SUMS-<version>`.

> [!NOTE]
> Every package brings its own Python and Qt; deb, rpm and Arch packages pull in the few system libraries Qt
> needs. On Ubuntu 23.10 and newer the deb also installs an AppArmor profile that lets the browser engine's sandbox start.

### Quick start

1. Install using your preferred method above.
2. Launch **M365 Linux** from your applications menu, or run `m365linux` in a terminal.
3. Sign in with your work/school or personal Microsoft account. Teams meeting links (`msteams:`) open in the
   app automatically.

Useful commands:

```sh
m365linux --check   # check whether your system supports everything (sandbox, screen sharing, security keys)
m365linux --trace   # diagnostics for bug reports: shows what was allowed/blocked (no tokens, nothing saved)
```

## Contributing

Help is welcome, with or without code: test the app on your distribution, ask and share in
[Discussions](https://github.com/rootnaut/m365linux/discussions), report bugs in
[Issues](https://github.com/rootnaut/m365linux/issues). How to do each, plus running from source,
tests and building the packages: [CONTRIBUTING.md](CONTRIBUTING.md). Security: [SECURITY.md](SECURITY.md).

## Architecture

![M365 Linux architecture](docs/architecture.svg)

- **[How M365Linux works](docs/ARCHITECTURE.md)**: start here, a plain-language tour of how the app is built.
- [System architecture](docs/03-system-architecture.md): layers (pure domain core → application coordinators →
  adapters/UI → composition root), ports and adapters, the synchronous decision rule.
- [Security architecture](docs/04-security-architecture.md): gatekeeper, sandbox, sign-in, data handling.
- [Architecture decision records](docs/decisions/).

## Support the project

M365Linux is free and open source. If it helps you, you can support its development through
**[GitHub Sponsors](https://github.com/sponsors/rootnaut)**. GitHub takes no fee on sponsorships from
personal accounts, so your support goes to the developer.

## License

[GPL-3.0](LICENSE).
