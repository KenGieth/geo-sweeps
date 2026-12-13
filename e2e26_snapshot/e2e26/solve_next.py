"""Run from NEXT/solve_next.py or from the published runner source snapshot."""
import sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
RUNTIME=HERE/'e2e_engine' if (HERE/'e2e_engine').is_dir() else HERE.parent
sys.path.insert(0,str(RUNTIME/'lib/m_arch'))
from e2e_solver import main

if __name__=='__main__':main()
