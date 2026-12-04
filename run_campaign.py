# -*- coding: utf-8 -*-
"""
Driver for large campaigns of independent OpenSeesPy analyses on a SLURM
cluster (see run_campaign.sbatch). The reference case is a campaign of
mainshock-aftershock (MS-AS) sequences: every ordered pair of records
(MS, AS) taken from a pool of ground motions, with MS != AS, is one
independent nonlinear time-history analysis (NLTHA).

For each pair, a worker process:
  1. builds the MS-AS sequence (MS record, quiet gap, AS record);
  2. runs the analysis with structural_analysis.run_analysis();
  3. reads the recorder files once and keeps only peak values, separately
     for the MS and AS phases (one small CSV per phase);
  4. writes a status record (completed / not converged / time reached).
     The status record is written LAST: if it exists, the pair is finished.

One run of this script is one shard of a SLURM job array: pair number k
belongs to shard (k mod nshards). Inside a shard, a pool of worker
processes runs one analysis per CPU core.

What to edit for your own study is grouped in the CONFIGURATION block.
"""
import argparse
import itertools
import json
import os
import re
import shutil
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

import pandas as pd

# One core per analysis: stop numerical libraries from starting extra
# threads (set before numpy/OpenSees are loaded by the workers).
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

from structural_analysis import run_analysis  # noqa: E402

# =============================== CONFIGURATION ===============================
DT = 0.005               # [s] time step of the records (same for all records)
GAP_TIME = 40.0          # [s] zero-acceleration gap between MS and AS
ACC_FACTOR = 1.0         # factor applied to the records (9.81 if records in g, model in m/s)
KEEP_RAW_OUTPUT = False  # True: keep the raw OpenSees files of every pair (debug only!)

BASE_DIR = Path(__file__).resolve().parent
GROUND_MOTION_DIR = BASE_DIR / "ground_motions"            # acc_<id>_EW.txt / acc_<id>_NS.txt
MODEL_FILE = BASE_DIR / "model" / "structural_model.py"    # your OpenSeesPy model
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", BASE_DIR / "OUTPUT"))

# Which recorder files to read, and which columns (0-based) to summarise.
#   2 columns (x, y): peak of the resultant sqrt(x^2 + y^2) and peaks of |x| and |y|
#   1 column  (c,):   peak of |c|
# The number at the end of the file name (node or element tag) is added to
# the output column names. Edit to match the recorders of your model.
RECORDERS = {
    "top_disp":   {"pattern": r"top_disp.*\.out$",   "columns": (0, 1)},  # top displacement X, Y
    "base_shear": {"pattern": r"base_force.*\.out$", "columns": (1, 2)},  # base shear (local y, z)
    "base_axial": {"pattern": r"base_force.*\.out$", "columns": (0,)},    # base axial force
}
# ============================================================================


# ------------------------------------------------------------------ records
def list_records():
    """Ids of the records that have both components (acc_<id>_EW/NS.txt)."""
    ids = []
    for ew in GROUND_MOTION_DIR.glob("acc_*_EW.txt"):
        rid = ew.name.split("_")[1]
        if rid.isdigit() and (GROUND_MOTION_DIR / f"acc_{rid}_NS.txt").is_file():
            ids.append(int(rid))
    if not ids:
        raise FileNotFoundError(f"No acc_<id>_EW.txt / acc_<id>_NS.txt pairs in {GROUND_MOTION_DIR}")
    return sorted(ids)


def read_record(rid, component):
    """List of acceleration values of record `rid`, component 'EW' or 'NS'."""
    path = GROUND_MOTION_DIR / f"acc_{rid}_{component}.txt"
    with open(path) as f:
        return [line.strip() for line in f if line.strip()]


def write_sequence(main_id, after_id, folder, gap_samples):
    """Write the two components of the sequence MS -> gap -> AS in `folder`.
    Returns the two file paths and the number of MS samples."""
    paths = {}
    for comp in ("EW", "NS"):
        main = read_record(main_id, comp)
        after = read_record(after_id, comp)
        paths[comp] = folder / f"sequence_{comp}.txt"
        paths[comp].write_text("\n".join(main + ["0.0"] * gap_samples + after) + "\n")
    return paths["EW"], paths["NS"], len(main)


