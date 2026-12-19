# 03 — System Architecture

- **Version:** 3.2 (REV-007: D-064…D-066 · REV-003: D-050…D-053 · REV-004: D-054…D-056 · REV-005: D-058…D-060)
- **Status:** ✅ Approved (D-057; v3.1 refinements via D-058…D-060)
- **Date:** 2026-11-04
- **Related:** [04-security-architecture.md](04-security-architecture.md), [decision records](decisions/README.md) (ADR-0001 onwards). Requirement, use-case and review IDs (FR-…, UC-…, REV-…, D-…) refer to the project's internal planning records.

Confidence tags: **[Verified]** checked in Qt documentation · **[Known]** · **[Unverified]** → SPIKE-001.

---

## 1. Architecture goals

| # | Quality | What it means here | Main requirements |
|---|---|---|---|
| 1 | **Security** | Every navigation, link and permission passes one gatekeeper, **synchronously**; fail closed on any error | F7, NFR-SEC, FR-PLAT-04…09 |
| 2 | **Testability** | Security decisions testable without a browser or Microsoft account | NFR-MAINT-04 |
| 3 | **Privacy** | No traffic except Microsoft content and the opt-in update check | NFR-PRIV |
| 4 | **Maintainability** | Microsoft addresses in one place; platform code isolated; layer rules enforced by tooling | NFR-MAINT-01, 05; ADR-0012 |
| 5 | **Usability / performance** | Fast switching; suspend unused services | NFR-PERF, NFR-USE |

---

## 2. Architectural style (ADR-0003 + ADR-0013)

### 2.1 Layers

```mermaid
flowchart TB
    MAIN["<b>L0 Composition root</b> — MOD-MAIN<br/>wiring · chooses run mode"]
    BOOT["<b>L1 Bootstrap</b> — MOD-BOOT<br/>standard library only · runs before Qt"]
    subgraph ADP["<b>L2 Adapters</b>"]
      UI["Presentation<br/>MOD-UI · MOD-DLG · MOD-AUTHUI · MOD-CLI"]
      INF["Infrastructure<br/>MOD-WEB · MOD-PLAT · MOD-EXT · MOD-NOTIF ·<br/>MOD-CFG · MOD-AUDIT · MOD-NET"]
    end
    APP["<b>L3 Application</b> — coordinators, services, ports<br/>MOD-POLC · MOD-START · MOD-WSC · MOD-SES · MOD-ORG ·<br/>MOD-DL · MOD-CRASH · MOD-UPD · MOD-CHECK"]
    DOM["<b>L4 Domain core</b> — pure Python, no Qt, no I/O<br/>MOD-CAT · MOD-URL · MOD-NAV · MOD-PERM · MOD-SIGNIN ·<br/>MOD-WS · MOD-TENANT · MOD-DLP · MOD-AUDEV · MOD-MSG"]
    MAIN --> BOOT
    MAIN --> ADP
    MAIN --> APP
    ADP --> APP
    ADP --> DOM
    APP --> DOM
```

- **Domain core** decides (pure functions, small state machines).
- **Application** runs use cases and defines **ports** (interfaces).
- **Adapters** implement ports; presentation and infrastructure **never import each other**.
- **Bootstrap** runs first, uses only the standard library, and **returns a result**; it never calls other layers.
- **Composition root** is the only module that knows all concrete classes; it wires adapters to ports and connects engine objects to UI objects.

### 2.2 Functional core, imperative shell

```
decide(event, state, context) -> (decision, new_state, audit_events)
```

Adapters translate engine events into plain data, call the application, execute the returned decision, then write the audit events.

### 2.3 Synchronous decision rule (fail closed)

Qt **accepts** a navigation that is not handled [Verified]. Therefore:

1. MOD-WEB's handlers for **navigation**, **new-window**, **permission** and **certificate** events call the decision port **directly** (no queued signals, no event bus).
2. The call **returns the decision**; MOD-WEB then performs **exactly one** accept/reject inside its own `try/except` — any exception → reject + audit (FR-F7-31).
3. Only follow-up side effects (audit write, opening the system browser, switching views, state updates) may run after the handler returned.
4. A test injects a failing and a slow decider and asserts the navigation is blocked.

---

## 3. Context view

```mermaid
flowchart LR
    U((User)) --> APP[M365 Workspace]
    KEY[[FIDO2 key]] --- APP
    APP <--> MS["Microsoft 365<br/>Entra sign-in · Teams · Outlook · Office · OneDrive · SharePoint"]
    APP --> BR[System browser]
    APP <--> DESK["Linux desktop<br/>notifications · portals · PipeWire · tray"]
    APP -. opt-in .-> GH[GitHub<br/>version check · crash issue page]
    APP --> FS[(Local files)]
```

