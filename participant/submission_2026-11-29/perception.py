"""perception.py"""

import numpy as np
from geom import (
    HEAD,
    HEAD_F,
    HEAD_OPTICAL_IN_BASE,
    MAST_XY,
    OVERVIEW,
    OVERVIEW_F,
    OVERVIEW_OPTICAL_IN_H,
    R0_WRIST,
    R1_WRIST,
    WRIST_F,
    WRIST_OPTICAL_IN_GRASP,
    backproject,
    is_blue,
    is_gray,
    pose_matrix,
    se2_apply,
    wrap,
    yaw_of,
)

MANIKIN_CENTER_H = np.array([0.0, 0.45])


def mast_observations(obs, min_points=30):
    pts, rgb = backproject(
        obs["depth"][OVERVIEW], obs["depth_valid"][OVERVIEW], OVERVIEW_F, OVERVIEW_OPTICAL_IN_H, obs["rgb"][OVERVIEW]
    )
    keep = (pts[:, 2] > 0.8) & (pts[:, 2] < 1.45) & is_gray(rgb) & (np.hypot(*(pts[:, :2] - MANIKIN_CENTER_H).T) > 0.45)
    pts = pts[keep]
    base = np.asarray(obs["base_pose_world"], float)
    out = []
    for robot, side in ((0, -1), (1, 1)):
        cluster = pts[np.sign(pts[:, 0]) == side]
        if len(cluster) >= min_points:
            out.append((robot, np.median(cluster[:, :2], 0), base[robot, :2], float(yaw_of(base[robot, 3:7]))))
    return out


def solve_manikin_pose(observations, iters=30):
    if len({o[0] for o in observations}) < 2:
        return None

    def residual(p):
        c, s = (np.cos(p[2]), np.sin(p[2]))
        out = []
        for _, mast_h, base_xy, yaw in observations:
            cy, sy = (np.cos(yaw), np.sin(yaw))
            mw = base_xy + np.array([cy * MAST_XY[0] - sy * MAST_XY[1], sy * MAST_XY[0] + cy * MAST_XY[1]])
            dx, dy = (mw[0] - p[0], mw[1] - p[1])
            out += [c * dx + s * dy - mast_h[0], -s * dx + c * dy - mast_h[1]]
        return np.array(out)

    p = np.zeros(3)
    for _ in range(iters):
        r = residual(p)
        J = np.stack([(residual(p + e) - r) / 1e-06 for e in np.eye(3) * 1e-06], 1)
        w = 1 / np.maximum(1, np.abs(r) / 0.05)
        p = p - np.linalg.solve(J.T @ (J * w[:, None]) + 1e-09 * np.eye(3), J.T @ (w * r))
    p[2] = wrap(p[2])
    return (p, float(np.sqrt(np.mean(residual(p) ** 2))))


def head_points_world(obs, robot, stride=2):
    cam = HEAD[robot]
    to_world = pose_matrix(obs["base_pose_world"][robot]) @ HEAD_OPTICAL_IN_BASE
    return backproject(obs["depth"][cam], obs["depth_valid"][cam], HEAD_F, to_world, obs["rgb"][cam], stride)


def shirt_centroid(obs, min_points=300, stride=2, cell=0.02):
    found = []
    for robot in (0, 1):
        pts, rgb = head_points_world(obs, robot, stride)
        blue = pts[is_blue(rgb) & (pts[:, 2] > 0.2)]
        if len(blue) * stride * stride >= min_points:
            found.append(blue)
    if not found:
        return None
    pts = np.concatenate(found)
    cells, index = np.unique(np.floor(pts[:, :2] / cell).astype(np.int64), axis=0, return_inverse=True)
    heights = np.bincount(index.ravel(), weights=pts[:, 2]) / np.bincount(index.ravel())
    return np.array([*((cells + 0.5) * cell).mean(0), heights.mean()])


