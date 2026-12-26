# Implements — game-engine toolkit

Three independent, versioned runtimes with one ownership rule: **PixelGen is the objective world authority**. EBE handles local observations, beliefs, institutions and explicit action requests; FPE controls the local view, hierarchy, scheduler and non-authoritative intents.

| Module | Language | Canonical source |
|---|---|---|
| PixelGen 1.0 | Python | [pixelgen/](pixelgen/pixelgen-v1.0.0-stable/) |
| EBE 1.0 | Lua | [ebe/](ebe/ebe-v1.0.0-stable/) |
| FPE 1.0 | JavaScript + Python bridge | [fpe/](fpe/fpe-v1.0.0-stable/) |

## Termux / low-spec runtime check

Install Python, Node.js, and an available Lua 5.3+ interpreter (for example Lua 5.4). With the repository checked out, run from its root:

```sh
python tools/audit.py --report reports/smoke.json
```

On Termux, if Lua is missing: `pkg install lua54`. If Node.js is also missing: `pkg install nodejs-lts` (or `nodejs`). Use `--lua /path/to/lua` if necessary. The audit probes Lua's real version and recognizes versioned executable names. Missing dependencies block only the affected suites; remaining suites still run, and the overall report remains a failure until all requested suites pass.

For one subsystem, add `--suite pixelgen`, `--suite ebe`, `--suite fpe` or `--suite interop`. For extended fuzz and stress, add `--mode full`. The default smoke profile tests runtime contracts without Pillow, Three.js, a renderer or Android SDK. It runs sequentially and prints the time per command plus a machine-readable report when requested. The full profile is deliberately opt-in for constrained devices.

On CI, each suite runs separately on pull requests, pushes to main and manual runs. Manual full mode is available.

The integration suite checks a real PixelGen event → EBE observation → exported action → PixelGen update → EBE acknowledgment → FPE before/after projections → non-authoritative FPE intent → exact snapshot restore. It also checks a small multi-world PixelGen/FPE bridge fuzz and the duplicate FPE distribution.

## Repository layout decision

The root-level `fpe-v1.0.0-stable/` is retained as a compatibility mirror. The audit detects divergence rather than deleting it or changing the stable runtime API. Use the nested canonical FPE directory for new integration work.

The visual FPE demo still loads Three.js from CDN, so this is an **offline runtime audit**, not a verified offline visual demo or Android APK. Real-device FPS/RAM and graphics tests remain separate.

See [Ukrainian audit notes](docs/AUDIT_UK.md).

## Headless runtime benchmark (Termux)

```sh
python tools/bench_runtime.py
```

The bounded default is a real 6×5 PixelGen world, 12 authoritative revisions, 30 EBE agents and 120 FPE steady ticks. It reports per-operation median, nearest-rank p95 and max time, each process's memory, replay and exact snapshot checks. No renderer, FPS claim or live concurrent host. Lua timings are CPU time; Python/Node timings are monotonic wall time. The default report is `reports/runtime-benchmark.json`. See [benchmark guide](docs/benchmarks/RUNTIME_BENCHMARK_UK.md).

### Live asynchronous host prototype

```sh
python tools/bench_host.py
```

A bounded local FIFO, resident PixelGen/EBE/FPE processes, overlapping EBE/FPE handoff within a command, revision-consistent published plans, and a synthetic 60 Hz UI heartbeat. The private host caches its own static world identity; public validation remains unchanged. FPE shares validated immutable projections internally, caches the hierarchy plan and uses native SHA-256 on Node with a portable browser fallback. The benchmark reports host stages plus separate Node wall-time and Lua CPU-time samples and supports `--execution reference` for a sequential full-validation comparison. See [host architecture and Termux test](docs/ASYNC_HOST_UK.md). No GPU renderer or automatic crash recovery yet.

### Coherent host checkpoint benchmark

```sh
python tools/bench_checkpoint.py
```

An explicit, checksummed atomic checkpoint stores the authoritative PixelGen state and both resident engine snapshots at a common revision. The benchmark restores in a new host, compares complete continuation snapshots byte-for-byte, and rejects corrupt or mismatched saves. `--strict` also tests inconsistent engine snapshots with recomputed checksums. The default report is `reports/host-checkpoint.json`. See [checkpoint guide](docs/ASYNC_HOST_UK.md#узгоджені-збереження).


### Fixed-work scaling benchmark (NPC count and world size)

```sh
python tools/bench_scale.py --verify-restore
python tools/bench_scale.py --axis world --report reports/scale-world.json
```

The NPC preset keeps the 6×5 world fixed and tests 30, 100, 200 real EBE
agents. The world preset holds the NPC count at 100 and tests 6×5, 8×6,
10×8 worlds. Each profile runs the same fixed command schedule, tests a
bounded FIFO burst, saves and validates the actual agent/cluster counts.
Optional exact continuation applies to the final requested profile.
Repeat `--profile COLSxROWS:AGENTS` to customize the matrix. See
[scaling guide](docs/SCALING_UK.md).