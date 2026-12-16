# How M365Linux works

This is a plain-language tour of M365Linux for anyone who wants to understand, review or contribute to it.
No prior knowledge of the code is needed. Technical terms are explained the first time they appear.

For the detailed reference, see [03-system-architecture.md](03-system-architecture.md),
[04-security-architecture.md](04-security-architecture.md) and the [decision records](decisions/).

![M365Linux architecture: composition root, presentation and adapters, application, domain core](architecture.svg)

The picture's source is [architecture.svg](architecture.svg).

---

## 1. The idea in one paragraph

M365Linux is a desktop window that shows Microsoft 365 web apps (Teams, Outlook, Word, Excel, PowerPoint,
OneDrive, SharePoint) using a built-in web engine. Unlike a normal browser it is **not** allowed to go anywhere:
a small, strict "gatekeeper" decides every time a page wants to open something, and only Microsoft 365 and
Microsoft sign-in pages may load inside the app. Everything else opens in your normal browser or is blocked.

## 2. The building blocks

```
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ main            Starts everything and plugs the parts together           │
 ├───────────────────────────────┬──────────────────────────────────────────┤
 │ ui                            │ infra                                    │
 │ Window, app tabs, dialogs,    │ Web engine (Qt WebEngine), files,        │
 │ security-key and screen-share │ settings, audit log, notifications,      │
 │ pickers, theme, icons         │ Linux checks, system browser             │
 ├───────────────────────────────┴──────────────────────────────────────────┤
 │ app            Coordinators: what to do next (start-up, tabs, sign-out,  │
 │                downloads, permissions questions)                          │
 ├──────────────────────────────────────────────────────────────────────────┤
 │ domain         The gatekeeper: pure rules, no screen, no network, no files│
 └──────────────────────────────────────────────────────────────────────────┘
   boot (runs first, before any of the above): safety checks at start-up
```

Each layer may only use the layers **below** it. This is checked automatically on every change
(a tool called *import-linter* fails the build if, say, the gatekeeper tried to use the screen).

| Folder (`src/m365linux/…`) | What lives there | Why it is separate |
|---|---|---|
| `domain/` | The rules: which addresses are Microsoft 365, what a click may open, which permissions are allowed, how addresses are checked | Pure Python. It cannot touch the network, the screen or files, so it is fast and fully testable. A bug here can't leak data on its own. |
| `app/` | Coordinators that use the rules: start-up, tabs, sign-in state, sign-out, downloads, questions to the user | Holds the "story" of the app, still without Qt. It talks to the outside world only through **ports** (see §5). |
| `infra/` | Adapters: the Qt web engine, settings files, the audit log, notifications, Linux checks, opening your browser | The only places that touch Qt, files or the operating system. |
| `ui/` | The window, the tab bar, dialogs, the security-key and screen-share pickers, colours and icons | Everything you see. |
| `boot/` | The start-up guard | Runs before anything else and before Qt is even loaded (§3). |
| `main/` | The composition root | One place that builds every part and connects them. |

## 3. What happens when you start the app

1. **Start-up guard** (`boot/guard.py`) — refuses to run as administrator (root), accepts only a few known
   command-line options and one Teams link, removes unknown environment variables, creates private folders
   (readable only by you), makes sure only one copy runs, and finishes a pending sign-out wipe.
2. **Building the app** (`main/gui.py`) — creates the web engine with one private profile, the window, the
   coordinators, and connects them.
3. **Sandbox check** (`app/startup.py`) — the app opens a blank page and checks that the web engine's sandbox
   is really active (the page runs in separate Linux namespaces with a system-call filter). **If not, the app
   refuses to start.** In the snap, the store allows no engine sandbox, so the app checks the snap's own
   confinement instead (ADR-0019).
4. **Welcome or your apps** — first time: the welcome screen. Signed in before: Teams opens.

Each app tab loads only when you first click it, and all tabs share one sign-in (one browser profile).

## 4. What happens when a page wants to open something

This is the heart of the app. Every time a page in the window wants to navigate, open a popup, use your
camera, start a download or ask for a security key, the web engine **stops and asks**:

```
 page wants to go to an address
        │
        ▼
 infra/web.py  ── asks, and waits for the answer ──▶  app/policy.py ──▶ domain/nav.py (the rules)
        ▲                                                                   │
        └──────────────────────  ALLOW / BLOCK / open in browser / …  ◀─────┘
```

- **Synchronous rule:** the engine waits for the answer, so nothing can slip through while the app is still
  thinking. Anything slower (showing a message, writing the audit log) happens right after, never during.