---

## 4. Module view

### 4.1 L4 Domain core

| ID | Module | Owns (single source of truth) | Requirements |
|---|---|---|---|
| MOD-CAT | **Service Catalogue** | 7 services, allowed hosts, subframe hosts, sign-in hosts + paths, consent endpoints, suffix list, permission table, Outlook compose template, sign-out address | F2, NFR-MAINT-05 |
| MOD-URL | **URL Normaliser** | Parsing/normalising rules, exact host match, scheme checks, `mailto` parsing, hand-off sanitising, compose-URL encoding | FR-F3-08, FR-F7-03, 22, 23 |
| MOD-NAV | **Navigation Policy** | **Navigation state per page/popup**: redirect chain (incl. "started by app/service"), popup state (blank / committed / closed) | FR-F7-01…08, 17…32 |
| MOD-PERM | **Permission Policy** | Permission decisions; validation of remembered answers | FR-F7-10…16 |
| MOD-SIGNIN | **Sign-in State** | **Account state**: signed out / signing in / signed in / expired | FR-F4-01, 02 |
| MOD-WS | **Workspace State** | **Service lifecycle**: enabled, visible, loaded, discarded, active, time since last shown, offline per service; suspend decisions | F1, F6-01…04, FR-F1-05 |
| MOD-TENANT | **Organisation Hosts** | Derivation and validation of the two exact hosts | FR-F3-04a, 05, 08 |
| MOD-DLP | **Download Policy** | Name cleaning, dangerous types, page rule, overwrite rule | F8 |
| MOD-AUDEV | **Audit Events & Redaction** | `AuditEvent` type (time, type, service, scheme, host only); text redaction | FR-F11-02, 08, 09 |
| MOD-MSG | **Messages** | All user-facing texts (message rule) | NFR-USE-01 |
| MOD-PATHS | **App Paths** | XDG paths and the shared wipe list, computed from an environment mapping (stdlib only) | FR-F4-04, 11; FR-PLAT-08 (D-063) |

**Shared domain types** are defined once in `m365ws/domain/types.py` (see 08 §0), incl. `NavigationEvent`, `NewWindowEvent`, `CommitEvent`, `Origin`, `AuditIntent`.

