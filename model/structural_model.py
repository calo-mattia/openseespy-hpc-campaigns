"""
EXAMPLE model: a reinforced concrete cantilever pier with a lumped mass on top.
It only shows the interface expected by structural_analysis.run_analysis();
replace it with your own model. Units: kN, m, s.
"""
from openseespy.opensees import *

wipe()
model('basic', '-ndm', 3, '-ndf', 6)

H = 6.0          # pier height [m]
MASS = 300.0     # mass at the top [t] (= kN s^2/m)
P = MASS * 9.81  # gravity load at the top [kN]

# ---- nodes: 1 at the base (fixed), 2 at the top (mass)
node(1, 0.0, 0.0, 0.0)
node(2, 0.0, 0.0, H)
fix(1, 1, 1, 1, 1, 1, 1)
mass(2, MASS, MASS, 0.0, 0.0, 0.0, 0.0)

# ---- materials: confined concrete (1), cover concrete (2), steel (3)
uniaxialMaterial('Concrete01', 1, -35e3, -0.004, -28e3, -0.014)
uniaxialMaterial('Concrete01', 2, -30e3, -0.002, -6e3, -0.005)
uniaxialMaterial('Steel02', 3, 450e3, 200e6, 0.01, 20.0, 0.925, 0.15)

# ---- fibre section: 1.2 m x 1.2 m square, 20 bars of 26 mm along the perimeter
b, c = 0.6, 0.05                      # half side, cover [m]
GJ = 1.0e7                            # torsional stiffness (elastic)
section('Fiber', 1, '-GJ', GJ)
patch('rect', 1, 10, 10, -b + c, -b + c, b - c, b - c)          # core
patch('rect', 2, 10, 1, -b, -b, b, -b + c)                      # cover: bottom
patch('rect', 2, 10, 1, -b, b - c, b, b)                        #        top
patch('rect', 2, 1, 8, -b, -b + c, -b + c, b - c)               #        left
patch('rect', 2, 1, 8, b - c, -b + c, b, b - c)                 #        right
layer('straight', 3, 6, 5.3e-4, -b + c, -b + c, -b + c, b - c)  # bars: one side
layer('straight', 3, 6, 5.3e-4, b - c, -b + c, b - c, b - c)    #       opposite side
layer('straight', 3, 4, 5.3e-4, -b + c + 0.22, -b + c, b - c - 0.22, -b + c)
layer('straight', 3, 4, 5.3e-4, -b + c + 0.22, b - c, b - c - 0.22, b - c)

# ---- element: force-based beam-column with P-Delta
geomTransf('PDelta', 1, 1.0, 0.0, 0.0)
beamIntegration('Lobatto', 1, 1, 5)
element('forceBeamColumn', 1, 1, 2, 1, 1)

# ---- gravity load (applied by run_analysis in one static step)
timeSeries('Linear', 1)
pattern('Plain', 1, 1)
load(2, 0.0, 0.0, -P, 0.0, 0.0, 0.0)

# ---- 5% stiffness-proportional damping on the first mode
# (the full solver is needed because this model has only two dynamic DOFs)
w1 = eigen('-fullGenLapack', 1)[0] ** 0.5
rayleigh(0.0, 0.0, 0.0, 2 * 0.05 / w1)

# ---- recorders: RELATIVE paths, names matching RECORDERS in run_campaign.py
recorder('Node', '-file', 'top_disp_2.out', '-node', 2, '-dof', 1, 2, 'disp')
recorder('Element', '-file', 'base_force_1.out', '-ele', 1, 'localForce')
