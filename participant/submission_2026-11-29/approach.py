"""approach.py"""

import numpy as np
from kinematics import FINGER_LINKS
from motion import (
    BODY_LINKS,
    CLEARANCE,
    LIFT_RANGE,
    MANIKIN_CLEARANCE,
    TABLE_MARGIN,
    TUBE_LINKS,
    WRIST_LINKS,
    fingertip_point,
    joints_from_setpoint,
)

FIELD_RES = 0.02
STRIDE = 3
CELL = STRIDE * FIELD_RES
HEADING_STEP = np.radians(10)
HEADING_SPAN = np.radians(60)
RADIUS = 1.6
VOXEL = 0.04
APPROACH_MARGIN = 0.02
SOFT = 0.1
SOFT_WEIGHT = 2.0
TURN_COST = 0.4
ZMAX = 1.5
GROUPS = (("tube", TUBE_LINKS), ("wrist", WRIST_LINKS), ("fingers", FINGER_LINKS), ("body", BODY_LINKS))


def _rot(theta):
    return np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])


def hem_pose(tips):
    d = tips[1, :2] - tips[0, :2]
    return (tips[:, :2].mean(0), float(np.arctan2(d[1], d[0])))


def base_pose7(x, y, yaw, z=0.0):
    return np.array([x, y, z, np.cos(yaw / 2), 0.0, 0.0, np.sin(yaw / 2)])


def place(model, joints, setpoint, yaw, tip, z=0.0):
    sp = np.array(setpoint, float)
    xy = np.zeros(2)
    for _ in range(3):
        poses = model.link_poses(joints_from_setpoint(joints, sp), base_pose7(*xy, yaw, z))
        err = tip - fingertip_point(poses, "mid")
        xy = xy + err[:2]
        sp[0] = float(np.clip(sp[0] + err[2], *LIFT_RANGE))
    poses = model.link_poses(joints_from_setpoint(joints, sp), base_pose7(*xy, yaw, z))
    return (np.r_[xy, yaw, sp], poses)


def base_xy(poses):
    return poses["base_link"][:2, 3].copy()


def _thin(points):
    keys = np.round(points / VOXEL).astype(np.int64)
    _, idx = np.unique(keys, axis=0, return_index=True)
    return points[np.sort(idx)]


class Footprint:
    PAD = (VOXEL / 2 + FIELD_RES) * np.sqrt(3) + APPROACH_MARGIN

    def __init__(self, model, poses, tips):
        mid, th = hem_pose(tips)
        R = _rot(th)
        local, thr_m, thr_t = ([], [], [])
        for poses_r in poses:
            for name, links in GROUPS:
                by_link = model.collision_points(poses_r, links)
                if not by_link:
                    continue
                p = _thin(np.concatenate(list(by_link.values())))
                p = p[p[:, 2] < ZMAX]
                local.append(np.c_[(p[:, :2] - mid) @ R, p[:, 2]])
                thr_m += [MANIKIN_CLEARANCE["m_" + name]] * len(p)
                thr_t += [CLEARANCE[name]] * len(p)
        self.local = np.concatenate(local)
        self.thr_m = np.array(thr_m) + self.PAD
        self.thr_t = np.array(thr_t) + self.PAD
        self.reach = float(np.linalg.norm(self.local[:, :2], axis=1).max())

    def world(self, m, th):
        return np.c_[np.asarray(m) + self.local[:, :2] @ _rot(th).T, self.local[:, 2]]


