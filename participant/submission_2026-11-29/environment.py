"""environment.py"""

import numpy as np
from perception import is_gray, scene_points, shirt_mask, table_height


def robot_cloud(robot_model, obs):
    joints = np.asarray(obs["joint_position"], float).reshape(2, 13)
    base = np.asarray(obs["base_pose_world"], float).reshape(2, 7)
    pts = [
        np.concatenate(list(robot_model.collision_points(robot_model.link_poses(joints[r], base[r])).values()))
        for r in (0, 1)
    ]
    return np.concatenate(pts)


def remove_robot_points(pts, rgb, robot_pts, margin=0.03):
    cells = np.unique(np.floor(robot_pts / margin).astype(np.int64), axis=0)
    offsets = np.stack(np.meshgrid(*[np.arange(-1, 2)] * 3, indexing="ij"), -1).reshape(-1, 3)
    key = lambda c: c[..., 0] * 73856093 ^ c[..., 1] * 19349663 ^ c[..., 2] * 83492791
    occupied = np.unique(key(cells[:, None, :] + offsets[None]))
    keys = key(np.floor(pts / margin).astype(np.int64))
    hit = occupied[np.minimum(np.searchsorted(occupied, keys), len(occupied) - 1)] == keys
    return (pts[~hit], rgb[~hit])


def environment_points(obs, robot_model, wrists=()):
    pts, rgb = scene_points(obs, wrists=wrists)
    return remove_robot_points(pts, rgb, robot_cloud(robot_model, obs))


def estimate_table(obs, centre_xy, robot_model, radius=1.0):
    pts, rgb = environment_points(obs, robot_model)
    z = table_height(pts, rgb, centre_xy, radius)
    if z is None:
        return None
    top = pts[
        is_gray(rgb)
        & (np.abs(pts[:, 2] - z) < 0.006)
        & (np.hypot(pts[:, 0] - centre_xy[0], pts[:, 1] - centre_xy[1]) < radius)
    ]
    cloth = pts[shirt_mask(pts, rgb, z, centre_xy, radius)]
    xy = np.concatenate([top[:, :2], cloth[:, :2]]) if len(cloth) else top[:, :2]
    if len(xy) < 500:
        return None
    centre = xy.mean(0)
    vt = min_area_axes(xy)
    local = (xy - centre) @ vt.T
    lo, hi = (np.percentile(local, 1, axis=0), np.percentile(local, 99, axis=0))
    return dict(z=z, centre=centre + (lo + hi) / 2 @ vt, axes=vt, half=(hi - lo) / 2)


def convex_hull(xy):
    from scipy.spatial import ConvexHull, QhullError

    pts = np.unique(np.round(xy / 0.005) * 0.005, axis=0)
    try:
        pts = pts[np.sort(ConvexHull(pts).vertices)]
    except (QhullError, ValueError):
        pass

    def half(points):
        out = []
        for p in points:
            while (
                len(out) >= 2
                and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])
                <= 0
            ):
                out.pop()
            out.append(p)
        return out

    lower, upper = (half(pts), half(pts[::-1]))
    return np.array(lower[:-1] + upper[:-1])


def min_area_axes(xy):
    hull = convex_hull(xy)
    best, axes = (np.inf, np.eye(2))
    for i in range(len(hull)):
        edge = hull[(i + 1) % len(hull)] - hull[i]
        if np.linalg.norm(edge) < 1e-06:
            continue
        u = edge / np.linalg.norm(edge)
        a = np.stack([u, [-u[1], u[0]]])
        local = hull @ a.T
        area = np.prod(local.max(0) - local.min(0))
        if area < best:
            best, axes = (area, a)
    return axes if abs(axes[0, 0]) >= abs(axes[1, 0]) else axes[::-1]


def box_signed_distance(points, table):
    local = (points[:, :2] - table["centre"]) @ table["axes"].T
    q = np.c_[np.abs(local) - table["half"], np.abs(points[:, 2] - table["z"] / 2) - table["z"] / 2]
    outside = np.linalg.norm(np.maximum(q, 0), axis=1)
    inside = np.minimum(q.max(1), 0)
    return outside + inside


def clearance(robot_model, poses, table, groups):
    out = {}
    for name, links in groups.items():
        pts = robot_model.collision_points(poses, links)
        if pts:
            out[name] = float(box_signed_distance(np.concatenate(list(pts.values())), table).min())
    return out