- **Fail closed:** if anything goes wrong while deciding, the answer is "block" or "deny", never "allow".
- **What the rules look at:** the exact address (checked by a strict parser that rejects disguised addresses),
  whether *you* clicked or a script did, which app the page belongs to, and where the current chain of
  redirects started.

Examples:

| Situation | Decision |
|---|---|
| You click a link to a news site in a Teams chat | Opens in your normal browser |
| A script in a page tries to go to an unknown site | Blocked |
| Teams sends you to Microsoft sign-in | Allowed in the app |
| Your company's own sign-in page (ADFS, Okta…) right after Microsoft's sign-in | Allowed in the app |
| You click a Word document from your organisation | Opens in the Word tab |
| An advert or Microsoft telemetry request | Blocked before it leaves your computer |
| Outlook "open in new window" | Opens as a window inside the app |

## 5. Ports and adapters (how the parts talk)

The coordinators in `app/` never call Qt directly. They call **ports**: small described interfaces in
`app/ports.py` such as *"show this message"*, *"load this address in that page"*, *"save the settings"*.
The `infra/` and `ui/` folders contain **adapters** that implement those ports with real Qt code.

Why: the coordinators can be tested with simple fakes (`tests/app/fakes.py`) in milliseconds, and the
real Qt parts can be replaced or fixed without touching the rules.

## 6. Signing in

- Work/school and personal Microsoft accounts are both supported. Microsoft's own redirects decide which kind
  you have; the app follows them inside the window.
- Multi-factor sign-in (Authenticator, codes, phone, **security keys / FIDO2**) happens on Microsoft's pages.
  Security keys use the engine's built-in WebAuthn; the app only shows the PIN/touch dialog
  (`ui/authui.py`) and never sees your credentials.
- Only Microsoft's own apps may complete a sign-in inside the app (checked by their public app IDs).
- Sign-in data lives in one private browser profile on your disk. **Sign out** deletes it: the app writes a
  marker, closes everything, signs out at Microsoft, restarts, and the start-up guard deletes the profile
  before anything loads.

## 7. Security in layers

1. **Engine sandbox** — every web page runs in separate processes with no view of your files, network setup
   or other programs (verified at every start). The snap has the snap's confinement instead (ADR-0019).
2. **Address allow-list** — only Microsoft 365 and sign-in pages load inside (§4).
3. **No bridge** — pages cannot run programs or read files. Downloads need your confirmation in a save
   dialog; camera, microphone and screen sharing ask you first; screen sharing never gets remembered.
4. **Private data** — app folders are readable only by you; the audit log records which site was blocked or
   allowed, never full addresses, tokens or message content.
5. **Ads and telemetry blocked** — requests to ad networks and Microsoft telemetry are dropped.

## 8. Where things are stored

| What | Where (Linux standard folders) |
|---|---|
| Browser profile (sign-in, cache of the web apps) | `~/.local/share/m365linux/profile` |
| Settings | `~/.config/m365linux/settings.ini` |
| Audit log, crash records | `~/.local/state/m365linux/` |
| Download staging (cleared at every start) | `~/.cache/m365linux/staging` |

Nothing is sent anywhere except to Microsoft 365 itself. Crash reports stay on your computer unless you choose
to report them.

## 9. Tests

- `tests/domain` — every rule, including attack sequences that must stay blocked and a random "fuzz" test.
- `tests/app` — the coordinators with fakes.
- `tests/infra`, `tests/integration` — real files, the real web engine against a local test server.
- `tests/ui` — the window and dialogs (safe default buttons, accessibility names, contrast).
- `tests/arch` — architecture rules (e.g. Microsoft addresses only in the catalogue).

Run `xvfb-run -a uv run pytest`. Each run also writes a JUnit report (`reports/junit.xml`).

## 10. Where to start reading

1. `domain/catalogue.py` — which Microsoft addresses belong to which app.
2. `domain/nav.py` — the navigation rules (start with `decide_navigation`).
3. `app/policy.py` — how the rules are applied to real pages.
4. `infra/web.py` — how Qt WebEngine events reach the rules.
5. `main/gui.py` — how everything is put together.

## Glossary

- **Qt / PySide6** — the toolkit used for the window; PySide6 is its Python version.
- **Qt WebEngine** — the Chromium-based web engine inside Qt.
- **Gatekeeper** — the rules in `domain/` that decide what may load.
- **Port / adapter** — an interface the coordinators use / the code that implements it with Qt.
- **Sandbox** — operating-system isolation of the web pages.
- **FIDO2 / WebAuthn** — the standard for signing in with a security key.
- **Federation** — your organisation's own sign-in page that Microsoft hands you over to.