**Page kinds:** SERVICE, POPUP, BLANK_CHECK and **UTILITY** (hidden helper pages for sign-out, organisation lookup and the right-click Download of an organisation's file — no permissions, no sign-in-state effect; downloads only on the download helper, ADR-0018; D-065 B5).

**State owners in L3:** MOD-POLC holds all `NavState` instances and the page-owner registry; MOD-WSC holds the `Workspace` and `SignInState`. Sign-in and workspace state change on **committed** loads (`observe_commit`), not on navigation requests.

**One owner per fact; update order per navigation event:**
1. `MOD-NAV.decide(event, nav_state, context)` → decision (context = organisation hosts, Office setting — passed as plain values).
2. MOD-WEB executes accept/reject.
3. `MOD-SIGNIN.observe(event, decision)` → new account state.
4. `MOD-WS.observe(event, decision)` → new service state.
5. Audit events written.

MOD-NAV does **not** need the account state (the "started by app/service" fact is part of its own chain state), so there is no one-step lag. MOD-WS receives "organisation confirmed" as a value from MOD-TENANT's result; it does not own the hosts.

### 4.2 L3 Application

| ID | Module | Responsibility | Requirements / UC |
|---|---|---|---|
| MOD-POLC | **Policy Coordinator** | Implements `PolicyPort` (synchronous): navigation, new window, permission, certificate error, download admission; runs follow-up effects (browser hand-off, open in service, compose mail); writes returned audit events | F7, F8 admission; UC-04…09; MUC-01…09 |
| MOD-START | **Start-up Coordinator** | Phase 2 start-up: catalogue/settings validation, sandbox gate on blank page, start-up audit events, first-start question (UC-18), crash prompt (UC-17), restart requests | §5.2 |
| MOD-WSC | **Workspace Coordinator** | Service switching (UC-03), suspend timers, offline handling (FR-F1-05), notification clicks (UC-10), settings changes and permission revocation (UC-15) | F1, F6, F10 |
| MOD-SES | **Session Service** | Sign-out, wipe, wipe marker, restart request | FR-F4-04…13; UC-13, 14 |
| MOD-ORG | **Organisation Service** | UC-02 flow | UC-02 |
| MOD-DL | **Download Service** | MOD-DLP + confirm + save | F8; UC-11 |
| MOD-CRASH | **Crash Service** | Text crash records, redaction, short-summary GitHub issue | FR-F11-07, 08 |
| MOD-UPD | **Update Service** | Opt-in version check via `NetPort` | FR-F10-05a/b, 06 |
| MOD-CHECK | **System Check** | "Check my system" use case via `PlatformPort`, output via `ReportPort` | FR-PLAT-06; UC-16 |

### 4.3 L2 Adapters, L1 Bootstrap, L0 Root

| ID | Module | Layer | Responsibility |
|---|---|---|---|
| MOD-WEB | **Web Engine Adapter** | Infrastructure | Hardened profile; **owns pages** (one per service, popup pages, blank sandbox-check page); engine event handlers with the synchronous rule (§2.3); lifecycle; error-page suppression; certificate handler |
| MOD-PLAT | **Platform** | Infrastructure | X11/Wayland, screen-share capability, sandbox verification of a given page process, system-check backend |
| MOD-EXT | **External Hand-off** | Infrastructure | Launch system browser for approved http(s) URLs only, via Qt's URL opener or the OpenURI portal — **never `xdg-open` directly** (D-059 B10) |
| MOD-NOTIF | **Notifications** | Infrastructure | D-Bus / portal back-ends, plain text; reports notification clicks |
| MOD-CFG | **Stores** | Infrastructure | `settings.ini` (kept) and `profile-state.ini` (wiped); 0600; validated on load |
| MOD-AUDIT | **Audit Writer** | Infrastructure | Escaped JSON lines, rotation 5 MB × 3; read access for the log viewer |
| MOD-NET | **HTTPS Client** | Infrastructure | Python HTTPS with certificate validation, **no redirects**, fixed User-Agent; never the engine profile |
| MOD-UI | **Shell UI** | Presentation | Main window, sidebar, **web views** (attaches pages handed over by MOD-MAIN), **popup windows** (title = current host), welcome, offline page, settings, permission manager, **log viewer**, tray menu |
| MOD-DLG | **Dialogs** | Presentation | Permission prompts, download confirm/overwrite, organisation confirm, **X11 screen/window picker**, crash preview, error messages |
| MOD-AUTHUI | **Security Key Dialogs** | Presentation | WebAuthn UX dialogs; receives the engine's request object (wired by MOD-MAIN) |
| MOD-CLI | **CLI Output** | Presentation | Implements `ReportPort` for `--check` (terminal output) |
| MOD-BOOT | **Bootstrap Guard** | L1 (stdlib) | Root check, core dumps off, argv allow-list, environment allow-list, umask/dirs, single-instance lock, pending wipe; returns `BootResult` |
| MOD-MAIN | **Composition Root** | L0 | Runs MOD-BOOT, imports Qt, creates and wires everything, chooses mode (normal / check / failed), performs restarts |

### 4.4 Ports → implementing adapters

| Port (defined in L3) | Direction | Implemented by | Used by |
|---|---|---|---|
| `PolicyPort` (sync decisions) | inbound | MOD-POLC | MOD-WEB |
| `EngineEventPort` (page loaded/failed, renderer started, notification shown) | inbound | MOD-WSC, MOD-START | MOD-WEB, MOD-NOTIF |
| `EnginePort` (load, set lifecycle, close pages, release profile, wipe paths) | outbound | MOD-WEB | MOD-WSC, MOD-SES, MOD-ORG, MOD-START, MOD-POLC |
| `ViewPort` (show service, welcome, offline, message) | outbound | MOD-UI | MOD-WSC, MOD-START, MOD-SES |
| `DialogPort` (ask permission, confirm download/org, pick screen, crash preview) | outbound | MOD-DLG | MOD-POLC, MOD-DL, MOD-ORG, MOD-CRASH, MOD-START |
| `StorePort` (settings, profile state) | outbound | MOD-CFG | MOD-POLC, MOD-WSC, MOD-ORG, MOD-SES, MOD-START |
| `AuditPort` | outbound | MOD-AUDIT | all coordinators/services |
| `BrowserPort` | outbound | MOD-EXT | MOD-POLC, MOD-UPD, MOD-CRASH |
| `NotifyPort` | outbound | MOD-NOTIF | MOD-WSC |
| `PlatformPort` (capabilities, sandbox check, system checks) | outbound | MOD-PLAT | MOD-START, MOD-CHECK |
| `NetPort` | outbound | MOD-NET | MOD-UPD |
| `ReportPort` | outbound | MOD-CLI | MOD-CHECK |
| `RestartPort` | outbound | MOD-MAIN | MOD-SES, MOD-START |
| `ClockPort` (time, monotonic, schedule) | outbound | MOD-MAIN | all coordinators/services |
| `FilePort` (safe file facts, staging moves) | outbound | MOD-CFG | MOD-DL, MOD-START |
| `UserCommandPort` (sign in/out, wipe, retry, retry organisation, report crash, show/quit) | inbound | MOD-WSC, MOD-START | MOD-UI, MOD-DLG |
| `CrashStorePort` (write, newest unoffered, mark offered) | outbound | MOD-CFG | MOD-CRASH |

**Direct adapter wiring by MOD-MAIN (no imports between adapters):**
- Pages (MOD-WEB) → views/popup windows (MOD-UI).
- WebAuthn request objects (MOD-WEB signal) → MOD-AUTHUI. The application is told only "security key prompt shown/finished" for audit; the PIN never leaves MOD-AUTHUI.
- X11 screen-capture request (MOD-WEB) → MOD-DLG picker, **after** `PolicyPort` allowed screen sharing.

### 4.5 Dependency rules (import-linter contracts)
1. L4 imports only L4.
2. L3 imports only L3 and L4.
3. L2 imports L3 ports, L4 types and **stateless** L4 helper functions (ADR-0014); presentation and infrastructure never import each other.
4. L1 imports only the Python standard library and MOD-PATHS (D-063); only L0 imports L1.
5. L0 may import everything.
6. Only MOD-PLAT contains X11/Wayland code; only MOD-CAT contains Microsoft addresses.
7. No cycles. **Services (MOD-SES, MOD-ORG, MOD-DL, MOD-CRASH, MOD-UPD, MOD-CHECK) never call coordinators**; they report results through callbacks given to them (D-064).

---

## 5. Process, isolation and start-up

### 5.1 Processes and trust boundaries

```mermaid
flowchart TB
    subgraph APPPROC["App process — TRUSTED<br/>our Python code + Qt + Chromium browser side (in-process)"]
        PY[Our modules]
        QWE[Qt WebEngine core]
    end
    subgraph RS["Renderer processes — UNTRUSTED, sandboxed, roughly one per site"]
        R1[teams site]
        R2[outlook site]
        R3[office / sharepoint sites]
        R4[third-party frames inside Teams]
    end
    OTHER[GPU / utility / network processes]
    RS -- "Chromium IPC only · no JS bridge" --> QWE
    QWE --> PY
    QWE --- OTHER
```

| Boundary | Guarantee | Confidence |
|---|---|---|
| Renderer ↔ app | Sandboxed renderers, Chromium IPC only, no JavaScript bridge | Sandbox [Known]; per-site split in Qt [Unverified] |
| Shared profile | One cookie store for all services on purpose (D-004) | [Known] |
| App process | Contains our code and Chromium's browser side | [Known] |
| App ↔ Linux | Normal user, single instance, private files; same-user tampering incl. `LD_PRELOAD`/`PYTHON*` set before start is out of scope (CON-10) | — |
| Packaging sandbox | Not a boundary against a compromised app | [Known] |

### 5.2 Start-up sequence (fail closed)

**Phase 1 — MOD-BOOT (standard library only):**
1. Refuse if running as root.
2. Disable core dumps.
3. **argv allow-list:** only `--check`, `--version`; anything else → refuse to start.
4. **Environment allow-list** (initial list, finalised in the MOD-BOOT spec): `HOME`, `USER`, `LOGNAME`, `PATH`, `LANG`, `LANGUAGE`, `LC_*`, `TZ`, `DISPLAY`, `XAUTHORITY`, `WAYLAND_DISPLAY`, `XDG_*`, `DBUS_SESSION_BUS_ADDRESS`, `QT_QPA_PLATFORM` (values `xcb`/`wayland` only); proxy variables: decision in spec. Everything else removed; names recorded.
5. umask 077; create data/config/cache/state directories with 0700.
6. **Single-instance lock** in `$XDG_RUNTIME_DIR`; after a restart, wait (bounded) for the previous process to exit.
7. **Pending wipe:** if marker present → delete the paths from the shared wipe list (no symlink following) → verify empty → remove marker. Failure → result `WIPE_FAILED`.
8. Return `BootResult(mode, removed_env_names, wipe_status)`.

**Phase 2 — MOD-MAIN + MOD-START:**
9. Import Qt; create the application object.
10. `WIPE_FAILED` → show message and quit (no profile created) (FR-F4-12).
11. Mode `check` → run MOD-CHECK (uses a temporary in-memory profile for the sandbox check) → print → exit (UC-16).
12. Validate Service Catalogue; load/validate stores.
13. Create the hardened profile (push off, local spellcheck, permission persistence off, honest UA, no DevTools, clipboard script access off, custom error handling).
14. Detect X11/Wayland and screen-share capability.
15. **Sandbox gate:** load a blank internal page; MOD-PLAT verifies its renderer is sandboxed; failure or timeout → message + quit (FR-PLAT-07). In the snap: snapd's confinement instead of the engine sandbox (ADR-0019).
16. Write start-up audit events (removed env names, checks).
17. Show UI; daily update check if turned on in Settings; previous crash → offer report.
18. Load Teams and Outlook (if signed in) or show welcome.

---

## 6. Runtime flows

### 6.1 Navigation (synchronous, fail closed)

```mermaid
sequenceDiagram
    participant R as Renderer
    participant W as MOD-WEB
    participant P as MOD-POLC
    participant N as MOD-NAV (core)
    R->>W: navigationRequested(url, mainFrame, type, userInitiated)
    W->>P: decide_navigation(event)  [direct call]
    P->>N: decide(event, nav_state, context)
    N-->>P: (decision, new_state, audit_events)
    P-->>W: decision
    W->>R: exactly one accept() / reject()  (exception → reject)
    W-->>P: (after return) run follow-ups
    Note over P: browser hand-off · open in service · compose mail ·<br/>MOD-SIGNIN / MOD-WS update · audit write
```

**Decisions:** `ALLOW`, `BLOCK`, `OPEN_IN_BROWSER`, `OPEN_IN_SERVICE(id, url)`, `COMPOSE_MAIL(fields)`.

**Core rules:**
- Consent endpoint: user-initiated → `OPEN_IN_BROWSER`; automatic → `BLOCK`; never `ALLOW` (FR-F7-29).
- Sign-in hosts: `ALLOW` only on catalogue sign-in paths and only within a chain started by the app/service or inside an approved popup (FR-F7-18, 30).
- Server redirect inherits a click only directly after the click (FR-F7-32).
- Automatic navigation to a non-allowed host → `BLOCK` (FR-F7-04).
- `mailto:` → `COMPOSE_MAIL` only if user-initiated; else `BLOCK` (FR-F7-22).

### 6.2 New window / popup

1. `newWindowRequested(url, userInitiated)` [Verified] → `PolicyPort.decide_new_window` (synchronous).
2. Allowed only if user-initiated from an allowed service page **and** URL is a sign-in path **or** empty (`about:blank`) (FR-F7-25, 26).
3. Other URLs → handled as a link (user-initiated → browser; else block); no window.
4. Allowed popup: MOD-WEB creates the page, MOD-MAIN gives it to MOD-UI, which keeps the window **hidden** until the popup commits a navigation to a sign-in path; then shows it with the current host in the title (FR-F7-26b, 26c).
5. No committed sign-in navigation within 5 s → close + audit (FR-F7-26b).
6. Popup navigations: sign-in hosts + opener's hosts only; no further windows (FR-F7-27). Opener closed/discarded → popup closed (FR-F7-28).
7. Microsoft's popup-based sign-in (blank first, then sign-in) → SPIKE-001.

### 6.3 Permission
1. `permissionRequested(origin, type)` [Verified ≥ 6.8]; engine persistence off (ADR-0010).
2. `PolicyPort.decide_permission` → MOD-PERM → `GRANT`, `DENY` or `ASK_USER(remember)`.
3. `ASK_USER` → MOD-DLG → answer stored if remembered → audit.
4. **Clipboard:** the engine's clipboard read/write permission is always `DENY`; script clipboard settings are off; the user's own Ctrl+C/Ctrl+V and context menu are unaffected (FR-F7-13a/b) [Verified: Qt clipboard settings/permission; Teams/Outlook behaviour → spike].
5. Limitation: no frame information; delegated iframes appear as the top-level origin (D-052, CON-13).

### 6.4 `mailto:`
1. MOD-NAV: user-initiated `mailto:` → `COMPOSE_MAIL(to, cc, bcc, subject, body)`; other parameters dropped; automatic → `BLOCK`.
2. MOD-URL validates addresses, removes CR/LF, caps lengths, percent-encodes each field into the **fixed compose template** from MOD-CAT (never string concatenation).
3. MOD-POLC opens it in the Outlook service; MOD-WSC switches the view. Bcc is visible in Outlook's compose form.
4. Whether Qt routes unusual schemes to desktop handlers first → SPIKE-001; MOD-WEB overrides those handlers if needed.

### 6.5 Certificate error
`certificateError` → `PolicyPort.decide_certificate` → always reject → audit → offline-style message for that service (FR-F7-09).

### 6.6 Download (D-065 B2: engine writes to a private 0700 staging folder first; file moved to the chosen location after confirmation; cancel → staged file deleted)
Engine download request (page, URL, name) → `PolicyPort.admit_download` [sync] (SERVICE pages, and the download helper page of ADR-0018; CON-14) → engine writes into the **staging folder** → MOD-DL: MOD-DLP cleaning + dangerous-type check → MOD-DLG confirm / overwrite → `FilePort` moves the staged file to the target (never executable, never opened); cancel → staged file deleted → audit (F8, FR-F8-09). Exact Qt download-signal behaviour → SPIKE-001.

**Right-click Download (ADR-0018):** MOD-DLP decides per link. An organisation's file → its SharePoint download address on a hidden UTILITY page (purpose *download*: only the organisation's two hosts and Microsoft's sign-in back to them), which closes once the file is staged or the download breaks, or after 60 s with no file. An organisation's folder → its OneDrive or SharePoint tab. Any other link → `EnginePort.download` from the page that was right-clicked.

### 6.7 Sign-in state and expiry
MOD-SIGNIN observes **committed** main-frame loads of SERVICE pages (UTILITY pages never affect it): commit on a sign-in path → *signing in* / *expired*; commit on a service host → *signed in*. MOD-WSC shows sign-in or welcome accordingly (UC-01, UC-12).

### 6.8 Offline
Primary signal: a service page's load fails with a network error → MOD-WS marks the service offline → MOD-WSC shows the offline page with retry (instead of Chromium's error page). Secondary: Qt's network-reachability information, if available, triggers automatic retry [Known]. (FR-F1-05)

