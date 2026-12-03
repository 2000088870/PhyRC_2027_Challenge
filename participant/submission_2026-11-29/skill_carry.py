"""Carry skill."""

import approach
import formation
import numpy as np
from environment import boxes_signed_distance
from geom import wrap
from motion import fingertip_point, joints_from_setpoint
from perception import tip_point
from ctrl_util import distance_to, move_profile, path_carrot, spin_carrot, spin_profile, tip_error, tracking_error
from params import (
    APPROACH_DIST_WEIGHT,
    APPROACH_MIN,
    CARROT_TOL,
    CARRY_FRONT,
    CARRY_HINT_WEIGHT,
    CARRY_LAG_GAIN,
    CARRY_LAG_MAX,
    CARRY_REPLANS,
    CARRY_SETTLE,
    CARRY_SPEED,
    CARRY_STALL,
    CARRY_TIMEOUT,
    CARRY_YAW_RATE,
    CARRY_YAW_TOL,
    DRESS_CATCH_UP,
    GRASP_HOLD_STEPS,
    LOOKAHEAD,
    MAX_WAIT_STEPS,
    NAV_TIMEOUT,
    NAV_TOL,
    ORBIT_CLEARANCE,
    PHASE_TIMEOUT,
    PLAN_SLACK,
    PROGRESS_WINDOW,
    REPLAY_DEMO_GRASP,
    REPLAY_TOL,
    SQUARE_ANGLE,
    SQUARE_TOE,
    STAGE_CLEAR,
    STALL_STEPS,
    WAYPOINT_TOL,
)


