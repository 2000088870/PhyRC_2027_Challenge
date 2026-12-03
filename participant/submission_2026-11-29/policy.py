"""Two-robot shirt dressing controller: load_policy() adapter and the control loop."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import numpy as np
from dressing import measure_anatomy, overview_points_h
from environment import extrude_low, manikin_cloud, point_tree
from geom import DT, RATES, se2_apply, wrap
from kinematics import Stretch4
from motion import TaskController
from perception import ManikinPoseFilter
from plan import robot_state
from ctrl_util import tilt_of
from params import (
    DRESS_RADIUS,
    FUSE_EVERY,
    NAV_RADIUS,
    RECOVER_ACTION,
    REPLAY_TOL,
    SCAN_YAW,
    TILT_RESUME,
    TILT_STEPS,
    TILT_STOP,
    TILT_SUSTAINED,
)
from scene import SceneMixin
from skill_grasp import GraspMixin
from skill_carry import CarryMixin
from skill_dress import DressMixin
from skill_regrasp import RegraspMixin
from skill_step2 import Step2Mixin

CONTROLLER_MODULES = (
    "params",
    "demo035",
    "ctrl_util",
    "scene",
    "skill_grasp",
    "skill_carry",
    "skill_dress",
    "skill_regrasp",
    "skill_step2",
)


class ControlLoop(SceneMixin, GraspMixin, CarryMixin, DressMixin, RegraspMixin, Step2Mixin):

    def __init__(self, plan, log=print):
        self.plan, self.log = (plan, log)
        self.model = Stretch4()
        self.controller = TaskController(self.model)
        states, measure = (plan["states"], int(plan["measure_keyframe"]))
        near = np.linalg.norm(states[: measure + 1, :, :2] - states[measure, :, :2], axis=-1).max(1) < NAV_RADIUS
        self.nav_end = measure - int(np.argmin(near[::-1])) + 1 if not near.all() else 0
        from perception import MANIKIN_CENTER_H

        self.split = int(np.argmax(plan["frame"] == 1))
        grasp_k = int(plan["grasp_keyframe"])
        self.table_end = self.split - 1
        if self.split > grasp_k + 1:
            tips = self.model.fingertips(np.array(states, float)[grasp_k : self.split]).reshape(-1, 4, 3)
            ref = tips[-1]
            rc = ref[:, :2].mean(0)
            for i, q in enumerate(tips):
                a = q[:, :2] - q[:, :2].mean(0)
                u, _, vt = np.linalg.svd(a.T @ (ref[:, :2] - rc))
                rot = u @ np.diag([1.0, np.sign(np.linalg.det(u @ vt))]) @ vt
                if np.linalg.norm(np.c_[a @ rot + rc, q[:, 2]] - ref, axis=1).max() < REPLAY_TOL:
                    self.table_end = grasp_k + i
                    break
        centre = se2_apply(plan["manikin_pose"], MANIKIN_CENTER_H)
        close = np.linalg.norm(states[:, :, :2] - centre, axis=-1).max(1) < DRESS_RADIUS
        after = np.flatnonzero(close & (np.arange(len(states)) >= self.split))
        self.dress_start = int(after[0]) if len(after) else self.split
        self.stage_k = self.dress_start
        flip = self._demo_flip(plan, self.dress_start)
        if flip is not None:
            self.stage_k = flip
        self.sides = None
        self.reset()

    def reset(self):
        self.t, self.mode, self.k, self.wait, self.hold = (0, "INIT", 0, 0, 0)
        self.pose_filter = ManikinPoseFilter()
        self.shirt_hits, self.near_hits, self.geometry_hits, self.table_hits = ([], [], [], [])
        self.targets, self.shirt, self.geometry, self.table, self.measured = (None, None, None, None, False)
        self.tables, self.manikin, self.navigated, self.transited = ([], None, False, False)
        self.grasp, self.tilted, self.tilt_run = (None, [False, False], [0, 0])
        self.replay_missed = False
        self.anatomy, self.dress, self.carry, self.clearing, self.oriented = (None, None, None, None, False)
        self.info = [None, None]

    def _move(self, obs, robot, desired, contact=False, speed="normal"):
        tgt = np.asarray(obs["controller_target"], float)[robot]
        if not hasattr(self, "adm"):
            self.adm, self.cmd_prev = ([np.zeros((2, 6)), np.zeros((2, 6))], [None, None])
        prev = self.cmd_prev[robot]
        if prev is not None and prev[0] == self.t - 1:
            asked_j, got_j = (prev[2], tgt[:5] - prev[1])
            den = float(np.asarray(asked_j)[:2] @ np.asarray(asked_j)[:2])
            if not hasattr(self, "adm_now"):
                self.adm_now = [np.nan, np.nan]
            self.adm_now[robot] = (
                float(np.asarray(asked_j)[:2] @ np.asarray(got_j)[:2]) / den if den > 1e-12 else np.nan
            )
            self.adm[robot][0, :5] += asked_j * got_j
            self.adm[robot][1, :5] += asked_j * asked_j
            vb = prev[3]
            self.adm[robot][0, 5] += float(vb @ (tgt[6:9] * np.array([1.0, -1.0, 1.0])))
            self.adm[robot][1, 5] += float(vb @ vb)
        action, info = self.controller.step(
            np.asarray(obs["joint_position"], float)[robot],
            np.asarray(obs["controller_target"], float)[robot, :5],
            np.asarray(obs["base_pose_world"], float)[robot],
            desired,
            tables=self._all_tables(),
            contact=contact,
            others=self._others(obs, robot),
            manikin=self._manikin_near(obs, robot),
            speed=speed,
            base_twist=np.asarray(obs["base_twist_world"], float)[robot],
        )
        self.info[robot] = info
        a = np.clip(np.asarray(action, float), -1.0, 1.0)
        self.cmd_prev[robot] = (self.t, tgt[:5].copy(), a[3:8] * RATES[3:8] * DT, a[0:3] * RATES[0:3])
        return action

    def _goto_state(self, obs, target, action, speed="normal"):
        for robot in (0, 1):
            action[robot] = self._move(
                obs, robot, dict(joint_goal=(target[robot, :3], target[robot, 3:8])), speed=speed
            )
        return action

    def __call__(self, obs):
        action = np.asarray(self._step(obs), np.float32)
        tilt = tilt_of(np.asarray(obs["base_pose_world"], float)[:, 3:7])
        for robot in (0, 1):
            self.tilt_run[robot] = self.tilt_run[robot] + 1 if tilt[robot] > TILT_SUSTAINED else 0
            if not self.tilted[robot] and (tilt[robot] > TILT_STOP or self.tilt_run[robot] >= TILT_STEPS):
                self.tilted[robot] = True
            elif self.tilted[robot] and tilt[robot] < TILT_RESUME:
                self.tilted[robot] = False
            if self.tilted[robot]:
                action[robot, :8] = 0.0
                action[robot, 3], action[robot, 4] = (RECOVER_ACTION, -RECOVER_ACTION)
                if not (self.carry is not None and (not getattr(self, "transited", False))):
                    action[robot, 8] = -1.0
        return action

    def _step(self, obs):
        self.t += 1
        if self.manikin is not None and self.t % FUSE_EVERY == 0 and (self.pose_filter.pose is not None):
            self._fuse_manikin(obs)
        state = robot_state(obs["base_pose_world"], obs["joint_position"])
        action = np.zeros((2, 9))
        if self.mode == "INIT":
            pose = self.pose_filter.update(obs)
            found = self._look_for_shirt(obs)
            if pose is not None and self.t >= self.pose_filter.frames:
                cloud = manikin_cloud(obs, pose)
                self.manikin_raw = cloud
                self.manikin = (point_tree(extrude_low(cloud)), cloud[:, :2].mean(0))
                self._update_tables(obs, overview=True)
                try:
                    self.anatomy = measure_anatomy(overview_points_h(obs))
                except ValueError:
                    pass
                self.mode = "EXECUTE" if found else "SCAN"
                if found:
                    self._map_plan(pose, np.median(self.shirt_hits, 0))
            return action
        if self.mode == "SCAN":
            if self._look_for_shirt(obs):
                self._map_plan(self.pose_filter.pose, np.median(self.shirt_hits, 0))
                self.mode = "EXECUTE"
                return action
            target = state.copy()
            target[:, 2] = SCAN_YAW
            self._goto_state(obs, target, action)
            if np.abs(wrap(state[:, 2] - SCAN_YAW)).max() < 0.05 and self.t > 400:
                self._map_plan(self.pose_filter.pose, self.plan["shirt"])
                self.mode = "EXECUTE"
            return action
        if self.mode == "EXECUTE":
            self._update_table(obs)
            if self.t % 20 == 0 and (not self.measured):
                self._update_tables(obs)
            return self._execute(state, obs, action)
        return action


def load_policy(checkpoint, observation_space, action_space):
    path = Path(checkpoint) if checkpoint else ROOT / "checkpoint.npz"
    plan = dict(np.load(path, allow_pickle=False))
    loop = ControlLoop(plan, log=lambda message: None)

    class Policy:

        @property
        def done(self):
            return loop.mode == "DONE"

        def reset(self):
            loop.reset()

        def __call__(self, obs):
            try:
                action = loop(obs)
            except Exception as exc:
                import traceback

                traceback.print_exc()
                print(f"[ctrl] fallback to zero action: {exc!r}", flush=True)
                action = np.zeros((2, 9), np.float32)
            action = np.nan_to_num(np.asarray(action, np.float32), nan=0.0, posinf=0.0, neginf=0.0)
            return np.clip(action, -1.0, 1.0).reshape(2, 9)

    return Policy()
