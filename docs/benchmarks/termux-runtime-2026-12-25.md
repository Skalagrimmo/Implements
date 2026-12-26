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

## Termux recheck after Python fast paths (commit 9886ee7)

Same canonical profile, same world fingerprint, exact replay/restore, 396 FPE
updates and 56 delivered observations. Total 36.714 s vs 66.110 s before
(44.5% less elapsed time, 1.80× speedup).

| Operation | Baseline P50 ms | Optimized P50 ms |
|---|---:|---:|
| PixelGen state initialize | 1695.582 | 680.976 |
| PixelGen apply event | 2145.307 | 709.547 |
| Python bridge projection update | 543.268 | 183.803 |
| PixelGen replay check | 2371.024 | 845.638 |
| EBE advance quiet (CPU) | 62.696 | 55.709 |
| EBE local assignment (CPU) | 40.721 | 41.184 |
| FPE steady step | 0.510 | 0.507 |

Separate peak RSS: Python 33700 KiB, Lua 9404 KiB, Node 74896 KiB. Only
the Python fast paths changed between these runs; EBE and FPE fluctuations
should not be attributed to an optimization of those runtimes.

## EBE fast-path follow-up

Native Lua 5.4 local development run, same 6×5/30 NPC/12-event canonical
fixture. Median of the per-run medians, 3 interleaved pairs, CPU ms:

| Operation | Before | After | Speedup |
|---|---:|---:|---:|
| advance quiet | 4.8175 | 2.4835 | 1.94× |
| advance after event | 3.4260 | 1.7935 | 1.91× |
| assign local observations | 3.2095 | 1.0865 | 2.95× |

Each of the six snapshots (including delivery log, cognition, reaction and
bus history) had identical SHA-256:
8b7048e91c2eefb3800bd26bcdb961c48a072b244b734def0f8c17b6d2ace773.
The first optimization avoids cloning each native memory entry during a
read-only rebuild; external memory implementations and overridden claims
hooks keep the copying protocol. The second uses the default string sort
only for all-string keys and reuses the sorted agent IDs between
observations that deliver nothing, refreshing after successful delivery
to preserve callback-driven changes. No change to cadence or decay,
reaction evaluation, output detachment, numeric key ordering, or save schema.
Local timings are not Android measurements; re-run the unchanged full
benchmark on the same handset.

Host design implication: renderer, cognition, and authoritative event
processing cannot assume a shared 60 Hz deadline. Authoritative events
should ultimately be processed on a bounded background queue, with
revision-consistent delivery to EBE/FPE and snapshots published to the
render path. This is a design recommendation, not an implemented host.

## Termux recheck after EBE fast paths (commit 8638ab3, 2026-12-26)

Same 6×5 world, 30 NPC, 12 events, 396 FPE updates and 56 evidence deliveries.
PASS, exact replay/restore. Overall 38.940 s, versus 36.714 s on the previous
commit and 66.110 s before Python fast paths. The overall run became 6.1%
slower than the prior run despite faster EBE CPU operations.

| Operation | Previous P50 ms | EBE fast path P50 ms |
|---|---:|---:|
| EBE advance quiet | 55.709 | 43.441 |
| EBE advance after event | 33.489 | 28.239 |
| EBE assign local | 41.184 | 15.636 |
| PixelGen apply event (wall) | 709.547 | 765.472 |
| Bridge projection update (wall) | 183.803 | 220.131 |

The local-assignment median fell 62.0% (2.63×). Python/FPE timing differences
are run-to-run variation, not changes to those engines in this commit.
Independent peak RSS was Python 33728 KiB, Lua 9700 KiB, Node 75296 KiB.
See the new live-host benchmark for simultaneous process sampling and
synthetic UI heartbeat.