class Field:
    CUTOFF = 0.45

    def __init__(self, tables, manikin_points, centre, half, table_cache=None):
        from scipy.ndimage import distance_transform_edt

        self.n = int(round(half / FIELD_RES))
        self.lo = np.r_[np.asarray(centre, float) - self.n * FIELD_RES, 0.0]
        nz = int(ZMAX / FIELD_RES) + 1
        self.shape = (2 * self.n + 1, 2 * self.n + 1, nz)
        grow = int(np.ceil(self.CUTOFF / FIELD_RES))
        zfirst = (self.shape[2], self.shape[0], self.shape[1])
        self.dm = np.full(zfirst, 9.0, np.float32)
        if manikin_points is not None and len(manikin_points):
            idx = np.round((np.asarray(manikin_points, float) - self.lo) / FIELD_RES).astype(int)
            idx[:, 2] = np.clip(idx[:, 2], 0, self.shape[2] - 1)
            idx = idx[((idx >= 0) & (idx < self.shape)).all(1)]
            if len(idx):
                lo = np.maximum(idx.min(0) - grow, 0)
                hi = np.minimum(idx.max(0) + grow + 1, self.shape)
                occ = np.zeros((hi - lo)[[2, 0, 1]], bool)
                occ[tuple((idx - lo)[:, [2, 0, 1]].T)] = True
                self.dm[lo[2] : hi[2], lo[0] : hi[0], lo[1] : hi[1]] = distance_transform_edt(~occ, sampling=FIELD_RES)
        key = (tuple(np.round(self.lo, 3)), self.shape, len(tables or ()))
        if table_cache is not None and table_cache.get("key") == key:
            self.dt = table_cache["dt"]
            return
        self.dt = np.full(zfirst, 9.0, np.float32)
        gz = FIELD_RES * np.arange(nz)
        for t in tables or ():
            corners = t["centre"] + np.array(
                [
                    sx * t["axes"][0] * t["half"][0] + sy * t["axes"][1] * t["half"][1]
                    for sx in (-1, 1)
                    for sy in (-1, 1)
                ]
            )
            lo = np.maximum(np.floor((corners.min(0) - self.lo[:2]) / FIELD_RES).astype(int) - grow, 0)
            hi = np.minimum(np.ceil((corners.max(0) - self.lo[:2]) / FIELD_RES).astype(int) + grow + 1, self.shape[:2])
            if (hi <= lo).any():
                continue
            gx = self.lo[0] + FIELD_RES * np.arange(lo[0], hi[0])
            gy = self.lo[1] + FIELD_RES * np.arange(lo[1], hi[1])
            xy = np.stack(np.meshgrid(gx, gy, indexing="ij"), -1)
            q = np.abs((xy - t["centre"]) @ t["axes"].T) - t["half"]
            qz = np.abs(gz - t["z"] / 2) - t["z"] / 2
            qx, qy, qz = (q[None, ..., 0], q[None, ..., 1], qz[:, None, None])
            out = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2 + np.maximum(qz, 0) ** 2)
            ins = np.minimum(np.maximum(np.maximum(qx, qy), qz), 0)
            box = self.dt[:, lo[0] : hi[0], lo[1] : hi[1]]
            np.minimum(box, (out + ins - t.get("margin", TABLE_MARGIN)).astype(np.float32), out=box)
        if table_cache is not None:
            table_cache.update(key=key, dt=self.dt)

    def lookup(self, pts):
        idx = np.round((pts - self.lo) / FIELD_RES).astype(int)
        ok = ((idx >= 0) & (idx < self.shape)).all(1)
        dm, dt = (np.full(len(pts), 9.0), np.full(len(pts), 9.0))
        zxy = tuple(idx[ok][:, [2, 0, 1]].T)
        dm[ok], dt[ok] = (self.dm[zxy], self.dt[zxy])
        return (dm, dt)


def margins_at(foot, field, m, th):
    dm, dt = field.lookup(foot.world(m, th))
    return float(np.minimum(dm - foot.thr_m, dt - foot.thr_t).min())