def shirt_hem_corners(obs):
    pts = []
    for robot in (0, 1):
        p, c = head_points_world(obs, robot, 1)
        pts.append(p[is_cloth(c) & (p[:, 2] > 0.5)])
    pts = np.concatenate(pts)
    if len(pts) < 2000:
        return None
    hem_y = np.percentile(pts[:, 1], 99)
    band = pts[pts[:, 1] > hem_y - 0.05]
    return np.array([[np.percentile(band[:, 0], 1), hem_y], [np.percentile(band[:, 0], 99), hem_y]])


def is_cloth(rgb):
    rgb = np.asarray(rgb, np.int16)
    return is_blue(rgb) | (rgb[..., 0] > 150) & (rgb[..., 1] > 150) & (rgb[..., 2] < 110)


def tip_point(obs, robot, which="mid"):
    if which == "mid":
        return fingertip_midpoint_world(obs, robot)
    base = pose_matrix(obs["base_pose_world"][robot])
    tips = np.asarray(obs["fingertip_position_base"], float).reshape(2, 2, 3)[robot]
    world = (np.c_[tips, np.ones(2)] @ base.T)[:, :3]
    return world[np.argmin(world[:, 2])]


def fingertip_midpoint_world(obs, robot):
    base = pose_matrix(obs["base_pose_world"][robot])
    tips = np.asarray(obs["fingertip_position_base"], float).reshape(2, 2, 3)[robot]
    return (base @ np.r_[tips.mean(0), 1.0])[:3]


def wrist_points_world(obs, robot, stride=1):
    cam = R0_WRIST if robot == 0 else R1_WRIST
    to_world = (
        pose_matrix(obs["base_pose_world"][robot]) @ pose_matrix(obs["grasp_pose_base"][robot]) @ WRIST_OPTICAL_IN_GRASP
    )
    return backproject(obs["depth"][cam], obs["depth_valid"][cam], WRIST_F, to_world, obs["rgb"][cam], stride)


def shirt_yellow_share(obs):
    from geom import HEAD

    rgb = np.asarray(obs["rgb"])[list(HEAD)]
    yellow, blue = (is_yellow(rgb).sum(), is_blue(rgb).sum())
    return float(yellow / (yellow + blue)) if yellow + blue > 400 else None


def is_yellow(rgb):
    rgb = np.asarray(rgb, np.int16)
    return (rgb[..., 0] > 150) & (rgb[..., 1] > 150) & (rgb[..., 2] < 110)


def scene_points(obs, wrists=(), stride=1):
    clouds = [head_points_world(obs, robot, stride) for robot in (0, 1)]
    clouds += [wrist_points_world(obs, robot, stride) for robot in wrists]
    return (np.concatenate([p for p, _ in clouds]), np.concatenate([c for _, c in clouds]))


def table_height(pts, rgb, centre_xy, radius=0.8):
    near = np.hypot(pts[:, 0] - centre_xy[0], pts[:, 1] - centre_xy[1]) < radius
    z = pts[near & is_gray(rgb) & (pts[:, 2] > 0.3) & (pts[:, 2] < 1.0), 2]
    if len(z) < 200:
        return None
    hist, edges = np.histogram(z, bins=np.arange(0.3, 1.0, 0.002))
    return float(edges[np.argmax(hist)] + 0.001)


def shirt_mask(pts, rgb, table_z, centre_xy, radius=0.6):
    return (
        (pts[:, 2] > table_z + 0.008)
        & (pts[:, 2] < table_z + 0.45)
        & ~is_gray(rgb)
        & (np.hypot(pts[:, 0] - centre_xy[0], pts[:, 1] - centre_xy[1]) < radius)
    )


