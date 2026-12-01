"""Step 1 only: RGB-D hover, roll, re-observe, pair-ready. No grasp claim.

Uses public observations and bundled static robot/camera calibration. No Isaac
imports. Distance to fingertip LINK ORIGINS is a proxy, not surface clearance.
"""
import json
import time
from pathlib import Path
import numpy as np

RATES = np.array([0.616, 1.21, 1.54])  # base-left, total arm, lift
ROLL_DELTA = (np.pi/2, np.pi/2)  # Experimental; verify directions in simulator.


def rotation(q):
    q = np.asarray(q, float)
    norm = np.linalg.norm(q)
    if norm < 1e-8 or not np.isfinite(q).all():
        raise ValueError('Invalid quaternion')
    w, x, y, z = q / norm
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def transform(p, q):
    t = np.eye(4)
    t[:3, :3], t[:3, 3] = rotation(q), p
    return t


def points(t, p):
    return np.asarray(p) @ t[:3, :3].T + t[:3, 3]


def optical_mount(spec):
    eye, aim, up = (np.array(spec[k], float) for k in ('eye_mount_m', 'target_mount_m', 'up_mount'))
    forward = aim - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    t = np.eye(4)
    t[:3, :3], t[:3, 3] = np.column_stack((right, down, forward)), eye
    return t


class Kinematics:
    def __init__(self, path=None):
        self.data = json.loads(Path(path or Path(__file__).with_name('static_robot_camera.json')).read_text())
        self.names = self.data['joint_names']
        for j in self.data['joints']:
            j['_a'] = transform(j['p0'], j['q0'])
            j['_b_inv'] = np.linalg.inv(transform(j['p1'], j['q1']))

    def frames(self, q):
        values = dict(zip(self.names, q))
        out = {'base_footprint': np.eye(4)}
        pending = list(self.data['joints'])
        while pending:
            rest = []
            for j in pending:
                if j['parent'] not in out:
                    rest.append(j)
                    continue
                motion = np.eye(4)
                if j['kind'] != 'PhysicsFixedJoint':
                    axis = np.eye(3)['XYZ'.index(j['axis'])]
                    value = values[j['name']]
                    if j['kind'] == 'PhysicsPrismaticJoint':
                        motion[:3, 3] = axis * value
                    else:
                        motion[:3, :3] = rotation(np.r_[np.cos(value/2), axis*np.sin(value/2)])
                out[j['child']] = out[j['parent']] @ j['_a'] @ motion @ j['_b_inv']
            if len(rest) == len(pending):
                raise ValueError('Disconnected static robot joint tree')
            pending = rest
        return out


def unproject(depth, valid, mask, fov=70, limit=1800):
    h, w = depth.shape
    ys, xs = np.nonzero(mask & valid & np.isfinite(depth) & (depth > 0))
    if len(xs) > limit:
        idx = np.linspace(0, len(xs)-1, limit).astype(int)
        ys, xs = ys[idx], xs[idx]
    z = depth[ys, xs]
    f = w / (2*np.tan(np.deg2rad(fov)/2))
    return np.column_stack(((xs-w/2)*z/f, (ys-h/2)*z/f, z))


def fit_table(p, rng):
    """RANSAC on RGB-selected visible table, then least-squares refinement."""
    if len(p) < 100:
        return None
    best = np.zeros(len(p), bool)
    for _ in range(50):
        a, b, c = p[rng.choice(len(p), 3, replace=False)]
        n = np.cross(b-a, c-a)
        length = np.linalg.norm(n)
        if length < 1e-8:
            continue
        n /= length
        if abs(n[2]) < np.cos(np.deg2rad(12)):
            continue
        inliers = np.abs((p-a) @ n) < 0.006
        if inliers.sum() > best.sum():
            best = inliers
    if best.sum() < max(80, 0.55*len(p)):
        return None
    inliers = p[best]
    center = np.mean(inliers, axis=0)
    _, _, vh = np.linalg.svd(inliers-center, full_matrices=False)
    n = vh[-1]
    if n[2] < 0:
        n = -n
    residual = float(np.sqrt(np.mean(((inliers-center) @ n)**2)))
    if n[2] < np.cos(np.deg2rad(12)) or residual > 0.005:
        return None
    return n, -float(n @ center), residual


