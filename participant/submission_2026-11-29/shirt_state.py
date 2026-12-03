"""shirt_state.py"""

import numpy as np
from body_model import arm_xy, arms_of, ridge
from geom import HEAD, HEAD_F, HEAD_OPTICAL_IN_BASE, SIZE, pose_matrix, se2_apply
from perception import is_cloth

NONE, BLOCKED, THROUGH, BARE, FRONT, CLOTH = range(6)
LABELS = ("none", "blocked", "through", "bare", "front", "cloth")
SURFACE_TOL = 0.05
STATIONS = np.arange(0.02, 0.6, 0.06)
BESIDE_OUT, BESIDE_DOWN = (0.03, 0.04)


def probes(anatomy):
    arms = arms_of(anatomy)
    pts, groups = ([], [])

    def add(name, p):
        p = np.atleast_2d(p)
        pts.append(p)
        groups.extend([name] * len(p))

    for side, label in ((1, "+x"), (-1, "-x")):
        a = arms[side]
        s = STATIONS[STATIONS < a["length"]]
        z = ridge(a, s)
        add("top_" + label, np.c_[arm_xy(a, s), z])
        w = (a["half_width"] if np.isfinite(a["half_width"]) else 0.035) + BESIDE_OUT
        for lat in (w, -w):
            add("beside_" + label, np.c_[arm_xy(a, s, lat), z - BESIDE_DOWN])
    plus, minus = (arms[1], arms[-1])
    for s in STATIONS[1:-2]:
        p, m = (arm_xy(plus, s), arm_xy(minus, s))
        z = float(min(ridge(plus, s), ridge(minus, s))) - 0.02
        for f in (0.3, 0.5, 0.7):
            add("bridge", np.r_[p + f * (m - p), z])
    shoulder_z = float(max(ridge(plus, plus["length"]), ridge(minus, minus["length"])))
    for x in (0.12, 0.16, -0.12, -0.16):
        add("shoulders", [x, anatomy["shoulder_y"] - 0.04, shoulder_z + 0.02])
    chest_y = anatomy["shoulder_y"] - 0.12
    for x in (-0.08, 0.0, 0.08):
        for dz in (0.05, 0.15):
            add("chest", [x, chest_y, shoulder_z - dz])
    neck_z = 0.5 * (shoulder_z + anatomy["head_top"]) - 0.04
    for ang in np.linspace(0, 2 * np.pi, 8, endpoint=False):
        add("neck", [0.07 * np.cos(ang), anatomy["head_back"] - 0.09 + 0.07 * np.sin(ang), neck_z])
    head_y = anatomy["head_back"] - 0.09
    add(
        "head",
        [
            [0.0, head_y, anatomy["head_top"] - 0.01],
            [0.04, head_y, anatomy["head_top"] - 0.03],
            [-0.04, head_y, anatomy["head_top"] - 0.03],
            [0.0, head_y - 0.08, anatomy["head_top"] - 0.1],
        ],
    )
    return (np.vstack(pts), np.array(groups))


def label(obs, H, points_h):
    world = np.c_[se2_apply(H, points_h[:, :2]), points_h[:, 2], np.ones(len(points_h))]
    best = np.full(len(points_h), NONE)
    for robot, cam in enumerate(HEAD):
        T = np.linalg.inv(pose_matrix(np.asarray(obs["base_pose_world"], float)[robot]) @ HEAD_OPTICAL_IN_BASE)
        p = world @ T.T
        z = p[:, 2]
        u = np.floor(HEAD_F * p[:, 0] / np.maximum(z, 1e-06) + SIZE / 2).astype(int)
        v = np.floor(HEAD_F * p[:, 1] / np.maximum(z, 1e-06) + SIZE / 2).astype(int)
        inside = (z > 0.05) & (u >= 0) & (u < SIZE) & (v >= 0) & (v < SIZE)
        lab = np.full(len(points_h), NONE)
        if inside.any():
            ui, vi, zi = (u[inside], v[inside], z[inside])
            depth = np.asarray(obs["depth"][cam])[vi, ui, 0]
            valid = np.asarray(obs["depth_valid"][cam])[vi, ui, 0] & (depth > 0)
            cloth = is_cloth(np.asarray(obs["rgb"][cam])[vi, ui])
            on, near, far = (np.abs(depth - zi) < SURFACE_TOL, depth <= zi - SURFACE_TOL, depth >= zi + SURFACE_TOL)
            got = np.full(len(ui), BLOCKED)
            got[valid & on & cloth] = CLOTH
            got[valid & on & ~cloth] = BARE
            got[valid & near & cloth] = FRONT
            got[valid & far] = THROUGH
            lab[inside] = got
        best = np.maximum(best, lab)
    return best


def summarize(labels, groups):
    out = {}
    for g in dict.fromkeys(groups):
        lab = labels[groups == g]
        seen = lab[lab >= THROUGH]
        out[g] = {LABELS[k]: float(np.mean(seen == k)) if len(seen) else np.nan for k in (THROUGH, BARE, FRONT, CLOTH)}
        out[g]["seen"] = float(len(seen)) / max(len(lab), 1)
    return out
