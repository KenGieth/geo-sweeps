"""Apply our one-condition deadline patch to pinned MIT upstream."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/m_arch'))
from budget31_fixes import patch_deadline
source=Path(sys.argv[1])/'src/optimizer/separator.rs'
source.write_text(patch_deadline(source.read_text()))
