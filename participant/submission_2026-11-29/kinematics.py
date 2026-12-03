"""kinematics.py"""

import json
from pathlib import Path
import numpy as np
from geom import pose_matrix

MODEL_PATH = Path(__file__).resolve().parent / "stretch4_model.json"
AXES = {"X": 0, "Y": 1, "Z": 2}


def _quat_matrix(q):
    w, x, y, z = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def _frame(pos, rot):
    out = np.eye(4)
    out[:3, :3] = _quat_matrix(rot)
    out[:3, 3] = pos
    return out


def _motion(kind, axis, q):
    out = np.eye(4)
    if kind == "prismatic":
        out[AXES[axis], 3] = q
    elif kind == "revolute":
        c, s = (np.cos(q), np.sin(q))
        i, j = [(1, 2), (2, 0), (0, 1)][AXES[axis]]
        out[i, i], out[i, j], out[j, i], out[j, j] = (c, -s, s, c)
    return out


class Stretch4:

    def __init__(self, path=MODEL_PATH):
        model = json.loads(Path(path).read_text())
        self.root = model["root"]
        self.order = {name: i for i, name in enumerate(model["joint_order"])}
        pending, known, self.chain = (list(model["joints"]), {self.root}, [])
        while pending:
            progressed = False
            for j in list(pending):
                if j["parent"] in known:
                    self.chain.append(
                        (
                            j["name"],
                            j["kind"],
                            j["axis"],
                            j["parent"],
                            j["child"],
                            _frame(j["pos0"], j["rot0"]),
                            np.linalg.inv(_frame(j["pos1"], j["rot1"])),
                        )
                    )
                    known.add(j["child"])
                    pending.remove(j)
                    progressed = True
            if not progressed:
                break
        self.fast = [
            (parent, child, kind, AXES[axis] if axis in AXES else None, self.order.get(name), pre, pre @ post, post)
            for name, kind, axis, parent, child, pre, post in self.chain
        ]
        self.colliders = {link: np.asarray(p) for link, p in model["colliders"].items()}
        self.default_world = {k: np.asarray(v) for k, v in model["default_link_world"].items()}
        self.jaw_open = {
            j["name"]: np.radians(j["upper"])
            for j in model["joints"]
            if j["name"] in ("gripper_finger_left_joint", "gripper_finger_right_joint")
        }

    def link_poses(self, joints, base_pose=None):
        root = pose_matrix(base_pose) if base_pose is not None else np.eye(4)
        poses = {self.root: root}
        for parent, child, kind, axis, index, pre, rest, post in self.fast:
            q = 0.0 if index is None else float(joints[index])
            if q == 0.0 or kind not in ("prismatic", "revolute"):
                local = rest
            elif kind == "prismatic":
                local = rest.copy()
                local[:3, 3] += q * pre[:3, axis]
            else:
                i, j = [(1, 2), (2, 0), (0, 1)][axis]
                c, s = (np.cos(q), np.sin(q))
                rotated = pre.copy()
                rotated[:, i], rotated[:, j] = (c * pre[:, i] + s * pre[:, j], c * pre[:, j] - s * pre[:, i])
                local = rotated @ post
            poses[child] = poses[parent] @ local
        return poses

    def fingertips(self, state):
        state = np.asarray(state, float)
        flat = state.reshape(-1, 8)
        out = np.empty((len(flat), 2, 3))
        joints = np.zeros(len(self.order))
        for name, q in self.jaw_open.items():
            joints[self.order[name]] = q
        lift, arm, wrist = (
            self.order["lift_joint"],
            [self.order[f"arm_l{i}_joint"] for i in range(1, 5)],
            [self.order[f"wrist_{n}_joint"] for n in ("yaw", "pitch", "roll")],
        )
        for n, s in enumerate(flat):
            joints[lift], joints[arm], joints[wrist] = (s[3], s[4] / 4, s[5:8])
            poses = self.link_poses(joints)
            c, si = (np.cos(s[2]), np.sin(s[2]))
            for f, link in enumerate(("gripper_fingertip_left_link", "gripper_fingertip_right_link")):
                p = poses[link][:3, 3]
                out[n, f] = (s[0] + c * p[0] - si * p[1], s[1] + si * p[0] + c * p[1], p[2])
        return out.reshape(state.shape[:-1] + (2, 3))

    def collision_points(self, poses, links=None):
        out = {}
        for link, pts in self.colliders.items():
            if (links is None or link in links) and link in poses:
                out[link] = pts @ poses[link][:3, :3].T + poses[link][:3, 3]
        return out


