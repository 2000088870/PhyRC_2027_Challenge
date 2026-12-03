"""Regrasp skill: hem at the head, conveyor strokes along the arms."""

import numpy as np
from dressing import arms_of
from geom import se2_apply
from perception import cloth_points, cloth_top_near
from plan import robot_state
from ctrl_util import pick_station, tilt_of
from params import (
    GRASP_REACH,
    GRASP_HOLD_STEPS,
    HEIGHT_STEP,
    PINCH_ABOVE_CLOTH,
    RELEASE_STEPS,
    SETTLE_GAIN,
    STALL_STEPS,
    TILT_RESUME,
    TIP_TOL,
    WAYPOINT_TOL,
)


class RegraspMixin:

    def _regrasp_step(self, obs, H, d, name, b, free, tips, action):
        g = d["rg"]
        threads = [p for n, p in d["wps"] if n == "thread"]
        grab, back = (threads[0], threads[-1])
        up = np.array([0.0, 0.0, HEIGHT_STEP])
        stage = g["stage"]
        if stage == "over" and "pinch" not in g:
            g["pinch"], seen, picked = (grab.copy(), [False, False], [None, None])
            g["back"] = back.copy()
            if g.get("final"):
                g["pinch"] = back.copy()
            if g.get("conveyor"):
                g["pinch"] = g["hold"].copy()
                end = self._conveyor_path(d, axis=True)[:, -1]
                g["back"] = np.c_[end[:, :2], back[:, 2]]
            if "depth" in obs and "rgb" in obs:
                stations = self._conveyor_path(d, axis=not g.get("final"))
                for r in (0, 1):
                    cloth = cloth_points(obs, r)
                    tops = [cloth_top_near(cloth, q[:2]) for q in stations[r]]
                    k = pick_station(tops, stations[r][:, 2], bool(g.get("final")))
                    if k is not None:
                        g["pinch"][r] = np.r_[stations[r][k][:2], tops[k] + PINCH_ABOVE_CLOTH]
                        seen[r], picked[r] = (
                            True,
                            (k, [None if z is None else round(z - q[2], 3) for z, q in zip(tops, stations[r])]),
                        )
            if g.get("final"):
                path = self._conveyor_path(d, inner=True)
                st_h = path[:, -1]
                seen = [False, False]
                arms_m = arms_of(self.anatomy)
                arm_half = max([a["half_width"] for a in arms_m.values() if np.isfinite(a["half_width"])], default=0.0)
                if "depth" in obs and "rgb" in obs:
                    for r in (0, 1):
                        cloth = cloth_points(obs, r)
                        z = cloth_top_near(cloth, st_h[r][:2])
                        if z is None:
                            continue
                        if z < st_h[r][2] - 2 * arm_half:
                            continue
                        step = path[r][-1][:2] - path[r][-2][:2]
                        p, steps = (st_h[r][:2].copy(), 0)
                        for _ in range(len(path[r])):
                            zq = cloth_top_near(cloth, p + step)
                            if zq is None or zq < st_h[r][2] - 2 * arm_half:
                                break
                            p, z, steps = (p + step, zq, steps + 1)
                        g["pinch"][r], seen[r] = (np.r_[p, z + PINCH_ABOVE_CLOTH], True)
                for r in (0, 1):
                    if not seen[r]:
                        g["pinch"][r] = g["hold"][r].copy()
                g["back"] = np.c_[st_h[:, :2], st_h[:, 2] - 2 * arm_half - HEIGHT_STEP]
                if d.get("v8h") == 1:
                    g["grab_only"] = True
        pinch = g.get("pinch", grab)
        goals = {
            "open": g["hold"],
            "up": g["hold"] + up,
            "over": pinch + up,
            "down": pinch,
            "close": g.get("closed_at", tips),
            "lift": pinch + up,
            "pull": (pinch if g.get("grab_only") else g.get("back", back)) + up,
        }[stage].copy()
        who = g.get("who", [0, 1])
        for r in (0, 1):
            if r not in who:
                goals[r] = g["hold"][r]
        action = self._dress_hold(obs, H, d, goals, np.array([True, True]), action)
        action[:, 8] = 0.0
        g["n"] += 1
        if stage == "open":
            action[who, 8] = -1.0
            done = g["n"] >= RELEASE_STEPS
        elif stage == "close":
            action[who, 8] = 1.0
            done = g["n"] >= GRASP_HOLD_STEPS
        else:
            done = True
            for r in who:
                err = float(np.linalg.norm(goals[r] - tips[r]))
                if err < g["best"][r] - SETTLE_GAIN:
                    g["best"][r], g["since"][r] = (err, 0)
                else:
                    g["since"][r] += 1
                tol = GRASP_REACH - PINCH_ABOVE_CLOTH if stage == "down" and g.get("conveyor") else WAYPOINT_TOL
                if g.get("final") and stage == "down":
                    tol = TIP_TOL
                done &= err < tol or g["since"][r] > STALL_STEPS
        if stage == "pull":
            tilt = tilt_of(np.asarray(obs["base_pose_world"], float)[:, 3:7])
            leaning = [r for r in who if tilt[r] > TILT_RESUME]
            if leaning and (not done):
                done = True
        if not done:
            return action
        order = ["open", "up", "over", "down", "close", "lift", "pull"]
        if g.get("throat") and stage in ("over", "down"):
            pass
        if stage == "down":
            g["closed_at"] = tips.copy()
        if stage == "pull" and g.get("conveyor"):
            d["rg"] = None
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0)
            if g.get("pair") and self._may_stroke(d, 1 - who[0]):
                r = 1 - who[0]
                d["rg"] = dict(
                    stage="open",
                    n=0,
                    hold=tips.copy(),
                    best=[np.inf, np.inf],
                    since=[0, 0],
                    who=[r],
                    conveyor=True,
                    pair=False,
                )
            return action
        if stage == "pull":
            if g.get("final") and d.get("v8h") == 1:
                d["v8h"] = 2
                w = dict(d["wps"])["head"]
                if np.linalg.norm(tips - w[::-1], axis=1).sum() < np.linalg.norm(tips - w, axis=1).sum():
                    d["wps"] = [
                        (n, q[::-1].copy()) if n in ("head", "raise", "pull", "down") else (n, q) for n, q in d["wps"]
                    ]
                d.update(wait=0)
            d["rg"] = None
            d.update(a=tips.copy(), s=0.0, stall=0, best=np.inf, since_best=0)
            return action
        g.update(stage=order[order.index(stage) + 1], n=0, best=[np.inf, np.inf], since=[0, 0])
        return action

    def _pa_ease_start(self, obs, d, who, nxt, action):
        rs = robot_state(obs["base_pose_world"], obs["joint_position"])
        tp = d.get("pa_taut") or [None, None]
        arm = [float(tp[r][4]) if tp[r] is not None else float(rs[r, 4]) for r in (0, 1)]
        d["pa_ease"] = dict(who=list(who), arm=arm, next=nxt, hold=rs.copy(), n=0, best=np.inf, since=0)
        return action

    def _hands_over_hem(self):
        obs = getattr(self, "_obs_now", None)
        if obs is None or "depth" not in obs or "rgb" not in obs:
            return []
        H = self.pose_filter.pose
        arms = arms_of(self.anatomy)
        bare, notes = ([], [])
        for r in (0, 1):
            a = arms[1 if self.sides[r] > 0 else -1]
            xy = se2_apply(H, np.asarray(a["hand"][:2], float)[None])[0]
            z = cloth_top_near(cloth_points(obs, r), xy)
            top = float(a["hand"][2])
            notes.append(f"robot_{r} cloth {('-' if z is None else round(z, 3))} hand top {top:.3f}")
            if z is not None and z >= top:
                bare.append(r)
        return bare
