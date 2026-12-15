"""Apply C4 exact-geometry env override to pinned Sparrow 6186a79 cli/src/cli.rs.

In Sparrow 6186a79 (src/config.rs), DEFAULT_SPARROW_CONFIG sets:
  - poly_simpl_tolerance: Some(0.001)
  - narrow_concavity_cutoff_ratio: Some((0.01, 0.01))

When SPARROW_EXACT_GEOM=1 is set at runtime (used on the final C3 n+1/n+2
compression run in parity.py), both fields are set to None before constructing
the jagua-rs Importer so polygons are imported without simplification or
narrow-concavity closing.
"""
from __future__ import annotations

from pathlib import Path
import sys

MARKER = "    let importer = Importer::new(config.cde_config, config.poly_simpl_tolerance, config.narrow_concavity_cutoff_ratio);"
PATCHED = """    if std::env::var("SPARROW_EXACT_GEOM").as_deref() == Ok("1") {
        config.poly_simpl_tolerance = None;
        config.narrow_concavity_cutoff_ratio = None;
        info!("[MAIN] C4 exact geometry enabled (poly_simpl_tolerance=None, narrow_concavity_cutoff_ratio=None)");
    }
    let importer = Importer::new(config.cde_config, config.poly_simpl_tolerance, config.narrow_concavity_cutoff_ratio);"""


def patch_cli_rs(text: str) -> str:
    if "SPARROW_EXACT_GEOM" in text:
        return text
    if text.count(MARKER) != 1:
        raise ValueError(f"Expected exactly 1 Importer::new marker in cli/src/cli.rs, found {text.count(MARKER)}")
    return text.replace(MARKER, PATCHED, 1)


def main() -> int:
    root = Path(sys.argv[1])
    cli_path = root / "cli" / "src" / "cli.rs"
    cli_path.write_text(patch_cli_rs(cli_path.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"Patched C4 exact-geom override into {cli_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
