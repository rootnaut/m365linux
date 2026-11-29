# 04 — Security Architecture

- **Version:** 1 (draft, D-072) · **Date:** 2026-11-07
- Companion to [03-system-architecture.md](03-system-architecture.md) (structure) and [13-threat-model.md](13-threat-model.md) (threats). This document lists **which control sits where**.

---

## 1. Security principles
1. **Not a browser.** Only the 7 catalogue services of the user's organisation and Microsoft sign-in render inside the app. Everything else goes to the system browser or is blocked (D-005, D-006, D-027).
2. **One gatekeeper, pure and testable.** Every security decision is a pure function in the domain core (ADR-0003, ADR-0013). Qt only asks and applies.
3. **Fail closed.** An error, timeout or unknown case means deny, block or abort, plus an audit entry (03 §2.3).
4. **Never weaken Microsoft's controls.** No bypass of Entra ID, Conditional Access, MFA or WebAuthn (D-014).
5. **No tokens in our hands.** The engine profile holds the session; our code never reads, copies or stores tokens (D-003).
6. **No tracking.** No telemetry, analytics or idle detection; network only for Microsoft content and the opt-in update check (D-024, NFR-PRIV-02).

## 2. Controls by layer

| Layer | Module(s) | Controls |
|---|---|---|
| L1 Bootstrap | MOD-BOOT, MOD-PATHS | Refuse root · core dumps off · argv and environment allow-lists · umask 077, 0700 dirs · single-instance lock · pending wipe before anything loads |
| L0 Root | MOD-MAIN | Hardened profile: permission persistence off (ADR-0010), push off, local spellcheck, no DevTools, honest user agent, clipboard read off · **sandbox gate** before any service loads |
| L4 Domain | MOD-CAT, MOD-URL, MOD-NAV, MOD-PERM, MOD-SIGNIN, MOD-TENANT, MOD-DLP, MOD-AUDEV | Exact host catalogue · canonical-ASCII URL parsing · navigation rules (consent first, click check before ALLOW, hand-off tokens) · permission table (D-021, D-068 B4) · org-host derivation · download admission · redaction |
| L3 Application | MOD-POLC, MOD-WSC, MOD-SES, MOD-DL, MOD-ORG | Single page creator · popup ownership · one permission question at a time · sign-out order (D-068 B1) · staging per download (D-067) |
| L2 Adapters | MOD-WEB, MOD-EXT, MOD-CFG, MOD-AUDIT, MOD-NET, MOD-PLAT | Synchronous forwarding of engine requests · sanitised hand-off to the system browser · validated stores · 0600 audit log · TLS-only update check · sandbox/Wayland detection |
| Packaging | — | AppArmor profile (ADR-0011) · hash-locked PySide6 wheels (ADR-0005) · signed releases (NFR-SEC-09) |

## 3. Authentication and session
- Sign-in runs **inside the engine** at `login.microsoftonline.com`. It is allowed only when the app or an approved popup started it (D-059 B1), and only for catalogue-listed first-party client IDs (D-059 B3).
- **FIDO2:** Qt WebEngine's WebAuthn UX request API. Our dialogs (MOD-AUTHUI) collect the PIN, the touch prompt and the account choice; the engine talks CTAP2 to the key. [Unverified with Microsoft → SPIKE-001]
- **Session lifetime** is controlled by the tenant. The app only detects signed-in or expired (MOD-SIGNIN).
- **Sign-out** (03 §6.9): marker → freeze → Microsoft sign-out → restart → wipe. A crash after the marker still wipes on the next start.

## 4. Isolation
- Renderers are sandboxed. There is **no JavaScript↔Python bridge** (no QWebChannel).
- Subframes cannot navigate the top frame and get no permissions (D-045 B3).
- Hidden or utility pages get no new permissions and no dialogs (D-067, D-068 B4).

## 5. Data at rest
| Data | Protection | Wiped at sign-out |
|---|---|---|
| Profile (cookies, cache, IndexedDB) | 0700 dirs; engine encryption [Unverified]; disk encryption recommended | ✅ |
| Staging downloads | 0700, one subfolder per request | ✅ |
| `profile-state.ini`, org hosts | 0600 | ✅ |
| Settings, remembered permissions | 0600, validated on load | Settings kept; permissions revocable |
| Audit log | 0600, rotated, redacted | Kept (D-041), user can clear |
| Crash dumps | Local only, redacted; manual report (D-040, D-048) | Kept |

## 6. Supply chain and release
- Exact pinned dependencies with hashes (uv lock); `pip-audit` on every pull request and release (NFR-SEC-08).
- Few runtime dependencies: PySide6 only. Dev tools: uv, ruff, mypy, pytest, pytest-qt, import-linter.
- Security release within **14 days** of a Qt WebEngine security release (D-043, NFR-SEC-10).
- Signed releases; mechanism chosen with the packaging decision (D-033).
- **GPL-3.0 + CLA** (D-071).

## 7. Security testing hooks
See [10-testing-strategy.md](10-testing-strategy.md) §4: each MUC has a regression test, the gatekeeper has 90 % coverage, and a release checklist covers the manual items.
