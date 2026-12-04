#!/bin/bash
# =============================================================================
# SLURM job array for an OpenSeesPy campaign (driver: run_campaign.py).
# Each array element is one shard: it runs its own share of the analyses on
# one node, one analysis per allocated core.
#
# Edit before use:  --partition, --account, --cpus-per-task, --array, CONDA_ENV
#
# Submit from the repository folder:     sbatch run_campaign.sbatch
# Re-run only some shards (e.g. after a time limit), keeping the TOTAL number
# of shards fixed, otherwise the pairs would be split differently:
#     NSHARDS=12 sbatch --array=3,7 run_campaign.sbatch
# =============================================================================
#SBATCH --job-name=ntha_campaign
#SBATCH --partition=<your_partition>
#SBATCH --account=<your_account>
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=32
#SBATCH --mem=0
#SBATCH --time=48:00:00
#SBATCH --array=0-11
#SBATCH -o logs/%x-%A_%a.out
#SBATCH -e logs/%x-%A_%a.err
#
# Tip: smaller elements (e.g. 32 cores each) start sooner on a busy cluster
# and fit under per-account CPU limits; the total throughput is the same.

set -euo pipefail

CONDA_ENV="your_conda_env"
NSHARDS="${NSHARDS:-$SLURM_ARRAY_TASK_COUNT}"   # total number of shards (see above)
SHARD="$SLURM_ARRAY_TASK_ID"

PROJECT="$SLURM_SUBMIT_DIR"                       # repository folder on shared storage
mkdir -p "$PROJECT/logs" "$PROJECT/OUTPUT/partials"
echo "[$(date)] job $SLURM_JOB_ID, shard $SHARD of $NSHARDS, node ${SLURMD_NODENAME:-$(hostname)}"

# ---- environment (some conda hooks fail under `set -u` without this)
export QT_XCB_GL_INTEGRATION="${QT_XCB_GL_INTEGRATION:-none}"
module load miniconda3                            # adjust to your cluster
eval "$(conda shell.bash hook)"
conda activate "$CONDA_ENV"

# ---- one thread per process: parallelism comes from the process pool
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1

# ---- node-local scratch: analyses write here, not on the shared filesystem
SCRATCH_BASE="${SLURM_TMPDIR:-${TMPDIR:-/tmp/$USER}}"
WORK="$SCRATCH_BASE/ntha_${SLURM_JOB_ID}_${SHARD}"
mkdir -p "$WORK"
cp -r "$PROJECT"/*.py "$PROJECT/model" "$PROJECT/ground_motions" "$WORK/"

# Bring back the status records of finished pairs, so that --resume knows
# what is already done (without this, a resubmitted shard starts from zero).
mkdir -p "$WORK/OUTPUT/partials"
cp -r "$PROJECT/OUTPUT/partials/status" "$WORK/OUTPUT/partials/" 2>/dev/null || true
export OUTPUT_DIR="$WORK/OUTPUT"

# ---- copy results back to shared storage (never makes the job fail)
sync_back () {
  rsync -a "$WORK/OUTPUT/partials/" "$PROJECT/OUTPUT/partials/" 2>/dev/null || true
}
trap 'echo "[$(date)] job stopped: saving results"; sync_back' TERM INT

# ---- run the shard in the background and save results every 5 minutes
cd "$WORK"
srun --cpu-bind=cores -c "$SLURM_CPUS_PER_TASK" \
  python -u run_campaign.py --workers "$SLURM_CPUS_PER_TASK" \
    --shard "$SHARD" --nshards "$NSHARDS" --resume --skip-merge &
PID=$!

while kill -0 "$PID" 2>/dev/null; do
  sleep 300
  sync_back
done

RC=0
wait "$PID" || RC=$?                              # keep going to the final copy even if it failed
sync_back
rm -rf "$WORK"
echo "[$(date)] shard $SHARD finished (exit code $RC)"
exit "$RC"
