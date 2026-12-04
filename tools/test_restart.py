"""
Check that an interrupted campaign can be resumed without manual bookkeeping.

1. Runs the example campaign without interruptions (reference).
2. Runs it again, kills it while it is running, then resumes it with --resume.
3. Checks that:
   - every planned pair has exactly one status record;
   - the pairs finished before the interruption were NOT run again;
   - the merged results are identical to the reference.

Linux/macOS (uses process groups). Usage, from the repository folder,
after tools/make_example_records.py:
    python tools/test_restart.py
"""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
WORKERS = "2"


def run(output_dir, *extra, wait=True):
    env = dict(os.environ, OUTPUT_DIR=str(output_dir))
    cmd = [sys.executable, str(REPO / "run_campaign.py"), "--workers", WORKERS, *extra]
    # new process group, so that the interruption stops the workers too (as SLURM does)
    proc = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    if wait:
        proc.wait()
    return proc


def load(output_dir):
    """Merged results, sorted by pair, without the runtime column (it always differs)."""
    frames = {}
    for name in ("main", "after", "status"):
        df = pd.read_csv(output_dir / f"results_{name}.csv").drop(columns=["runtime_s"], errors="ignore")
        frames[name] = df.sort_values(["main_id", "after_id"]).reset_index(drop=True)
    return frames


ref_dir, test_dir = REPO / "OUTPUT_reference", REPO / "OUTPUT_restart"
for d in (ref_dir, test_dir):
    shutil.rmtree(d, ignore_errors=True)

print("1) reference run ...")
run(ref_dir)
n_planned = len(pd.read_csv(ref_dir / "results_status.csv"))

print("2) interrupted run ...")
proc = run(test_dir, "--skip-merge", wait=False)
status_dir = test_dir / "partials" / "status"
while len(list(status_dir.glob("*.json"))) < n_planned // 3:   # stop it after about one third
    time.sleep(0.2)
os.killpg(proc.pid, signal.SIGKILL)       # hard stop of driver and workers, as at a time limit
proc.wait()
time.sleep(1.0)
before = {f.name: f.stat().st_mtime for f in status_dir.glob("*.json")}
print(f"   killed after {len(before)} of {n_planned} pairs")

print("3) resumed run ...")
run(test_dir, "--resume")

after = {f.name: f.stat().st_mtime for f in status_dir.glob("*.json")}
rerun = [name for name, t in before.items() if after[name] != t]
ref, test = load(ref_dir), load(test_dir)

checks = {
    "every pair has one status record": len(after) == n_planned,
    "finished pairs were not run again": not rerun,
    "results identical to the reference": all(ref[k].equals(test[k]) for k in ref),
}
for text, ok in checks.items():
    print(f"   [{'OK' if ok else 'FAILED'}] {text}")
sys.exit(0 if all(checks.values()) else 1)
