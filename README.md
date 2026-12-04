# OpenSeesPy campaigns on HPC with SLURM job arrays

A small, readable workflow to run **hundreds of thousands of independent OpenSeesPy
analyses** on a cluster, without MPI and without changing your model.

The reference case is a campaign of **mainshock–aftershock (MS–AS) sequences**: every
ordered pair of records from a pool of ground motions is one nonlinear time-history
analysis, and peak responses are stored separately for the two phases. The same
structure works for any large batch of independent analyses.

How it works, in short:

- **SLURM job array** – the list of analyses is split into *shards*; each array element
  runs one shard on one node.
- **One analysis per core** – inside a shard, a pool of Python processes runs one
  OpenSeesPy analysis per allocated core; numerical libraries are limited to one thread
  each, so the cores are not oversubscribed.
- **Small output** – each analysis runs in its own folder on node-local scratch; the raw
  recorder files are reduced to a few peak values and deleted.
- **Status records** – each finished analysis leaves a small record: *completed*,
  *not converged* (with the time reached) or *gravity failed*. A run that stops for any
  reason can be resubmitted and continues from where it stopped.
- **Merge at the end** – partial files are merged once, after all shards have finished.

This repository contains the workflow only. The example model and ground motions are
placeholders to test it: replace them with your own.

## Files

```
run_campaign.py          driver: builds the sequences, runs the pool, writes results, merges
structural_analysis.py   one analysis: model, gravity, ground motion, convergence fallbacks
run_campaign.sbatch      SLURM job array (one shard per array element)
merge.sbatch             final merge, after all shards
model/structural_model.py        EXAMPLE model (RC cantilever pier) - replace with yours
tools/make_example_records.py    creates synthetic test records in ground_motions/
```

## 1. Try it on your computer (5 minutes)

```bash
pip install openseespy pandas
python tools/make_example_records.py      # 4 synthetic records -> 12 MS-AS pairs
python run_campaign.py --workers 4        # runs all pairs and merges the results
```

Results are written to `OUTPUT/`:

| file | content |
|---|---|
| `results_main.csv` | peak responses in the MS phase, one row per pair |
| `results_after.csv` | peak responses in the AS phase, one row per pair |
| `results_status.csv` | status, time reached and runtime of each analysis |

## 2. Use your own model and records

1. **Model** – put your OpenSeesPy script in `model/structural_model.py`. It must build the
   whole model when run (nodes, elements, masses, damping, gravity loads, recorders),
   with recorders writing to *relative* paths. Gravity loads go in their own load pattern.
   The full contract is at the top of `structural_analysis.py`.
2. **Records** – put them in `ground_motions/` as `acc_<id>_EW.txt` and `acc_<id>_NS.txt`
   (one value per line, same time step for all). EW is applied along X, NS along Y.
3. **Settings** – at the top of `run_campaign.py`: time step `DT`, gap between MS and AS
   `GAP_TIME`, scale factor `ACC_FACTOR`, and `RECORDERS`, which says which recorder files
   to read and which columns to keep.

Run a few pairs locally before going to the cluster.

## 3. Run on the cluster

```bash
# edit partition, account, cores, array size and conda environment in both .sbatch files
sbatch run_campaign.sbatch                              # prints the job id
sbatch --dependency=afterok:<job_id> merge.sbatch       # merges when all shards are done
```

Useful situations:

- **A shard hit the time limit or a node failed** – resubmit only that shard. Keep the
  *total* number of shards, otherwise the analyses are split differently:
  `NSHARDS=12 sbatch --array=3,7 run_campaign.sbatch`
  Finished pairs are skipped automatically (`--resume`).
- **Some pairs ended with a Python error** – they have no status record; the merge prints
  how many are missing. Resubmit the array: only those pairs are run.
- **Jobs stay pending for a long time** – use smaller array elements (e.g. 32 cores):
  they start sooner and fit under per-account CPU limits.
- **Excel output** – `python run_campaign.py --merge-only --excel` (slow for large tables).

## 4. Non-converged analyses

An analysis that stops because the solver cannot converge is **not** re-run: in seismic
studies this often means the structure is near collapse. It is stored with status
`not_converged` and the time reached, compared with the end of the MS phase
(`ms_end_time`). How to treat it (collapse, exclusion, ...) is a decision for your
post-processing; the peak values up to the interruption are in the result files.

## Requirements

Python 3.9+, `openseespy`, `pandas` (and `openpyxl` only for `--excel`); a SLURM cluster
for large campaigns (the driver itself also runs on a laptop).

## Citation

If you use this workflow, please cite:

> Calò M., Monteiro R. *A scalable high-performance computing workflow for large-scale
> OpenSeesPy simulation campaigns.* [journal, year, DOI to be completed]

## License

MIT – see `LICENSE`.
