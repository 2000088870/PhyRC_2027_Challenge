"""Shortlist pre-descent teleop motions from public policy observations."""

import argparse
from collections import Counter
import json
from pathlib import Path

import h5py
import numpy as np


FIELDS = [
    "base_forward_velocity", "base_left_velocity", "base_yaw_velocity",
    "lift_velocity", "arm_extension_velocity", "wrist_yaw_velocity",
    "wrist_pitch_velocity", "wrist_roll_velocity", "gripper_command",
]
MOVES = {
    "retract": (4, -1, .005),
    "yaw": (5, 0, np.deg2rad(2)),
    "pitch": (6, 0, np.deg2rad(2)),
    "roll": (7, 0, np.deg2rad(2)),
}


def runs(mask):
    edges = np.flatnonzero(np.diff(mask.astype(np.int8), prepend=0, append=0))
    return zip(edges[::2], edges[1::2])


def boundaries(episode, field, shape):
    before = episode[f"obs/{field}"][:].reshape(shape)
    after = episode[f"next_obs/{field}"][:].reshape(shape)
    if not (np.isfinite(before).all() and np.isfinite(after).all()):
        raise ValueError(f"nonfinite {field}")
    if not np.allclose(before[1:], after[:-1], atol=1e-5, rtol=0):
        raise ValueError(f"discontinuous {field}")
    return np.concatenate([before, after[-1:]], axis=0)


def shortlist(episode):
    n = len(episode["actions"])
    if n < 2 or episode["actions"].shape != (n, 18):
        raise ValueError("invalid action shape")
    actions = episode["actions"][:].reshape(n, 2, 9)
    if not np.isfinite(actions).all() or np.any(np.abs(actions) > 1):
        raise ValueError("invalid action values")
    t = boundaries(episode, "simulation_time_s", (n,))
    if not np.allclose(np.diff(t), .05, atol=1e-5, rtol=0):
        raise ValueError("expected continuous 20 Hz observations")
    q = boundaries(episode, "joint_position", (n, 2, 13))
    closed = boundaries(episode, "gripper_close_command", (n, 2)).astype(bool)
    for robot in range(2):
        for camera in ("wrist", "head"):
            for stream in ("obs", "next_obs"):
                prefix = f"{stream}/robot_{robot}_{camera}_"
                for key in ("rgb", "depth", "depth_valid"):
                    if len(episode[prefix + key]) != n:
                        raise ValueError(f"unaligned {prefix + key}")
    candidates = []
    for robot in range(2):
        command = actions[:, robot]
        lift = q[:, robot, 3]
        for close in np.flatnonzero(~closed[:-1, robot] & closed[1:, robot]) + 1:
            # Find the most recent measured descent before a close command.
            # Closing is a phase marker only and carries no grasp-success label.
            last = max(0, close - 240)
            lowering = [
                i for i, end in runs(command[:close, 3] < -.05)
                if i >= last and lift[i] - lift[end] >= .005
            ]
            if not lowering:
                continue
            lower = lowering[-1]
            start = max(0, lower - 60)
            for move, (axis, direction, minimum) in MOVES.items():
                other = np.delete(command[:, :8], axis, axis=1)
                idle = (np.abs(other) <= .05).all(axis=1)
                for sign in ((direction,) if direction else (-1, 1)):
                    active = idle & ~closed[:-1, robot] & (sign * command[:, axis] > .05)
                    active[:start] = False
                    active[lower:] = False
                    value = (q[:, robot, 4:8].sum(axis=1) if axis == 4
                             else q[:, robot, axis + 3])
                    for first, end in runs(active):
                        if end - first < 3 or closed[end, robot]:
                            continue
                        delta = float(value[end] - value[first])
                        if axis != 4:
                            delta = float(np.arctan2(np.sin(delta), np.cos(delta)))
                        if sign * delta < minimum:
                            continue
                        rgbd = []
                        for camera in ("wrist", "head"):
                            key = f"robot_{robot}_{camera}_"
                            usable = []
                            for stream, frame in (("obs", first), ("next_obs", end - 1)):
                                depth = episode[f"{stream}/{key}depth"][frame]
                                valid = episode[f"{stream}/{key}depth_valid"][frame].astype(bool)
                                usable.append(bool(np.any(valid & np.isfinite(depth) & (depth > 0))))
                            if all(usable):
                                rgbd.append(camera)
                        if rgbd:
                            candidates.append(dict(
                                robot=robot, move=move, actions=[int(first), int(end)],
                                lower_action=int(lower), close_observation=int(close),
                                delta=round(delta, 6), unit="m" if axis == 4 else "rad",
                                robot_camera_pairs=rgbd, review="needs_visibility_check",
                            ))
    return candidates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    episodes, skipped = [], []
    files = sorted(set(args.data.rglob("policy.hdf5")) | set(args.data.glob("demo_*.hdf5")))
    for path in files:
        source = path.relative_to(args.data).as_posix()
        try:
            with h5py.File(path, "r") as h5:
                if h5.attrs.get("schema") != "phyrc-policy-dataset-v1" or not h5.attrs.get("complete"):
                    raise ValueError("unsupported or incomplete file")
                contract = json.loads(h5.attrs["contract_json"])
                if [f["name"] for f in contract["action"]["fields"]] != FIELDS:
                    raise ValueError("unexpected action layout")
                for name, episode in h5["data"].items():
                    try:
                        if not episode.attrs.get("complete"):
                            raise ValueError("incomplete episode")
                        episodes.append(dict(source=source, episode=name, candidates=shortlist(episode)))
                    except (KeyError, OSError, ValueError) as exc:
                        skipped.append(dict(source=source, episode=name, reason=str(exc)))
        except (KeyError, OSError, ValueError) as exc:
            skipped.append(dict(source=source, reason=str(exc)))
    summary = dict(
        episodes=len(episodes), episodes_with_candidates=sum(bool(e["candidates"]) for e in episodes),
        candidates_by_motion=Counter(c["move"] for e in episodes for c in e["candidates"]),
        skipped=len(skipped),
    )
    report = dict(
        summary=summary,
        index="actions [start,end); compare obs[start] with next_obs[end-1]",
        scope="shortlist for review; a nonempty RGB-D pair does not prove sweep coverage improved",
        episodes=episodes, skipped=skipped,
    )
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
