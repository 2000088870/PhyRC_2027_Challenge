"""plan.py"""

import argparse
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geom import wrap, yaw_of
from perception import ManikinPoseFilter, shirt_centroid, shirt_geometry

CAMS = ("overview", "robot_0_wrist", "robot_1_wrist", "robot_0_head", "robot_1_head")
KEEP_TOL = np.array([0.01, 0.01, 0.02, 0.005, 0.005, 0.03, 0.03, 0.03])


def robot_state(base_pose, joints):
    base_pose, joints = (np.asarray(base_pose), np.asarray(joints))
    return np.concatenate(
        [
            base_pose[..., :2],
            yaw_of(base_pose[..., 3:7])[..., None],
            joints[..., 3:4],
            joints[..., 4:8].sum(-1, keepdims=True),
            joints[..., 8:11],
        ],
        -1,
    )


def runtime_obs(group, i):
    return {
        "rgb": np.stack([group[f"{c}_rgb"][i] for c in CAMS]),
        "depth": np.stack([group[f"{c}_depth"][i] for c in CAMS]),
        "depth_valid": np.stack([group[f"{c}_depth_valid"][i] for c in CAMS]),
        "base_pose_world": group["base_pose_world"][i].reshape(2, 7),
        "grasp_pose_base": group["grasp_pose_base"][i].reshape(2, 7),
        "fingertip_position_base": group["fingertip_position_base"][i].reshape(2, 2, 3),
    }


def demo_grasp_path(obs, actions, states, start, stop, hem):
    from geom import pose_matrix

    along = hem["along"] / np.linalg.norm(hem["along"])
    out = hem["outward"] / np.linalg.norm(hem["outward"])
    steps = np.arange(start, stop + 1)
    base = obs["base_pose_world"][start : stop + 1].reshape(len(steps), 2, 7)
    tips = obs["fingertip_position_base"][start : stop + 1].reshape(len(steps), 2, 2, 3)
    mid = np.zeros((len(steps), 2, 3))
    for i in range(len(steps)):
        for r in (0, 1):
            w = (pose_matrix(base[i, r]) @ np.r_[tips[i, r].mean(0), 1.0])[:3]
            d = w[:2] - hem["corners"][0]
            mid[i, r] = [d @ along, d @ out, w[2] - hem["table_z"]]
    grip = np.zeros((len(steps), 2), np.int8)
    for r in (0, 1):
        column = actions[start : stop + 1, 9 * r + 8]
        grip[column > 0.5, r], grip[column < -0.5, r] = (1, -1)
    yaw = wrap(states[start : stop + 1, :, 2] - np.arctan2(out[1], out[0]))
    return dict(
        grasp_path_mid=mid.astype(np.float32),
        grasp_path_yaw=yaw.astype(np.float32),
        grasp_path_wrist=states[start : stop + 1, :, 5:8].astype(np.float32),
        grasp_path_grip=grip,
    )


def build(path, split_mid=None):
    import h5py

    with h5py.File(path, "r") as h:
        demo = h["data/demo_0"]
        obs, actions = (demo["obs"], demo["actions"][:])
        n = len(actions)
        states = robot_state(obs["base_pose_world"][:].reshape(n, 2, 7), obs["joint_position"][:].reshape(n, 2, 13))
        grip = np.zeros((n, 2), np.int8)
        for robot in (0, 1):
            column = actions[:, 9 * robot + 8]
            grip[column > 0.5, robot], grip[column < -0.5, robot] = (1, -1)
        first_close = []
        for robot in (0, 1):
            closes = np.flatnonzero(grip[:, robot] == 1)
            if not len(closes):
                raise ValueError(f"robot_{robot} never closes its gripper in this demo")
            first_close.append(int(closes[0]))
        grasp_done = max(first_close)
        pose_filter = ManikinPoseFilter()
        for i in range(pose_filter.frames):
            pose_filter.update(runtime_obs(obs, i))
        grasp_base = np.stack([states[first_close[r], r, :2] for r in (0, 1)])
        arrived = np.linalg.norm(states[:, :, :2] - grasp_base, axis=-1).max(1) < 0.4
        speed = np.abs(np.diff(states, axis=0)).max(axis=(1, 2))
        still = np.r_[False, np.convolve(speed < 0.001, np.ones(10), "full")[: n - 1] >= 10]
        measure = int(np.flatnonzero((arrived & still)[: min(first_close)])[0])
        shirt, geometry = ([], [])
        for i in range(measure, measure + 5):
            frame = runtime_obs(obs, i)
            centroid = shirt_centroid(frame)
            if centroid is not None:
                shirt.append(centroid)
                found = shirt_geometry(frame, centroid[:2])
                if found is not None:
                    geometry.append(found)
        if not shirt or not geometry:
            raise ValueError("Shirt not measurable at the measurement keyframe")
        hem = {key: np.median([g[key] for g in geometry], 0) for key in ("corners", "outward", "along", "table_z")}
        grasp_path = demo_grasp_path(obs, actions, states, measure, grasp_done, hem)
    moved = np.linalg.norm(states[:, :, :2] - states[grasp_done, :, :2], axis=-1).min(1) > 0.5
    if split_mid is not None:
        moved = np.linalg.norm(states[:, :, :2].mean(1) - states[grasp_done, :, :2].mean(0), axis=-1) > split_mid
    split = int(np.flatnonzero(moved & (np.arange(n) > grasp_done))[0])
    keep, last = ([0], states[0])
    for i in range(1, n):
        if measure < i < grasp_done:
            continue
        delta = np.abs(states[i] - last)
        delta[:, 2] = np.abs(wrap(states[i, :, 2] - last[:, 2]))
        if grip[i].any() and i > grasp_done or i in (split, measure, grasp_done) or (delta > KEEP_TOL).any():
            keep.append(i)
            last = states[i]
    keep = np.array(keep)
    grip = grip[keep]
    grip[keep == grasp_done] = 0
    return dict(
        states=states[keep].astype(np.float32),
        grip=grip,
        step=keep.astype(np.int32),
        frame=(keep >= split).astype(np.int8),
        manikin_pose=np.asarray(pose_filter.pose, np.float64),
        manikin_rms=np.float64(pose_filter.rms or -1),
        shirt=np.median(shirt, 0),
        split_step=np.int32(split),
        measure_keyframe=np.int32(np.flatnonzero(keep == measure)[0]),
        grasp_keyframe=np.int32(np.flatnonzero(keep == grasp_done)[0]),
        grasp_order=np.int32(np.argsort(first_close, kind="stable")),
        grasp_wrist=np.stack([states[first_close[r], r, 5:8] for r in (0, 1)]).astype(np.float32),
        hem_corners=np.median([g["corners"] for g in geometry], 0),
        **grasp_path,
        table_z=np.float64(np.median([g["table_z"] for g in geometry])),
        source=np.array(str(path)),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--split-mid",
        type=float,
        default=None,
        help="leave the table once the base midpoint moves farther than this (m), instead of each base > 0.5 m",
    )
    args = parser.parse_args()
    plan = build(args.dataset, args.split_mid)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, **plan)


if __name__ == "__main__":
    main()