### 6.9 Sign-out / wipe (D-068 B1, replaces D-065 B1 order)
1. MOD-SES writes the wipe marker (fsync) **first**. Failure → abort: "Your local data was NOT deleted"; services stay closed; retry or quit.
2. **Freeze:** MOD-WSC closes all service pages, MOD-DL cancels downloads (staged files removed), all open questions are denied, no new dialogs/pages are allowed.
3. Microsoft sign-out on a **UTILITY** page (sign-out URL from FN-CAT-08; 10 s timeout). Offline or timeout → the user is told the Microsoft sign-out could not be performed (FR-F4-05); local wipe still happens.
4. `RestartPort.restart()` → new process → MOD-BOOT Phase 1 wipes the shared list, verifies, removes the marker → welcome screen.
A crash at any point after step 1 still wipes on next start. The wipe list (profile, cache, staging, `profile-state.ini`) comes from MOD-PATHS; settings and audit are kept (D-041).

### 6.10 Suspend
MOD-WS tracks time since last shown; over the delay and suspendable → MOD-WSC → `EnginePort.set_lifecycle(Discarded)` [Verified] (ADR-0009); its popups close. Teams/Outlook never.

### 6.11 Organisation confirmation (UC-02)
MOD-ORG asks MOD-POLC for a **UTILITY** page (purpose *org lookup*) and an app-started load of the OneDrive start page → MOD-NAV reports the first redirect target matching `<label>-my.sharepoint.com` within that app-started chain as an **organisation candidate** (decision BLOCK — never rendered) → MOD-TENANT derives exact hosts → `DialogPort` confirm → `StorePort` save → MOD-WSC enables OneDrive/SharePoint → the utility page is closed on every path, including timeout (D-065 B5).

