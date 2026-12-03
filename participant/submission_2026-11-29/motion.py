"""motion.py"""

import numpy as np
from environment import box_signed_distance
from geom import DT, JOINT, RATES, wrap
from kinematics import FINGER_LINKS, robot_distance, witness_distance

LIFT_RANGE = (JOINT["lift_joint"]["lower"], JOINT["lift_joint"]["upper"])
ARM_RANGE = (0.0, sum((JOINT[f"arm_l{i}_joint"]["upper"] for i in range(1, 5))))
_WRIST = [
    np.radians([JOINT[f"wrist_{n}_joint"]["lower"], JOINT[f"wrist_{n}_joint"]["upper"]])
    for n in ("yaw", "pitch", "roll")
]
CT_JOINT = slice(0, 5)
TUBE_LINKS = ("lift_link", "arm_l0_link", "arm_l1_link", "arm_l2_link", "arm_l3_link", "arm_l4_link", "wrist_link")
WRIST_LINKS = (
    "wrist_yaw_link",
    "wrist_pitch_link",
    "wrist_roll_link",
    "gripper_camera_link",
    "tool_attachment_site_link",
    "quick_connect_interface_link",
)
BODY_LINKS = ("base_link", "mast_link", "head_link", "wheel_0_link", "wheel_1_link", "wheel_2_link")
TABLE_MARGIN = 0.015
CLEARANCE = dict(tube=0.08, body=0.16, wrist=0.03, fingers=0.03)
CLEARANCE_CONTACT = dict(tube=0.06, body=0.16, wrist=-0.01, fingers=-0.02)
MANIKIN_CLEARANCE = dict(m_tube=0.03, m_wrist=0.02, m_fingers=0.01, m_body=0.03)


def fingertip_mid(poses):
    return 0.5 * (poses["gripper_fingertip_left_link"][:3, 3] + poses["gripper_fingertip_right_link"][:3, 3])


def fingertip_point(poses, which):
    if which == "mid":
        return fingertip_mid(poses)
    left, right = (poses["gripper_fingertip_left_link"][:3, 3], poses["gripper_fingertip_right_link"][:3, 3])
    return left if left[2] < right[2] else right


def joints_from_setpoint(joints, setpoint):
    q = np.array(joints, float)
    q[3], q[4:8], q[8:11] = (setpoint[0], setpoint[1] / 4, setpoint[2:5])
    return q


SPEED = dict(
    normal=np.array([0.3, 0.3, 0.8, 0.25, 0.2, 1.5, 1.5, 1.5]),
    fine=np.array([0.06, 0.06, 0.3, 0.06, 0.06, 0.8, 0.8, 0.8]),
    fast=None,
)
SPEED["fast"] = np.r_[SPEED["normal"][:3], RATES[3:5], SPEED["normal"][5:]]
SETPOINT_LO = np.array([LIFT_RANGE[0], ARM_RANGE[0]] + [w[0] for w in _WRIST])
SETPOINT_HI = np.array([LIFT_RANGE[1], ARM_RANGE[1]] + [w[1] for w in _WRIST])
DAMPER_XI = 0.3
SLACK_WEIGHT = 1000000.0
ACTIVE_BAND = 0.15
ROBOT_GAP = 0.01
ROBOT_XI = 0.1
BASE_ACCEL = np.array([1.32, 1.32, 4.4])
BASE_REACH = 1.0
ROBOT_SUBSAMPLE = 1


def _shift_base(base_pose, d):
    bp = np.array(base_pose, float)
    yaw = 2 * np.arctan2(bp[6], bp[3])
    c, s = (np.cos(yaw), np.sin(yaw))
    bp[0] += c * d[0] - s * d[1]
    bp[1] += s * d[0] + c * d[1]
    yaw += d[2]
    bp[3:7] = [np.cos(yaw / 2), 0.0, 0.0, np.sin(yaw / 2)]
    return bp


