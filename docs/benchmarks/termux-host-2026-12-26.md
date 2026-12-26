# Implements asynchronous host — Termux, 26.12.2026

Device-side report supplied by the maintainer on branch `audit/runtime-integration`,
commit `cdd49f9`. Default live host profile (6 events, 30 agents, budget 3).

| Metric | Measured |
|---|---:|
| Result | PASS |
| Startup | 10.785 s |
| Workload after startup | 9.147 s |
| Final revision | 6 |
| Delivered EBE evidence | 28 |
| FPE updates | 18 |
| Max pending commands | 3 |
| Queue-full retries | 0 |
| UI heartbeat target | 60 Hz |
| Heartbeats while commands pending | 524 |
| Missed UI deadlines | 19 |
| Heartbeat p50 / p95 / max | 16.596 / 17.597 / 62.410 ms |
| Event submit-to-observe p50 / p95 | 1514.226 / 1580.825 ms |
| Cognition submit-to-observe p50 | 1520.838 ms |
| Plan submit-to-observe p50 | 1525.779 ms |
| Last plan JSON | 46571 bytes |
| Peak sampled sum RSS | 126296 KiB (~123.3 MiB) |
| UI / coordinator / EBE / FPE RSS in peak sample | 26716 / 32488 / 4952 / 62140 KiB |

World fingerprint: `ff06afa542ab7ddc1f8d142cb979e2f8f2fa78023ce3bd049bc5b36615ba072a`.

The UI heartbeat is synthetic, not graphical FPS; the reported sum of RSS
may double-count shared pages. A ~1.5 s command latency still matters to
simulation responsiveness because all three command kinds share a FIFO.
This is not a checkpoint benchmark. Future comparisons should retain the
same workload and separate startup, heartbeat, command latency and save/restore.