### 6.12 Update check (opt-in)
MOD-UPD → `NetPort` (HTTPS, certificate validation, no redirects, fixed User-Agent) → version number only → notice with fixed release-page link via `BrowserPort`. Never asked at start: once a day only if turned on in Settings, or once from Settings' Check for updates button (off the UI thread).

### 6.13 Crash report
MOD-CRASH stores text records (traceback, versions, event type), redacted. On next start the user may report: `DialogPort` shows the full text; `BrowserPort` opens a GitHub issue URL containing **only a short summary** (≤ 2048 characters); the user pastes the reviewed details.

---

## 7. Data view

| Data | Classification | Location (XDG) | Owner | Protection | Wiped on sign-out |
|---|---|---|---|---|---|
| Session cookies, tokens | **Secret** | `~/.local/share/<app>/profile/` | Engine only | 0700; encryption at rest [Unverified] | ✅ |
| Web caches, IndexedDB, service workers | **Sensitive** | profile dir + `~/.cache/<app>/` | Engine | 0700 | ✅ |
| Organisation hosts, remembered permissions | Internal | `~/.config/<app>/profile-state.ini` | MOD-CFG | 0600, validated on load | ✅ |
| Settings | Internal | `~/.config/<app>/settings.ini` | MOD-CFG | 0600, validated on load | ❌ (D-041) |
| Audit log | Internal (hosts only) | `~/.local/state/<app>/audit/` | MOD-AUDIT | 0600, escaped JSON lines, 5 MB × 3 | ❌ (D-041) |
| Crash records | Internal (text only) | `~/.local/state/<app>/crashes/` | MOD-CRASH | 0600; redacted; no memory dumps | ❌ (user can delete) |
| Wipe marker | Internal | `~/.local/state/<app>/wipe-pending` | MOD-SES / MOD-BOOT | 0600; removed after verified wipe | — |
| Instance lock | Internal | `$XDG_RUNTIME_DIR/<app>.lock` | MOD-BOOT | 0600 | — |
| Service Catalogue | Public | inside the package | MOD-CAT | Signed release | — |
| Downloads | User data | user-chosen folder | User | Never executable | — |
| Security key PIN | **Secret** | memory, one request | MOD-AUTHUI | Never logged/stored | — |

