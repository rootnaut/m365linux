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
- Camera and microphone: once the gate passes, a message names those that are switched off and the command to
  switch them on. It comes at start because Chromium never asks for a camera it cannot see, so a hint at request
  time would never show. The security-key dialog names `u2f-devices` when it is off, and `--check` lists all three.
  The guard keeps `SNAP_COOKIE` in the snap so that `snapctl` works.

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