def detect_tables(pts, rgb, table_z=None, min_area=0.25, cell=0.04):
    from scipy import ndimage

    if table_z is None:
        z = pts[is_gray(rgb) & (pts[:, 2] > 0.3) & (pts[:, 2] < 1.0), 2]
        if len(z) < 500:
            return []
        hist, edges = np.histogram(z, bins=np.arange(0.3, 1.0, 0.002))
        table_z = float(edges[np.argmax(hist)] + 0.001)
    top = pts[is_gray(rgb) & (np.abs(pts[:, 2] - table_z) < 0.008), :2]
    if len(top) < 200:
        return []
    origin = top.min(0)
    idx = np.floor((top - origin) / cell).astype(int)
    grid = np.zeros(idx.max(0) + 1, bool)
    grid[idx[:, 0], idx[:, 1]] = True
    grid = ndimage.binary_closing(grid, iterations=2)
    labels, count = ndimage.label(grid)
    tables = []
    for label in range(1, count + 1):
        member = labels[idx[:, 0], idx[:, 1]] == label
        if grid[labels == label].sum() * cell * cell < min_area or member.sum() < 100:
            continue
        xy = top[member]
        axes = min_area_axes(xy)
        local = (xy - xy.mean(0)) @ axes.T
        lo, hi = (np.percentile(local, 1, axis=0), np.percentile(local, 99, axis=0))
        tables.append(dict(z=table_z, centre=xy.mean(0) + (lo + hi) / 2 @ axes, axes=axes, half=(hi - lo) / 2))
    return tables


def manikin_cloud(obs, manikin_pose, voxel=0.02):
    from geom import OVERVIEW, OVERVIEW_F, OVERVIEW_OPTICAL_IN_H, backproject, se2_apply
    from perception import MANIKIN_CENTER_H

    pts = backproject(obs["depth"][OVERVIEW], obs["depth_valid"][OVERVIEW], OVERVIEW_F, OVERVIEW_OPTICAL_IN_H)
    keep = (np.hypot(*(pts[:, :2] - MANIKIN_CENTER_H).T) < 0.6) & (pts[:, 2] > 0.03) & (pts[:, 2] < 1.6)
    pts = pts[keep]
    world = np.c_[se2_apply(manikin_pose, pts[:, :2]), pts[:, 2]]
    return np.unique(np.round(world / voxel), axis=0) * voxel


def boxes_signed_distance(points, tables):
    return np.min([box_signed_distance(points, t) for t in tables], axis=0)


def edge_margin(table, obs, robot_model, factor=1.5, lo=0.01, hi=0.04):
    from geom import HEAD_F

    corners = np.array(
        [
            table["centre"] + (sx * table["axes"][0] * table["half"][0] + sy * table["axes"][1] * table["half"][1])
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
    )
    corners = np.c_[corners, np.full(4, table["z"])]
    joints = np.asarray(obs["joint_position"], float).reshape(2, 13)
    bases = np.asarray(obs["base_pose_world"], float).reshape(2, 7)
    cams = [robot_model.link_poses(joints[r], bases[r])["camera_center_link"][:3, 3] for r in (0, 1)]
    distance = min((np.linalg.norm(corners - c, axis=1).max() for c in cams))
    return float(np.clip(factor * distance / HEAD_F, lo, hi))


FUSE_BOX_H = ((-0.45, 0.45), (-0.4, 0.95), (0.03, 0.58))
SELF_RADIUS = 0.25
EXTRUDE_TOP = 0.6
EXTRUDE_STEP = 0.04


def extrude_low(cloud, top=EXTRUDE_TOP, step=EXTRUDE_STEP):
    low = cloud[cloud[:, 2] < top]
    if not len(low):
        return cloud
    zs = np.arange(0.03, top, step)
    cols = [np.c_[np.repeat(p[None, :2], int(np.sum(zs < p[2])), 0), zs[zs < p[2]]] for p in low]
    return np.vstack([cloud] + [c for c in cols if len(c)])


def point_tree(points):
    from scipy.spatial import cKDTree

    return cKDTree(np.unique(np.asarray(points, float), axis=0), compact_nodes=False, balanced_tree=False)


def head_manikin_voxels(obs, manikin_pose, robot_model, voxel=0.02):
    from geom import se2_apply, se2_inverse
    from perception import head_points_world, is_cloth

    pts, rgb = ([], [])
    for robot in (0, 1):
        p, c = head_points_world(obs, robot, stride=2)
        pts.append(p)
        rgb.append(c)
    pts, rgb = (np.concatenate(pts), np.concatenate(rgb))
    h = se2_apply(se2_inverse(manikin_pose), pts[:, :2])
    (x0, x1), (y0, y1), (z0, z1) = FUSE_BOX_H
    keep = (
        (h[:, 0] > x0)
        & (h[:, 0] < x1)
        & (h[:, 1] > y0)
        & (h[:, 1] < y1)
        & (pts[:, 2] > z0)
        & (pts[:, 2] < z1)
        & ~is_cloth(rgb)
    )
    pts, rgb = remove_robot_points(pts[keep], rgb[keep], robot_cloud(robot_model, obs))
    bases = np.asarray(obs["base_pose_world"], float).reshape(2, 7)[:, :2]
    pts = pts[np.linalg.norm(pts[:, None, :2] - bases[None], axis=2).min(1) > SELF_RADIUS]
    return np.unique(np.round(pts / voxel).astype(np.int64), axis=0)
