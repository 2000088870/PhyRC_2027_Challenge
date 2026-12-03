"""Tables, manikin cloud and shirt measurement from the cameras."""

import formation
import numpy as np
from environment import (
    FUSE_BOX_H,
    detect_tables,
    edge_margin,
    environment_points,
    estimate_table,
    extrude_low,
    head_manikin_voxels,
    point_tree,
    remove_robot_points,
    robot_cloud,
)
from geom import OVERVIEW, OVERVIEW_F, OVERVIEW_OPTICAL_IN_H, backproject, se2_apply, se2_compose, se2_inverse
from perception import shirt_centroid, shirt_geometry
from params import (
    APPROACH_FINGER_CLEARANCE,
    APPROACH_TUBE_CLEARANCE,
    FINGER_BOTTOM_ABOVE_LIFT,
    FUSE_HITS,
    FUSE_RANGE,
    TABLE_SEARCH_RANGE,
    TUBE_BOTTOM_ABOVE_LIFT,
)


class SceneMixin:

    def _map_plan(self, manikin_pose, shirt, quiet=False):
        plan = self.plan
        targets = plan["states"].astype(np.float64).copy()
        table = plan["frame"] == 0
        targets[table, :, :2] += shirt[:2] - plan["shirt"][:2]
        relative = se2_compose(manikin_pose, se2_inverse(plan["manikin_pose"]))
        for i in np.flatnonzero(~table):
            for robot in (0, 1):
                targets[i, robot, :3] = se2_compose(relative, targets[i, robot, :3])
        safe_lift = float(plan["table_z"]) + max(
            APPROACH_TUBE_CLEARANCE - TUBE_BOTTOM_ABOVE_LIFT, APPROACH_FINGER_CLEARANCE - FINGER_BOTTOM_ABOVE_LIFT
        )
        approach = (np.arange(len(targets)) >= self.nav_end) & (np.arange(len(targets)) < int(plan["grasp_keyframe"]))
        targets[approach, :, 3] = np.maximum(targets[approach, :, 3], safe_lift)
        targets[approach, :, 4] = np.minimum(targets[approach, :, 4], 0.02)
        targets[approach, :, 5:] = 0.0
        self.targets, self.shirt = (targets, shirt)

    def _look_for_shirt(self, obs):
        centroid = shirt_centroid(obs, stride=4)
        if centroid is not None:
            self.shirt_hits.append(centroid)
        return len(self.shirt_hits) >= 3

    def _update_table(self, obs, force=False):
        if self.shirt is None or (self.measured and (not force)):
            return
        bases = np.asarray(obs["base_pose_world"], float)[:, :2]
        if not force and (self.t % 20 or np.linalg.norm(bases - self.shirt[:2], axis=1).min() > TABLE_SEARCH_RANGE):
            return
        table = estimate_table(obs, self.shirt[:2], self.model)
        if table is None:
            return
        self.table_hits = (self.table_hits + [table])[-5:]
        hits = self.table_hits
        self.table = dict(
            z=float(np.median([h["z"] for h in hits])),
            centre=np.median([h["centre"] for h in hits], 0),
            axes=hits[-1]["axes"],
            half=np.median([h["half"] for h in hits], 0),
        )
        self.table["margin"] = edge_margin(self.table, obs, self.model)

    def _all_tables(self):
        tables = [] if self.table is None else [self.table]
        for t in self.tables:
            if self.table is None or np.linalg.norm(t["centre"] - self.table["centre"]) > 0.4:
                tables.append(t)
        return tables

    def _update_tables(self, obs, overview=False):
        pts, rgb = environment_points(obs, self.model)
        if overview and self.pose_filter.pose is not None:
            p, c = backproject(
                obs["depth"][OVERVIEW],
                obs["depth_valid"][OVERVIEW],
                OVERVIEW_F,
                OVERVIEW_OPTICAL_IN_H,
                obs["rgb"][OVERVIEW],
            )
            p = np.c_[se2_apply(self.pose_filter.pose, p[:, :2]), p[:, 2]]
            p, c = remove_robot_points(p, c, robot_cloud(self.model, obs))
            pts, rgb = (np.concatenate([pts, p]), np.concatenate([rgb, c]))
        for found in detect_tables(pts, rgb):
            found["margin"] = edge_margin(found, obs, self.model)
            area = np.prod(found["half"])
            match = [i for i, t in enumerate(self.tables) if np.linalg.norm(t["centre"] - found["centre"]) < 0.4]
            if not match:
                self.tables.append(found)
            elif area > np.prod(self.tables[match[0]]["half"]):
                self.tables[match[0]] = found

    def _fuse_manikin(self, obs):
        bases = np.asarray(obs["base_pose_world"], float)[:, :2]
        if np.linalg.norm(bases - self.manikin[1], axis=1).min() > FUSE_RANGE:
            return
        hits = getattr(self, "fuse_hits", None)
        if hits is None:
            hits = self.fuse_hits = {}
            self.fused = set(map(tuple, np.round(self._manikin_raw() / 0.02).astype(np.int64)))
        new = []
        for v in map(tuple, head_manikin_voxels(obs, self.pose_filter.pose, self.model)):
            hits[v] = hits.get(v, 0) + 1
            if hits[v] == FUSE_HITS and v not in self.fused:
                self.fused.add(v)
                new.append(v)
        if new:
            cloud = np.vstack([self._manikin_raw(), np.array(new, float) * 0.02])
            self.manikin_raw = cloud
            self.manikin = (point_tree(extrude_low(cloud)), self.manikin[1])
            if len(new) >= 20:
                pass

    def _manikin_raw(self):
        return (
            getattr(self, "manikin_raw", None)
            if getattr(self, "manikin_raw", None) is not None
            else self.manikin[0].data
        )

    def _manikin_near(self, obs, robot):
        if self.manikin is None:
            return None
        base = np.asarray(obs["base_pose_world"], float)[robot, :2]
        return self.manikin[0] if np.linalg.norm(base - self.manikin[1]) < 1.6 else None

    def _others(self, obs, robot):
        other = 1 - robot
        bases = np.asarray(obs["base_pose_world"], float)[:, :2]
        if np.linalg.norm(bases[0] - bases[1]) > 1.6:
            return None
        return self.model.link_poses(
            np.asarray(obs["joint_position"], float)[other], np.asarray(obs["base_pose_world"], float)[other]
        )

    def _measure_shirt(self, obs):
        moving = (
            np.abs(np.asarray(obs["joint_velocity"])[:, 3:11]).max() > 0.02
            or np.abs(np.asarray(obs["base_twist_world"])).max() > 0.02
        )
        self.wait += 1
        if moving and self.wait < 40:
            return False
        centroid = shirt_centroid(obs, stride=2)
        if centroid is not None:
            self.near_hits.append(centroid)
            geometry = shirt_geometry(obs, centroid[:2])
            if geometry is not None:
                self.geometry_hits.append(geometry)
        if len(self.geometry_hits) < 5 and self.wait < 80:
            return False
        if self.near_hits:
            self._map_plan(self.pose_filter.pose, np.median(self.near_hits, 0), quiet=True)
        if self.geometry_hits:
            hits = self.geometry_hits
            self.geometry = dict(
                table_z=float(np.median([g["table_z"] for g in hits])),
                corners=np.median([g["corners"] for g in hits], 0),
                outward=np.median([g["outward"] for g in hits], 0),
                along=np.median([g["along"] for g in hits], 0),
            )
            for key in ("outward", "along"):
                self.geometry[key] /= np.linalg.norm(self.geometry[key])
            ah = [g["armhole"] for g in hits if g.get("armhole") is not None]
            self.geometry["armhole"] = np.median(ah, 0) if ah else None
        self.table_hits = []
        self._update_table(obs, force=True)
        if self.table is not None:
            pass
        self.measured, self.wait = (True, 0)
        return True

    def _unseen_low(self):
        (x0, x1), (y0, y1), (z0, z1) = FUSE_BOX_H
        g = np.stack(
            np.meshgrid(
                np.arange(x0, x1 + 1e-09, 0.05),
                np.arange(y0, y1 + 1e-09, 0.05),
                np.arange(z0, z1 + 1e-09, 0.05),
                indexing="ij",
            ),
            -1,
        ).reshape(-1, 3)
        return np.c_[se2_apply(self.pose_filter.pose, g[:, :2]), g[:, 2]]

    def _obstacles(self):
        cloud = None if self.manikin is None else self.manikin[0].data
        if cloud is not None and self.pose_filter.pose is not None:
            return formation.Obstacles(self._all_tables(), np.vstack([cloud, self._unseen_low()]))
        return formation.Obstacles(self._all_tables(), cloud)

    def _safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            return None