class CarryMixin:

    def _navigate(self, state, obs, action, goal_k, carry):
        goal = self.targets[goal_k].copy()
        if carry:
            if self.wait == 0:
                self.carry_joints = state[:, 3:].copy()
            goal[:, 3:] = self.carry_joints
        else:
            goal[:, 4] = 0.0
        self.wait += 1
        err = tracking_error(state, goal)
        if (np.abs(err[:, :3]) < NAV_TOL).all() or self.wait > NAV_TIMEOUT:
            self.k, self.wait = (goal_k, 0)
            return (action, True)
        return (self._goto_state(obs, goal, action), False)

    def _execute(self, state, obs, action):
        if not self.navigated and self.k < self.nav_end:
            action, self.navigated = self._navigate(state, obs, action, self.nav_end, carry=False)
            return action
        self.navigated = True
        if not self.transited and self.split <= self.k < self.dress_start:
            action, self.transited = self._carry_skill(state, obs, action)
            return action
        if self.transited and self.k >= self.stage_k and (self.anatomy is not None):
            return self._dress_skill(state, obs, action)
        last = len(self.targets) - 1
        if not self.measured and self.k >= int(self.plan["measure_keyframe"]):
            if not self._measure_shirt(obs):
                return action
        if self.hold > 0:
            self.hold -= 1
            return action
        k = self.k
        grasp_k = int(self.plan["grasp_keyframe"])
        if self.measured and int(self.plan["measure_keyframe"]) <= k < grasp_k:
            k = self.k = grasp_k
        if k == grasp_k:
            if (
                REPLAY_DEMO_GRASP
                and (not self.replay_missed)
                and ("grasp_path_mid" in self.plan)
                and (self.geometry is not None)
            ):
                return self._replay_grasp(state, obs, action, k)
            return self._grasp_skill(state, obs, action, k)
        grip = self.plan["grip"][k]
        if grip.any():
            speed = np.abs(np.asarray(obs["joint_velocity"])[:, 3:11]).max()
            settled = tip_error(state, self.targets[k]) < REPLAY_TOL and speed < 0.05
            if settled or self.wait > MAX_WAIT_STEPS:
                action[:, 8] = grip
                self.hold = GRASP_HOLD_STEPS if (grip == 1).any() else 0
                self.k, self.wait = (min(k + 1, last), 0)
                if k == last:
                    self.mode = "DONE"
                return action
            self.wait += 1
            return self._goto_state(obs, self.targets[k], action)
        window_end = min(k + PROGRESS_WINDOW, last)
        upcoming = np.flatnonzero(
            self.plan["grip"][k + 1 : window_end + 1].any(1) | (np.arange(k + 1, window_end + 1) == grasp_k)
        )
        stop = k + 1 + int(upcoming[0]) if len(upcoming) else window_end
        if not self.transited and k < self.split:
            stop = min(stop, self.split - 1)
        if self.transited and self.anatomy is not None:
            stop = min(stop, self.stage_k)
        if k == stop and distance_to(state, self.targets[k]) < 1:
            k = self.k = k + 1
            self.wait = 0
            return action
        distance = [distance_to(state, self.targets[i]) for i in range(k, stop + 1)]
        nearest = k + int(np.argmin(distance))
        if nearest > k and distance[nearest - k] < 1.5 or distance[0] < 1:
            k = self.k = max(nearest, k + (distance[0] < 1))
            self.wait = 0
        else:
            self.wait += 1
            if self.wait > MAX_WAIT_STEPS:
                if not self.transited and self.table_end <= k < self.split - 1:
                    k = self.k = self.split
                else:
                    k = self.k = k + 1
                self.wait = 0
        if k > last:
            self.mode = "DONE"
            return action
        if k == grasp_k:
            return action
        lead = min(k + LOOKAHEAD, stop if stop != grasp_k else stop - 1)
        return self._goto_state(obs, self.targets[lead], action)

    def _state_tip(self, s, joints, z):
        q = joints_from_setpoint(joints, s[3:8])
        pose = np.array([s[0], s[1], z, np.cos(s[2] / 2), 0.0, 0.0, np.sin(s[2] / 2)])
        return fingertip_point(self.model.link_poses(q, pose), "mid")

    def _carry_skill(self, state, obs, action):
        tips = np.array([tip_point(obs, r) for r in (0, 1)])
        c = getattr(self, "carry", None)
        goal = self.targets[self.dress_start]
        if c is None:
            if self.anatomy is not None and (not self.oriented):
                return (self._clear_table(state, obs, action), False)
            spin, path, appr = (0.0, None, None)
            joints = np.asarray(obs["joint_position"], float)
            z = np.asarray(obs["base_pose_world"], float)[:, 2]
            b = np.array([self._state_tip(goal[r], joints[r], z[r]) for r in (0, 1)])
            yaw_goal, wrist_goal = (goal[:, 2], goal[:, 5:8])
            legs = [b]
            if self.anatomy is not None:
                H = self.pose_filter.pose
                ahead = CARRY_FRONT * np.array([np.sin(H[2]), -np.cos(H[2])])
                if self.stage_k > self.dress_start:
                    self.dress = None
                else:
                    plus_first = self._demo_plus_first()
                    d = self._dress_setup(obs, tips, at_table=True, plus_first=plus_first)
                    b = b.copy()
                    b[:, :2] = d["wps"][0][1][:, :2]
                    yaw_goal = np.array([h[0] for h in d["hold"]])
                    wrist_goal = np.array([h[1] for h in d["hold"]])
                legs = [np.c_[b[:, :2] + ahead, b[:, 2]], b]
                appr = self._safe(self._approach_plan, state, tips, b, yaw_goal, wrist_goal, joints, z)
                if appr is not None:
                    legs[0] = appr["wait"]
                path = self._formation_path(
                    state, tips, legs[0], away=None if appr is not None else ahead / np.linalg.norm(ahead)
                )
                if path is not None:
                    spin = float(path["thetas"][-1] - path["th0"])
                    legs[0] = path["goal"]
                    legs.insert(1, legs[0].copy())
                elif self.stage_k == self.dress_start:
                    spin = self._formation_spin(state, tips, legs[0])
            dyaw = []
            for r in (0, 1):
                if path is not None:
                    dyaw.append(spin)
                    continue
                if spin:
                    dyaw.append(spin + float(wrap(yaw_goal[r] - state[r, 2] - spin)))
                    continue
                short = float(wrap(yaw_goal[r] - state[r, 2]))
                other = state[1 - r, :2]
                arm = state[r, :2] - tips[r, :2]

                def sweep_clearance(d):
                    th = np.linspace(0.0, d, 24)
                    rot = np.stack(
                        [np.cos(th) * arm[0] - np.sin(th) * arm[1], np.sin(th) * arm[0] + np.cos(th) * arm[1]], 1
                    )
                    return float(np.linalg.norm(tips[r, :2] + rot - other, axis=1).min())

                long = short - np.sign(short) * 2 * np.pi
                pick = (
                    short
                    if sweep_clearance(short) >= ORBIT_CLEARANCE
                    or abs(short) < 0.5
                    or sweep_clearance(short) >= sweep_clearance(long)
                    else long
                )
                dyaw.append(pick)
            self.carry = c = dict(
                a=tips.copy(),
                legs=legs,
                leg=0,
                yaw0=state[:, 2].copy(),
                dyaw=np.array(dyaw),
                s=0.0,
                wait=0,
                wrist=wrist_goal,
                spin=spin,
                path=path,
                yaw_goal=np.asarray(yaw_goal, float),
                stall=0,
                replans=0,
                appr=appr,
                apath=None,
            )
        b = c["legs"][c["leg"]]
        length = float(np.linalg.norm(b - c["a"], axis=1).max())
        turn = float(np.abs(c["dyaw"]).max())
        carrot = c["a"] + c["s"] * (b - c["a"])
        yaw = c["yaw0"] + c["s"] * c["dyaw"]
        hint = None
        if c["leg"] == 0 and c["path"] is not None:
            carrot, turned, hint = path_carrot(c["path"], c["a"], b, c["s"])
            yaw = c["yaw0"] + turned + c["s"] * (c["dyaw"] - c["spin"])
            length = float(np.linalg.norm(np.diff(c["path"]["mids"], axis=0), axis=1).sum()) + float(
                np.linalg.norm(c["a"][0] - c["a"][1])
            ) / 2 * abs(c["spin"])
        elif c.get("apath") is not None and c["leg"] == len(c["legs"]) - 1:
            carrot, turned, hint = path_carrot(c["apath"], c["a"], b, c["s"])
            yaw = c["yaw0"] + turned
            length = float(np.linalg.norm(np.diff(c["apath"]["mids"], axis=0), axis=1).sum()) + float(
                np.linalg.norm(c["a"][0] - c["a"][1])
            ) / 2 * abs(c["spin"])
        elif c["leg"] == 0 and c["spin"]:
            carrot = spin_carrot(c["a"], b, c["spin"], c["s"])
            yaw = c["yaw0"] + spin_profile(c["s"]) * c["dyaw"]
            length = max(length, float(np.linalg.norm(c["a"][0] - c["a"][1])) / 2 * abs(c["spin"]))
        lag = max(
            np.linalg.norm(tips - carrot, axis=1).max() / CARROT_TOL,
            np.abs(wrap(state[:, 2] - yaw)).max() / CARRY_YAW_TOL,
        )
        if lag < c.get("best_lag", np.inf) - CARRY_LAG_GAIN:
            c["best_lag"], c["since_best"] = (lag, 0)
        else:
            c["since_best"] = c.get("since_best", 0) + 1
        settled_lag = c["since_best"] > STALL_STEPS and lag < CARRY_LAG_MAX
        if lag < 1.0 or settled_lag:
            c["s"] = min(1.0, c["s"] + 0.05 * min(CARRY_SPEED / max(length, 0.001), CARRY_YAW_RATE / max(turn, 0.001)))
            c["stall"] = 0
            if settled_lag:
                c["best_lag"], c["since_best"] = (lag, 0)
        elif c["s"] < 1.0:
            c["stall"] += 1
        c["wait"] += 1
        if "trace" in c and c["wait"] % 5 == 0:
            c["trace"].append(
                (self.t, c["leg"], c["s"], tips.copy(), state[:, :3].copy(), [i and i["active"] for i in self.info])
            )
        if (
            hint is not None
            and c.get("apath") is not None
            and (c["leg"] == len(c["legs"]) - 1)
            and (c["stall"] > CARRY_STALL)
            and (c["replans"] < CARRY_REPLANS)
        ):
            c["replans"] += 1
            self._safe(self._start_approach, c, state, tips)
            return (action, False)
        if hint is not None and c["stall"] > CARRY_STALL and (c["replans"] < CARRY_REPLANS):
            path = self._formation_path(state, tips, b)
            c["replans"] += 1
            if path is not None:
                spin = float(path["thetas"][-1] - path["th0"])
                c.update(
                    a=tips.copy(),
                    path=path,
                    spin=spin,
                    s=0.0,
                    stall=0,
                    yaw0=state[:, 2].copy(),
                    best_lag=np.inf,
                    since_best=0,
                    dyaw=np.full(2, spin),
                )
                return (action, False)
            c["stall"] = 0
        done = c["s"] >= 1.0 and (np.linalg.norm(tips - b, axis=1).max() < WAYPOINT_TOL * 2 or settled_lag)
        if hint is not None and c["s"] >= 1.0 and (np.linalg.norm(tips - carrot, axis=1).max() < CARROT_TOL):
            done = True
        if done and c["leg"] + 1 < len(c["legs"]):
            orient = c["path"] is not None and c["leg"] == 0
            c.update(
                a=tips.copy(),
                leg=c["leg"] + 1,
                yaw0=yaw.copy(),
                s=0.0,
                best_lag=np.inf,
                since_best=0,
                dyaw=(
                    self._orbit_turns(state, tips, c["appr"]["yaw_wait"] if c.get("appr") else c["yaw_goal"])
                    if orient
                    else np.zeros(2)
                ),
            )
            if c.get("appr") is not None and c["leg"] == len(c["legs"]) - 1:
                self._safe(self._start_approach, c, state, tips)
            if orient:
                c["legs"][1] = tips.copy()
            return (action, False)
        settled = (
            c["leg"] + 1 == len(c["legs"])
            and c["s"] >= 0.5
            and (c["stall"] > STALL_STEPS)
            and (np.linalg.norm(tips - b, axis=1).max() < CARRY_SETTLE)
        )
        if done or settled or c["wait"] > CARRY_TIMEOUT:
            self.k, self.wait = (self.dress_start, 0)
            return (action, True)
        for r in (0, 1):
            desired = dict(tip_goal=(carrot[r], (yaw[r], c["wrist"][r]), DRESS_CATCH_UP))
            if hint is not None:
                desired["base_hint"] = (hint[r], CARRY_HINT_WEIGHT)
            action[r] = self._move(obs, r, desired)
        return (action, False)

    def _orbit_turns(self, state, tips, yaw_goal):
        obstacles = self._obstacles()
        out = []
        for r in (0, 1):
            short = float(wrap(yaw_goal[r] - state[r, 2]))
            arm = state[r, :2] - tips[r, :2]

            def clearance(turn):
                th = np.linspace(0.0, turn, 24)
                arc = tips[r, :2] + np.stack(
                    [np.cos(th) * arm[0] - np.sin(th) * arm[1], np.sin(th) * arm[0] + np.cos(th) * arm[1]], 1
                )
                env = float((obstacles.clearance(arc) - formation.BASE_RADIUS).min())
                return min(env, float(np.linalg.norm(arc - state[1 - r, :2], axis=1).min()) - 2 * formation.BASE_RADIUS)

            long = short - np.sign(short) * 2 * np.pi
            cs, cl = (clearance(short), clearance(long))
            out.append(short if cs >= min(cl, 0.0) or cs >= cl else long)
        return np.array(out)

    def _clear_table(self, state, obs, action):
        cl = self.clearing
        tips = np.array([tip_point(obs, r) for r in (0, 1)])
        if cl is None:
            facing = tips[:, :2].mean(0) - state[:, :2].mean(0)
            facing /= np.linalg.norm(facing)
            across = np.array([-facing[1], facing[0]])
            spread = np.array([0.53 * across - 0.4 * facing, -0.53 * across - 0.4 * facing])
            shift, score = formation.best_spot(self._obstacles(), tips, spread)
            target = state.copy()
            target[:, :2] += shift
            self.clearing = cl = dict(phase="retreat", target=target, wait=0)
        cl["wait"] += 1
        if cl["phase"] == "retreat":
            if not (tip_error(state, cl["target"]) < CARROT_TOL or cl["wait"] > PHASE_TIMEOUT * 2):
                return self._goto_state(obs, cl["target"], action)
            if abs(wrap(state[0, 2] - state[1, 2])) <= SQUARE_ANGLE:
                self.oriented = True
                return action
            along = tips[1, :2] - tips[0, :2]
            normal = np.array([along[1], -along[0]]) / np.linalg.norm(along)
            if normal @ (state[:, :2].mean(0) - tips[:, :2].mean(0)) < 0:
                normal = -normal
            heading = float(np.arctan2(-normal[1], -normal[0]))
            left = np.array([-np.sin(heading), np.cos(heading)])
            toe = np.where((tips[:, :2] - tips[:, :2].mean(0)) @ left > 0, -SQUARE_TOE, SQUARE_TOE)
            cl.update(
                phase="square",
                wait=0,
                yaw0=state[:, 2].copy(),
                s=0.0,
                tips0=tips.copy(),
                wrist0=np.asarray(obs["controller_target"], float)[:, 2:5].copy(),
                dyaw=self._orbit_turns(state, tips, heading + toe),
            )
            return action
        yaw = cl["yaw0"] + cl["s"] * cl["dyaw"]
        if (
            np.linalg.norm(tips - cl["tips0"], axis=1).max() < CARROT_TOL
            and np.abs(wrap(state[:, 2] - yaw)).max() < CARRY_YAW_TOL
        ):
            cl["s"] = min(1.0, cl["s"] + 0.05 * CARRY_YAW_RATE / max(float(np.abs(cl["dyaw"]).max()), 0.001))
        done = cl["s"] >= 1.0 and np.abs(wrap(state[:, 2] - yaw)).max() < 0.08
        if done or cl["wait"] > CARRY_TIMEOUT:
            self.oriented = True
            return action
        wrist = cl["wrist0"].copy()
        wrist[:, 0] *= 1.0 - cl["s"]
        for r in (0, 1):
            action[r] = self._move(obs, r, dict(tip_goal=(cl["tips0"][r], (yaw[r], wrist[r]), DRESS_CATCH_UP)))
        return action

    def _approach_plan(self, state, tips, b, yaw_goal, wrist_goal, joints, z):
        poses = []
        for r in (0, 1):
            _, p = approach.place(self.model, joints[r], np.r_[state[r, 3:5], wrist_goal[r]], yaw_goal[r], b[r], z[r])
            poses.append(p)
        foot = approach.Footprint(self.model, poses, b)
        mb, thb = approach.hem_pose(b)
        cache = {}
        f = approach.funnel(foot, (mb, thb), self._all_tables(), self.manikin[0].data, cache=cache)
        mid_a, th_a = approach.hem_pose(tips)
        R = formation._rot(th_a)
        offsets = np.vstack([(state[:, :2] - mid_a) @ R, (tips[:, :2] - mid_a) @ R])
        obstacles = self._obstacles()
        nodes = np.argwhere(np.isfinite(f["cost"]))
        mids = mb + approach.CELL * (nodes[:, :2] - f["centre"][:2])
        far = np.linalg.norm(mids - mb, axis=1) >= APPROACH_MIN
        nodes, mids = (nodes[far], mids[far])
        score = f["cost"][tuple(nodes.T)] + APPROACH_DIST_WEIGHT * np.linalg.norm(mids - mid_a, axis=1)
        now = [
            self.model.link_poses(
                joints_from_setpoint(joints[r], state[r, 3:8]), approach.base_pose7(*state[r, :3], z[r])
            )
            for r in (0, 1)
        ]
        sweep = [approach.Footprint(self.model, now, tips)]
        for fr in (1 / 3, 2 / 3):
            ps = []
            for r in (0, 1):
                phi = state[r, 2] - th_a + fr * float(wrap(yaw_goal[r] - thb - (state[r, 2] - th_a)))
                wr = state[r, 5:8] + fr * (wrist_goal[r] - state[r, 5:8])
                ps.append(approach.place(self.model, joints[r], np.r_[state[r, 3:5], wr], thb + phi, b[r], z[r])[1])
            sweep.append(approach.Footprint(self.model, ps, b))

        def room(n):
            m_, th_ = f["pose"](*n)
            return (
                formation.margin(obstacles, m_, th_, offsets) >= STAGE_CLEAR
                and min((approach.margins_at(F, f["field"], m_, th_) for F in sweep)) >= 0.0
            )

        pick = next((tuple(nodes[i]) for i in np.argsort(score) if room(nodes[i])), None)
        if pick is None:
            return None
        m, th = f["pose"](*pick)
        rel = (b[:, :2] - mb) @ formation._rot(thb)
        wait = np.c_[m + rel @ formation._rot(th).T, b[:, 2]]
        return dict(
            foot=foot,
            target=(mb, thb),
            rel=rel,
            wait=wait,
            b=b,
            poses=poses,
            cache=cache,
            yaw_wait=np.asarray(yaw_goal, float) + (th - thb),
        )

    def _start_approach(self, c, state, tips):
        a = c["appr"]
        f = approach.funnel(a["foot"], a["target"], self._all_tables(), self.manikin[0].data, cache=a["cache"])
        m, th = approach.hem_pose(tips)
        dist, node = approach.nearest_node(f, m, th)
        mids, thetas = approach.path_from(f, node)
        thetas = np.unwrap(np.r_[th, thetas])
        mids = np.vstack([m, mids])
        mb, thb = a["target"]
        R = formation._rot(thb)
        bases = np.array([approach.base_xy(p) for p in a["poses"]])
        c["apath"] = dict(mids=mids, thetas=thetas, th0=th, rel=a["rel"], offsets=(bases - mb) @ R, goal=a["b"])
        spin = float(thetas[-1] - th)
        c.update(
            a=tips.copy(),
            s=0.0,
            stall=0,
            yaw0=state[:, 2].copy(),
            best_lag=np.inf,
            since_best=0,
            spin=spin,
            dyaw=np.full(2, spin),
        )

    def _formation_path(self, state, a, b, away=None):
        mid_a = a[:, :2].mean(0)
        th_a = float(np.arctan2(*(a[1, :2] - a[0, :2])[::-1]))
        th_b = float(np.arctan2(*(b[1, :2] - b[0, :2])[::-1]))
        R = formation._rot(th_a)
        offsets = np.vstack([(state[:, :2] - mid_a) @ R, (a[:, :2] - mid_a) @ R])
        obstacles = self._obstacles()
        b, moved = (b.copy(), (0.0, 0.0, 0.0))
        mid_b = b[:, :2].mean(0)
        goal_margin = formation.margin(obstacles, mid_b, th_b, offsets)
        if away is not None and goal_margin < STAGE_CLEAR:
            across = np.array([-away[1], away[0]])
            best = None
            for d in np.arange(0.0, 1.01, 0.1):
                for lat in (0.0, 0.2, -0.2, 0.4, -0.4, 0.6, -0.6):
                    for dth in (0.0, 0.35, -0.35, 0.7, -0.7):
                        mg = formation.margin(obstacles, mid_b + d * away + lat * across, th_b + dth, offsets)
                        cost = abs(d) + abs(lat) + 0.5 * abs(dth) if mg >= STAGE_CLEAR else 10.0 - mg
                        if best is None or cost < best[0]:
                            best = (cost, mg, (d, lat, dth))
            _, goal_margin, moved = best
            d, lat, dth = moved
            rot = formation._rot(dth)
            b[:, :2] = mid_b + d * away + lat * across + (b[:, :2] - mid_b) @ rot.T
            th_b += dth
        mid_b = b[:, :2].mean(0)
        path = formation.plan(obstacles, (*mid_a, th_a), (*mid_b, th_b), offsets)
        for slack in PLAN_SLACK if path is None else ():
            path = formation.plan(obstacles, (*mid_a, th_a), (*mid_b, th_b), offsets, slack=slack)
            if path is not None:
                break
        if path is None:
            return None
        thetas = np.unwrap([th_a] + [p[1] for p in path])[1:]
        mids = np.array([p[0] for p in path])
        mids[-1] = mid_b
        return dict(mids=mids, thetas=thetas, th0=th_a, rel=offsets[2:], offsets=offsets[:2], goal=b)

    def _formation_spin(self, state, a, b):
        u, v = (a[1, :2] - a[0, :2], b[1, :2] - b[0, :2])
        theta = float(np.arctan2(u[0] * v[1] - u[1] * v[0], u @ v))
        if abs(theta) < np.pi / 2:
            return 0.0
        tables = self._all_tables()

        def clearance(spin):
            worst = np.inf
            for s in np.linspace(0.0, 1.0, 21):
                ang = spin * spin_profile(s)
                rot = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
                mid = a[:, :2].mean(0) + move_profile(s) * (b[:, :2].mean(0) - a[:, :2].mean(0))
                bases = mid + (state[:, :2] - a[:, :2].mean(0)) @ rot.T
                for z in (0.2, 0.6):
                    pts = np.c_[bases, np.full(2, z)]
                    if tables:
                        worst = min(worst, float(boxes_signed_distance(pts, tables).min()))
                    if self.manikin is not None:
                        worst = min(worst, float(self.manikin[0].query(pts)[0].min()))
            return worst

        other = theta - np.sign(theta) * 2 * np.pi
        ca, cb = (clearance(theta), clearance(other))
        pick = theta if ca >= cb else other
        return pick
