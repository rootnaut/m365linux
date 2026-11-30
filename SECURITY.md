# Security policy

## Supported versions

Only the latest release receives security fixes. A release that includes a Qt WebEngine (Chromium)
security update follows within 14 days of that update.

## Reporting a vulnerability

Please report vulnerabilities **privately**, not in a public issue: use
[GitHub's private vulnerability reporting](https://github.com/sysn00b/m365linux/security/advisories/new)
for this repository.

Include what you found, how to reproduce it, and the output of `m365linux --check`. Do not include
passwords, tokens or other people's data.

You will get an answer within 7 days. Once a fix is released, the advisory is published and you are
credited unless you prefer otherwise.

## Scope

In scope: the app's gatekeeper (navigation, popup, permission and download decisions), sign-in and
sign-out handling, local data storage, the packages and their install scripts.

Out of scope: vulnerabilities in Microsoft 365 services themselves (report those to Microsoft) and in
Qt WebEngine / Chromium (report those upstream; we ship their fixes).
