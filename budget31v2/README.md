# Step 3.1 revision: deadline and active-block refinement

The default solver, original checker, data and reference binaries stay unchanged. This is a separate candidate; no default promotion.

Changes from `sblocks_budget.py`:

- Sparrow upstream `6186a79ecc33ba74a4b559b74eb68910c830e073`: add `!term.kill()` to the inner improvement loop. The existing target-width patch is retained. Only candidate growth uses the patched binary; all block searches and references use their original binary.
- Allow native graceful interruption within its own time slice, then hard kill if necessary, retaining process logs and an explicit timeout status.
- Preserve original raw-outline sliding for growth, and audit the warm document at an extended integer sheet length. Independent audits found the historical slid documents valid under the original checker and margin; switching to disjoint boxes was therefore removed before the final cohort. Raw validity is not a native feasibility oracle.
- When excess exceeds4%, refine the block contributing most repeated length to the exact n+1 composition (`copies * length`). Unused blocks are excluded. The one-percent saving estimate is descriptive, not a tuned constant or a promise of realized gain.

Replay of the same two historical warm inputs, seed42/314159, same runner: original and freshly rebuilt controls timed out at39.0s without output; the one-condition patched build returned at36.1s with output. Both returned strips still exceedL. This verifies process termination, not an extra kit or valid final contest output.

Build evidence: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49075290438

The upstream repository has no checked-in Cargo.lock. The build generates one, then builds the paired control and patched binary using the same lock and toolchain; both are preserved in the build artifact. This directory records the lock, compiler version, complete patch and shipped binary hash. No SIMD or heuristic-parameter tuning is added. Sparrow is MIT (`native/LICENSE-sparrow`); linked jagua-rs2.0.0 is MPL-2.0, with its source/checksum pinned in Cargo.lock.

Benchmark: same eight canonical DEV inputs as the prior pilot; six predefined seeds42,314159,7,2026,20261213,271828; old90% blocks vs prior52.5% vs revised52.5%. All three methods share the same runner and three CPUs within every case-seed. Internal105s, external120s,144runs total. Bootstrap resamples eight cases after averaging the six seeds; additional seeds do not create additional independent cases. Original failure penalties and margin audits are retained.

Frozen protocol: `PLAN.json`, runtime hashes: `SOURCES.json`. Initial run49075813188 was canceled and fully excluded for a fractional-sheet schema bug before score analysis; all artifacts retained. A corrected schema regression test uses the unchanged checker. The final paired run is recorded in the results report.

Qualification:24mock/analyzer tests passed locally; revised controller plus helpers82% statement coverage. Native build, replay, solvers and independent geometry judging run on Actions, not the laptop.
