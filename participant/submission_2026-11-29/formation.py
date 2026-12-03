"""formation.py"""

import heapq
import numpy as np
from environment import boxes_signed_distance, point_tree

CELL = 0.05
HEADINGS = 36
BASE_RADIUS = 0.3
TABLE_PAD = 0.13
HEM_RADIUS = 0.25
TIP_RADIUS = 0.15
TURN_COST = 0.4
MAX_EXPAND = 200000


def _rot(theta):
    return np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])


class Obstacles:

    def __init__(self, tables, manikin_points):
        self.tables = tables
        pts = np.asarray(manikin_points, float) if manikin_points is not None else np.zeros((0, 3))
        pts = pts[pts[:, 2] < 1.4] if len(pts) else pts
        self.manikin = point_tree(pts[:, :2]) if len(pts) else None

    def clearance(self, xy):
        xy = np.atleast_2d(xy)
        d = np.full(len(xy), 9.0)
        if self.tables:
            d = np.minimum(d, boxes_signed_distance(np.c_[xy, np.full(len(xy), 0.3)], self.tables) - TABLE_PAD)
        if self.manikin is not None:
            d = np.minimum(d, self.manikin.query(xy)[0])
        return d


def footprint(m, theta, offsets):
    return np.vstack([m + offsets @ _rot(theta).T, m])


def radii(offsets):
    return np.r_[BASE_RADIUS, BASE_RADIUS, np.full(len(offsets) - 2, TIP_RADIUS), HEM_RADIUS]


def margin(obstacles, m, theta, offsets):
    return float((obstacles.clearance(footprint(m, theta, offsets)) - radii(offsets)).min())


def plan(obstacles, start, goal, offsets, goal_tol=0.1, slack=0.0):
    start = np.asarray(start, float)
    goal = np.asarray(goal, float)
    k0 = int(round(start[2] / (2 * np.pi / HEADINGS))) % HEADINGS
    kg = int(round(goal[2] / (2 * np.pi / HEADINGS))) % HEADINGS
    origin = start[:2]

    def pose(node):
        i, j, k = node
        return (origin + CELL * np.array([i, j]), k * 2 * np.pi / HEADINGS)

    floor = (
        min(0.0, margin(obstacles, start[:2], start[2], offsets), margin(obstacles, goal[:2], goal[2], offsets)) - slack
    )
    gi = np.round((goal[:2] - origin) / CELL).astype(int)
    goal_node = (int(gi[0]), int(gi[1]), kg)

    def h(node):
        m, _ = pose(node)
        dk = min((node[2] - kg) % HEADINGS, (kg - node[2]) % HEADINGS) * 2 * np.pi / HEADINGS
        return float(np.linalg.norm(m - goal[:2])) + TURN_COST * dk

    moves = [(di, dj, 0) for di in (-1, 0, 1) for dj in (-1, 0, 1) if di or dj] + [(0, 0, 1), (0, 0, -1)]
    start_node = (0, 0, k0)
    best = {start_node: 0.0}
    parent = {start_node: None}
    heap = [(h(start_node), 0.0, start_node)]
    seen = 0
    ok_cache = {}
    while heap and seen < MAX_EXPAND:
        _, g, node = heapq.heappop(heap)
        if g > best.get(node, np.inf):
            continue
        seen += 1
        if (
            abs(node[0] - goal_node[0]) * CELL <= goal_tol
            and abs(node[1] - goal_node[1]) * CELL <= goal_tol
            and (node[2] == kg)
        ):
            path = []
            while node is not None:
                path.append(pose(node))
                node = parent[node]
            return path[::-1]
        neighbours = [(node[0] + di, node[1] + dj, (node[2] + dk) % HEADINGS) for di, dj, dk in moves]
        todo = [n for n in neighbours if n not in ok_cache]
        if todo:
            discs = np.vstack([footprint(*pose(n), offsets) for n in todo])
            margins = (obstacles.clearance(discs).reshape(len(todo), -1) - radii(offsets)).min(1)
            ok_cache.update(((n, float(v) >= floor - 1e-06) for n, v in zip(todo, margins)))
        for (di, dj, dk), nxt in zip(moves, neighbours):
            if not ok_cache[nxt]:
                continue
            step = CELL * np.hypot(di, dj) + TURN_COST * abs(dk) * 2 * np.pi / HEADINGS
            ng = g + step
            if ng < best.get(nxt, np.inf):
                best[nxt] = ng
                parent[nxt] = node
                heapq.heappush(heap, (ng + h(nxt), ng, nxt))
    return None


def best_spot(obstacles, tips, spread_offsets, distances=(0.0, 0.4, 0.7, 1.0, 1.3, 1.6), headings=24):
    mid = tips[:, :2].mean(0)
    here = np.vstack([mid + spread_offsets, mid])
    best, best_score = (np.zeros(2), -np.inf)
    for d in distances:
        for a in np.linspace(0, 2 * np.pi, headings, endpoint=False) if d > 0 else [0.0]:
            shift = d * np.array([np.cos(a), np.sin(a)])
            bases = mid + shift + spread_offsets
            ring = np.vstack(
                [
                    b + 0.75 * np.c_[np.cos(t), np.sin(t)]
                    for b in bases
                    for t in [np.linspace(0, 2 * np.pi, 16, endpoint=False)]
                ]
            )
            sweep = float(obstacles.clearance(np.vstack([ring, bases, mid + shift])).min())
            way = np.vstack([here + f * shift for f in np.linspace(0, 1, 8)])
            go = float((obstacles.clearance(way) - BASE_RADIUS).min())
            start = float((obstacles.clearance(here) - BASE_RADIUS).min())
            if go < min(start, 0.0) - 0.02:
                continue
            score = sweep - 0.05 * d
            if score > best_score:
                best, best_score = (shift, score)
    return (best, best_score)
