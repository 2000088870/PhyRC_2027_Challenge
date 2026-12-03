"""Dressing skill: threading, head/pull/down, holds."""

import numpy as np
import shirt_state
from dress_state import OUT_SPAN, OVER_FRONT, ArmMonitor, arm_coverage
from dressing import arms_of, conveyor_paths, stand_pose, waypoints
from geom import se2_apply, se2_inverse
from motion import BODY_LINKS
from perception import cloth_points, cloth_top_near, is_yellow, scene_points, tip_point
from plan import robot_state
from ctrl_util import tilt_of, tip_speed_limit
from demo035 import DEMO2_BASE, DEMO2_YAW, DEMO3_STROKE, DEMO5_COLLAR
from params import (
    TIPS_Z_TOL,
    GRASP_REACH,
    CARROT_TOL,
    DRESS_CATCH_UP,
    DRESS_SPEED,
    FINAL_HOLD,
    HEAD_EXIT_ERR,
    HEIGHT_RANGE,
    HEIGHT_STEP,
    OPEN_STEPS,
    POST_LAG,
    POST_LAG_PHASES,
    POST_PHASES,
    PULL_EXTEND,
    PULL_STEP,
    RELEASE_STEPS,
    RETHREAD_OUT,
    RETHREAD_UP,
    SENSE_EVERY,
    SETTLE_GAIN,
    STALL_STEPS,
    STAND_HINT_WEIGHT,
    THREADING,
    THREAD_DONE_DEEP,
    TILT_RESUME,
    TIPS_RETRY_DZ,
    TIPS_SPEED,
    WAYPOINT_TIMEOUT,
    WAYPOINT_TOL,
)


