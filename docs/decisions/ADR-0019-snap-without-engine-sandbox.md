# ADR-0019: The snap runs the engine without its own sandbox; snapd's confinement is the boundary

- **Status:** Accepted
- **Date:** 2026-12-16
- **Deciders:** Project owner

## Context
The snap asked for `browser-support` with `allow-sandbox: true`, so that the engine's renderer sandbox
(namespaces + seccomp, FR-PLAT-07) could start inside it. The Snap Store refused (review, 2026-12-16): setting
up that sandbox needs privileges that make a compromised snap more dangerous, so the store keeps it for highly
trusted projects and advises `--no-sandbox`. It also refused to connect `camera`, `audio-record` and
`u2f-devices` by itself: users connect them, and the app should check with `snapctl is-connected`.

Facts from a strict snap on snapd 2.78 [Verified 2026-12-16]:
- The app cannot read its own AppArmor label: `browser-support` denies `@{PROC}/@{pid}/attr/{,apparmor/}current`
  on purpose, because browsers read it "to determine if it is confined or not". A process without AppArmor
  confinement can always read it.
- `snapctl is-connected` needs `SNAP_COOKIE` ("cannot invoke snapctl operation commands from outside of a
  snap" without it). It exits 0 when the plug is connected and 1, printing nothing, when it is not; errors also
  exit 1, but print why.

More facts, snapd 2.78 on Ubuntu 24.04 [Verified 2026-12-17]:
- With `camera` and `audio-record` off, the snap sees no camera and no microphone at all (Qt lists 0 of each
  inside the confinement), and the sound server refuses to record for it.
- A snap cannot connect its own plugs, and AppArmor stops it from asking GNOME Settings to open a page
  (`org.gnome.Settings` over D-Bus: AccessDenied). GNOME Settings 46 has a switch for each of a snap's plugs
  under Apps › the app, so users need no terminal.
- After `snap connect m365linux:u2f-devices`, a running app sees the key only once it is restarted.

## Options considered
### Option A — Snap only: the engine without its sandbox, snapd's confinement checked at start
- Pros: The app is in the Snap Store and App Center, and store updates reach users quickly.
- Cons: The snap is weaker than the other packages.
- Security implications: A page that broke the engine would get what the snap itself may use: the Microsoft 365
  session in the app's profile, the home folder (`home`, for downloads), removable media, the network and the
  X11 display. snapd's AppArmor, seccomp and device rules still keep it from the rest of the system. ADR-0011
  calls running without the sandbox unacceptable; that stays true for every other package.

### Option B — Stay out of the Snap Store
- Pros: No step down in security, no code change.
- Cons: No store listing and no automatic updates; snap users install a file by hand and connect the sandbox plug
  themselves.

### Option C — Patch the engine to keep seccomp-bpf without its namespaces
- Pros: Keeps most of the renderer sandbox.
- Cons: Chromium does not start without a namespace or setuid sandbox ("No usable sandbox!"); it needs an engine
  patch and rebuild (ADR-0017) and is untested inside a snap.

## Decision
Option A, for the snap only.
- The app starts the engine with `--no-sandbox` only when its code runs from the m365linux snap
  (`/snap/m365linux/`, which only snapd mounts) **and** the read of its own AppArmor label is denied, or the
  label is `snap.m365linux.<app> (enforce)`. No variable or argument can switch it on: the guard still refuses
  `--no-sandbox` and removes `QTWEBENGINE_*`.
- In that case the start-up gate (FR-PLAT-07) checks that the renderer is ours, started when expected and under a
  seccomp filter (snapd's, which it inherits) instead of checking for its own namespaces. Everywhere else the gate
  is unchanged. A snap without AppArmor (e.g. on Fedora) is not confined this way, so it keeps needing the engine
  sandbox and refuses to start without it.
- Camera and microphone: a short message names those that are off and points to Settings › Apps › M365 Linux,
  where the desktop turns them on. It comes once per signed-in profile, when the first sign-in completes (owner's
  choice, 2026-12-17): while they are off the snap sees no camera or microphone at all, so Teams never asks and a
  hint at request time would never show. The security-key window shows the same message instead of "Insert your
  security key" while `u2f-devices` is off, and `--check` lists all three with the `snap connect` command. The
  guard keeps `SNAP_COOKIE` in the snap so that `snapctl` works.

## Rationale
The store's terms leave A or B. The owner chose A on 2026-12-16. The gatekeeper loads only Microsoft 365 pages and
blocks ads, which shrinks what a hijacked page could attack, and store updates bring engine fixes quickly. Every
other package keeps the full sandbox.

## Consequences
- SECURITY.md, the README and the snap's store description say that the snap has no engine sandbox.
- A snap installed with `--devmode` is not confined the same way; devmode is for development only.
- If the store grants `allow-sandbox` later (for example after publisher vetting), putting `allow-sandbox: true`
  back and dropping `--no-sandbox` brings back the normal gate.

## References
- Snap Store review, 2026-12-16; FR-PLAT-07; NFR-SEC-04; ADR-0011; ADR-0017
