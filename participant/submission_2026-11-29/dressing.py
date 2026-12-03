"""dressing.py"""

import numpy as np
from body_model import arm_xy, arms_of, fit_arm, ridge
from geom import OVERVIEW, OVERVIEW_F, OVERVIEW_OPTICAL_IN_H, backproject
from kinematics import FINGER_LINKS, Stretch4
from motion import MANIKIN_CLEARANCE

FRONT_AHEAD = 0.325
NEAR_AHEAD = 0.04
BELOW_HAND = 0.092
PAST_TIPS = 0.09
RELEASE_FRONT = 0.06
RELEASE_ABOVE = 0.015
PULL_BEHIND = 0.07
PULL_ABOVE = 0.05
DOWN_X = 0.1
DOWN_BEHIND = 0.1
DOWN_TO = 0.38
THREAD_SHORT = 0.05
ABOVE_ARM = 0.0
BACK_FROM = 0.62
HALF_WIDTH_MAX = 0.28


def _finger_reach():
    model = Stretch4()
    poses = model.link_poses(np.zeros(len(model.order)))
    tip = np.mean([poses[f"gripper_fingertip_{s}_link"][:3, 3] for s in ("left", "right")], 0)
    axis = tip - poses["wrist_roll_link"][:3, 3]
    axis /= np.linalg.norm(axis)
    pts = np.concatenate([np.reshape(v, (-1, 3)) for v in model.collision_points(poses, FINGER_LINKS).values()])
    return float(((pts - tip) @ axis).max()) + MANIKIN_CLEARANCE["m_fingers"]


FINGER_REACH = _finger_reach()


def overview_points_h(obs):
    return backproject(obs["depth"][OVERVIEW], obs["depth_valid"][OVERVIEW], OVERVIEW_F, OVERVIEW_OPTICAL_IN_H)


def measure_anatomy(points_h):
    p = points_h[
        (np.abs(points_h[:, 0]) < 0.5)
        & (points_h[:, 1] > -0.6)
        & (points_h[:, 1] < 0.9)
        & (points_h[:, 2] > 0.3)
        & (points_h[:, 2] < 1.6)
    ]
    centre = p[(np.abs(p[:, 0]) < 0.1) & (p[:, 2] > 0.6)]
    torso_y = np.percentile(centre[:, 1], 90)
    arms = p[(np.abs(p[:, 0]) > 0.11) & (np.abs(p[:, 0]) < 0.32) & (p[:, 1] < torso_y - 0.1) & (p[:, 2] > 0.8)]
    hands, fitted = ([], {})
    torso_xy = np.median(centre[:, :2], 0)
    for side in (1, -1):
        a = arms[np.sign(arms[:, 0]) == side]
        if len(a) < 20:
            raise ValueError(f"arm {side:+d} not visible ({len(a)} pts)")
        fitted[side] = fit_arm(a, torso_xy)
        hands.append(fitted[side]["hand"])
    hands = np.array(hands)
    edges = np.arange(arms[:, 1].min(), arms[:, 1].max() + 0.05, 0.05)
    arm_y, arm_z = ([], [])
    for lo in edges:
        s = arms[(arms[:, 1] >= lo) & (arms[:, 1] < lo + 0.05)]
        if len(s) >= 5:
            arm_y.append(lo + 0.025)
            arm_z.append(s[:, 2].max())
    shoulder_y = float(arms[:, 1].max())
    upper = centre[centre[:, 2] > np.percentile(arms[:, 2], 10)]
    head_top = float(np.percentile(upper[:, 2], 99))
    head_back = float(np.percentile(upper[upper[:, 2] > head_top - 0.15, 1], 98))
    back = centre[(centre[:, 2] > BACK_FROM) & (centre[:, 2] < head_top - 0.2)]
    back_y = float(np.percentile(back[:, 1], 98))
    body = p[(p[:, 2] > 0.03) & (p[:, 1] > hands[:, 1].min() - 0.1)]
    half_width = float(np.percentile(np.abs(body[:, 0]), 99.5))
    return dict(
        hands=hands,
        arm_y=np.array(arm_y),
        arm_z=np.array(arm_z),
        shoulder_y=shoulder_y,
        head_top=head_top,
        head_back=head_back,
        back_y=back_y,
        half_width=half_width,
        arms=fitted,
    )


TIP_RIGHT = 0.087
TIP_FORWARD = 0.45
STAND_ARM = 0.3
STAND_CLEARANCE = 0.06


def stand_pose(anatomy, side, tip_x, body_points):
    reach = TIP_FORWARD + STAND_ARM
    theta, base_x = (0.0, side * (anatomy["half_width"] + STAND_CLEARANCE + 0.2))
    for _ in range(6):
        yaw = -np.pi / 2 - side * theta
        c, s = (np.cos(yaw), np.sin(yaw))
        x_rot = c * body_points[:, 0] - s * body_points[:, 1]
        inner = float((-side * x_rot).max())
        base_x = side * (anatomy["half_width"] + STAND_CLEARANCE + inner)
        sin_t = side * (base_x - tip_x - TIP_RIGHT * np.cos(theta)) / reach
        theta = float(np.arcsin(np.clip(sin_t, -0.8, 0.8)))
    return (base_x, -np.pi / 2 - side * theta)