class DressMixin:

    def _dress_setup(self, obs, tips, at_table=False, plus_first=None):
        H = self.pose_filter.pose
        half = float(np.linalg.norm(tips[0, :2] - tips[1, :2])) / 2
        bases = np.asarray(obs["base_pose_world"], float)[:, :2]
        facing = tips[:, :2].mean(0) - bases.mean(0)
        left = np.array([-facing[1], facing[0]])
        force = plus_first
        plus_first = (tips[0, :2] - tips[1, :2]) @ left >= 0
        if not at_table:
            plus_first = se2_apply(se2_inverse(H), tips[:, :2])[:, 0] @ [1, -1] > 0
        if force is not None:
            plus_first = force
        self.sides = np.array([1.0, -1.0]) if plus_first else np.array([-1.0, 1.0])
        wps = []
        for name, pts in waypoints(self.anatomy, half):
            pts = pts if self.sides[0] > 0 else pts[::-1]
            wps.append((name, np.c_[se2_apply(H, pts[:, :2]), pts[:, 2]]))
        joints = np.asarray(obs["controller_target"], float)[:, :5]
        body = np.concatenate(
            list(self.model.collision_points(self.model.link_poses(np.zeros(13)), BODY_LINKS).values())
        )
        pairs = waypoints(self.anatomy, half)[0][1]
        stand = [
            stand_pose(self.anatomy, self.sides[r], pairs[0, 0] if self.sides[r] > 0 else pairs[1, 0], body)
            for r in (0, 1)
        ]
        hold = [(H[2] + stand[r][1], (joints[r, 2], 0.0, joints[r, 4])) for r in (0, 1)]
        self.dress = d = dict(wps=wps, hold=hold, stand_x=[stand[r][0] for r in (0, 1)])
        return d

    def _dress_skill(self, state, obs, action):
        H = self.pose_filter.pose
        tips = np.array([tip_point(obs, r) for r in (0, 1)])
        d = self.dress
        if d is None:
            d = self._dress_setup(obs, tips)
        if "a" not in d:
            d["wps"].insert(0, ("rise", np.c_[tips[:, :2], np.full(2, d["wps"][0][1][0, 2])]))
            d.update(
                i=0,
                a=tips.copy(),
                s=0.0,
                wait=0,
                phase="move",
                t0=self.t,
                released=set(),
                opening=0,
                arms=ArmMonitor(),
                sensed=False,
                extend=0,
                dz=0.0,
                stall=0,
            )
        if d.pop("redo_now", False):
            return self._redo_step3(obs, d, tips, action)
        if d["phase"] == "release" and d.get("v8h") == 2:
            if d.get("v8_held") is None and (not d.get("s3_redo")) and self._head_covered(obs, H, d):
                return self._redo_step3(obs, d, tips, action)
            if d.get("v8_held") is None:
                d["v8_held"] = tips.copy()
            d["v8_n"] = d.get("v8_n", 0) + 1
            if d.get("reloc") is not None:
                return self._reloc_step(obs, H, d, tips, action)
            S5 = d.get("s5")
            if S5 is None and d["v8_n"] > FINAL_HOLD:
                st = robot_state(obs["base_pose_world"], obs["joint_position"])
                now = np.c_[se2_apply(se2_inverse(H), st[:, :2]), st[:, 2] - H[2]]
                rows = lambda xy, yaw: np.array([now[0], [xy[0], xy[1], yaw]])
                phases = ["open"] + [rows(b, now[1, 2]) for b in DEMO2_BASE[:-1]] + [rows(DEMO2_BASE[-1], DEMO2_YAW)]
                d["reloc"] = dict(
                    where="front for the collar (demo)",
                    after="s5",
                    phases=phases,
                    k=0,
                    n=0,
                    best=np.inf,
                    since=0,
                    goal=rows(DEMO2_BASE[-1], DEMO2_YAW),
                    who=[1],
                    hold_tips=tips.copy(),
                )
                d["s5"] = dict(phase="drive", j=0, best=np.inf, since=0, n=0)
                return action
            goals = dict(d["wps"])["down"].copy()
            if S5 is not None and S5["phase"] == "collar":
                if "keys" not in S5:
                    S5["keys"] = self._collar_keys(obs, H)
                pt, grip = S5["keys"][S5["j"]]
                goals[1] = self._demo2_w(H, pt)
            action = self._dress_hold(obs, H, d, goals, np.array([True, S5 is None or S5["phase"] == "collar"]), action)
            action[:, 8] = 0.0
            if S5 is not None and S5["phase"] == "collar":
                err = float(np.linalg.norm(goals[1] - tips[1]))
                if err < S5["best"] - SETTLE_GAIN:
                    S5["best"], S5["since"] = (err, 0)
                else:
                    S5["since"] += 1
                at = err < WAYPOINT_TOL or S5["since"] > STALL_STEPS
                prev = S5["keys"][S5["j"] - 1][1] if S5["j"] > 0 else -1.0
                action[1, 8] = prev if not at else grip
                if at:
                    S5["n"] += 1
                    if grip == prev or S5["n"] >= RELEASE_STEPS:
                        S5.update(j=S5["j"] + 1, best=np.inf, since=0, n=0)
                        if S5["j"] >= len(S5["keys"]):
                            S5["phase"] = "done"
            elif S5 is not None:
                action[1, 8] = -1.0
            return action
        if d["phase"] == "release":
            d["wait"] += 1
            if d["wait"] > FINAL_HOLD:
                action[:, 8] = -1.0
            if d["wait"] >= FINAL_HOLD + RELEASE_STEPS:
                self.mode = "DONE"
            return action
        name, b = d["wps"][d["i"]]
        if (
            name == "lift"
            and (not d.get("held_adj"))
            and ("depth" in obs)
            and ("rgb" in obs)
            and (self.anatomy is not None)
        ):
            d["held_adj"] = True
            arms_m = arms_of(self.anatomy)
            adj, info = (np.zeros(2), [])
            for r in (0, 1):
                tip = tip_point(obs, r)
                held = cloth_top_near(cloth_points(obs, r), tip[:2])
                hand_top = float(arms_m[int(np.sign(self.sides[r]))]["hand"][2])
                if held is not None:
                    adj[r] = hand_top - float(b[r, 2]) - (held - float(tip[2]))
                info.append(
                    f"robot_{r}: held cloth top {('-' if held is None else round(held - float(tip[2]), 3))} from its tip, own hand top {hand_top:.3f}, shift {adj[r]:+.3f}"
                )
            for k, (n, pts) in enumerate(d["wps"]):
                if k >= d["i"] and n in ("lift", "tips", "reup", "relift", "retips"):
                    pts = pts.copy()
                    pts[:, 2] += adj
                    d["wps"][k] = (n, pts)
            name, b = d["wps"][d["i"]]
        name = "thread" if name == "rethread" else name
        arms = d["arms"]
        if self.anatomy is not None and self.t % SENSE_EVERY == 0:
            coverage = arm_coverage(obs, self.anatomy, H)
            if coverage is not None:
                arms.update(coverage, allow_out=name not in THREADING)
                d["sensed"] = True
            if self.t % (10 if name in THREADING else 20) == 0 and d["sensed"]:
                if hasattr(self, "adm"):
                    self.adm = [np.zeros((2, 6)), np.zeros((2, 6))]
        free = np.isnan(b).any(1)
        for r in np.flatnonzero(free):
            if r not in d["released"]:
                d["released"].add(int(r))
                d["opening"] = OPEN_STEPS
        if d["opening"] > 0:
            d["opening"] -= 1
            for r in d["released"]:
                action[r, 8] = -1.0
            return action
        self._obs_now = obs
        if d.get("reloc") is not None:
            return self._reloc_step(obs, H, d, tips, action)
        if d.get("demo2") is not None and d["demo2"]["phase"] != "drive":
            return self._demo2_step(obs, H, d, tips, action)
        if d.get("pa_ease") is not None:
            E = d["pa_ease"]
            rs = robot_state(obs["base_pose_world"], obs["joint_position"])
            target = E["hold"].copy()
            for r in E["who"]:
                target[r, 4] = E["arm"][r]
            action = self._goto_state(obs, target, action, speed="fine")
            action[:, 8] = 0.0
            err = max((abs(float(rs[r, 4]) - E["arm"][r]) for r in E["who"]))
            E["n"] += 1
            if err < E["best"] - 0.001:
                E["best"], E["since"] = (err, 0)
            else:
                E["since"] += 1
            if err < 0.005 or E["since"] > STALL_STEPS:
                d["pa_ease"] = None
                if E["next"] == "v8h":
                    return self._reloc_start(obs, d, H, tips, action, "head", "final", who=[0, 1])
            return action
        if d.get("rg") is not None:
            return self._regrasp_step(obs, H, d, name, b, free, tips, action)
        if name == "head" and d["sensed"] and (d.get("v8h") != 2):
            if not self._both_in(d):
                return self._dress_abort(d, name, action, "an arm left the shirt before the routing")
            if not d.get("shoulder_pull"):
                d["shoulder_pull"] = True
                self._conveyor_progress(d)
                return self._demo2_start(obs, d, H, tips, action)
            if d.get("routed"):
                d["v8h"] = 1
                return self._pa_ease_start(obs, d, [0, 1], "v8h", action)
            return self._dress_abort(d, name, action, "the per-arm routing ended without both hands out")
        b = np.where(free[:, None], d["a"], b)
        seg = b - d["a"]
        length = float(np.linalg.norm(seg, axis=1).max())
        carrot = d["a"] + seg * (min(d["s"], length) / length if length > 1e-06 else 1.0)
        active = ~free
        lead = active
        if name == "head" and d["i"] + 1 < len(d["wps"]):
            lets_go = np.isnan(d["wps"][d["i"] + 1][1]).any(1) & active
            lead = lets_go if lets_go.any() else active
        if name in POST_PHASES or name == "thread":
            v_hw = min(
                [tip_speed_limit(state[r], seg[r]) for r in np.flatnonzero(active) if np.linalg.norm(seg[r]) > 1e-06]
                or [DRESS_SPEED]
            )
            v_hw = min(v_hw, DRESS_SPEED)
            d["post_v"] = min(v_hw, max(length - d["s"], CARROT_TOL) / POST_LAG)
        tol = CARROT_TOL + (d["post_v"] * POST_LAG if name in POST_LAG_PHASES else 0.0)
        if np.linalg.norm(tips - carrot, axis=1)[lead].max() < tol:
            d["s"] += (
                TIPS_SPEED
                if name == "tips"
                else d["post_v"] if name in POST_PHASES or name == "thread" else DRESS_SPEED
            ) * 0.05
            d["stall"] = 0
        elif d["s"] < length:
            d["stall"] += 1
        d["wait"] += 1
        err = float(np.linalg.norm(tips - b, axis=1)[lead].max())
        if err < d.get("best", np.inf) - SETTLE_GAIN:
            d["best"], d["since_best"] = (err, 0)
        else:
            d["since_best"] = d.get("since_best", 0) + 1
        stuck = d["since_best"] > STALL_STEPS
        deep_enough = d["sensed"] and all((arms.over[side] and arms.deep[side] >= THREAD_DONE_DEEP for side in (1, -1)))
        if name == "thread" and stuck and deep_enough:
            return self._dress_next(d, name, b, free, tips, action, "settled with both arms covered")
        covered = not d["sensed"] or all(
            (arms.over[side] and ((arms.last.get(side) or {}).get("hand") or 0) >= 0.5 for side in (1, -1))
        )
        if name == "head" and d["sensed"] and covered and (err < HEAD_EXIT_ERR):
            return self._dress_next(d, name, b, free, tips, action, f"near (lead error {err:.3f} m, both arms covered)")
        if name == "head" and stuck and covered:
            return self._dress_next(d, name, b, free, tips, action, "settled (no progress, both arms covered)")
        tries = d.setdefault("thread_tries", [])
        if (
            name == "thread"
            and d["stall"] > STALL_STEPS
            and (d["dz"] > 1e-06)
            and (len(tries) < PULL_EXTEND)
            and (not tries or d["best"] <= tries[-1] + SETTLE_GAIN)
        ):
            tries.append(d["best"])
            back = next((pts for n, pts in d["wps"] if n == "tips"))
            d["wps"].insert(d["i"], ("retips", np.where(free[:, None], tips, back)))
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0)
            return action
        seen_cov = d.setdefault("pass_cov", [])
        for side in (1, -1):
            if d["sensed"] and ((arms.last.get(side) or {}).get("hand") or 0.0) >= 0.5 and (side not in seen_cov):
                seen_cov.append(side)
        slipped = [
            side
            for side in seen_cov
            if not arms.over[side]
            and (arms.last.get(side) or {}).get("hand") == 0.0
            and ((arms.last.get(side) or {}).get("bare", 0.0) > OUT_SPAN)
        ]
        if name == "thread" and slipped and (not d.get("slip_reup")):
            d["slip_reup"] = True
            self._tips_retry(d, tips, pair=True)
            d["wps"].insert(d["i"] + 4, ("rethread", d["wps"][d["i"]][1].copy()))
            d.update(i=d["i"] + 1, a=tips.copy(), s=0.0, wait=0, stall=0, best=np.inf, since_best=0, pass_cov=[])
            return action
        if name == "thread" and slipped and (d["dz"] < HEIGHT_RANGE[1] - 1e-06):
            self._dress_adjust(
                d,
                +HEIGHT_STEP,
                f"the hem slipped off the {('+x' if slipped[0] > 0 else '-x')} hand early in the thread",
            )
            back = next((pts for n, pts in d["wps"] if n == "tips"))
            d["wps"].insert(d["i"], ("retips", np.where(free[:, None], tips, back)))
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0, pass_cov=[])
            return action
        if name in THREADING and d["stall"] > STALL_STEPS and (d["dz"] < HEIGHT_RANGE[1] - 1e-06):
            self._dress_adjust(
                d,
                +HEIGHT_STEP,
                f"tips stuck {np.round(np.linalg.norm(tips - carrot, axis=1), 3).tolist()} m from the carrot (hooked under a forearm?)",
            )
            if name == "thread":
                back = next((pts for n, pts in d["wps"] if n == "tips"))
                d["wps"].insert(d["i"], ("retips", np.where(free[:, None], tips, back)))
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0)
            return action
        if name == "thread" and stuck and covered and (d["dz"] >= HEIGHT_RANGE[1] - 1e-06):
            return self._dress_next(
                d, name, b, free, tips, action, "settled (hem at its highest, no progress, both arms covered)"
            )
        if name in ("tips", "retips", "reup", "relift") and stuck:
            return self._dress_next(d, name, b, free, tips, action, "settled (no progress)")
        if name in POST_PHASES + ("head",):
            tilt = tilt_of(np.asarray(obs["base_pose_world"], float)[:, 3:7])
            leaning = [int(r) for r in np.flatnonzero(active) if tilt[r] > TILT_RESUME]
            if leaning:
                return self._dress_next(
                    d,
                    name,
                    b,
                    free,
                    tips,
                    action,
                    f"STOPPED: robot {leaning} started to tip ({np.round(np.degrees(tilt), 1).tolist()} deg)",
                )
        reached = d["s"] >= length and np.linalg.norm(tips - b, axis=1)[lead].max() < WAYPOINT_TOL
        if reached and name in ("lift", "tips", "relift", "retips"):
            reached = bool((b[lead, 2] - tips[lead, 2]).max() < TIPS_Z_TOL)
        if name in POST_PHASES and d.get("pdb") == d["i"] and (stuck or reached):
            d["pdb"] = None
            return self._dress_next(
                d, name, b, free, tips, action, f"fa103t back-off {('reached' if reached else 'settled')}"
            )
        tries = d.setdefault("pd_tries", {}).setdefault(name, [])
        if (
            name in POST_PHASES
            and name not in ("pull", "raise")
            and (stuck or d["wait"] > WAYPOINT_TIMEOUT)
            and (not reached)
            and (d["i"] > 0)
            and (len(tries) < PULL_EXTEND)
            and (not tries or d["best"] <= tries[-1] + SETTLE_GAIN)
        ):
            tries.append(d["best"])
            d["wps"].insert(d["i"], (name, np.where(free[:, None], d["wps"][d["i"]][1], d["wps"][d["i"] - 1][1])))
            d["pdb"] = d["i"]
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0, wait=0)
            return action
        if (
            reached
            and d["sensed"]
            and (name == "pull")
            and (d["extend"] < PULL_EXTEND)
            and (not all(arms.out.values()))
        ):
            d["extend"] += 1
            back = np.array([-np.sin(H[2]), np.cos(H[2])])
            nb = b.copy()
            nb[active, :2] += PULL_STEP[0] * back
            nb[active, 2] += PULL_STEP[1]
            d["wps"][d["i"]] = (name, np.where(free[:, None], d["wps"][d["i"]][1], nb))
            d.update(a=np.where(free[:, None], d["a"], tips), s=0.0, wait=0)
            return action
        if reached or d["wait"] > WAYPOINT_TIMEOUT:
            return self._dress_next(d, name, b, free, tips, action, "reached" if reached else "TIMED OUT")
        return self._dress_hold(obs, H, d, carrot, active, action)

    def _dress_next(self, d, name, b, free, tips, action, how):
        if name == "tips" and TIPS_RETRY_DZ > 0 and d["sensed"] and (not d.get("tips_retry")):
            bare = self._hands_over_hem()
            if bare:
                how += self._tips_retry(d, tips, bare[0])
            elif self._hem_short(d):
                how += self._tips_retry(d, tips, pair=True)
        if (
            name == "pull"
            and how == "reached"
            and (d.get("v8h") == 2)
            and (not d.get("s3_redo"))
            and (not d.get("pd_tries", {}).get("pull"))
        ):
            d["redo_now"] = True
            return action
        if name == "head" and d.get("v8h") == 2 and (not d.get("throat_done")):
            d["throat_done"] = True
            how += self._throat_start(d, tips)
        nxt = d["wps"][d["i"] + 1][0] if d["i"] + 1 < len(d["wps"]) else None
        missing = []
        if name in THREADING and nxt not in THREADING and (not self._both_in(d)):
            missing = [r for r in (0, 1) if not (d["sensed"] and d["arms"].inside(int(np.sign(self.sides[r]))))]
            missing = [r for r in missing if not self._covered_now(d, int(np.sign(self.sides[r])))]
        if name in THREADING and nxt not in THREADING and (not self._both_in(d)) and missing:
            if d.get("pair_rethread"):
                return self._dress_abort(
                    d,
                    name,
                    action,
                    f"leaving the threading ({how}) with the arm of robot {missing} not in after its retry",
                )
            how += self._tips_retry(d, tips, pair=True)
            thread = next((p for n, p in d["wps"] if n == "thread"))
            d["wps"].insert(d["i"] + 4, ("rethread", thread.copy()))
            d.update(pair_rethread=True, thread_tries=[])
            how += f" and thread again together (robot {missing} not in)"
        elif (
            name in ("thread", "rethread")
            and nxt not in THREADING
            and self._shoulder_bare(d)
            and (len(d.setdefault("thread_tries", [])) < PULL_EXTEND)
            and (not d["thread_tries"] or d["best"] <= d["thread_tries"][-1] + SETTLE_GAIN)
        ):
            d["thread_tries"].append(d["best"])
            back = next((pts for n, pts in d["wps"] if n == "tips"))
            thread = next((p for n, p in d["wps"] if n == "thread"))
            d["wps"][d["i"] + 1 : d["i"] + 1] = [
                ("retips", np.where(free[:, None], tips, back)),
                ("rethread", thread.copy()),
            ]
            how += f"; robot_0 shoulder not covered ({d['arms'].text()}): back to the raised tips point and thread again (attempt {len(d['thread_tries'])})"
        elif nxt in ("raise", "pull") and (not self._both_in(d)):
            return self._dress_abort(d, name, action, f"an arm is not in the shirt before the pull ({how})")
        d.update(i=d["i"] + 1, s=0.0, wait=0, stall=0, best=np.inf, since_best=0, pass_cov=[])
        d["a"] = np.where(free[:, None], d["a"], tips)
        if d["i"] == len(d["wps"]):
            d["phase"], d["wait"] = ("release", 0)
        return action

    def _refresh_waypoints(self):
        d, H = (self.dress, self.pose_filter.pose)
        front = next((p for n, p in d["wps"] if n == "front"))
        half = float(np.linalg.norm(front[0, :2] - front[1, :2])) / 2
        fresh = []
        for name, pts in waypoints(self.anatomy, half):
            pts = pts if self.sides[0] > 0 else pts[::-1]
            fresh.append(
                (name, np.c_[se2_apply(H, pts[:, :2]), pts[:, 2] + (d.get("dz", 0.0) if name in THREADING else 0.0)])
            )
        i = d.get("i", 0) if "a" in d else 0
        names = [n for n, _ in fresh]
        current = d["wps"][i][0] if i < len(d["wps"]) else None
        if current not in names:
            if current == "rise":
                d["wps"], d["i"] = ([d["wps"][i]] + fresh, 0)
            return
        d["wps"], d["i"] = (fresh, names.index(current))

    def _dress_adjust(self, d, delta, why):
        delta = float(np.clip(d["dz"] + delta, *HEIGHT_RANGE) - d["dz"])
        d["dz"] += delta
        for k, (n, pts) in enumerate(d["wps"]):
            if n in THREADING:
                pts = pts.copy()
                pts[:, 2] += delta
                d["wps"][k] = (n, pts)

    def _collar_keys(self, obs, H):
        keys = list(DEMO5_COLLAR)
        if not ("depth" in obs and "rgb" in obs) or self.anatomy is None:
            return keys
        p1, p2 = (np.asarray(DEMO5_COLLAR[0][0], float), np.asarray(DEMO5_COLLAR[1][0], float))
        pts, rgb = scene_points(obs, wrists=(1,))
        yel = pts[is_yellow(rgb)]
        if len(yel) < 5:
            return keys
        yh = np.c_[se2_apply(se2_inverse(H), yel[:, :2]), yel[:, 2]]
        m = (
            (np.abs(yh[:, 0] - p2[0]) < 2 * GRASP_REACH)
            & (yh[:, 1] < float(self.anatomy["head_back"]))
            & (yh[:, 2] > p2[2] - GRASP_REACH)
        )
        if m.sum() < 5:
            return keys
        sel = yh[m]
        low = sel[sel[:, 2] <= np.percentile(sel[:, 2], 10)]
        g = np.median(low, 0)
        if g[2] <= p2[2] + GRASP_REACH:
            return keys
        a = g + (p1 - p2)
        return [(tuple(a), -1.0), (tuple(g), 1.0), (DEMO5_COLLAR[4][0], -1.0), (DEMO5_COLLAR[5][0], -1.0)]

    def _dress_hold(self, obs, H, d, goal, active, action):
        name = d["wps"][d["i"]][0] if d["i"] < len(d["wps"]) else ""
        for r in np.flatnonzero(active):
            base_h = se2_apply(se2_inverse(H), np.asarray(obs["base_pose_world"], float)[r, :2][None])[0]
            x = d["stand_x"][r]
            if name in ("reup", "relift", "retips") and (r == d.get("rethread_robot") or d.get("rethread_pair")):
                x += np.sign(x) * RETHREAD_OUT
            hint = se2_apply(H, np.array([[x, base_h[1]]]))[0]
            fast = name in POST_PHASES
            action[r] = self._move(
                obs,
                r,
                dict(
                    tip_goal=(
                        goal[r],
                        d["hold"][r],
                        max(DRESS_CATCH_UP, 2 * d.get("post_v", 0.0)) if fast else DRESS_CATCH_UP,
                    ),
                    base_hint=(hint, STAND_HINT_WEIGHT),
                ),
                speed="fast" if fast else "fine" if d.get("slow") else "normal",
            )
        return action

    def _dress_abort(self, d, name, action, why):
        d["phase"], d["wait"] = ("release", 0)
        return action

    def _head_covered(self, obs, H, d):
        if "depth" not in obs or "rgb" not in obs or self.anatomy is None:
            return False
        if d.get("probes") is None:
            d["probes"] = shirt_state.probes(self.anatomy)
        pts, groups = d["probes"]
        head = shirt_state.summarize(shirt_state.label(obs, H, pts), groups).get("head", {})
        return not np.isnan(head.get("cloth", np.nan)) and head["cloth"] + head["front"] > 0

    def _redo_step3(self, obs, d, tips, action):
        d["s3_redo"] = True
        k = [n for n, _ in d["wps"]].index("head")
        last = dict(d["wps"])
        d["wps"] = d["wps"][:k] + [
            (n, last["head" if n == "raise" else n].copy()) for n in ("head", "raise", "pull", "down")
        ]
        d["throat_done"] = False
        d.update(
            i=k,
            phase="move",
            v8h=1,
            pd_tries={},
            pdb=None,
            a=tips.copy(),
            s=0.0,
            wait=0,
            stall=0,
            best=np.inf,
            since_best=0,
        )
        return self._pa_ease_start(obs, d, [0, 1], "v8h", action)

    def _throat_point(self, obs, H, tips):
        if not ("depth" in obs and "rgb" in obs) or self.anatomy is None:
            return None
        pts, rgb = scene_points(obs, wrists=(1,))
        yel = pts[is_yellow(rgb)]
        if len(yel) < 5:
            return None
        yh = np.c_[se2_apply(se2_inverse(H), yel[:, :2]), yel[:, 2]]
        m = (
            (np.abs(yh[:, 0]) < 2 * GRASP_REACH)
            & (yh[:, 2] < tips[:, 2].min())
            & (yh[:, 1] < float(self.anatomy["head_back"]))
        )
        if m.sum() < 5:
            return None
        sel = yh[m]
        deep = sel[sel[:, 1] >= np.percentile(sel[:, 1], 90)]
        return np.median(deep, 0)

    def _hem_on_crown(self, obs, H):
        if not ("depth" in obs and "rgb" in obs) or self.anatomy is None:
            return False
        pts, rgb = scene_points(obs, wrists=(0, 1))
        yel = pts[is_yellow(rgb)]
        if len(yel) < 5:
            return False
        yh = np.c_[se2_apply(se2_inverse(H), yel[:, :2]), yel[:, 2]]
        top = float(self.anatomy["head_top"])
        m = (
            (np.abs(yh[:, 0]) < 2 * GRASP_REACH)
            & (yh[:, 2] > top - GRASP_REACH)
            & (yh[:, 1] < float(self.anatomy["head_back"]))
        )
        return int(m.sum()) >= 5

    def _throat_start(self, d, tips):
        obs, H = (getattr(self, "_obs_now", None), self.pose_filter.pose)
        if obs is not None and self._hem_on_crown(obs, H):
            return "; throat stroke: the hem already lies on the head top"
        t = self._throat_point(obs, H, tips) if obs is not None else None
        if t is None:
            return "; throat stroke: hem at the throat not seen"
        w = lambda p: np.r_[se2_apply(H, np.asarray(p, float)[None, :2])[0], float(p[2])]
        up = np.array([0.0, 0.0, HEIGHT_STEP])
        fwd = t + np.array([0.0, *DEMO3_STROKE[0]])
        top = t + np.array([0.0, *DEMO3_STROKE[1]])
        pinch, back = (tips.copy(), tips.copy())
        pinch[1] = w(t)
        back[1] = w(fwd) - up
        d["rg"] = dict(
            stage="open",
            n=0,
            hold=tips.copy(),
            best=[np.inf, np.inf],
            since=[0, 0],
            who=[1],
            pinch=pinch,
            back=back,
            throat=True,
        )
        k = [n for n, _ in d["wps"]].index("raise")
        pts = tips.copy()
        pts[1] = w(top)
        d["wps"][k] = ("raise", pts)
        return "; throat stroke"

    def _may_stroke(self, d, r):
        side = int(np.sign(self.sides[r]))
        m = d["arms"].last.get(side) or {} if d["sensed"] else {}
        if m.get("hand") is None:
            return d["sensed"] and d["arms"].deep[side] >= OVER_FRONT
        return m["front"] >= OVER_FRONT

    def _hem_short(self, d):
        m = d["arms"].last.get(1) or {} if d["sensed"] else {}
        return m.get("hand") is not None and m["hand"] < 1.0

    def _tips_retry(self, d, tips, r=None, rethread=False, pair=False):
        r = int(np.flatnonzero(self.sides > 0)[0]) if r is None else int(r)
        targets = dict(d["wps"])
        H = self.pose_filter.pose
        up = tips.copy()
        for k in (0, 1) if pair else (r,):
            up_h = se2_apply(se2_inverse(H), tips[k : k + 1, :2])[0] + np.array(
                [np.sign(self.sides[k]) * RETHREAD_UP[0], 0.0]
            )
            up[k] = np.r_[se2_apply(H, up_h[None])[0], tips[k, 2] + RETHREAD_UP[1]]
        if pair:
            fix = [("reup", up)] + [
                ("re" + n, targets[n] + np.array([0.0, 0.0, TIPS_RETRY_DZ])) for n in ("lift", "tips")
            ]
            d.update(tips_retry=True, rethread_robot=None, rethread_pair=True)
            d["wps"][d["i"] + 1 : d["i"] + 1] = fix
            return f"; +x hand not fully covered ({d['arms'].text()}): both robots redo lift/tips {TIPS_RETRY_DZ:+.2f} m higher"
        d["rethread_pair"] = False
        o = 1 - r
        hold = tips.copy()
        if rethread:
            hold[o] = np.r_[targets["tips"][o][:2], tips[o][2]]
            up[o] = hold[o]
        fix = [("reup", up)]
        for n in ("lift", "tips"):
            pts = hold.copy()
            pts[r] = targets[n][r] + np.array([0.0, 0.0, TIPS_RETRY_DZ])
            fix.append(("re" + n, pts))
        if rethread:
            for n, p in d["wps"]:
                if n == "thread":
                    pts = p.copy()
                    fix.append(("rethread", pts))
        d["tips_retry"] = True
        d["rethread_robot"] = r
        self._retried(d).add(r)
        d["wps"][d["i"] + 1 : d["i"] + 1] = fix
        side = "+x" if self.sides[r] > 0 else "-x"
        return f"; {side} arm not in ({d['arms'].text()}): robot_{r} redoes lift/tips {TIPS_RETRY_DZ:+.2f} m higher" + (
            " and its own thread pass while the other robot holds" if rethread else ""
        )

    def _both_in(self, d):
        if d.get("routed"):
            return True
        return bool(d["sensed"]) and all((d["arms"].inside(int(np.sign(s))) for s in self.sides))

    def _covered_now(self, d, side):
        m = d["arms"].last.get(side) or {}
        return bool(
            d["sensed"] and m.get("hand") is not None and (m["hand"] >= 0.6) and (m.get("front", 0.0) >= OVER_FRONT)
        )

    def _shoulder_bare(self, d):
        if not d["sensed"]:
            return False
        sh = (d["arms"].last.get(int(np.sign(self.sides[0]))) or {}).get("shoulder")
        return sh is not None and sh <= 0.5

    def _retried(self, d):
        done = d.setdefault("retried", set())
        if d.get("tips_retry") and d.get("rethread_robot") is not None:
            done.add(int(d["rethread_robot"]))
        return done

    def _conveyor_path(self, d, inner=False, axis=False):
        H = self.pose_filter.pose
        front = next((p for n, p in d["wps"] if n == "front"))
        half = float(np.linalg.norm(front[0, :2] - front[1, :2])) / 2
        pts = conveyor_paths(self.anatomy, half, inner, axis)
        pts = pts if self.sides[0] > 0 else pts[::-1]
        return np.stack([np.c_[se2_apply(H, p[:, :2]), p[:, 2]] for p in pts])

    def _conveyor_progress(self, d):
        arms, now = (d["arms"], {})
        seen = arms.__dict__.get("hand_seen", {})
        for side in (1, -1):
            m = arms.last.get(side) or {}
            hand = seen.get(side)
            hand = m.get("hand") if hand is None else hand
            now[side] = tuple(
                (
                    float(v)
                    for v in (
                        -(1.0 if hand is None else hand),
                        m.get("bare") or 0.0,
                        m.get("front") or 0.0,
                        m.get("shoulder") or 0.0,
                    )
                )
            )
        best = d.get("cv_best")
        d["cv_best"] = {s: tuple((max(n, b) for n, b in zip(now[s], best[s]))) if best else now[s] for s in now}
        if best is None:
            return True
        moved = any((any((n > b for n, b in zip(now[s], best[s]))) for s in now))
        return moved