# ------------------------------------------------------- reading recorders
class PeakXY:
    """Running peaks of a pair of columns (x, y)."""

    def __init__(self):
        self.res = self.x_at_res = self.y_at_res = None
        self.abs_x = self.abs_y = None

    def add(self, x, y):
        r = (x * x + y * y) ** 0.5
        if self.res is None or r > self.res:
            self.res, self.x_at_res, self.y_at_res = r, x, y
        self.abs_x = abs(x) if self.abs_x is None else max(self.abs_x, abs(x))
        self.abs_y = abs(y) if self.abs_y is None else max(self.abs_y, abs(y))

    def as_dict(self, prefix):
        return {f"{prefix}_res": self.res, f"{prefix}_x_at_res": self.x_at_res,
                f"{prefix}_y_at_res": self.y_at_res,
                f"{prefix}_absmax_x": self.abs_x, f"{prefix}_absmax_y": self.abs_y}


class PeakAbs:
    """Running peak of |value| of one column."""

    def __init__(self):
        self.peak = None

    def add(self, v):
        self.peak = abs(v) if self.peak is None else max(self.peak, abs(v))

    def as_dict(self, prefix):
        return {f"{prefix}_absmax": self.peak}


def summarise_file(path, columns, split_row):
    """Read a recorder file once. Rows before `split_row` belong to the MS
    phase, the others to the AS phase. Returns (ms_tracker, as_tracker)."""
    make = PeakXY if len(columns) == 2 else PeakAbs
    phases = (make(), make())
    with open(path, errors="ignore") as f:
        for row, line in enumerate(f):
            values = line.split()
            try:
                picked = [float(values[c]) for c in columns]
            except (IndexError, ValueError):
                continue                      # incomplete or non-numeric line
            phases[0 if row < split_row else 1].add(*picked)
    return phases


def collect_results(folder, split_row):
    """Summarise all recorder files in `folder` that match RECORDERS."""
    row_ms, row_as = {}, {}
    for path in sorted(folder.glob("*.out")):
        for label, spec in RECORDERS.items():
            if not re.search(spec["pattern"], path.name, re.IGNORECASE):
                continue
            tag = re.findall(r"\d+", path.stem)
            prefix = f"{label}_{tag[-1]}" if tag else label
            tracker_ms, tracker_as = summarise_file(path, spec["columns"], split_row)
            row_ms.update(tracker_ms.as_dict(prefix))
            row_as.update(tracker_as.as_dict(prefix))
    return row_ms, row_as


# ------------------------------------------------------------------ worker
def pair_name(main_id, after_id):
    return f"main_{main_id:04d}_after_{after_id:04d}"


def worker(main_id, after_id, output_dir):
    """Run and post-process one MS-AS pair (executed in a separate process)."""
    name = pair_name(main_id, after_id)
    folder = output_dir / "runs" / name
    folder.mkdir(parents=True, exist_ok=True)

    gap_samples = int(round(GAP_TIME / DT))
    acc_ew, acc_ns, n_main = write_sequence(main_id, after_id, folder, gap_samples)

    # Run inside the pair folder, so that the recorders write there.
    t0 = time.time()
    cwd = os.getcwd()
    os.chdir(folder)
    try:
        status = run_analysis(str(MODEL_FILE), str(acc_ew), str(acc_ns), dt=DT, g=ACC_FACTOR)
    finally:
        os.chdir(cwd)

    # Recorder row 0 is the gravity step; the gap (free vibration) is kept
    # with the MS phase, so that the AS phase starts with the AS record.
    split_row = 1 + n_main + gap_samples
    row_ms, row_as = collect_results(folder, split_row)

    ids = {"main_id": main_id, "after_id": after_id}
    partials = output_dir / "partials"
    for phase, row in (("main", row_ms), ("after", row_as)):
        (partials / phase).mkdir(parents=True, exist_ok=True)
        pd.DataFrame([{**ids, **row}]).to_csv(partials / phase / f"{name}.csv", index=False)

    # Status record last: its presence means "this pair is finished".
    status.update(ids, ms_end_time=(n_main + gap_samples) * DT, runtime_s=round(time.time() - t0, 1))
    (partials / "status").mkdir(parents=True, exist_ok=True)
    (partials / "status" / f"{name}.json").write_text(json.dumps(status))

    if not KEEP_RAW_OUTPUT:
        shutil.rmtree(folder, ignore_errors=True)
    return status["status"]


# ------------------------------------------------------------------- tasks
def finished_pairs(output_dir):
    """Pairs that already have a status record (used by --resume)."""
    done = set()
    for path in (output_dir / "partials" / "status").glob("main_*_after_*.json"):
        parts = path.stem.split("_")          # ['main', '0001', 'after', '0002']
        done.add((int(parts[1]), int(parts[3])))
    return done