The **shared wipe list** (paths to delete) is defined once in a standard-library module used by both MOD-BOOT and MOD-SES.

---

## 8. Deployment view (preliminary)

- One application for X11 and Wayland (D-015).
- PySide6 wheels from PyPI, hash-locked, bundled (ADR-0005 + addendum).
- Native packages ship an AppArmor profile (ADR-0011); Flatpak decided after SPIKE-001 (D-033).
- Development tools: uv, ruff, mypy, pytest, pytest-qt, import-linter (ADR-0004, ADR-0012).

---

## 9. Coverage

### 9.1 Requirements → modules

| Requirements | Decide (L4) | Coordinate (L3) | Execute (L2) |
|---|---|---|---|
| F1 Shell, FR-F1-05 offline | MOD-WS | MOD-WSC | MOD-UI, MOD-WEB |
| F2 Catalogue | MOD-CAT | — | — |
| F3 Organisation, FR-F3-08 | MOD-TENANT, MOD-URL | MOD-ORG | MOD-CFG, MOD-WEB, MOD-DLG |
| F4 Session, FR-F4-11…13 | MOD-SIGNIN | MOD-SES | MOD-WEB, MOD-BOOT, MOD-MAIN |
| F5 Security key | — | (audit only) | MOD-AUTHUI |
| F6 Web content | MOD-WS | MOD-WSC | MOD-WEB, MOD-UI |
| F7 Navigation, popups, mailto | MOD-NAV, MOD-URL, MOD-CAT | MOD-POLC | MOD-WEB, MOD-UI, MOD-EXT |
| F7 Permissions, clipboard | MOD-PERM | MOD-POLC, MOD-WSC (revoke) | MOD-WEB, MOD-DLG, MOD-CFG |
| FR-F7-09 certificates | — | MOD-POLC | MOD-WEB |
| F8 Downloads | MOD-DLP | MOD-POLC, MOD-DL | MOD-WEB, MOD-DLG |
| F9 Notifications & tray | — | MOD-WSC | MOD-NOTIF, MOD-UI |
| F10 Settings, update | — | MOD-WSC, MOD-UPD | MOD-CFG, MOD-UI, MOD-NET |
| F11 Audit, log viewer, crash | MOD-AUDEV | all; MOD-CRASH | MOD-AUDIT, MOD-UI, MOD-DLG |
| FR-PLAT-01…03, 07 | — | MOD-START | MOD-PLAT, MOD-DLG |
| FR-PLAT-04, 05a/b, 08 | — | — | MOD-BOOT |
| FR-PLAT-06 | — | MOD-CHECK | MOD-PLAT, MOD-CLI |
| FR-PLAT-09, NFR-PRIV-04 | — | MOD-START | MOD-WEB |