def shirt_geometry(obs, centre_xy):
    pts, rgb = scene_points(obs)
    table_z = table_height(pts, rgb, centre_xy)
    if table_z is None:
        return None
    mask = shirt_mask(pts, rgb, table_z, centre_xy)
    shirt, colour = (pts[mask], rgb[mask])
    if len(shirt) < 2000:
        return None
    xy = shirt[:, :2]
    robots = np.asarray(obs["base_pose_world"], float)[:, :2]
    guess = robots.mean(0) - xy.mean(0)
    guess /= np.linalg.norm(guess)
    perp = np.array([-guess[1], guess[0]])
    u, v = (xy @ perp, xy @ guess)
    bins = np.floor((u - u.min()) / 0.02).astype(int)
    front = np.full(bins.max() + 1, -np.inf)
    np.maximum.at(front, bins, v)
    centres = u.min() + (np.arange(len(front)) + 0.5) * 0.02
    ok = np.isfinite(front)
    lo, hi = np.percentile(centres[ok], [10, 90])
    ok &= (centres > lo) & (centres < hi)
    cu, cv = (centres[ok], front[ok])
    best = np.zeros(len(cu), bool)
    for i in range(len(cu)):
        for j in range(i + 2, len(cu)):
            m = (cv[j] - cv[i]) / (cu[j] - cu[i])
            inliers = np.abs(cv - (cv[i] + m * (cu - cu[i]))) < 0.008
            if inliers.sum() > best.sum():
                best = inliers
    if best.sum() < 3:
        best[:] = True
    slope = np.polyfit(cu[best], cv[best], 1)[0]
    along = (perp + slope * guess) / np.hypot(1, slope)
    if (robots[1] - robots[0]) @ along < 0:
        along = -along
    outward = np.array([-along[1], along[0]])
    if outward @ guess < 0:
        outward = -outward
    s = xy @ outward
    edge = np.percentile(s, 99)
    on_edge = s > edge - 0.04
    t = xy[on_edge] @ along
    corners = np.array([edge * outward + np.percentile(t, 1) * along, edge * outward + np.percentile(t, 99) * along])
    depth, tt = (edge - s, xy @ along)
    starts = np.arange(0.0, float(depth.max()), 0.02)
    width = np.full(len(starts), np.nan)
    for i, lo in enumerate(starts):
        m = (depth >= lo) & (depth < lo + 0.02)
        if m.sum() >= 2:
            width[i] = np.percentile(tt[m], 99) - np.percentile(tt[m], 1)
    armhole = None
    ok = np.isfinite(width)
    if ok.sum() > 2:
        w = np.where(ok, width, np.nanmin(width))
        j = int(np.argmax(np.diff(w)))
        body = float(np.max(w[: j + 1]))
        wide = np.flatnonzero(w > body)
        if len(wide):
            armhole = (float(starts[wide.min()]), float(starts[wide.max()] + 0.02))
    return dict(
        table_z=table_z,
        corners=corners,
        outward=outward,
        along=along,
        yellow_on_edge=int(is_yellow(colour[on_edge]).sum()),
        points=int(len(shirt)),
        armhole=armhole,
    )


class ManikinPoseFilter:

    def __init__(self, frames=5):
        self.frames, self.observations, self.count, self.pose = (frames, [], 0, None)

    def update(self, obs):
        if self.pose is not None:
            return self.pose
        self.observations += mast_observations(obs)
        self.count += 1
        if self.count >= self.frames:
            solved = solve_manikin_pose(self.observations)
            self.pose = solved[0] if solved else np.zeros(3)
            self.rms = solved[1] if solved else None
        return self.pose


def to_world(T, xy_h):
    return se2_apply(T, xy_h)


def cloth_points(obs, robot):
    pts, rgb = scene_points(obs, wrists=(robot,))
    return pts[is_cloth(rgb)]


def cloth_top_near(cloth, xy, radius=0.03):
    near = cloth[np.hypot(cloth[:, 0] - xy[0], cloth[:, 1] - xy[1]) < radius]
    return float(np.percentile(near[:, 2], 90)) if len(near) >= 5 else None