def tasks_for_shard(ids, shard, nshards, skip=()):
    """Ordered pairs (MS, AS) with MS != AS assigned to this shard.
    The numbering of the pairs does not depend on what is already done, so a
    pair always belongs to the same shard, also when a run is resumed."""
    pairs = itertools.permutations(ids, 2)
    return [p for k, p in enumerate(pairs) if k % nshards == shard and p not in skip]


def run_pool(tasks, workers, output_dir, log_every=200):
    """Run the tasks with `workers` processes, keeping at most 2 x workers
    tasks queued, so that memory does not grow with the size of the shard."""
    queue = iter(tasks)
    running = {}
    counts = {"completed": 0, "not_converged": 0, "gravity_failed": 0, "error": 0}
    t0 = time.time()

    with ProcessPoolExecutor(max_workers=workers) as pool:
        def submit_next():
            pair = next(queue, None)
            if pair is not None:
                running[pool.submit(worker, *pair, output_dir)] = pair

        for _ in range(2 * workers):
            submit_next()

        while running:
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                main_id, after_id = running.pop(future)
                try:
                    counts[future.result()] += 1
                except Exception:
                    # A Python error (not a convergence problem): no status record
                    # is written, so the pair is run again by the next --resume.
                    counts["error"] += 1
                    print(f"[ERROR] {pair_name(main_id, after_id)}\n{traceback.format_exc()}",
                          file=sys.stderr, flush=True)
                submit_next()

                n_done = sum(counts.values())
                if n_done % log_every == 0:
                    rate = n_done / max((time.time() - t0) / 60, 1e-9)
                    print(f"--- {n_done} done ({rate:.1f}/min) {counts}", flush=True)

    return counts, (time.time() - t0) / 3600


# ------------------------------------------------------------------- merge
def merge(output_dir, excel=False):
    """Merge the per-pair files into results_main.csv, results_after.csv
    and results_status.csv (run once, after all shards have finished)."""
    partials = output_dir / "partials"
    for phase in ("main", "after"):
        files = sorted((partials / phase).glob("*.csv"))
        if not files:
            raise RuntimeError(f"No partial results in {partials / phase}")
        df = pd.concat((pd.read_csv(f) for f in files), ignore_index=True)
        df.to_csv(output_dir / f"results_{phase}.csv", index=False)
        if excel:  # optional, slow for very large tables (Excel limit: 1,048,576 rows)
            df.to_excel(output_dir / f"results_{phase}.xlsx", index=False)
        print(f"results_{phase}.csv: {len(df)} rows")

    status = pd.DataFrame([json.loads(f.read_text()) for f in sorted((partials / "status").glob("*.json"))])
    status.to_csv(output_dir / "results_status.csv", index=False)
    print("Status of the analyses:\n" + status["status"].value_counts().to_string())

    # Pairs planned but without a status record (e.g. Python errors, shards
    # killed before the end): re-run them with --resume.
    n = len(list_records())
    missing = n * (n - 1) - len(status)
    print(f"Pairs without a status record: {missing}" + ("  -> re-run with --resume" if missing else ""))


# -------------------------------------------------------------------- main
def parse_args():
    p = argparse.ArgumentParser(description="Run one shard of an OpenSeesPy MS-AS campaign.")
    p.add_argument("--workers", type=int,
                   default=int(os.environ.get("SLURM_CPUS_PER_TASK", os.cpu_count() or 2)),
                   help="parallel analyses (default: allocated cores)")
    p.add_argument("--shard", type=int, default=0, help="index of this shard (0 ... nshards-1)")
    p.add_argument("--nshards", type=int, default=1, help="total number of shards")
    p.add_argument("--resume", action="store_true", help="skip pairs that already have a status record")
    p.add_argument("--merge-only", action="store_true", help="do not run analyses, only merge the results")
    p.add_argument("--skip-merge", action="store_true", help="do not merge at the end (used by the shards)")
    p.add_argument("--excel", action="store_true", help="also write .xlsx files when merging")
    return p.parse_args()


def main():
    args = parse_args()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if not args.merge_only:
        ids = list_records()
        skip = finished_pairs(OUTPUT_DIR) if args.resume else set()
        tasks = tasks_for_shard(ids, args.shard, args.nshards, skip)
        print(f"{len(ids)} records | shard {args.shard + 1}/{args.nshards} | "
              f"{len(tasks)} pairs to run | {args.workers} workers", flush=True)

        counts, hours = run_pool(tasks, args.workers, OUTPUT_DIR)
        print(f"[TIMING] shard={args.shard} workers={args.workers} hours={hours:.3f} {counts}", flush=True)

    if not args.skip_merge:
        merge(OUTPUT_DIR, excel=args.excel)


if __name__ == "__main__":
    main()
