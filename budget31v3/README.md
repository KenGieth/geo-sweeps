# Stable block output (step 3.1, revision3)

The seed7 five-kit loss on `lt_chenh_kich_thuoc_040` was traced to missing JSON: the old k3 search logged a feasible width near870mm, then overran its exploration/compression time and was killed before final output. Without that block, composition fell to14kits.

This candidate retains the previous grow deadline fix and active-composition refinement. Cold blocks and refinement now use that same pinned deadline-patched binary. The exploration/compression flags, seed offsets, k1..4 selection, max96pieces and52.5% block allocation remain unchanged. A bounded flush interval replaces the old silent timeout; every block records timing/return code/output presence and must pass the unchanged checker, complete k-kit count and1.0001mm margin before use.

Preflight: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49081273522 (replay the old lost k3 input, then require at least19kits on the complete historical seed7 case within120s).

Final protocol compares only unchanged old90% blocks with stable52.5%: the same8DEV inputs ×6predeclared seeds ×2methods =96runs. Each case-seed pair shares a runner and three CPUs; order alternates. Internal105s, outer120s. Failures retain their original penalties. Source/input hashes are fixed before dispatch; no locked/val/holdout inputs are read and no default is promoted.

Qualification:40local mock/analyzer tests pass. New controller+block helper statement coverage81%, helper96%. The87% in commit349aa62's message is a typo; the measured81% report is authoritative. All native solver/build/replay/real-data geometry checks run on Actions.

Binary reused unchanged from revision2: SHA256 `6e6de7de4a9f98fcffefa8c2e36a33c24292ba76521768c4d8bdc5db13b3b206`, MIT Sparrow6186a79 with our inner-loop termination check, linked MPL-2.0 jagua-rs. Source patch, lockfile, compiler version and licenses are in `budget31v2/native/`. No SIMD, competitor code, new heuristic constants or random restarts are added.

## Completed result

Paired run: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49081595322 (source `b117669`). Independent96-output rejudge: https://github.com/lenamkhanhh/geo-sweeps/actions/runs/49082555484 (analyzer93% coverage).

| Method | Kits/48runs | Accepted | Margin | Max wall |
|---|---:|---:|---:|---:|
| Old90% |1500|48/48|41/48|97.23s|
| Stable52.5% |1508|48/48|48/48|97.63s|

New candidate retained/certified all162initial blocks, with0missing output,0hard kills and0controller errors. The targeted case improved its six-seed floor14→19; range19–23 versus old14–24, population std1.49 versus4.28. This is descriptive stability on six seeds, not a generalization claim.

Aggregate+8kits (+0.53%), paired W/T/L4/39/5. Still no stable winner: worst paired loss4kits; case-bootstrap WA CI95%[-72,673.37;39,356.71]mm² contains zero. At seed7 the old k4 is1017.00mm versus candidate1429.55mm, despite k3 surviving in both. Remaining quality gap differs from the lost-output defect. Default is unchanged; no val/locked/holdout tests run.

All48encrypted raw artifacts retained locally; full inventory/hash and geometry verification ran on Actions. Optional slow local unpack was stopped without using partial counts. Details and rows are in private team `docs/khanh/2026-12-13-buoc31-v3.md`.