### 9.2 Audit events → emitter

| Event (FR-F11-01) | Emitted by |
|---|---|
| Removed environment variables, start-up check results, sandbox check | MOD-START (from `BootResult` and `PlatformPort`) |
| Sign-in detected / expired | MOD-POLC (from MOD-SIGNIN transitions) |
| Sign-out, wipe, wipe marker | MOD-SES |
| Blocked navigation, link to browser, mail compose, popup closed | MOD-POLC (returned by MOD-NAV) |
| Permission granted / denied | MOD-POLC (returned by MOD-PERM) |
| Permission revoked in Settings | MOD-WSC |
| Certificate error | MOD-POLC |
| Download saved / refused | MOD-DL / MOD-POLC |
| Organisation confirmed / rejected | MOD-ORG |
| Security key prompt shown / finished (no PIN) | MOD-START via MOD-MAIN wiring callback |
| Crash recorded / reported | MOD-CRASH |

### 9.3 Use cases → flows

| Use case | Flows / modules |
|---|---|
| UC-01 | §5.2, §6.1, §6.7, MOD-AUTHUI |
| UC-02 | §6.11 |
| UC-03 | MOD-WSC, MOD-WS, §6.10 |
| UC-04 | §6.1 → MOD-EXT |
| UC-05 | §6.1 (`OPEN_IN_SERVICE`) |
| UC-06 | §6.1, §6.2 |
| UC-07 | §6.4 |
| UC-08, UC-09 | §6.3, MOD-PLAT, MOD-DLG (X11 picker) |
| UC-10 | MOD-NOTIF → MOD-WSC |
| UC-11 | §6.6 |
| UC-12 | §6.7 |
| UC-13, UC-14 | §6.9 |
| UC-15 | MOD-WSC, MOD-UI, MOD-CFG, MOD-PERM |
| UC-16 | §5.2 step 11, MOD-CHECK |
| UC-17 | §6.13 |
| UC-18 | §5.2 step 17, §6.12 |

