"""dress_state.py"""

import numpy as np
from body_model import arm_xy, arms_of, ridge
from geom import HEAD, HEAD_F, HEAD_OPTICAL_IN_BASE, SIZE, pose_matrix, se2_apply
from perception import is_cloth

NONE, BLOCKED, ABOVE, BARE, COVERED = range(5)
LABELS = ("none", "blocked", "above", "bare", "covered")
SURFACE_TOL = 0.05
STEP = 0.02
AHEAD = 0.06
SPREAD = (-0.025, 0.0, 0.025)


def arm_axis(anatomy, H, side):
    arm = arms_of(anatomy)[side]
    s = np.arange(-AHEAD, arm["length"] + 1e-06, STEP)
    xy = arm_xy(arm, s[:, None], np.asarray(SPREAD)[None, :])
    z = np.broadcast_to(ridge(arm, s)[:, None], xy.shape[:2])
    world = se2_apply(H, xy.reshape(-1, 2)).reshape(xy.shape)
    return (np.concatenate([world, z[..., None]], -1), s)


def _observe(obs, cam, robot, pts):
    T = np.linalg.inv(pose_matrix(obs["base_pose_world"][robot]) @ HEAD_OPTICAL_IN_BASE)
    p = np.c_[pts, np.ones(len(pts))] @ T.T
    z = p[:, 2]
    u = np.floor(HEAD_F * p[:, 0] / np.maximum(z, 1e-06) + SIZE / 2).astype(int)
    v = np.floor(HEAD_F * p[:, 1] / np.maximum(z, 1e-06) + SIZE / 2).astype(int)
    inside = (z > 0.05) & (u >= 0) & (u < SIZE) & (v >= 0) & (v < SIZE)
    out = np.full(len(pts), NONE)
    if not inside.any():
        return out
    ui, vi = (u[inside], v[inside])
    depth = np.asarray(obs["depth"][cam])[vi, ui, 0]
    valid = np.asarray(obs["depth_valid"][cam])[vi, ui, 0] & (depth > 0)
    cloth = is_cloth(np.asarray(obs["rgb"][cam])[vi, ui])
    label = np.full(len(ui), NONE)
    on = valid & (np.abs(depth - z[inside]) < SURFACE_TOL)
    near = valid & (depth <= z[inside] - SURFACE_TOL)
    label[on & cloth] = COVERED
    label[on & ~cloth] = BARE
    label[near & cloth] = ABOVE
    label[near & ~cloth] = BLOCKED
    out[inside] = label
    return out


def arm_coverage(obs, anatomy, H):
    if "rgb" not in obs or "depth" not in obs:
        return None
    rank = np.array([0, 1, 2, 3, 3])
    result = {}
    for side in (1, -1):
        pts, s = arm_axis(anatomy, H, side)
        flat = pts.reshape(-1, 3)
        per_cam = np.stack([_observe(obs, cam, robot, flat) for robot, cam in enumerate(HEAD)])
        best = np.take_along_axis(per_cam, np.argmax(rank[per_cam], 0)[None], 0)[0]
        best = best.reshape(len(s), len(SPREAD))
        label = np.empty(len(s), int)
        for i, row in enumerate(best):
            counts = np.bincount(row, minlength=5)
            label[i] = max(range(5), key=lambda k: (counts[k], rank[k]))
        result[side] = (s, label)
    return result


def summarize(s, label, hand=0.08):

    def part(mask):
        seen = mask & ((label == COVERED) | (label == BARE))
        n = int(seen.sum())
        return dict(seen=n, covered=float((label[seen] == COVERED).mean()) if n else None)

    return dict(
        ahead=part(s < 0), hand=part((s >= 0) & (s < hand)), arm=part(s >= hand), above=int((label == ABOVE).sum())
    )


HAND_LEN = 0.08
OUT_SPAN = 0.12
SHOULDER_FROM = 0.3
OUT_HOLD = 3
DEEP = 0.25
OVER_FRONT = 0.1
MAX_GAP = 0.04


def evidence_run(s, label, evidence, stop):
    end = None
    for si, li in zip(s, label):
        if li in stop:
            break
        if li in evidence:
            end = si
        elif si - (end if end is not None else s[0]) > MAX_GAP + 1e-09:
            break
    return 0.0 if end is None else float(end)


def arm_metrics(s, label):

    def frac(mask):
        seen = mask & ((label == COVERED) | (label == BARE))
        return float((label[seen] == COVERED).mean()) if seen.sum() >= 2 else None

    hand = frac((s >= 0) & (s < HAND_LEN))
    on = s >= 0
    ss, ll = (s[on], label[on])
    front = bare = 0.0
    if hand is not None and hand >= 0.5:
        front = evidence_run(ss, ll, (COVERED, ABOVE), (BARE,))
    elif hand is not None:
        bare = evidence_run(ss, ll, (BARE,), (COVERED, ABOVE))
    seen = float(np.isin(ll, (COVERED, BARE, ABOVE)).mean()) if len(ll) else 0.0
    return dict(hand=hand, front=front, bare=bare, shoulder=frac(s >= SHOULDER_FROM), seen=seen)


class ArmMonitor:

    def __init__(self):
        self.over = {1: False, -1: False}
        self.out = {1: False, -1: False}
        self.run = {1: 0, -1: 0}
        self.run_over = {1: 0, -1: 0}
        self.deep = {1: 0.0, -1: 0.0}
        self.last = {}
        self.hand_seen = {1: None, -1: None}

    def update(self, coverage, allow_out=True):
        seen = self.__dict__.setdefault("hand_seen", {1: None, -1: None})
        for side, (s, label) in coverage.items():
            m = arm_metrics(s, label)
            self.last[side] = m
            if m["hand"] is not None:
                seen[side] = m["hand"]
            covered = m["hand"] is not None and m["hand"] >= 0.6 and (m["front"] >= OVER_FRONT)
            self.run_over[side] = self.run_over[side] + 1 if covered else 0
            if self.run_over[side] >= OUT_HOLD:
                self.over[side] = True
                self.deep[side] = max(self.deep[side], m["front"])
            hit = (
                allow_out
                and self.deep[side] >= DEEP
                and (m["bare"] > OUT_SPAN)
                and (m["shoulder"] is not None)
                and (m["shoulder"] >= 0.5)
            )
            if m["hand"] is not None:
                self.run[side] = self.run[side] + 1 if hit else 0
            if self.run[side] >= OUT_HOLD:
                self.out[side] = True
        return self

    def inside(self, side):
        hand = self.__dict__.get("hand_seen", {}).get(side)
        if hand is None:
            hand = (self.last.get(side) or {}).get("hand")
        shoulder = (self.last.get(side) or {}).get("shoulder")
        on_arm = hand is not None and hand >= 0.5 or (shoulder is not None and shoulder >= 0.5)
        return bool(self.out[side] or (self.over[side] and on_arm))

    def text(self):
        parts = []
        for side in (1, -1):
            m = self.last.get(side)
            if m is None:
                continue
            f = lambda v: "-" if v is None else f"{v:.2f}"
            parts.append(
                f"{('+x' if side > 0 else '-x')}: hand {f(m['hand'])} front {m['front']:.2f} bare {m['bare']:.2f} shoulder {f(m['shoulder'])} over {int(self.over[side])} deep {self.deep[side]:.2f} out {int(self.out[side])}"
            )
        return " | ".join(parts)
