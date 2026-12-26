# Termux smoke baseline — 2026-12-25

Source: user-reported console output from a real Android/Termux run.
The exact handset model, CPU ABI, memory state, Node version, repository
commit, temperature and battery mode were not recorded in the pasted output.
Do not infer FPS, real-time update latency, or peak RAM from these tests.

## Environment and result

- Python: 3.14.11; Lua executable: lua5.4; Node executable: node
- suite=all, mode=smoke, schema=1
- 22/22 recorded test commands completed with exit code 0.
- Overall result: PASS; total elapsed 360.547 s (6 min 0.547 s).
- FPE mirror: 77 identical files.
- Three-engine roundtrip: PixelGen revision 1 -> 2; 30 clusters; budget 3;
  FPE snapshot restored exactly.

| Suite | Summed test time (seconds) |
|---|---:|
| Interop (including mirror check) | 57.288 |
| PixelGen | 112.944 |
| EBE | 9.491 |
| FPE | 180.734 |
| Sum | 360.457 |

The total includes a further 0.090 s not attributed to individual entries.

## Per-command measurements

| Test | Seconds |
|---|---:|
| FPE/mirror | 0.344 |
| PixelGen -> FPE bridge fuzz | 33.592 |
| EBE <-> PixelGen actual action | 16.300 |
| PixelGen -> FPE before | 1.727 |
| PixelGen -> FPE after | 1.936 |
| FPE handoff + intent + snapshot | 3.389 |
| PixelGen/test_v100.py | 30.177 |
| PixelGen/test_v093.py | 82.767 |
| EBE/smoke.lua | 0.118 |
| EBE/hardening.lua | 0.168 |
| EBE/renderer_forwarding.lua | 0.036 |
| EBE/run_all.lua | 9.169 |
| FPE/test_bridge.py | 4.098 |
| FPE/test_validation.py | 2.507 |
| FPE/test_web_core.js | 6.759 |
| FPE/test_scheduler.js | 10.935 |
| FPE/test_handoff.js | 95.524 |
| FPE/test_public_api.js | 7.167 |
| FPE/test_action_requests.js | 2.433 |
| FPE/test_persistence.js | 7.962 |
| FPE/test_rc_hardening.js | 5.500 |
| FPE/test_v100_promotion.js | 37.849 |

The handoff suite includes 1000 replays, duplicate/stale/conflict/foreign-world
checks and 18 malformed cases. The PixelGen v093 suite validates hostile input,
atomic I/O and a migration matrix. Together these two regression tests consumed
178.291 s (49.5% of the elapsed total). These batch times do not establish the
latency of a normal gameplay event.

## Next benchmark

Measure warm and cold timings for a small representative world independently:
generation and projection initialization, one authoritative event, EBE local
agent update, FPE handoff/step, persistence and actual render performance.
Record median/p95, peak memory, hardware, runtime versions and commit. Keep
deterministic trace and exact restore tests as correctness gates. Do not weaken
validation or rewrite stable APIs based solely on the batch timings.
