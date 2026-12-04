#!/bin/bash
# Merge the results of all shards (run once, after the job array has finished):
#     sbatch --dependency=afterok:<array_job_id> merge.sbatch
# With afterany instead of afterok it runs even if some shards failed;
# the number of missing pairs is printed at the end (re-run them with --resume).
#SBATCH --job-name=ntha_merge
#SBATCH --partition=<your_partition>
#SBATCH --account=<your_account>
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --time=04:00:00
#SBATCH -o logs/%x-%j.out

set -euo pipefail
export QT_XCB_GL_INTEGRATION="${QT_XCB_GL_INTEGRATION:-none}"
module load miniconda3
eval "$(conda shell.bash hook)"
conda activate "your_conda_env"

cd "$SLURM_SUBMIT_DIR"
python -u run_campaign.py --merge-only
