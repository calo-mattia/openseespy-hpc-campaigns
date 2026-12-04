"""
Generic OpenSeesPy nonlinear time-history analysis (NLTHA) routine.

run_analysis() runs one complete analysis on a user-supplied model:
  1. builds the model by running the user's model script;
  2. applies the gravity (static) loads defined in that script;
  3. runs the transient analysis under a bidirectional acceleration record,
     trying a short list of fallback algorithms when a step does not converge.

It returns a small status dictionary, so that the caller can tell apart a
completed analysis from one that stopped because the solver could not
converge. A non-converged analysis is NOT an error of the workflow: in
seismic studies it often means that the structure is close to collapse, and
the decision on how to treat it belongs to the post-processing.

Contract for the model script (model_path)
------------------------------------------
- It is a plain Python file that builds the full model when run: it must do
  its own `from openseespy.opensees import *`, then define nodes, elements,
  materials, masses, damping, gravity loads and recorders. The model is
  assumed to be 3D (ndm = 3), with the two horizontal directions along the
  global X (dof 1) and Y (dof 2) axes.
- Gravity loads go in a load pattern of its own (e.g. timeSeries 'Linear'
  + pattern 'Plain'); they are applied here in a single load step.
- Recorders must write to paths RELATIVE to the current working directory:
  the caller moves into a dedicated folder before calling run_analysis().
- Tags 100, 101 (timeSeries) and 200, 201 (patterns) are used here for the
  ground motion and must not be used by the model.
"""

import os
import runpy

from openseespy.opensees import (wipe, wipeAnalysis, constraints, numberer, system,
                                 test, algorithm, integrator, analysis, analyze,
                                 timeSeries, pattern, loadConst, getTime)

# Fallback strategies tried, in this order, when a step does not converge.
# Each entry: (convergence test arguments, algorithm arguments).
STATIC_STRATEGIES = [
    (('NormDispIncr', 1.0e-12, 100), ('Newton',)),
    (('NormDispIncr', 1.0e-9, 1000), ('Newton', '-initial')),
    (('NormDispIncr', 1.0e-9, 1000), ('NewtonLineSearch', 0.8)),
]
DYNAMIC_STRATEGIES = [
    (('EnergyIncr', 1.0e-8, 200), ('Newton',)),
    (('EnergyIncr', 1.0e-4, 2000), ('Newton', '-initial')),
    (('EnergyIncr', 1.0e-4, 2000), ('NewtonLineSearch', 0.8)),
]


def _step(strategies, *analyze_args):
    """Try one analysis step with each strategy in turn.
    Returns True as soon as one of them converges, False if all fail.
    The first (default) strategy is restored before returning."""
    converged = False
    for test_args, algo_args in strategies:
        test(*test_args)
        algorithm(*algo_args)
        if analyze(1, *analyze_args) == 0:
            converged = True
            break
    default_test, default_algo = strategies[0]
    test(*default_test)
    algorithm(*default_algo)
    return converged


def _count_samples(path):
    """Number of non-empty lines (samples) in a single-column record file."""
    with open(path) as f:
        return sum(1 for line in f if line.strip())


def run_analysis(model_path, acc_ew, acc_ns, dt=0.005, g=1.0):
    """
    Run gravity + transient analysis of the model in `model_path` under the
    records `acc_ew` (applied along X) and `acc_ns` (applied along Y).

    Parameters
    ----------
    model_path : str   Python script that builds the model (see module docstring).
    acc_ew, acc_ns : str   Single-column acceleration files, constant step `dt`.
    dt : float   Time step of the records [s].
    g : float    Factor applied to the records: 1.0 if they are already in model
                 units, 9.81 if they are in g and the model uses m and s.

    Returns
    -------
    dict with keys:
        status        'completed', 'not_converged' or 'gravity_failed'
        time_reached  time at which the analysis stopped [s]
        duration      total duration of the record [s]
    """
    for path in (model_path, acc_ew, acc_ns):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)

    duration = _count_samples(acc_ew) * dt

    # ---------------------------------------------------------- 1. model
    wipe()
    runpy.run_path(model_path)          # the script builds the model in the OpenSees domain

    # ---------------------------------------------------------- 2. gravity
    constraints('Transformation')
    numberer('RCM')
    system('SparseGeneral')
    integrator('LoadControl', 1.0)
    test(*STATIC_STRATEGIES[0][0])
    algorithm(*STATIC_STRATEGIES[0][1])
    analysis('Static')
    if not _step(STATIC_STRATEGIES):
        wipe()
        return {"status": "gravity_failed", "time_reached": 0.0, "duration": duration}
    # Freeze the gravity loads at their full value and restart the clock at 0,
    # so that they do not keep growing during the transient analysis.
    loadConst('-time', 0.0)
    wipeAnalysis()

    # ---------------------------------------------------------- 3. ground motion
    timeSeries('Path', 100, '-dt', dt, '-filePath', os.path.abspath(acc_ew), '-factor', g)
    timeSeries('Path', 101, '-dt', dt, '-filePath', os.path.abspath(acc_ns), '-factor', g)
    pattern('UniformExcitation', 200, 1, '-accel', 100)
    pattern('UniformExcitation', 201, 2, '-accel', 101)

    constraints('Transformation')
    numberer('RCM')
    system('SparseGeneral')
    integrator('Newmark', 0.5, 0.25)
    test(*DYNAMIC_STRATEGIES[0][0])
    algorithm(*DYNAMIC_STRATEGIES[0][1])
    analysis('Transient')

    # One step at a time, so that a non-converged step stops the analysis
    # at a known time instead of silently skipping part of the record.
    n_steps = int(round(duration / dt))
    status = "completed"
    for _ in range(n_steps):
        if not _step(DYNAMIC_STRATEGIES, dt):
            status = "not_converged"
            break

    time_reached = round(getTime(), 4)
    wipe()                               # also closes the recorder files
    return {"status": status, "time_reached": time_reached, "duration": duration}
