"""Grasp skill."""

import numpy as np
from geom import se2_apply, se2_inverse, wrap
from motion import ARM_RANGE, LIFT_RANGE, SETPOINT_HI, SETPOINT_LO
from perception import cloth_points, cloth_top_near, tip_point
from params import (
    FLAT_CLOTH,
    FLAT_CLOTH_MAX,
    GRASP_HOLD_STEPS,
    GRASP_TRIES,
    GRASP_WRIST,
    GRIP_ALONG,
    HOVER_ABOVE,
    LIFT_FOLLOW,
    LIFT_TEST,
    PHASE_TIMEOUT,
    PINCH_ABOVE_CLOTH,
    PINCH_INSET,
    REPLAY_TOL,
    REPLAY_WAIT,
    RETRY_STEP,
    TIP_SPEED,
    TIP_SPEED_SLOW,
    TIP_TOL,
)


class GraspMixin:

    def _demo_plus_first(self):
        xy = se2_apply(se2_inverse(self.plan["manikin_pose"]), self.plan["states"][self.dress_start, :, :2])
        return bool(xy[0, 0] > xy[1, 0])

    @staticmethod
    def _demo_flip(plan, start):
        states = plan["states"]
        xy = np.stack([se2_apply(se2_inverse(plan["manikin_pose"]), states[:, r, :2]) for r in (0, 1)], 1)
        order = np.sign(xy[:, 1, 0] - xy[:, 0, 0])
        aligned = (np.abs(wrap(states[:, 0, 2] - states[:, 1, 2])) < np.radians(30)) & (
            np.abs(wrap(states[:, :, 2] - states[start, :, 2])) < np.radians(45)
        ).all(1)
        done = np.flatnonzero((order != order[start]) & aligned & (np.arange(len(states)) > start))
        return int(done[0]) if len(done) else None

    def _tip(self, obs, robot, goal, hold, speed, contact, point="mid"):
        action = np.zeros((2, 9))
        action[robot] = self._move(
            obs,
            robot,
            dict(tip_goal=(goal, hold, speed, point)),
            contact=contact,
            speed="fine" if contact else "normal",
        )
        return (action, float(np.linalg.norm(goal - tip_point(obs, robot, point))))

    def _guarded(self, g, obs, robot, err, point):
        z = tip_point(obs, robot, point)[2]
        g["z_hist"].append(z)
        stalled = len(g["z_hist"]) > 8 and g["z_hist"][-9] - z < 0.002 and (g["goal"][2] < z - 0.004)
        return stalled or err < TIP_TOL or self.wait >= PHASE_TIMEOUT

    def _grasp_skill(self, state, obs, action, k):
        geo = self.geometry
        if self.grasp is None:
            if geo is None:
                action[:, 8] = 1.0
                self.hold, self.k = (GRASP_HOLD_STEPS, k + 1)
                return action
            self.grasp = dict(queue=[int(r) for r in self.plan["grasp_order"]], tries=0, phase="start")
        g = self.grasp
        if not g["queue"]:
            self._rebase_after_grasp(state, k)
            self.grasp, self.k, self.wait = (None, k + 1, 0)
            return action
        robot = g["queue"][0]
        table_z, out = (geo["table_z"], geo["outward"])
        self.wait += 1
        if g["phase"] == "start":
            inward_along = geo["along"] if robot == 0 else -geo["along"]
            along = GRIP_ALONG + g["tries"] * RETRY_STEP
            xy = geo["corners"][robot] + along * inward_along - PINCH_INSET * out
            surface = cloth_top_near(cloth_points(obs, robot), xy)
            if surface is None or surface > table_z + FLAT_CLOTH_MAX:
                surface = table_z + FLAT_CLOTH
            g.update(
                hold=(state[robot, 2], np.array(GRASP_WRIST, float)),
                surface=surface,
                pinch=np.r_[xy, surface + PINCH_ABOVE_CLOTH],
                phase="hover",
                z_hist=[],
            )
            g["goal"] = g["pinch"] + np.array([0, 0, HOVER_ABOVE])
            self.wait = 0
        if g["phase"] == "hover":
            move, err = self._tip(obs, robot, g["goal"], g["hold"], TIP_SPEED, contact=True)
            if err > TIP_TOL and self.wait < PHASE_TIMEOUT:
                return move
            g.update(phase="down", goal=g["pinch"].copy(), z_hist=[])
            self.wait = 0
            return move
        if g["phase"] == "down":
            move, err = self._tip(obs, robot, g["goal"], g["hold"], TIP_SPEED_SLOW, contact=True)
            if not self._guarded(g, obs, robot, err, "mid"):
                return move
            tip = tip_point(obs, robot, "mid")
            action[robot, 8] = 1.0
            g["phase"], self.wait, self.hold = ("lift", 0, GRASP_HOLD_STEPS)
            return action
        if g["phase"] == "lift":
            if self.wait == 1:
                g["goal"] = tip_point(obs, robot, "mid") + np.array([0, 0, LIFT_TEST])
            move, err = self._tip(obs, robot, g["goal"], g["hold"], TIP_SPEED_SLOW, contact=True)
            if err > TIP_TOL and self.wait < PHASE_TIMEOUT // 2:
                return move
            g["phase"], self.wait = ("verify", 0)
            return action
        if g["phase"] == "verify":
            if self.wait < 6:
                return action
            tip = tip_point(obs, robot, "mid")
            top = cloth_top_near(cloth_points(obs, robot), tip[:2], 0.04)
            rise = top - g["surface"] if top is not None else 0.0
            held = rise >= LIFT_FOLLOW
            if held:
                g["queue"].pop(0)
                g.update(tries=0, phase="start")
                return action
            action[robot, 8] = -1.0
            self.hold = 12
            return self._retry(g, robot, action, "lift test failed")
        return action

    def _replay_grasp(self, state, obs, action, k):
        geo, plan = (self.geometry, self.plan)
        mid, grip = (plan["grasp_path_mid"], plan["grasp_path_grip"])
        if self.grasp is None:
            self.grasp = dict(i=0, wait=0)
        g = self.grasp
        i = g["i"]
        along, out = (geo["along"], geo["outward"])
        heading = float(np.arctan2(out[1], out[0]))
        if i >= len(mid):
            last = len(mid) - 1
            holds = [
                (heading + float(plan["grasp_path_yaw"][last, r]), np.asarray(plan["grasp_path_wrist"][last, r], float))
                for r in (0, 1)
            ]
            return self._replay_lift_test(state, obs, action, k, g, holds)
        errors = []
        anchor = plan["grasp_anchor"] if "grasp_anchor" in plan else (0, 0)

        def goal_of(j, r):
            a, o, dz = mid[j, r]
            corner, sign = (geo["corners"][1], -1.0) if int(anchor[r]) == 1 else (geo["corners"][0], 1.0)
            return np.r_[corner + sign * a * along + o * out, geo["table_z"] + dz]

        tips_now = [tip_point(obs, r) for r in (0, 1)]
        while (
            i + 1 < len(mid)
            and (not grip[i].any())
            and all((np.linalg.norm(goal_of(i, r) - tips_now[r]) <= REPLAY_TOL for r in (0, 1)))
        ):
            i += 1
        if i != g["i"]:
            g.update(i=i, wait=0)
        for r in (0, 1):
            goal = goal_of(i, r)
            hold = (heading + float(plan["grasp_path_yaw"][i, r]), np.asarray(plan["grasp_path_wrist"][i, r], float))
            action[r] = self._move(obs, r, dict(tip_goal=(goal, hold, TIP_SPEED)), contact=True, speed="fine")
            action[r, 8] = 0.0
            errors.append(float(np.linalg.norm(goal - tip_point(obs, r))))
        g["wait"] += 1
        if max(errors) > REPLAY_TOL and g["wait"] < REPLAY_WAIT:
            return action
        if grip[i].any():
            action[:, 8] = grip[i]
            self.hold = GRASP_HOLD_STEPS if (grip[i] == 1).any() else 12
        g.update(i=i + 1, wait=0)
        return action

    def _replay_lift_test(self, state, obs, action, k, g, holds):
        t = g.setdefault("test", dict(phase="lift", wait=0))
        if t["phase"] == "lift" and t["wait"] == 0:
            t["start"] = [tip_point(obs, r, "mid") for r in (0, 1)]
            t["base"] = [cloth_top_near(cloth_points(obs, r), t["start"][r][:2], 0.04) for r in (0, 1)]
        t["wait"] += 1
        goals = [t["start"][r] + np.array([0, 0, LIFT_TEST if t["phase"] == "lift" else 0.0]) for r in (0, 1)]
        if t["phase"] in ("lift", "lower"):
            errors = []
            for r in (0, 1):
                action[r] = self._move(
                    obs, r, dict(tip_goal=(goals[r], holds[r], TIP_SPEED_SLOW)), contact=True, speed="fine"
                )
                action[r, 8] = 0.0
                errors.append(float(np.linalg.norm(goals[r] - tip_point(obs, r, "mid"))))
            if max(errors) > TIP_TOL and t["wait"] < PHASE_TIMEOUT // 2:
                return action
            if t["phase"] == "lower":
                return self._replay_grasp_done(state, k, t)
            t["phase"], t["wait"] = ("verify", 0)
            return action
        if t["wait"] < 6:
            return action
        t["held"] = []
        for r in (0, 1):
            tip = tip_point(obs, r, "mid")
            top = cloth_top_near(cloth_points(obs, r), tip[:2], 0.04)
            base = t["base"][r] if t["base"][r] is not None else self.geometry["table_z"] + FLAT_CLOTH
            rise = top - base if top is not None else 0.0
            t["held"].append(bool(rise >= LIFT_FOLLOW))
        t["phase"], t["wait"] = ("lower", 0)
        return action

    def _replay_grasp_done(self, state, k, t):
        missed = [r for r in (0, 1) if not t["held"][r]]
        if not missed:
            self._rebase_after_grasp(state, k)
            self.grasp, self.k, self.wait = (None, k + 1, 0)
            return np.zeros((2, 9))
        action = np.zeros((2, 9))
        action[missed, 8] = -1.0
        self.replay_missed, self.hold, self.wait = (True, 12, 0)
        self.grasp = dict(queue=missed, tries=0, phase="start")
        return action

    def _retry(self, g, robot, action, why):
        g["tries"] += 1
        if g["tries"] >= GRASP_TRIES:
            g["queue"].pop(0)
            g.update(tries=0)
        g["phase"], self.wait = ("start", 0)
        return action

    def _rebase_after_grasp(self, state, k):
        split = int(np.argmax(self.plan["frame"] == 1)) or len(self.targets)
        delta = state - self.targets[k]
        wrist = self.targets[k:, :, 5:] + delta[:, 5:]
        for shift in (2 * np.pi, -2 * np.pi):
            out = (wrist < SETPOINT_LO[2:]) | (wrist > SETPOINT_HI[2:])
            moved = wrist + shift
            fits = out & (moved >= SETPOINT_LO[2:]) & (moved <= SETPOINT_HI[2:])
            wrist[fits] = moved[fits]
        self.targets[k:, :, 5:] = np.clip(wrist, SETPOINT_LO[2:], SETPOINT_HI[2:])
        delta[:, 2], delta[:, 5:] = (0.0, 0.0)
        self.targets[k:split] += delta
        self.targets[k:split, :, 3] = np.clip(self.targets[k:split, :, 3], *LIFT_RANGE)
        self.targets[k:split, :, 4] = np.clip(self.targets[k:split, :, 4], *ARM_RANGE)
