"""Default solver (13/12/2026): hybrid rotation + 1.02 mm construction gap + micro-jitter + 100 s engine.

Usage: python solve.py --input in.json --output out.json [--seed 42] [--threads 3]
Confirmed on 100 BTC holdout inputs (GitHub Actions, paired per runner): 1842 -> 1850 kits,
WA -1.58% (95% CI -2.98..-0.31) vs the previous final_solver; min gap 1.0198 mm; see RESULTS.md.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import solver_v2

if __name__ == '__main__':
    args = sys.argv[1:]
    if '--profile' not in args:
        args += ['--profile', 'gap102']
    if '--rot-mode' not in args:
        args += ['--rot-mode', 'hybrid']
    if '--budget' not in args:
        args += ['--budget', '105']
    sys.argv = [sys.argv[0]]+args
    solver_v2.main()
