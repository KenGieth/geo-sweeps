# Step 3.1: dev pilot

Independent public scheduling experiment on existing Sparrow adapters. This does not replace the default solver. No competitor source, patches or constant tables are used.

`PLAN.json` fixes eight canonical DEV cases, seeds42/314159, three CPUs, internal105s/external120s, three methods and rotated order. One case and all six runs share one runner. `SOURCES.json` pins Git/Linux runtime bytes. Locked test inputs are never loaded.

The candidate charges an eight-second default fallback to its own budget, spends52.5% on blocks, then attempts exact n+1 compression. If excess exceeds4%, it refines a block instead. Outputs must pass the unchanged checker and margin audit1.0001mm, followed by micro-jitter.

- Pilot: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49072762898
- Independent hash/completeness checks and rejudge: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49074064680
- Result: default488 kits, old blocks502, candidate501 over16runs/method. Candidate valid/margin16/16, max97.17s. No promotion: growth-time gate fails and paired WA confidence intervals do not establish improvement.

Raw artifacts contain data/layouts only and are encrypted using the repository artifact secret. All code executed by these workflows is public. No private-source archive is decrypted or executed.

Controller qualification:7mock tests,82% coverage. Analyzer:5tests plus independent48-output rejudge,93% combined coverage. No native solver/build runs locally.

Reproduce frozen pilot (not latest mutable code): checkout `9b6721146cb382567f1e279deff32468c9d726bc` and dispatch `budget31.yml` at that ref. Existing evidence should be retained; do not replace original runs with better-scoring retries. `budget31-analyze.yml` takes the original `run_id` and checks the frozen runtime hashes before analysis.
