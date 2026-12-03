"""Relocation of a robot; dressing steps 2 and 5."""

import numpy as np
from dressing import FRONT_AHEAD, TIP_FORWARD, arms_of, conveyor_paths
from geom import se2_apply, se2_inverse, wrap
from motion import LIFT_RANGE
from perception import is_yellow, scene_points
from plan import robot_state
from ctrl_util import side_pose
from demo035 import (
    DEMO2_BASE,
    DEMO2_COLLAR_DOWN,
    DEMO2_HEM,
    DEMO2_HEM_DOWN,
    DEMO2_WRIST,
    DEMO2_YAW,
    DEMO_HEM_SLACK,
    DEMO_PUSH_ABOVE,
    DEMO_PUSH_END,
)
from params import GRASP_REACH, HEIGHT_STEP, RELEASE_STEPS, SETTLE_GAIN, STALL_STEPS, WAYPOINT_TOL


class Step2Mixin:

    def _reloc_start(self, obs, d, H, tips, action, where, after, who=None):
        front = next((p for n, p in d["wps"] if n == "front"))
        half = float(np.linalg.norm(front[0, :2] - front[1, :2])) / 2
        st = robot_state(obs["base_pose_world"], obs["joint_position"])
        now = np.c_[se2_apply(se2_inverse(H), st[:, :2]), st[:, 2] - H[2]]
        side = [1 if self.sides[r] > 0 else -1 for r in (0, 1)]
        row = [0 if side[r] > 0 else 1 for r in (0, 1)]
        out = [0.0 if side[r] > 0 else np.pi for r in (0, 1)]
        tip = conveyor_paths(self.anatomy, half, inner=True)[:, -1]
        goal = [side_pose(tip[row[r]][:2], side[r]) for r in (0, 1)]
        phases = [
            "open",
            np.array([[now[r, 0], now[r, 1], out[r]] for r in (0, 1)]),
            np.array([[goal[r][0], goal[r][1], out[r]] for r in (0, 1)]),
            np.array([[goal[r][0], goal[r][1], np.pi / 2] for r in (0, 1)]),
            np.array(goal),
        ]
        d["reloc"] = dict(
            where=where,
            after=after,
            phases=phases,
            k=0,
            n=0,
            best=np.inf,
            since=0,
            goal=np.array(goal),
            who=list(who) if who else [0, 1],
            hold_tips=tips.copy(),
        )
        if after == "final" and d.get("wrist_saved"):
            d["reloc"]["wrist"] = {r: d["wrist_saved"][r] for r in d["reloc"]["who"] if r in d["wrist_saved"]}
        return action

    def _reloc_step(self, obs, H, d, tips, action):
        R = d["reloc"]
        ph = R["phases"][R["k"]]
        state = robot_state(obs["base_pose_world"], obs["joint_position"])
        who = R.get("who", [0, 1])
        still = [r for r in (0, 1) if r not in who]
        hold_t = R.get("hold_tips", tips)
        if isinstance(ph, str):
            action = self._dress_hold(obs, H, d, hold_t, np.array([True, True]), action)
            action[who, 8] = -1.0
            action[still, 8] = 0.0
            R["n"] += 1
            if R["n"] >= RELEASE_STEPS:
                R.update(k=R["k"] + 1, n=0, best=np.inf, since=0)
            return action
        target = np.zeros((2, 8))
        for r in (0, 1):
            target[r, :2] = se2_apply(H, ph[r][None, :2])[0]
            target[r, 2] = ph[r][2] + H[2]
            target[r, 3] = LIFT_RANGE[1]
            target[r, 4] = 0.0
            target[r, 5:8] = state[r, 5:8]
        for r, w in (R.get("wrist") or {}).items():
            target[r, 5:8] = w
        for r in who:
            action[r] = self._move(obs, r, dict(joint_goal=(target[r, :3], target[r, 3:8])))
        if still:
            action = self._dress_hold(obs, H, d, hold_t, np.array([r in still for r in (0, 1)]), action)
        action[who, 8] = -1.0
        action[still, 8] = 0.0
        err = max(
            (
                float(
                    np.linalg.norm(state[r, :2] - target[r, :2]) + abs(wrap(state[r, 2] - target[r, 2])) * TIP_FORWARD
                )
                for r in who
            )
        )
        if err < R["best"] - SETTLE_GAIN:
            R["best"], R["since"] = (err, 0)
        else:
            R["since"] += 1
        R["n"] += 1
        if err < WAYPOINT_TOL or R["since"] > STALL_STEPS:
            R.update(k=R["k"] + 1, n=0, best=np.inf, since=0)
            if R["k"] == len(R["phases"]):
                for r in who:
                    d["stand_x"][r] = float(R["goal"][r][0])
                    d["hold"][r] = (float(R["goal"][r][2] + H[2]), d["hold"][r][1])
                for r, w in (R.get("wrist") or {}).items():
                    d["hold"][r] = (d["hold"][r][0], w)
                    d["wrist_saved"].pop(r, None)
                d["reloc"] = None
                if R["after"] == "s5":
                    d["s5"].update(phase="collar", j=0, best=np.inf, since=0, n=0)
                    d["hold"][1] = (d["hold"][1][0], np.array(DEMO2_WRIST, float))
                    return action
                if R["after"] == "demo2":
                    d["demo2"].update(phase="push", k=0, n=0, best=np.inf, since=0)
                    saved = d.setdefault("wrist_saved", {})
                    if 1 not in saved:
                        saved[1] = np.asarray(d["hold"][1][1], float).copy()
                    d["hold"][1] = (d["hold"][1][0], np.array(DEMO2_WRIST, float))
                    return action
                d["rg"] = dict(
                    stage="open", n=0, hold=tips.copy(), best=[np.inf, np.inf], since=[0, 0], final=True, who=list(who)
                )
        return action

    def _demo2_start(self, obs, d, H, tips, action):
        d["shoulder_pull"] = True
        d["demo2"] = dict(phase="hem", k=0, n=0, best=np.inf, since=0, hold=tips.copy(), hem_k=0)
        return action

    def _collar(self, obs, H, tips):
        if not ("depth" in obs and "rgb" in obs) or self.anatomy is None:
            return None
        pts, rgb = scene_points(obs, wrists=(0, 1))
        yel = pts[is_yellow(rgb)]
        yel = yel[np.linalg.norm(yel - tips[0], axis=1) > 2 * GRASP_REACH]
        if len(yel) < 5:
            return None
        yh = np.c_[se2_apply(se2_inverse(H), yel[:, :2]), yel[:, 2]]
        hands = np.asarray(self.anatomy["hands"], float)
        half = abs(hands[0, 0] - hands[1, 0]) / 2
        arms_m = arms_of(self.anatomy)
        thick = 2 * max([a["half_width"] for a in arms_m.values() if np.isfinite(a["half_width"])], default=0.0)
        m = (
            (np.abs(yh[:, 0] - hands[:, 0].mean()) < half)
            & (yh[:, 1] > hands[:, 1].mean() - FRONT_AHEAD)
            & (yh[:, 1] < hands[:, 1].mean() + DEMO_PUSH_END)
            & (yh[:, 2] > hands[:, 2].mean() - thick)
        )
        return np.median(yh[m], 0) if m.sum() >= 5 else None

    def _collar_step(self, obs, H, d, tips, action):
        D = d["demo2"]
        hands = np.asarray(self.anatomy["hands"], float)
        target = np.array([hands[:, 0].mean(), hands[:, 1].mean() + DEMO_PUSH_END, hands[:, 2].mean()])
        if D.get("cphase") is None:
            D.update(cphase="measure", pushes=0)
        goals = D["hold"].copy()
        goals[0] = self._demo2_w(H, np.asarray(DEMO2_HEM[D["hem_k"]]) - np.array([0.0, D.get("slack", 0.0), 0.0]))
        if D["cphase"] == "hold":
            k1 = np.asarray(DEMO2_HEM[1]) - np.array([0.0, D.get("slack", 0.0), 0.0])
            seq = (k1, np.asarray(DEMO2_HEM_DOWN, float), k1)
            k = D.get("hk", 0)
            goals[0] = self._demo2_w(H, seq[min(k, len(seq) - 1)])
            kc = k - len(seq)
            goals[1] = self._demo2_w(H, DEMO2_COLLAR_DOWN[kc] if kc >= 0 else D["path"][-1])
            action = self._dress_hold(obs, H, d, goals, np.array([True, True]), action)
            action[:, 8] = 0.0
            e0 = float(np.linalg.norm(goals[0 if kc < 0 else 1] - tips[0 if kc < 0 else 1]))
            if e0 < D.get("hbest", np.inf) - SETTLE_GAIN:
                D["hbest"], D["hn"] = (e0, 0)
            else:
                D["hn"] = D.get("hn", 0) + 1
            if e0 < WAYPOINT_TOL or D["hn"] > STALL_STEPS:
                D.update(hk=k + 1, hn=0, hbest=np.inf)
                if k + 1 >= len(seq) + len(DEMO2_COLLAR_DOWN):
                    return self._collar_done(obs, d, tips, action, "fa103h: hem down the back and up again")
            return action
        if D["cphase"] == "measure":
            c = self._collar(obs, H, tips)
            if c is None:
                c = hands.mean(0)
            D["collar"] = c
            back = float(c[1] - hands[:, 1].mean())
            off = target - c
            if back >= DEMO_PUSH_END and abs(off[0]) < GRASP_REACH:
                return self._collar_done(obs, d, tips, action, f"collar {back:.3f} m behind the hands, no push")
            if abs(off[0]) < 2 * GRASP_REACH:
                off[0] = 0.0
            u = np.r_[off[:2], 0.0] / max(float(np.linalg.norm(off[:2])), 1e-06)
            zp = float(hands[:, 2].mean()) + DEMO_PUSH_ABOVE
            start = np.r_[c[:2] - u[:2] * GRASP_REACH, zp]
            push = np.r_[off[0], target[1] - start[1], 0.0]
            D["slack"] = DEMO_HEM_SLACK
            up = np.array([0.0, 0.0, HEIGHT_STEP])
            D["path"] = [start + up, start, np.r_[start[:2] + push[:2], zp]]
            D.update(cphase="move", j=0, best=np.inf, since=0)
            D["pushes"] += 1
            return action
        goals[1] = self._demo2_w(H, D["path"][D["j"]])
        action = self._dress_hold(obs, H, d, goals, np.array([True, True]), action)
        action[:, 8] = 0.0
        err = float(np.linalg.norm(goals[1] - tips[1]))
        if err < D["best"] - SETTLE_GAIN:
            D["best"], D["since"] = (err, 0)
        else:
            D["since"] += 1
        if err < WAYPOINT_TOL or D["since"] > STALL_STEPS:
            D.update(j=D["j"] + 1, best=np.inf, since=0)
            if D["j"] >= len(D["path"]):
                D["j"] = len(D["path"]) - 1
                D["cphase"] = "hold"
                D["hem_k"] = 1
        return action

    def _collar_done(self, obs, d, tips, action, why):
        d["demo2"] = None
        d.update(routed=True, a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0)
        return self._pa_ease_start(obs, d, [0, 1], "step3", action)

    def _demo2_w(self, H, p):
        return np.r_[se2_apply(H, np.asarray(p, float)[None, :2])[0], float(p[2])]

    def _demo2_step(self, obs, H, d, tips, action):
        D = d["demo2"]
        D["n"] += 1
        if D["phase"] == "push":
            return self._collar_step(obs, H, d, tips, action)
        goals = D["hold"].copy()
        goals[0] = self._demo2_w(H, DEMO2_HEM[D["hem_k"]])
        action = self._dress_hold(obs, H, d, goals, np.array([True, True]), action)
        action[:, 8] = 0.0
        err = float(np.linalg.norm(goals[0] - tips[0]))
        if err < D["best"] - SETTLE_GAIN:
            D["best"], D["since"] = (err, 0)
        else:
            D["since"] += 1
        if not (err < WAYPOINT_TOL or D["since"] > STALL_STEPS):
            return action
        D.update(phase="drive", hold=tips.copy())
        st = robot_state(obs["base_pose_world"], obs["joint_position"])
        now = np.c_[se2_apply(se2_inverse(H), st[:, :2]), st[:, 2] - H[2]]
        rows = lambda xy, yaw: np.array([now[0], [xy[0], xy[1], yaw]])
        phases = ["open"] + [rows(b, now[1, 2]) for b in DEMO2_BASE[:-1]] + [rows(DEMO2_BASE[-1], DEMO2_YAW)]
        d["reloc"] = dict(
            where="front (demo)",
            after="demo2",
            phases=phases,
            k=0,
            n=0,
            best=np.inf,
            since=0,
            goal=rows(DEMO2_BASE[-1], DEMO2_YAW),
            who=[1],
            hold_tips=tips.copy(),
        )
        return action
