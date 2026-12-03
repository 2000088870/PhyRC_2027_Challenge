"""Helpers: tracking errors, speed limits, carrot profiles, tilt, standing poses."""

import numpy as np
from dressing import STAND_ARM, TIP_FORWARD, TIP_RIGHT
from geom import RATES, wrap
from perception import is_cloth, scene_points
from params import CARROT_TOL, _ROBOT


def cloth_points_head(obs, robot=None):
    pts, rgb = scene_points(obs)
    return pts[is_cloth(rgb)]


def tracking_error(state, target):
    err = target - state
    yaw = state[:, 2]
    c, s = (np.cos(yaw), np.sin(yaw))
    out = err.copy()
    out[:, 0], out[:, 1] = (c * err[:, 0] + s * err[:, 1], -s * err[:, 0] + c * err[:, 1])
    out[:, 2] = wrap(err[:, 2])
    return out


def tip_error(state, target):
    return float(np.linalg.norm(_ROBOT.fingertips(state) - _ROBOT.fingertips(target), axis=-1).max())


def tip_speed_limit(state, direction):
    s = np.asarray(state, float)
    u = np.asarray(direction, float)
    u = u / max(np.linalg.norm(u), 1e-09)
    h = 0.0001
    c, si = (np.cos(s[2]), np.sin(s[2]))
    steps = np.zeros((4, 8))
    steps[0, :2], steps[1, :2], steps[2, 3], steps[3, 4] = ((c * h, si * h), (-si * h, c * h), h, h)
    tips = _ROBOT.fingertips(np.vstack([s, s + steps])).mean(1)
    J = (tips[1:] - tips[0]).T / h
    q = np.linalg.pinv(J) @ u
    return float(1.0 / max(np.max(np.abs(q) / RATES[[0, 1, 3, 4]]), 1e-09))


def distance_to(state, target):
    return tip_error(state, target) / CARROT_TOL


def smoothstep(x):
    x = float(np.clip(x, 0.0, 1.0))
    return x * x * (3 - 2 * x)


def spin_profile(s):
    return smoothstep(s / 0.4)


def move_profile(s):
    return smoothstep((s - 0.3) / 0.7)


def spin_carrot(a, b, spin, s):
    ma, mb = (a.mean(0), b.mean(0))
    w = spin_profile(s)
    ang = spin * w
    rot = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    back = np.array([[np.cos(spin), np.sin(spin)], [-np.sin(spin), np.cos(spin)]])
    offset = ((1 - w) * (a[:, :2] - ma[:2]) + w * (b[:, :2] - mb[:2]) @ back.T) @ rot.T
    m = move_profile(s)
    mid = ma + m * (mb - ma)
    return np.c_[mid[:2] + offset, a[:, 2] + m * (b[:, 2] - a[:, 2])]


def path_carrot(path, a, b, s):
    n = len(path["mids"])
    x = s * (n - 1)
    i = min(int(x), n - 2) if n > 1 else 0
    f = x - i if n > 1 else 0.0
    j = min(i + 1, n - 1)
    mid = (1 - f) * path["mids"][i] + f * path["mids"][j]
    th = (1 - f) * path["thetas"][i] + f * path["thetas"][j]
    rot = np.array([[np.cos(th), -np.sin(th)], [np.sin(th), np.cos(th)]])
    tips = mid + path["rel"] @ rot.T
    return (np.c_[tips, a[:, 2] + s * (b[:, 2] - a[:, 2])], float(th - path["th0"]), mid + path["offsets"] @ rot.T)


def tilt_of(quat):
    x, y = (quat[:, 1], quat[:, 2])
    return np.arccos(np.clip(1 - 2 * (x * x + y * y), -1.0, 1.0))


def front_pose(tip, x_b):
    L, c = (TIP_FORWARD + STAND_ARM, TIP_RIGHT)
    R, phi = (float(np.hypot(L, c)), float(np.arctan2(c, L)))
    yaw = phi + float(np.arccos(np.clip((tip[0] - x_b) / R, -1.0, 1.0)))
    return np.array([x_b, tip[1] - (L * np.sin(yaw) - c * np.cos(yaw)), yaw])


def side_pose(tip, side):
    L, c = (TIP_FORWARD + STAND_ARM, TIP_RIGHT)
    yaw = np.pi if side > 0 else 0.0
    b = np.asarray(tip, float) - L * np.array([np.cos(yaw), np.sin(yaw)]) - c * np.array([np.sin(yaw), -np.cos(yaw)])
    return np.array([b[0], b[1], yaw])


def pick_station(tops, arm_z, final):
    cand = [k for k, z in enumerate(tops) if z is not None]
    if not cand:
        return None
    if not final:
        return cand[0]
    cand = [k for k in cand if k >= len(tops) // 2] or cand
    return min(cand, key=lambda k: (tops[k] - arm_z[k], -k))
