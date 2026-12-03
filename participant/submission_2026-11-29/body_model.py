"""body_model.py"""

import numpy as np

RIDGE_SLICE = 0.05
RIDGE_MIN_POINTS = 5


def fit_arm(points, torso_xy):
    xy = points[:, :2]
    mean = xy.mean(0)
    direction = np.linalg.svd(xy - mean, full_matrices=False)[2][0]
    if (torso_xy - mean) @ direction < 0:
        direction = -direction
    normal = np.array([-direction[1], direction[0]])
    s, lat = ((xy - mean) @ direction, (xy - mean) @ normal)
    front = s < np.percentile(s, 3) + 0.03
    hand_s = float(s[front].min())
    hand_xy = mean + hand_s * direction + float(np.median(lat[front])) * normal
    out = normal if (hand_xy - torso_xy) @ normal > 0 else -normal
    s = s - hand_s
    ridge_s, ridge_z = ([], [])
    for lo in np.arange(0.0, s.max() + RIDGE_SLICE, RIDGE_SLICE):
        z = points[(s >= lo) & (s < lo + RIDGE_SLICE), 2]
        if len(z) >= RIDGE_MIN_POINTS:
            ridge_s.append(lo + RIDGE_SLICE / 2)
            ridge_z.append(z.max())
    across = (xy - hand_xy) @ out
    return dict(
        hand=np.r_[hand_xy, points[front, 2].max()],
        dir=direction,
        out=out,
        length=float(s.max()),
        ridge_s=np.array(ridge_s),
        ridge_z=np.array(ridge_z),
        half_width=float(np.percentile(np.abs(across - np.median(across)), 95)),
    )


def axis_aligned_arm(anatomy, side):
    hand = np.asarray(anatomy["hands"][0 if side > 0 else 1], float)
    return dict(
        hand=hand,
        dir=np.array([0.0, 1.0]),
        out=np.array([float(side), 0.0]),
        length=float(anatomy["shoulder_y"] - hand[1]),
        ridge_s=np.asarray(anatomy["arm_y"]) - hand[1],
        ridge_z=np.asarray(anatomy["arm_z"]),
        half_width=np.nan,
    )


def arms_of(anatomy):
    return anatomy.get("arms") or {side: axis_aligned_arm(anatomy, side) for side in (1, -1)}


def arm_xy(arm, s, lateral=0.0):
    s, lateral = (np.asarray(s, float), np.asarray(lateral, float))
    return arm["hand"][:2] + s[..., None] * arm["dir"] + lateral[..., None] * arm["out"]


def ridge(arm, s):
    return np.interp(s, arm["ridge_s"], arm["ridge_z"], left=arm["hand"][2], right=arm["ridge_z"][-1])
