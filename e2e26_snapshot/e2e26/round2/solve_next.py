"""Research-only Round2 entry; dispatch only the frozen accepted configuration."""
import argparse,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();config=json.loads((ROOT/'e2e26/round2/SELECTED.json').read_text())
    script=(ROOT/config['script']).resolve();assert script.is_relative_to(ROOT/'lib/m_arch')
    os.execv(sys.executable,[sys.executable,str(script),'--input',str(Path(a.input).resolve()),
        '--output',str(Path(a.output).resolve()),'--budget',str(a.budget),'--seed',str(a.seed),*config.get('args',[])])


if __name__=='__main__':main()
