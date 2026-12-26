# Implements private host pipeline — Termux, 26.12.2026

Device-side results supplied by the maintainer, `464757c`, default 6-event
profile. Same device-side workload as `ff274a1`.

| Metric | ff274a1 | 464757c |
|---|---:|---:|
| Workload wall, s | 8.286 | 2.821 |
| Startup (host), s | 10.987 | 10.171 |
| Event submit→observe P50, ms | 1362.8486 | 456.3666 |
| Event submit→observe P95, ms | 1434.0792 | 484.8821 |
| UI heartbeat P95, ms | 17.3593 | 17.4065 |
| UI heartbeat max, ms | 19.5445 | 17.9142 |
| Missed UI deadlines | 0 | 0 |
| Sampled sum RSS, KiB | 123560 | 125376 |
| EBE delivered | 28 | 28 |
| FPE updates | 18 | 18 |
| Plan payload bytes | 325879 | 325879 |

Event stages, six samples, wall clock (milliseconds):

| Stage | Mean | P50 | P95 |
|---|---:|---:|---:|
| Apply | 15.5393 | 15.6795 | 25.2551 |
| Bundle | 17.3437 | 17.0197 | 18.3253 |
| Projection | 60.3505 | 60.3795 | 62.8351 |
| Handoff wait | 333.1713 | 325.5072 | 393.7097 |
| Total | 426.4049 | 416.7637 | 474.6368 |

Checkpoint PASS, exact continuation SHA-256 unchanged
(`2c26c1bf5bb509b88a5e56fd6b134003b2c3fae66b76c6941b3ce0deb5b1d18a`):
checkpoint file 92776 bytes, continued file 115482 bytes, save-alone 280.035
ms, queued save 782.957 ms, restore 10611.594 ms. Corruption and config
mismatch rejected. The strict cross-engine mismatch test was not run on device.

The new bottleneck was the wait for resident replies, including FPE
validation/planning and IPC. The next revision separately measures FPE wall
time and EBE CPU time. UI metrics are synthetic (not graphics FPS), RSS is
sampled summed RSS rather than unique physical RAM, and a single before/after
run does not establish performance across all devices and workloads.
