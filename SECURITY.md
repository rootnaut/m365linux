# Security

M365 Linux is built so that a Microsoft 365 web app can do as little as possible outside its own window,
and so that nothing about you leaves your computer except your normal Microsoft 365 traffic.

## How the app protects you

### Sandboxed browser engine
- The pages run in Qt WebEngine (Chromium) with its **renderer sandbox switched on**: every page runs in a
  separate process, isolated with Linux namespaces and a seccomp system-call filter.
- The app **checks at every start that the sandbox works** and refuses to run without it. There is no
  "no sandbox" fallback.
- On Ubuntu 23.10 and newer the `.deb` installs an AppArmor profile so the sandbox can start; the snap
  gets the same through its confinement.

### Only Microsoft 365 loads inside
- A gatekeeper written in plain Python checks **every navigation, popup, permission request and
  download** before the engine acts on it. The rules are a fixed list of Microsoft 365 addresses, and
  they are covered by unit tests.
- Links to any other website open in your normal browser, or are blocked. Advertising networks never
  load.
- Camera, microphone and screen sharing are available to Teams only, and only after you allow them.
  Teams and Outlook may show notifications. Location, clipboard reading and every other permission are
  always refused.
- Downloads are saved only after you confirm, and risky file types (scripts, installers, programs) get a
  warning first.

### Your sign-in and your data
- **The app never sees or stores your password.** You sign in on Microsoft's own sign-in page; security
  keys (FIDO2) talk to the browser engine directly.
- Like any browser, the app keeps Microsoft's session cookies so you stay signed in. They are stored in
  your home folder (`~/.local/share/m365linux`) in folders only your user can read.
- **Signing out** ends the session at Microsoft and **deletes all local app data** (profile, cache,
  sign-in state), so the next sign-in starts fresh.

### No telemetry
- Microsoft's telemetry inside the web apps is blocked, and **the app sends no data of its own**.
- The update check is **opt-in**: once a day it downloads a version number from this repository, nothing
  else, and nothing is installed automatically.
- Crash records stay on your computer. You are shown the full text and decide whether to report it.
- The app's own log records only which website addresses were allowed or blocked: no page content, no
  tokens.

### Hardened start-up
- Refuses to run as root, switches off core dumps, removes unexpected environment variables, and
  allows only one running copy.
- Release files are published with SHA-256 checksums; Python dependencies are pinned with hashes.

## Reporting a problem

**Most security problems: open a public issue.** Examples: a Microsoft page that should open in the app
but goes to your browser (or the other way round), a permission you think the app should not grant, a
missing warning. Use the **Bug report** on the
[Issues](https://github.com/sysn00b/m365linux/issues) page and include the output of
`m365linux --check`.

**A vulnerability that could be used against people before a fix exists**, for example a way for a web
page to escape the sandbox, run code, read your session or get around the gatekeeper: please report it
**privately** through
[GitHub's private vulnerability reporting](https://github.com/sysn00b/m365linux/security/advisories/new).
Posting it publicly would show attackers how to use it while every user is still unprotected. You get
an answer within 7 days; once the fix is released the report is published, and you are credited unless
you prefer otherwise.

Never include passwords, tokens or other people's data in a report.

## Supported versions

Only the latest release receives fixes. When Qt WebEngine (Chromium) publishes a security update, a new
release follows within 14 days.

## Out of scope

Problems in Microsoft 365 services themselves (report those to Microsoft) and in Qt WebEngine / Chromium
(report those upstream; we ship their fixes).
