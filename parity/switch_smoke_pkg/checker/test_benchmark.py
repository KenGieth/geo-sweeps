import json
from pathlib import Path
import sys

import psutil
import pytest

from benchmark_fair import ensure_gate, run_process, scored_verdict
from checker import check, parse_instance


def simple():
    return {"L": 4, "W": 4, "pieces": [{"id": "p", "quantity": 1,
            "vertices": [[0, 0], [4, 0], [4, 4], [0, 4]]}]}


def test_audit_gate_is_required(tmp_path):
    with pytest.raises((ValueError, FileNotFoundError)):
        ensure_gate(tmp_path)


def test_successful_process(tmp_path):
    cpus = psutil.Process().cpu_affinity()[:3]
    result = run_process([sys.executable, "-c", "print('done')"], 5, cpus, tmp_path/"process.log")
    assert result["status"] == "OK"
    assert result["effective_affinity"] == cpus
    assert "done" in (tmp_path/"process.log").read_text()


def test_nonzero_exit(tmp_path):
    result = run_process([sys.executable, "-c", "raise SystemExit(3)"], 5,
                         psutil.Process().cpu_affinity()[:3], tmp_path/"failure.log")
    assert result["status"] == "PROCESS_ERROR"
    assert result["returncode"] == 3


def test_timeout_stops_process_tree(tmp_path):
    child = tmp_path/"child.pid"
    script = ("import subprocess,sys,time; "
              "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
              f"open({str(child)!r},'w').write(str(p.pid)); time.sleep(30)")
    result = run_process([sys.executable, "-c", script], 0.7,
                         psutil.Process().cpu_affinity()[:3], tmp_path/"timeout.log")
    assert result["status"] == "TIMEOUT"
    assert child.exists() and not psutil.pid_exists(int(child.read_text()))


@pytest.mark.parametrize("status", ["TIMEOUT", "PROCESS_ERROR", "MISSING_OUTPUT"])
def test_valid_output_does_not_override_failed_execution(status):
    data = simple()
    verdict = check(data, {"placements": [{"set_id": 1, "piece_id": "p", "vertices": data["pieces"][0]["vertices"]}]})
    score = scored_verdict(parse_instance(data), verdict, {"status": status})
    assert not score["accepted"] and score["n"] == 0 and score["WA"] == 16


def test_zero_output_is_valid_but_scores_zero():
    data = simple()
    verdict = check(data, {"placements": []})
    score = scored_verdict(parse_instance(data), verdict, {"status": "OK"})
    assert score["accepted"] and score["n"] == 0 and score["WA"] == 16
