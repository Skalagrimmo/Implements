# Implements FPE fast path — Termux, 26.12.2026

Device-side results supplied by the maintainer, commit `f3b0e73` and
previous `464757c`, default live host benchmark.

| Metric | 464757c | f3b0e73 |
|---|---:|---:|
| Workload s | 2.821 | 1.789 |
| Startup s | 10.171 | 10.143 |
| Event submit→observe P50 ms | 456.3666 | 247.972 |
| Event P95 ms | 484.8821 | 279.2358 |
| Handoff wait P50 ms | 325.5072 | 134.3999 |
| UI heartbeat P95 ms | 17.4065 | 17.308 |
| UI heartbeat max ms | 17.9142 | 20.025 |
| Missed UI deadlines | 0 | 0 |
| Sampled sum RSS KiB | 125376 | 124308 |
| Event / cognition / plan commands | 6 / 6 / 6 | 6 / 7 / 10 |
| Delivered EBE observations | 28 | 28 |
| FPE updates | 18 | 30 |

New resident detail (six samples):

| Operation | Clock | P50 ms | P95 ms |
|---|---|---:|---:|
| EBE load | CPU | 33.6205 | 43.022 |
| EBE ingest | CPU | 3.271 | 11.527 |
| EBE assign | CPU | 11.7605 | 13.62 |
| FPE read | Wall | 5.3441 | 5.719 |
| FPE accept | Wall | 107.448 | 159.3988 |
| FPE plan | Wall | 13.4181 | 13.9761 |
| Coordinator total | Wall | 233.4644 | 267.2835 |

CHECKPOINT PASS: 92776 bytes, continued 115482 bytes, write alone
302.288 ms, queued save 562.499 ms, restore 9686.09 ms. Exact continuation
SHA-256 `2c26c1bf5bb509b88a5e56fd6b134003b2c3fae66b76c6941b3ce0deb5b1d18a`.
Corruption and config mismatch rejected; strict cross-engine mismatch not
run on device.

These are live-cadence runs: the faster host completed extra periodic
commands, so elapsed times are not fixed-work comparisons. Synthetic UI
does not measure graphical FPS. Sampled summed RSS is not unique RAM.
The new scaling benchmark uses a fixed command trace to compare profiles.