class TaskController:

    def __init__(self, model):
        self.model = model

    GROUPS = (("tube", TUBE_LINKS), ("wrist", WRIST_LINKS), ("fingers", FINGER_LINKS), ("body", BODY_LINKS))

    def _poses(self, joints, setpoint, base_pose, x):
        return self.model.link_poses(joints_from_setpoint(joints, setpoint + x[3:]), _shift_base(base_pose, x[:3]))

    def _evaluate(self, poses, tables, others, manikin, wanted, point="mid"):
        out, witness = (dict(tip=fingertip_point(poses, point)), {})
        for name, links in self.GROUPS:
            need_table, need_manikin = (tables and name in wanted, manikin is not None and "m_" + name in wanted)
            if not (need_table or need_manikin):
                continue
            by_link = self.model.collision_points(poses, links)
            names, ends = (list(by_link), np.cumsum([len(p) for p in by_link.values()]))
            owner = lambda i: (
                names[np.searchsorted(ends, i, "right")],
                int(i - np.r_[0, ends][np.searchsorted(ends, i, "right")]),
            )
            pts = np.concatenate(list(by_link.values()))
            if need_table:
                d = np.stack([box_signed_distance(pts, t) - t.get("margin", TABLE_MARGIN) for t in tables])
                ti, pi = np.unravel_index(np.argmin(d), d.shape)
                out[name], witness[name] = (float(d[ti, pi]), ("table", *owner(pi), tables[ti]))
            if need_manikin:
                dist, nearest = manikin.query(pts)
                pi = int(np.argmin(dist))
                out["m_" + name], witness["m_" + name] = (
                    float(dist[pi]),
                    ("manikin", *owner(pi), manikin.data[nearest[pi]]),
                )
        if others is not None and "robot" in wanted:
            out["robot"], arg = robot_distance(self.model, poses, others, stride=ROBOT_SUBSAMPLE, witness=True)
            witness["robot"] = None if arg is None else ("robot", arg)
        return (out, witness)

    def _witness_value(self, w, poses, others):
        if w[0] == "robot":
            return witness_distance(self.model, w[1], poses, others)
        kind, link, i, target = w
        p = self.model.colliders[link][i] @ poses[link][:3, :3].T + poses[link][:3, 3]
        if kind == "table":
            return float(box_signed_distance(p[None], target)[0] - target.get("margin", TABLE_MARGIN))
        return float(np.linalg.norm(p - target))

    def step(
        self,
        joints,
        setpoint,
        base_pose,
        desired,
        tables=None,
        contact=False,
        others=None,
        manikin=None,
        speed="normal",
        base_twist=None,
    ):
        import osqp
        from scipy import sparse

        vmax = SPEED[speed] * DT
        base_pose = np.asarray(base_pose, float)
        yaw = 2 * np.arctan2(base_pose[6], base_pose[3])
        h = 0.001
        limits = dict(CLEARANCE_CONTACT if contact else CLEARANCE, robot=ROBOT_GAP, **MANIKIN_CLEARANCE)
        tw = np.zeros(6) if base_twist is None else np.asarray(base_twist, float)
        v_now = np.array([np.cos(yaw) * tw[0] + np.sin(yaw) * tw[1], -np.sin(yaw) * tw[0] + np.cos(yaw) * tw[1], tw[5]])
        braking = (v_now[0] ** 2 + v_now[1] ** 2) / (2 * BASE_ACCEL[0]) + v_now[2] ** 2 / (
            2 * BASE_ACCEL[2]
        ) * BASE_REACH
        limits = {k: v + braking for k, v in limits.items()}
        point = desired["tip_goal"][3] if "tip_goal" in desired and len(desired["tip_goal"]) > 3 else "mid"
        f0, witness = self._evaluate(
            self._poses(joints, setpoint, base_pose, np.zeros(8)), tables, others, manikin, set(limits), point
        )
        near = {k for k in f0 if k != "tip" and f0[k] < limits[k] + ACTIVE_BAND}
        grads = {k: np.zeros(8) for k in near}
        J = np.zeros((3, 8))
        for i in range(8):
            e = np.zeros(8)
            e[i] = h
            poses = self._poses(joints, setpoint, base_pose, e)
            J[:, i] = (fingertip_point(poses, point) - f0["tip"]) / h
            for k in grads:
                if witness[k] is not None:
                    grads[k][i] = (self._witness_value(witness[k], poses, others) - f0[k]) / h
        P, c = (np.diag(np.full(8, 0.0001)), np.zeros(8))
        if "joint_goal" in desired:
            base_goal, sp_goal = desired["joint_goal"]
            target = np.zeros(8)
            if base_goal is not None:
                e = np.asarray(base_goal[:2]) - base_pose[:2]
                eb = np.array([np.cos(yaw) * e[0] + np.sin(yaw) * e[1], -np.sin(yaw) * e[0] + np.cos(yaw) * e[1]])
                dist = np.linalg.norm(eb)
                step_len = min(vmax[0], np.sqrt(2 * 1.0 * dist) * DT, dist)
                target[:2] = eb / dist * step_len if dist > 1e-05 else 0.0
                ey = wrap(base_goal[2] - yaw)
                target[2] = np.clip(ey, -vmax[2], vmax[2])
            err = np.asarray(sp_goal) - setpoint
            target[3:] = np.clip(err, -vmax[3:], vmax[3:])
            w = np.array([1, 1, 1, 4, 4, 1, 1, 1], float)
            P += np.diag(w)
            c -= w * target
        else:
            goal, hold, tip_speed = desired["tip_goal"][:3]
            e = np.asarray(goal) - f0["tip"]
            dist = np.linalg.norm(e)
            de = e / dist * min(tip_speed * DT, dist) if dist > 1e-05 else np.zeros(3)
            P += 50.0 * J.T @ J
            c -= 50.0 * J.T @ de
            hold_target = np.zeros(8)
            hold_target[2] = np.clip(wrap(hold[0] - yaw), -vmax[2], vmax[2])
            hold_target[5:] = np.clip(np.asarray(hold[1]) - setpoint[2:], -vmax[5:], vmax[5:])
            w = np.array([0.5, 0.05, 2, 0, 0, 2, 2, 2], float)
            P += np.diag(w)
            c -= w * hold_target
            if "base_hint" in desired:
                xy, weights = desired["base_hint"]
                e = np.asarray(xy, float) - base_pose[:2]
                eb = np.array([np.cos(yaw) * e[0] + np.sin(yaw) * e[1], -np.sin(yaw) * e[0] + np.cos(yaw) * e[1]])
                wh = np.asarray(weights, float)
                P[:2, :2] += np.diag(wh)
                c[:2] -= wh * np.clip(eb, -vmax[:2], vmax[:2])
        lo, hi = (-vmax.copy(), vmax.copy())
        lo[:3] = np.maximum(lo[:3], (v_now - BASE_ACCEL * DT) * DT)
        hi[:3] = np.minimum(hi[:3], (v_now + BASE_ACCEL * DT) * DT)
        lo[3:] = np.maximum(lo[3:], SETPOINT_LO - setpoint)
        hi[3:] = np.minimum(hi[3:], SETPOINT_HI - setpoint)
        hi = np.maximum(hi, lo)
        rows = [(k, g) for k, g in grads.items() if np.linalg.norm(g) > 1e-06]
        m = len(rows)
        active = [k for k, _ in rows]
        A = np.zeros((8 + 2 * m, 8 + m))
        A[:8, :8] = np.eye(8)
        l_all, u_all = ([lo], [hi])
        for i, (k, g) in enumerate(rows):
            A[8 + i, :8], A[8 + i, 8 + i] = (g, 1.0)
            A[8 + m + i, 8 + i] = 1.0
        l_all.append([-(ROBOT_XI if k == "robot" else DAMPER_XI) * (f0[k] - limits[k]) for k, _ in rows])
        u_all.append(np.full(m, np.inf))
        l_all.append(np.zeros(m))
        u_all.append(np.full(m, np.inf))
        P_all = np.zeros((8 + m, 8 + m))
        P_all[:8, :8] = P
        P_all[8:, 8:] = np.eye(m) * SLACK_WEIGHT
        solver = osqp.OSQP()
        solver.setup(
            P=sparse.csc_matrix(P_all),
            q=np.r_[c, np.zeros(m)],
            A=sparse.csc_matrix(A),
            l=np.concatenate(l_all),
            u=np.concatenate(u_all),
            verbose=False,
            polishing=False,
            max_iter=4000,
            eps_abs=1e-07,
            eps_rel=1e-07,
        )
        res = solver.solve()
        ok = res.info.status in ("solved", "solved inaccurate")
        x = np.clip(res.x[:8], lo, hi) if ok and res.x is not None else np.zeros(8)
        if not ok:
            if any((f0.get(k, 1) < limits[k] for k in ("tube", "wrist", "fingers"))):
                x[3] = min(vmax[3], hi[3])
        action = np.zeros(9)
        action[:3] = x[:3] / DT / RATES[:3]
        action[3:8] = x[3:] / DT / RATES[3:8]
        info = dict(
            status=res.info.status,
            active=active,
            clearance={k: round(v, 3) for k, v in f0.items() if k != "tip"},
            tip=f0["tip"],
        )
        return (np.clip(action, -1.0, 1.0), info)
