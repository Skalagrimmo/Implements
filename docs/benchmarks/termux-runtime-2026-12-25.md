# Termux runtime benchmark — 2026-12-25

User-reported Android/Termux output from commit `5ebb9d3`. Exact handset model,
runtime versions, load, and temperature were not supplied with this log.
This is a headless sequential-process benchmark, not game FPS or concurrent RAM.

Canonical profile: seed 7301, 6×5 sectors, 30 agents, 12 events, 120 steady
FPE ticks, 24 quiet EBE advances, scheduler budget 3. PASS in 66.110 seconds;
revision 12, exact replay/restore, 396 FPE updates, 56 delivered observations.
World fingerprint: ff06afa542ab7ddc1f8d142cb979e2f8f2fa78023ce3bd049bc5b36615ba072a.

| Operation | Clock | P50 ms | P95 ms |
|---|---|---:|---:|
| PixelGen world cold | wall | 3903.954 | 3903.954 |
| PixelGen state initialize | wall | 1695.582 | 1695.582 |
| PixelGen apply event | wall | 2145.307 | 2335.082 |
| PixelGen incremental bundle | wall | 1.037 | 3.001 |
| Python bridge projection update | wall | 543.268 | 695.129 |
| EBE ingest event | CPU | 3.360 | 4.187 |
| EBE assign local | CPU | 40.721 | 69.437 |
| EBE advance quiet | CPU | 62.696 | 74.886 |
| FPE steady step | wall | 0.510 | 0.993 |
| FPE get plan | wall | 12.473 | 15.784 |
| FPE accept revision | wall | 331.968 | 436.212 |

Independent process peak RSS: Python 36468 KiB (~35.6 MiB), Lua 9368 KiB
(~9.1 MiB), Node 74280 KiB (~72.5 MiB). Do not sum those peaks as measured
concurrent memory.

## Fast-path follow-up

Local cProfile on the same canonical world identified repeated canonicalization
and redundant deepcopy calls as the primary Python-side bottleneck.
Fast paths avoid redundant copies in read-only hashes and speed exact built-in
JSON scalar/container conversion. FPE's world fingerprint copies only the outer
dict and gameplay dict whose metadata is removed; the projection fingerprint copies
only the outer dict. Both FPE mirrors changed identically. No hash is cached,
no world/state validation removed, no user-controlled fingerprint trusted and
no dynamic-state mutation or scheduler semantics changed.

Local Python 3.12.16, three interleaved baseline/fast-path runs, 12 consecutive
events and projections per run, median of the three run medians (wall ms):

| Operation | Baseline | Fast path | Ratio |
|---|---:|---:|---:|
| apply event | 102.772 | 38.525 | 2.67× |
| build projection | 34.502 | 9.482 | 3.64× |

All six runs produced the same complete world fingerprint and the same digest
of all 12 state/projection fingerprint pairs:
3c7835a99aaf05d2d4fb32f36fe0006d88ee31ff83bed8acc7c29b8ce6d6a873.
These are host-development measurements, not measured Android speedups.

Repeat on the same phone with `python tools/bench_runtime.py`. Compare
`pixelgen.apply_event`, `bridge.projection_update`, total time and independent
memory peaks. FPE JS and EBE Lua are not optimized by this change. After the
phone measurement, prioritize decoupling authoritative events, EBE cognition
and plan updates from rendering; steady FPE step is already inexpensive.
