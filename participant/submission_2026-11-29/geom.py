"""geom.py"""

import json
from pathlib import Path
import numpy as np

_MODEL = json.loads((Path(__file__).resolve().parent / "stretch4_model.json").read_text())
LINK = {k: np.asarray(v, float) for k, v in _MODEL["default_link_world"].items()}
JOINT = {j["name"]: j for j in _MODEL["joints"]}
SIZE = 256
DT = 0.05
RATES = np.array([0.616, 0.616, 2.86, 1.54, 1.21, 5.5, 5.5, 5.5])
OVERVIEW, R0_WRIST, R1_WRIST, R0_HEAD, R1_HEAD = range(5)
HEAD = (R0_HEAD, R1_HEAD)
MAST_XY = LINK["mast_link"][:2, 3].copy()


def look_at(eye, target, up):
    eye = np.asarray(eye, float)
    back = eye - np.asarray(target, float)
    back /= np.linalg.norm(back)
    right = np.cross(up, back)
    right /= np.linalg.norm(right)
    out = np.eye(4)
    out[:3, :3] = np.column_stack((right, np.cross(back, right), back))
    out[:3, 3] = eye
    return out


USD_TO_OPTICAL = np.diag([1.0, -1.0, -1.0, 1.0])
OVERVIEW_OPTICAL_IN_H = look_at([0.0, 2.8, 2.25], [0.0, 0.45, 1.0], [0, 0, 1]) @ USD_TO_OPTICAL
OVERVIEW_F = SIZE / 2 / np.tan(np.deg2rad(60) / 2)
CAMERA_CENTER_IN_BASE = LINK["camera_center_link"]
HEAD_OPTICAL_IN_BASE = CAMERA_CENTER_IN_BASE @ look_at([0.0017, 0, 0], [1.0017, 0, 0], [0, 0, -1]) @ USD_TO_OPTICAL
HEAD_F = SIZE / 2 / np.tan(np.deg2rad(70) / 2)
_GRASP_CENTER, _GRIPPER_CAMERA = (LINK["grasp_center_link"], LINK["gripper_camera_link"])
WRIST_OPTICAL_IN_GRASP = (
    np.linalg.inv(_GRASP_CENTER) @ _GRIPPER_CAMERA @ look_at([0, 0, 0], [-0.075, -0.35, 0], [1, 0, 0]) @ USD_TO_OPTICAL
)
WRIST_F = SIZE / 2 / np.tan(np.deg2rad(70) / 2)
_V, _U = np.mgrid[0:SIZE, 0:SIZE]


def yaw_of(q):
    w, x, y, z = (q[..., 0], q[..., 1], q[..., 2], q[..., 3])
    return np.arctan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def pose_matrix(pose):
    x, y, z, w, qx, qy, qz = (float(v) for v in pose)
    out = np.eye(4)
    out[:3, :3] = [
        [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * w), 2 * (qx * qz + qy * w)],
        [2 * (qx * qy + qz * w), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * w)],
        [2 * (qx * qz - qy * w), 2 * (qy * qz + qx * w), 1 - 2 * (qx * qx + qy * qy)],
    ]
    out[:3, 3] = [x, y, z]
    return out


def backproject(depth, valid, f, optical_to_frame, rgb=None, stride=1):
    z = np.asarray(depth)[::stride, ::stride, 0]
    mask = np.asarray(valid)[::stride, ::stride, 0] & (z > 0)
    u, v = (_U[::stride, ::stride][mask], _V[::stride, ::stride][mask])
    zz = z[mask]
    pts = np.stack([(u + 0.5 - SIZE / 2) / f * zz, (v + 0.5 - SIZE / 2) / f * zz, zz, np.ones_like(zz)], 1)
    out = (pts @ optical_to_frame.T)[:, :3]
    if rgb is None:
        return out
    return (out, np.asarray(rgb)[::stride, ::stride][mask].astype(np.int16))


def wrap(angle):
    return (angle + np.pi) % (2 * np.pi) - np.pi


def se2_apply(T, xy):
    c, s = (np.cos(T[2]), np.sin(T[2]))
    xy = np.asarray(xy, float)
    return np.stack([c * xy[..., 0] - s * xy[..., 1] + T[0], s * xy[..., 0] + c * xy[..., 1] + T[1]], -1)


def se2_compose(a, b):
    x, y = se2_apply(a, b[:2])
    return np.array([x, y, wrap(a[2] + b[2])])


def se2_inverse(T):
    c, s = (np.cos(T[2]), np.sin(T[2]))
    return np.array([-(c * T[0] + s * T[1]), s * T[0] - c * T[1], -T[2]])


def is_blue(rgb):
    rgb = np.asarray(rgb, np.int16)
    return (rgb[..., 2] > rgb[..., 0] + 40) & (rgb[..., 2] > rgb[..., 1] + 40)


def is_gray(rgb, tol=25):
    rgb = np.asarray(rgb, np.int16)
    return (np.abs(rgb[..., 0] - rgb[..., 2]) < tol) & (np.abs(rgb[..., 1] - rgb[..., 2]) < tol)