def funnel(foot, target, tables, manikin_points, radius=RADIUS, cache=None):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    m0, th0 = (np.asarray(target[0], float), float(target[1]))
    ri = int(radius / CELL)
    nk = int(round(HEADING_SPAN / HEADING_STEP))
    field = Field(tables, manikin_points, m0, radius + foot.reach + 0.1, cache)
    c0 = field.n
    I = 2 * ri + 1
    K = 2 * nk + 1
    margin = np.full((I, I, K), -9.0)
    pairs, group = np.unique(np.c_[foot.thr_m, foot.thr_t], axis=0, return_inverse=True)
    comb = [np.minimum(field.dm - np.float32(tm), field.dt - np.float32(tt)) for tm, tt in pairs]
    iz = np.clip(np.round(foot.local[:, 2] / FIELD_RES).astype(int), 0, field.shape[2] - 1)
    span = 2 * STRIDE * ri + 1
    for kk in range(K):
        th = th0 + (kk - nk) * HEADING_STEP
        d = np.round(foot.local[:, :2] @ _rot(th).T / FIELD_RES).astype(int)
        reads = np.unique(np.c_[group, iz, d], axis=0)
        g = np.full((I, I), 9.0, np.float32)
        for gi, z, dx, dy in reads:
            x0, y0 = (c0 + dx - STRIDE * ri, c0 + dy - STRIDE * ri)
            np.minimum(g, comb[gi][z, x0 : x0 + span : STRIDE, y0 : y0 + span : STRIDE], out=g)
        margin[:, :, kk] = g
    ii, jj = np.meshgrid(np.arange(I) - ri, np.arange(I) - ri, indexing="ij")
    inside = (ii**2 + jj**2 <= ri**2)[..., None]
    floor = min(0.0, float(margin[ri, ri, nk]))
    ok = inside & (margin >= floor - 1e-06)
    ok[ri, ri, nk] = True
    flat = np.arange(I * I * K).reshape(I, I, K)
    rows, cols, w = ([], [], [])
    for di, dj, dk in [(1, 0, 0), (0, 1, 0), (1, 1, 0), (1, -1, 0), (0, 0, 1)]:
        a = (slice(max(0, -di), I - max(0, di)), slice(max(0, -dj), I - max(0, dj)), slice(0, K - dk))
        b = (slice(max(0, di), I + min(0, di) or None), slice(max(0, dj), I + min(0, dj) or None), slice(dk, K))
        both = ok[a] & ok[b]
        step = CELL * np.hypot(di, dj) + TURN_COST * HEADING_STEP * dk
        tight = np.maximum(0.0, (SOFT - np.minimum(margin[a], margin[b])) / SOFT)
        rows.append(flat[a][both])
        cols.append(flat[b][both])
        w.append((step * (1.0 + SOFT_WEIGHT * tight))[both])
    rows, cols, w = (np.concatenate(rows), np.concatenate(cols), np.concatenate(w))
    graph = coo_matrix((w, (rows, cols)), shape=(flat.size, flat.size)).tocsr()
    cost, pred = dijkstra(graph, directed=False, indices=int(flat[ri, ri, nk]), return_predecessors=True)

    def pose(i, j, k):
        return (m0 + CELL * np.array([i - ri, j - ri]), th0 + (k - nk) * HEADING_STEP)

    return dict(
        cost=cost.reshape(I, I, K),
        margin=margin,
        pred=pred,
        pose=pose,
        floor=floor,
        target=(m0, th0),
        field=field,
        shape=(I, I, K),
        centre=(ri, ri, nk),
    )


def path_from(f, node):
    shape = f["shape"]
    n = int(np.ravel_multi_index(node, shape))
    out = []
    while n >= 0:
        out.append(f["pose"](*np.unravel_index(n, shape)))
        n = int(f["pred"][n])
    out[-1] = f["target"]
    return (np.array([m for m, _ in out]), np.array([th for _, th in out]))


def nearest_node(f, m, th):
    I, _, K = f["shape"]
    ri, _, nk = f["centre"]
    reach = np.argwhere(np.isfinite(f["cost"]))
    dm = (np.asarray(m) - f["target"][0]) / CELL + ri
    dk = np.angle(np.exp(1j * (th - f["target"][1]))) / HEADING_STEP + nk
    dist = np.hypot(reach[:, 0] - dm[0], reach[:, 1] - dm[1]) * CELL + TURN_COST * HEADING_STEP * np.abs(
        reach[:, 2] - dk
    )
    i = int(np.argmin(dist))
    return (float(dist[i]), tuple((int(v) for v in reach[i])))
