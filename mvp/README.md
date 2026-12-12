# MVP data pipeline

This folder builds and audits the IT Hackathon nesting MVP. It reuses the existing frozen independent checker and hard-120-second harness; it does not modify either solver.

The snapshot has 450 canonical cases grouped into 450 families, plus 60 paired input-rotation variants. A separate 98-case FittedGenes conversion canary is not part of the benchmark. Sources, quantities, units, raw-contour seam policy, split and input hashes are recorded.

## Workflows

- mvp-data: qualify gates first; phase=build rebuilds the fixed selection and canary, adds checked feasibility certificates, then freezes protocol metadata.
- mvp-pilot: execute predeclared family blocks, 120 seconds and three logical CPUs per run. Every solver/root seed and canonical–rotation pair for one family shares a worker.
- mvp-final-audit: fetch the three pinned pilot artifacts using scoped Actions read permission, rebuild, certify witnesses, rejudge all 208 raw outputs and recompute paired statistics.
- Final audit runs 48 tests, targeted critical static checks, and a minimum 80% core statement-coverage gate.

Vinh source is private and stored in an encrypted source bundle. Working data/raw output artifacts are encrypted with the repository secret MVP_ARTIFACT_KEY. No personal GitHub OAuth token is uploaded. The bootstrap dataset asset preserves the frozen input snapshot; use the final validated artifact for current certification metadata.

## Trigger

```powershell
gh workflow run mvp-data.yml -R lenamkhanhh/geo-sweeps -f phase=qualify
gh workflow run mvp-data.yml -R lenamkhanhh/geo-sweeps -f phase=build
gh workflow run mvp-final-audit.yml -R lenamkhanhh/geo-sweeps -f transport=api
```

The companion runners are KenGieth/geo-sweeps and wibulord2k7/geo-sweeps. The final audit currently references the exact pilot runs registered in its workflow. GitHub artifacts expire according to retention settings; keep downloaded copies and checksums.

## Contracts

- Checker SHA-256: 532d81a27883ace0de6dfa7bacf23809ef32b1f6211a7ba75dbbecee38270f2b.
- Frozen benchmark manifest: 4225f5acdb20e8f8f2a6e6c7ffbac4823d0d2ef6eb57414d91f9c8685d339664.
- manifest_certified.jsonl may add witnesses; manifest.jsonl and all evaluated inputs remain immutable.
- A feasibility witness proves at least one kit, not an optimum or solver-performance label.
- Root seeds are 42/314159. Vinh CLI does not expose seed control; its root labels are repeated executions.
- Missing outcomes stay missing, never zero. Rotation performance must be measured separately.
- Family signatures and available ancestry do not prove exhaustive near-duplicate detection. Update the seen-family ledger when later experiments influence tuning.
- Canary conversion uses raw contours with zero added seam allowance and a locked 0.05 mm curve tolerance. Unsupported cases are reported rather than silently altered.
- Runtime source references and hashes are pinned. Rebuild still needs authorized sources; a fully offline distribution is not claimed.

The module map is gates.py (admission/geometry), build_dataset.py (assembly/canary), upstream_curves.py (pinned upstream curve adapter), qualification.py/frozen_corpus.py (oracles/mutation/property checks), supplement_witnesses.py (certificate addendum), mvp_bench.py (frozen schedule/wrapper), and audit_bench.py (raw-evidence audit).

Raw/converted upstream data are working evaluation copies, not a public dataset release. See the encrypted artifact's SOURCES.md for provenance and rights limitations.

