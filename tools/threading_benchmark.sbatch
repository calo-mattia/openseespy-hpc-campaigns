#!/bin/bash
# =============================================================================
# Shows the effect of thread control on one node: the SAME set of pairs is run
#   A) with one BLAS/OpenMP thread per process (as in run_campaign.sbatch);
#   B) with each library free to use all the cores of the node
#      (P processes x P threads = oversubscription).
# Compare the "pairs/min" in the log. Edit partition, account, environment.
#     sbatch tools/threading_benchmark.sbatch
# =============================================================================
#SBATCH --job-name=thread_bench
#SBATCH --partition=<your_partition>
#SBATCH --account=<your_account>
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=32
#SBATCH --exclusive
#SBATCH --time=04:00:00
#SBATCH -o logs/%x-%j.out

set -euo pipefail
N_PAIRS=320                      # same pairs in both cases (about 10 per core)
P="$SLURM_CPUS_PER_TASK"

export QT_XCB_GL_INTEGRATION="${QT_XCB_GL_INTEGRATION:-none}"
module load miniconda3
eval "$(conda shell.bash hook)"
conda activate "your_conda_env"
cd "$SLURM_SUBMIT_DIR"

run_case () {                    # $1 = label, $2 = threads per process
  export OMP_NUM_THREADS="$2" OPENBLAS_NUM_THREADS="$2" MKL_NUM_THREADS="$2" NUMEXPR_NUM_THREADS="$2"
  export OUTPUT_DIR="${SLURM_TMPDIR:-/tmp/$USER}/bench_$1_$SLURM_JOB_ID"
  rm -rf "$OUTPUT_DIR"
  START=$(date +%s)
  python -u run_campaign.py --workers "$P" --limit "$N_PAIRS" --skip-merge > /dev/null
  SECONDS_USED=$(( $(date +%s) - START ))
  echo "$1: $N_PAIRS pairs, $P processes x $2 threads -> ${SECONDS_USED} s," \
       "$(( N_PAIRS * 60 / SECONDS_USED )) pairs/min"
  rm -rf "$OUTPUT_DIR"
}

run_case A_one_thread 1
run_case B_all_threads "$P"
