"""Keyframes from our friction-0.35 teleoperation demonstration (public observations only)."""

import numpy as np

DEMO2_HEM = ((0.27, 0.44, 0.95), (0.12, 0.55, 1.16))
DEMO2_BASE = ((-0.62, 0.4), (-0.5, -0.25), (0.13, -0.76), (0.15, -0.8))
DEMO2_YAW = np.radians(108.0)
DEMO2_WRIST = (-0.28, -0.1, -1.13)
DEMO2_COLLAR_DOWN = (
    (-0.03, 0.36, 1.01),
    (0.0, 0.17, 1.08),
    (-0.04, 0.39, 0.96),
    (-0.01, 0.15, 1.0),
    (-0.01, 0.42, 0.93),
    (0.0, 0.3, 0.81),
)
DEMO5_COLLAR = (
    ((0.0, 0.3, 0.94), -1.0),
    ((-0.01, 0.36, 0.936), 1.0),
    ((-0.02, 0.39, 1.125), 1.0),
    ((-0.02, 0.37, 0.97), 1.0),
    ((-0.01, 0.33, 0.82), -1.0),
    ((0.0, 0.27, 0.8), -1.0),
)
DEMO2_HEM_DOWN = (0.18, 0.61, 0.81)
DEMO_HEM_SLACK = 0.09
DEMO_PUSH_ABOVE = 0.03
DEMO2_HANDS_Y = -0.083
DEMO2_PUSH_END_Y = 0.28
DEMO_PUSH_END = DEMO2_PUSH_END_Y - DEMO2_HANDS_Y
DEMO3_STROKE = ((-0.138, 0.242), (-0.045, 0.38))
