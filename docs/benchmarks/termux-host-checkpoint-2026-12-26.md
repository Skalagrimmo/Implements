# Implements checkpoint + live host — Termux, 26.12.2026

Device-side report supplied by the maintainer, commit `ff274a1`, branch
`audit/runtime-integration`. Checkpoint exact continuation SHA-256 matches
the earlier development-environment run.

| Checkpoint metric | Measured |
|---|---:|
| Result | PASS |
| Startup | 16.995 s |
| Save with earlier queued work | 2773.495 ms |
| Save alone | 475.317 ms |
| Restore incl. startup/replay | 15622.7 ms |
| Checkpoint | 92776 bytes |
| Continuation | 115482 bytes |
| Saved/resumed revision | 1 / 2 |
| Saved/resumed sequence | 5 / 9 |
| Corrupt and config mismatch | Rejected |
| Cross-engine mismatch test | Not exercised on device |

Continuation SHA-256:
`2c26c1bf5bb509b88a5e56fd6b134003b2c3fae66b76c6941b3ce0deb5b1d18a`.

## Live host

| Metric | cdd49f9 | ff274a1 |
|---|---:|---:|
| Startup s | 10.785 | 10.987 |
| Workload s | 9.147 | 8.286 |
| Event P50 ms | 1514.2256 | 1362.8486 |
| Event P95 ms | 1580.8253 | 1434.0792 |
| UI interval P95 ms | 17.5965 | 17.3593 |
| UI interval max ms | 62.4095 | 19.5445 |
| Missed UI deadlines | 19 | 0 |
| Max pending | 3 | 3 |
| Queue full retries | 0 | 0 |
| Sampled sum RSS KiB | 126296 | 123560 |
| Delivered observations | 28 | 28 |
| FPE updates | 18 | 18 |

The new run transferred 7 plans (325879 payload bytes), one on init and
one per authoritative revision. Six events, six cognition and six plan
commands were completed. Both runs are synthetic UI loops, not actual FPS;
sampled summed RSS may double-count shared pages. Timing variation on
mobile hardware is expected. This is a single before/after sample, not a
controlled repeated statistical experiment.
