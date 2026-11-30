# ADR-0016: Freeze Word and Excel instead of discarding them

- **Status:** Accepted (amends ADR-0009 for Word and Excel)
- **Date:** 2026-11-30
- **Deciders:** Project owner

## Context
The owner reported Word and Excel as slow to come back after being off-screen, and laggy while working. Under ADR-0009 a suspended service is Discarded, so returning to it reloads the whole Office web app.

## Decision
- Word and Excel are suspended with lifecycle state **Frozen**: no CPU, instant return. PowerPoint, OneDrive and SharePoint stay Discarded.
- The engine starts with `--enable-gpu-rasterization`. Chromium's GPU blocklist still applies, so a bad driver stays on CPU raster.

## Consequences
- Word and Excel keep their memory while suspended. This relaxes NFR-PERF-03 for these two services; the owner chose speed over memory.
- Popups still close on suspend (FR-F7-28), as before.
- The service list lives in `_FREEZE_ONLY` in `infra/web.py`.