class RGBDServo:
    def __init__(self, masks, save_png, snap_dir, snap_every, snap_enabled=True):
        self.masks, self.save_png = masks, save_png
        self.snap_dir, self.snap_every, self.snap_enabled = snap_dir, snap_every, snap_enabled
        self.kin = Kinematics()
        self.rng = np.random.default_rng(7)  # RANSAC only; never an episode/spawn seed
        self.state = ['WAIT', 'WAIT']
        self.target = [None, None]
        self.stable = [None, None]
        self.progress = [None, None]
        self.latest = [None, None]
        self.reason = ['waiting NAV/PREP', 'waiting NAV/PREP']
        self.last_png, self.last_log = -1e9, -1e9
        self.started = [None, None]
        self.roll_target = [None, None]
        self.finished = False
        self.fault = None
        self.obs = None
        # Conservative experimental values; these are link-origin clearances.
        self.hover = 0.10
        self.roll_clearance = 0.12
        self.ready_s = 0.6

    def update(self, obs):
        for name, shape in [('depth', (5,256,256,1)), ('depth_valid', (5,256,256,1)),
                            ('grasp_pose_base', (2,7)), ('fingertip_position_base', (2,2,3))]:
            if np.asarray(obs[name]).shape != shape:
                raise ValueError(f'{name}: expected {shape}')
        self.obs = obs

    def geometry(self, r):
        obs = self.obs
        q = np.asarray(obs['joint_position'], float)[r]
        bp = np.asarray(obs['base_pose_world'], float)[r]
        gp = np.asarray(obs['grasp_pose_base'], float)[r]
        fp = np.asarray(obs['fingertip_position_base'], float)[r]
        frames = self.kin.frames(q)
        # Anchor the joint tree to the measured grasp link. This avoids assuming
        # the public base/root frame is identical to the USD base_footprint.
        root = transform(gp[:3], gp[3:]) @ np.linalg.inv(frames['grasp_center_link'])
        world = transform(bp[:3], bp[3:])
        for k, name in enumerate(('gripper_fingertip_left_link', 'gripper_fingertip_right_link')):
            expected = (root @ frames[name])[:3, 3]
            if np.linalg.norm(expected-fp[k]) > 0.02:
                raise ValueError('Static FK disagrees with public fingertip positions >2 cm')
        return q, world, root, frames, points(world, gp[:3]), points(world, fp)

    def perceive(self, r, geo):
        q, world, root, frames, grip, tips = geo
        # Head sees the shirt when the wrist is occluded or rolls. Both camera
        # types are tried; no overview world pose or audit metadata is used.
        for camera in (3+r, 1+r):
            im = np.asarray(self.obs['rgb'])[camera]
            blue, yellow = self.masks(im)
            yy, xx = np.nonzero(blue)
            if len(xx) < 400:
                continue
            # Near-side hem, relative to observed shirt. Excludes collar and
            # most sleeve stripes; never a fixed wrist pixel rectangle.
            bottom = float(np.percentile(yy, 96))
            hem_mask = yellow & (np.indices(yellow.shape)[0] >= bottom-18)
            dep = np.asarray(self.obs['depth'])[camera, ..., 0]
            valid = np.asarray(self.obs['depth_valid'])[camera, ..., 0].astype(bool)
            spec = self.kin.data['cameras'][camera-1]
            valid &= (dep >= spec['clip_m'][0]) & (dep <= spec['clip_m'][1])
            camera_world = world @ root @ frames[spec['mount_role']] @ optical_mount(spec)
            hem = points(camera_world, unproject(dep, valid, hem_mask, spec['horizontal_fov_deg']))
            if len(hem) < 20:
                continue
            # World X ordering matches this legacy approach layout (robot_0
            # left, robot_1 right). Reject reversed layouts rather than swapping.
            side_x = np.quantile(hem[:, 0], 0.2 if r == 0 else 0.8)
            local = hem[np.abs(hem[:, 0]-side_x) < 0.025]
            if len(local) < 8:
                continue
            target = np.median(local, axis=0)
            # Select neutral-color table surrounding the observed garment.
            grid_y, grid_x = np.indices(blue.shape)
            roi = ((grid_x > xx.min()-24) & (grid_x < xx.max()+24)
                   & (grid_y > yy.min()-18) & (grid_y < yy.max()+25))
            neutral = (np.ptp(im.astype(float), axis=2) < 28) & (im.mean(axis=2) > 90)
            table_points = points(camera_world, unproject(dep, valid, roi & neutral & ~(blue|yellow)))
            if len(table_points):
                table_points = table_points[np.linalg.norm(table_points[:,:2]-target[:2], axis=1) < 0.65]
            plane = fit_table(table_points, self.rng)
            if plane is None:
                continue
            n, d, residual = plane
            height = float(n @ target+d)
            if not -0.012 < height < 0.04:
                continue
            if self.target[r] is not None:
                if np.linalg.norm(target-self.target[r]) > 0.08:
                    continue
                target = 0.75*self.target[r]+0.25*target
            self.target[r] = target
            return dict(target=target, normal=n, offset=d, camera=camera,
                        plane_rms=residual, tip_heights=tips@n+d, grip=grip)
        return None

    def move(self, r, action, geo, goal, speed=0.035):
        q, world, root, frames, grip, tips = geo
        # Local measured-state-anchored numerical Jacobian: base-left, total
        # extension, lift. No collision meshes or simulator Jacobian API.
        jac = np.empty((3,3))
        jac[:,0] = world[:3,1]
        for col, idx in ((1, slice(4,8)), (2, 3)):
            trial = q.copy()
            trial[idx] += 0.001/4 if col == 1 else 0.001
            moved = world @ root @ self.kin.frames(trial)['grasp_center_link']
            jac[:,col] = (moved[:3,3]-grip)/0.001
        if np.linalg.cond(jac) > 50:
            raise ValueError('Ill-conditioned approach Jacobian')
        error = goal-grip
        velocity = 1.4*error
        velocity *= min(1.0, speed/max(np.linalg.norm(velocity), 1e-9))
        rates = np.linalg.solve(jac, velocity)
        normalized = np.clip(rates/RATES, -0.15, 0.15)
        action[r, [1,4,3]] = normalized
        if q[3] <= 0.05 and action[r,3] < 0 or q[3] >= 1.0 and action[r,3] > 0:
            raise ValueError('Lift approach limit')
        extension = q[4:8].sum()
        if extension <= 0.025 and action[r,4] < 0 or extension >= 0.47 and action[r,4] > 0:
            raise ValueError('Arm approach limit; reposition required')
        return float(np.linalg.norm(error))

    def arm_step(self, arm, args):
        t, jp, bp, *rest = args
        action = args[-1]
        r = arm.r
        if self.fault:
            action[r] = 0
            return
        if arm.s in ('NAV', 'OPEN', 'PREP', 'IDLE', 'LOST'):
            arm.step(*args)
            return
        if self.started[r] is None:
            self.started[r] = t
            self.state[r] = 'HOVER'
            self.roll_target[r] = float(jp[10] + ROLL_DELTA[r])
        arm.s = 'CL_'+self.state[r]
        action[r] = 0
        action[r,8] = -1  # Step 1 explicitly keeps fingers open.
        tilt = np.degrees(np.arccos(np.clip(rotation(bp[3:])[2,2], -1, 1)))
        if tilt > 3.5:
            self.fault = f'R{r} base tilt {tilt:.1f} deg'
            return
        if t-self.started[r] > 90 and self.state[r] != 'READY':
            self.fault = f'R{r} approach timeout'
            return
        geo = self.geometry(r)
        data = self.perceive(r, geo)
        self.latest[r] = data
        if data is None:
            self.stable[r] = None
            if self.state[r] == 'READY':
                self.state[r] = 'VERIFY'
                arm.s = 'CL_VERIFY'
            self.reason[r] = 'No reliable hem/depth/table; stationary re-observation'
            return
        n, d, grip = data['normal'], data['offset'], data['grip']
        tips = geo[-1]
        if float(np.min(data['tip_heights'])) < 0.035:
            self.fault = f'R{r} fingertip-origin clearance <3.5 cm'
            return
        # During roll, reserve the entire fingertip-origin orbit about grasp
        # center. This does not certify palm/finger surface clearance.
        radius = float(np.max(np.linalg.norm(tips-grip, axis=1)))
        clearance = max(self.hover, radius+0.06, self.roll_clearance)
        goal = data['target'] + n*clearance
        error = self.move(r, action, geo, goal)
        self.reason[r] = f"cam={data['camera']} error={error:.3f}m low_tip={min(data['tip_heights']):.3f}m"
        if error > 0.018:
            if self.state[r] == 'READY':
                self.state[r] = 'VERIFY'
                arm.s = 'CL_VERIFY'
            self.stable[r] = None
            if self.progress[r] is None or t-self.progress[r][0] > 3:
                if self.progress[r] is not None and error > self.progress[r][1]-0.004:
                    self.fault = f'R{r} approach not reducing error'
                self.progress[r] = (t, error)
            return
        self.progress[r] = None
        if self.state[r] == 'HOVER':
            self.stable[r] = t if self.stable[r] is None else self.stable[r]
            if t-self.stable[r] >= self.ready_s:
                self.state[r], self.stable[r] = 'ROLL', None
        elif self.state[r] == 'ROLL':
            err = self.roll_target[r]-jp[10]
            if abs(err) > 0.035:
                action[r,7] = float(np.clip(1.2*err/5.5, -0.06, 0.06))
                self.stable[r] = None
            else:
                self.state[r], self.stable[r] = 'VERIFY', None
        elif self.state[r] in ('VERIFY', 'READY'):
            if abs(self.roll_target[r]-jp[10]) > 0.06:
                self.state[r], self.stable[r] = 'ROLL', None
            else:
                self.stable[r] = t if self.stable[r] is None else self.stable[r]
                if t-self.stable[r] >= self.ready_s:
                    self.state[r] = 'READY'
        arm.s = 'CL_'+self.state[r]

    def annotate(self, images, mark):
        """Magenta: observed target; cyan: public fingertip link origins."""
        for r in (0,1):
            if self.latest[r] is None:
                continue
            geo = self.geometry(r)
            q, world, root, frames, grip, tips = geo
            for camera in (1+r,3+r):
                spec = self.kin.data['cameras'][camera-1]
                t = world @ root @ frames[spec['mount_role']] @ optical_mount(spec)
                xyz = points(np.linalg.inv(t), np.vstack((self.latest[r]['target'],tips)))
                f = 256/(2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
                for k,p in enumerate(xyz):
                    if p[2] <= 0:
                        continue
                    u,v = 128+f*p[:2]/p[2]
                    if 0 <= u < 256 and 0 <= v < 256:
                        mark(images[camera],u,v,(255,0,255) if k==0 else (0,255,255),4)

    def finalize(self, t, action, owner):
        if self.fault:
            action[:] = 0
        if not self.fault and all(s == 'READY' for s in self.state) and all(x is not None for x in self.latest):
            if not self.finished:
                print('[RGBD] BOTH_READY: step 1 completed; maintain hover, no close/lower/lift', flush=True)
                owner.events.append('BOTH_READY_STEP1')
                self.finished = True
        else:
            self.finished = False
        if t-self.last_log >= 1:
            print(f'[RGBD] t={t:.2f} states={self.state} reason={self.reason} fault={self.fault}', flush=True)
            self.last_log = t
        if self.snap_enabled and t-self.last_png >= self.snap_every:
            # Preserve original RGB montage; add a separate 5-camera depth
            # montage and mask PNG. No depth replaces the original RGB.
            try:
                if owner.dir is None:
                    owner.dir = str(Path(self.snap_dir)/time.strftime('lan_%m%d_%H%M%S'))
                folder = Path(owner.dir or self.snap_dir)
                folder.mkdir(parents=True, exist_ok=True)
                dep = np.asarray(self.obs['depth'])[...,0]
                valid = np.asarray(self.obs['depth_valid'])[...,0].astype(bool)
                normalized = np.clip(np.nan_to_num(dep)/np.array([10,3,3,5,5])[:,None,None], 0, 1)
                gray = np.where(valid & np.isfinite(dep), 255*(1-normalized), 0).astype(np.uint8)
                for name, data in [('depth', gray), ('depth_valid', valid.astype(np.uint8)*255)]:
                    row = np.concatenate([np.repeat(x[...,None],3,axis=2) for x in data], axis=1)
                    self.save_png(str(folder/f't{t:06.1f}_{name}.png'), row)
            except OSError as exc:
                print(f'[RGBD PNG] {exc}', flush=True)
            self.last_png = t
