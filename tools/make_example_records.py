"""
Create a few SYNTHETIC ground motions to test the workflow on a laptop,
before moving to the cluster. They are random signals with an envelope,
not real earthquakes: replace them with your own records.

Writes ground_motions/acc_<id>_EW.txt and acc_<id>_NS.txt (in m/s^2),
one value per line, time step DT as in run_campaign.py.
"""
import math
import random
from pathlib import Path

DT = 0.005        # [s] must match run_campaign.DT
DURATION = 15.0   # [s]
N_RECORDS = 4

out = Path(__file__).resolve().parent.parent / "ground_motions"
out.mkdir(exist_ok=True)
random.seed(1)

n = int(DURATION / DT)
for rid in range(1, N_RECORDS + 1):
    pga = 1.0 + 1.5 * rid                       # [m/s^2], increasing with the id
    for comp in ("EW", "NS"):
        f = random.uniform(1.0, 3.0)            # dominant frequency [Hz]
        values = []
        for i in range(n):
            t = i * DT
            envelope = min(t / 2.0, 1.0) * math.exp(-max(t - 6.0, 0.0) / 3.0)
            values.append(pga * envelope * math.sin(2 * math.pi * f * t + random.uniform(-0.3, 0.3)))
        (out / f"acc_{rid}_{comp}.txt").write_text("\n".join(f"{v:.6f}" for v in values) + "\n")
print(f"{N_RECORDS} synthetic records written to {out}")