### 9.4 Misuse cases → enforcement points

| Misuse case | Enforcement point | Status |
|---|---|---|
| MUC-01 Consent phishing | MOD-NAV: consent never in app; click → browser; automatic → block | ✅ Designed |
| MUC-02 Silent redirect | MOD-NAV: automatic → BLOCK; strict redirect rule; synchronous decision | ✅ Designed; redirect reporting → spike |
| MUC-03 Foreign SharePoint | MOD-TENANT + MOD-URL exact match | ✅ Designed |
| MUC-04 Embedded app abuse | MOD-NAV (subframe can't move top frame); MOD-PERM | ⚠️ Partly — delegated permissions (D-052) |
| MUC-05 Dangerous file | MOD-DLP on every download | ✅ Designed (initiator: CON-14) |
| MUC-06 Weakening the app | MOD-BOOT allow-lists, root/lock; sandbox gate on blank page; AppArmor | ✅ Designed; verify method → spike |
| MUC-07 Popup steering | MOD-NAV popup rules; hidden until sign-in; 5 s timeout | ✅ Designed; MSAL flow → spike |
| MUC-08 Mail-client trick | §6.4 user-initiated, fixed template, Outlook compose | ✅ Designed; scheme routing → spike |
| MUC-09 Lookalike website | MOD-CAT exact hosts + MOD-NAV | ✅ Designed |

---

## 10. Architecture decisions

See [decisions/README.md](decisions/README.md): ADR-0001 (engine, Proposed) and ADR-0002 … ADR-0013 (Accepted).

---

## 11. Open technical questions → SPIKE-001

1. PySide6 / Qt WebEngine 6.12 availability; PipeWire in the wheel; codecs; third-party licences.
2. `isUserInitiated()` on server redirects; how redirect steps are reported.
3. FIDO2 with Microsoft sign-in, organisation-restricted keys, PIN change.
4. Cookie encryption at rest.
5. Exact host lists, sign-in paths, consent endpoints, subframe hosts, Outlook compose template.
6. "Unsupported browser" behaviour.
7. Site isolation / process split; network service in-process?
8. Delegated iframe permissions inside Teams (D-052).
9. Sandbox verification method on a blank page; Ubuntu 24.04 + AppArmor; Debian; Fedora; Flatpak.
10. Do unusual schemes reach the navigation handler before desktop handlers?
11. Microsoft popup sign-in (blank first) with the hidden-popup rule.
12. Wipe while running vs. after restart; lock hand-over on restart.
13. Service workers after Discarded; WebRTC exposure for non-Teams services; clipboard behaviour in Teams/Outlook with permission denied.
14. Synchronous decision timing: confirm Qt waits for the handler (no async decision possible).