ARM_LINKS = (
    "lift_link",
    "arm_l0_link",
    "arm_l1_link",
    "arm_l2_link",
    "arm_l3_link",
    "arm_l4_link",
    "wrist_link",
    "wrist_yaw_link",
    "wrist_pitch_link",
    "wrist_roll_link",
    "gripper_camera_link",
    "tool_attachment_site_link",
    "quick_connect_interface_link",
)
FINGER_LINKS = (
    "gripper_finger_left_link",
    "gripper_finger_right_link",
    "gripper_fingertip_left_link",
    "gripper_fingertip_right_link",
    "grasp_center_link",
)
BODY_LINKS = ("base_link", "mast_link", "head_link", "wheel_0_link", "wheel_1_link", "wheel_2_link")


def _build_hulls(model):
    from scipy.spatial import ConvexHull

    hulls = {}
    for link, pts in model.colliders.items():
        if len(pts) < 4:
            continue
        hull = ConvexHull(pts)
        centre = pts.mean(0)
        hulls[link] = (hull.equations, centre, float(np.linalg.norm(pts - centre, axis=1).max()))
    return hulls


def link_spheres(model, poses):
    if not hasattr(model, "hulls"):
        model.hulls = _build_hulls(model)
    return {
        link: (poses[link][:3, :3] @ c + poses[link][:3, 3], r)
        for link, (_, c, r) in model.hulls.items()
        if link in poses
    }


BODY_MARGIN = dict(
    base_link=0.035,
    arm_l0_link=0.03,
    lift_link=0.02,
    head_link=0.015,
    mast_link=0.015,
    quick_connect_interface_link=0.01,
    gripper_fingertip_left_link=0.01,
    gripper_fingertip_right_link=0.01,
)
BODY_MARGIN_DEFAULT = 0.005


def body_margin(link):
    return BODY_MARGIN.get(link, BODY_MARGIN_DEFAULT)


def robot_distance(model, poses_a, poses_b, cutoff=0.25, stride=1, witness=False):
    if not hasattr(model, "hulls"):
        model.hulls = _build_hulls(model)
    sa, sb = (link_spheres(model, poses_a), link_spheres(model, poses_b))
    best, arg = (cutoff, None)
    for side, (src, dst, s_src, s_dst) in enumerate(((poses_a, poses_b, sa, sb), (poses_b, poses_a, sb, sa))):
        names_a, names_b = (list(s_src), list(s_dst))
        ca, ra = (np.array([s_src[n][0] for n in names_a]), np.array([s_src[n][1] for n in names_a]))
        cb, rb = (np.array([s_dst[n][0] for n in names_b]), np.array([s_dst[n][1] for n in names_b]))
        margin = np.array([body_margin(n) for n in names_a])[:, None] + np.array([body_margin(n) for n in names_b])
        bound = np.linalg.norm(ca[:, None] - cb[None], axis=2) - ra[:, None] - rb[None] - margin
        for i, j in zip(*np.nonzero(bound <= cutoff)):
            if bound[i, j] > best:
                continue
            la, lb = (names_a[i], names_b[j])
            pts = model.colliders[la][::stride] @ src[la][:3, :3].T + src[la][:3, 3]
            local = (pts - dst[lb][:3, 3]) @ dst[lb][:3, :3]
            eq = model.hulls[lb][0]
            per_point = (local @ eq[:, :3].T + eq[:, 3]).max(1)
            d = float(per_point.min() - margin[i, j])
            if d < best:
                best, arg = (d, (side, la, int(np.argmin(per_point)) * stride, lb, float(margin[i, j])))
    return (best, arg) if witness else best


def witness_distance(model, arg, poses_a, poses_b):
    side, la, index, lb, margin = arg
    src, dst = (poses_a, poses_b) if side == 0 else (poses_b, poses_a)
    p = model.colliders[la][index] @ src[la][:3, :3].T + src[la][:3, 3]
    local = (p - dst[lb][:3, 3]) @ dst[lb][:3, :3]
    eq = model.hulls[lb][0]
    return float((eq[:, :3] @ local + eq[:, 3]).max() - margin)