def conveyor_paths(anatomy, half_width, inner=False, axis=False):
    axis_only = axis
    arms = arms_of(anatomy)
    pair_of = (arms[1], arms[-1])
    arm_half = max([a["half_width"] for a in pair_of if np.isfinite(a["half_width"])], default=0.0)
    mean_dir = pair_of[0]["dir"] + pair_of[1]["dir"]
    mean_dir /= np.linalg.norm(mean_dir)
    lead = min((float(a["hand"][:2] @ mean_dir) for a in pair_of))

    def along(a, s):
        return (lead + np.asarray(s, float) - a["hand"][:2] @ mean_dir) / (a["dir"] @ mean_dir)

    shoulder = max((float(a["hand"][:2] @ mean_dir + a["length"] * (a["dir"] @ mean_dir)) for a in pair_of)) - lead
    thread_s = shoulder - THREAD_SHORT
    stations = [0.0, PAST_TIPS, *np.linspace(PAST_TIPS, thread_s, 8)[1:]]
    out = np.zeros((2, len(stations), 3))
    for k, s in enumerate(stations):
        axis = [arm_xy(a, along(a, s)) for a in pair_of]
        across = (axis[0] - axis[1]) / np.linalg.norm(axis[0] - axis[1])
        for r, sign in ((0, 1.0), (1, -1.0)):
            a, dist = (pair_of[r], float(along(pair_of[r], s)))
            z = float(ridge(a, dist)) if dist >= 0 else float(a["hand"][2])
            out[r, k] = [*axis[r] + (0.0 if axis_only else -1.0 if inner else 1.0) * sign * arm_half * across, z]
    return out


def waypoints(anatomy, half_width):
    arms = arms_of(anatomy)
    pair_of = (arms[1], arms[-1])
    w = min(float(half_width), HALF_WIDTH_MAX)
    arm_half = max([a["half_width"] for a in pair_of if np.isfinite(a["half_width"])], default=0.0)
    mean_dir = pair_of[0]["dir"] + pair_of[1]["dir"]
    mean_dir /= np.linalg.norm(mean_dir)
    lead = min((float(a["hand"][:2] @ mean_dir) for a in pair_of))

    def along(a, s):
        return (lead + np.asarray(s, float) - a["hand"][:2] @ mean_dir) / (a["dir"] @ mean_dir)

    def top(s):
        return max(
            (
                float(ridge(a, max(float(along(a, s)), 0.0))) if along(a, s) >= 0 else float(a["hand"][2])
                for a in pair_of
            )
        )

    hand_z = max((a["hand"][2] for a in pair_of))
    shoulder = max((float(a["hand"][:2] @ mean_dir + a["length"] * (a["dir"] @ mean_dir)) for a in pair_of)) - lead
    tips_z = max(hand_z, top(PAST_TIPS)) + ABOVE_ARM
    thread_s = shoulder - THREAD_SHORT
    cx = float((arms[1]["hand"][0] + arms[-1]["hand"][0]) / 2)
    down = [cx - DOWN_X, anatomy["back_y"] + DOWN_BEHIND, DOWN_TO]

    def pair(s, z):
        axis = [arm_xy(a, along(a, s)) for a in pair_of]
        mid, across = ((axis[0] + axis[1]) / 2, (axis[0] - axis[1]) / np.linalg.norm(axis[0] - axis[1]))
        ws = min(max(w, float(np.linalg.norm(axis[0] - axis[1])) / 2 + arm_half + FINGER_REACH), HALF_WIDTH_MAX)
        return np.array([[*mid + ws * across, z], [*mid - ws * across, z]])

    def near_head(s, z):
        axis = [arm_xy(a, along(a, s)) for a in pair_of]
        across = (axis[0] - axis[1]) / np.linalg.norm(axis[0] - axis[1])
        return np.array([[*axis[0] - arm_half * across, z], [*axis[1] + arm_half * across, z]])

    head = near_head(thread_s, top(thread_s) + FINGER_REACH)
    behind = [anatomy["head_back"] + PULL_BEHIND, anatomy["head_top"] + PULL_ABOVE]
    pull = np.array([[head[0, 0], *behind], [head[1, 0], *behind]])
    down2 = np.array([[cx + DOWN_X, *down[1:]], [cx - DOWN_X, *down[1:]]])

    def edge(s, z):
        axis = [arm_xy(a, along(a, s)) for a in pair_of]
        across = (axis[0] - axis[1]) / np.linalg.norm(axis[0] - axis[1])
        return np.array([[*axis[0] + arm_half * across, z], [*axis[1] - arm_half * across, z]])

    def sling(s, z):
        axis = [arm_xy(a, along(a, s)) for a in pair_of]
        return np.array([[*axis[0], z + FINGER_REACH], [*axis[1], z + FINGER_REACH]])

    return [
        ("front", pair(-FRONT_AHEAD, hand_z - BELOW_HAND)),
        ("near", pair(-NEAR_AHEAD, hand_z - BELOW_HAND)),
        ("lift", pair(-NEAR_AHEAD, tips_z)),
        ("tips", pair(PAST_TIPS, tips_z)),
        ("thread", pair(thread_s, top(thread_s) + ABOVE_ARM)),
        ("head", head),
        ("raise", head.copy()),
        ("pull", pull),
        ("down", down2),
    ]
