"""PhyRC closed-loop staging and opt-in Step 3 lift trials.

Only public observations. The lift trial keeps the grippers open.
Runtime files: this adapter, rgbd_servo.py, static_robot_camera.json, step3_shell.py, robot_depth.py.

Bien the snapchg cua v16: dieu khien giong het v16 (4 file con giu nguyen byte),
chi them mot dieu kien chup anh khi anh RGB cua camera thay doi. Phep so sanh
chi doc obs['rgb'] (quan sat cong khai) va chay sau khi action da tinh xong.
"""
import os
import struct
import sys
import zlib
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from rgbd_servo import RGBDServo
from step3_shell import Step3Shell, STEP3_CONTROL_VERSION, lift_trial_from_env

SNAP=True
SNAP_DIR='/output/anh'
SNAP_EVERY=5.
FOCUSED_SNAP_EVERY=2.
FOCUSED_SNAP_COOLDOWN=0.5
SWEEP_UNKNOWN_CHANGE=0.05  # Fraction of the checked cells (five percentage points).
ROLL_SNAP_CHANGE_RAD=np.deg2rad(10.)
BRANCH_SNAP_COOLDOWN=0.5
SNAP_VERSION=STEP3_CONTROL_VERSION
SETTLED_SNAP_EVERY=5.
# Chup khi anh camera thay doi. Cac nguong duoi la gia thuyet ban dau, can chinh theo luot VM.
IMAGE_CHANGE_SNAP=True
IMAGE_CHANGE_STRIDE=8        # lay mau thua 1/8 moi chieu de so sanh nhanh
IMAGE_CHANGE_PIXEL_DELTA=12  # chenh lech muc xam (0-255) de coi mot pixel la da doi
IMAGE_CHANGE_FRACTION=0.02   # ty le pixel da doi trong mot camera de coi anh camera da doi
IMAGE_CHANGE_COOLDOWN=0.25   # giay mo phong toi thieu giua hai anh do thay doi (toi da 4 anh/s)


def sweep_snapshot_metrics(status):
    metrics = {}
    for robot in status['robots']:
        measured = robot['measured']
        if 'corridor' in measured:
            bodies = list(measured['corridor'].values())
            queries = sum(body['queries'] for body in bodies)
            unknown = sum(body['unknown'] for body in bodies)
            metrics[robot['robot']] = (
                None, unknown / queries if queries else None,
                frozenset({'corridor'}) if measured.get('obstacle_points') else frozenset(),
            )
            continue
        if 'sweep' not in measured:
            continue  # Trial phase changes already trigger a capture.
        sweep = measured.get('sweep') or {}
        bodies = list(sweep.get('body_reports', {}).values())
        queries = sum(body.get('query_cells', 0) for body in bodies)
        unknown = sum(body.get('unknown_cells', 0) for body in bodies)
        obstacles = frozenset(
            name for name, body in sweep.get('body_reports', {}).items()
            if body.get('obstacle_points', 0)
        )
        fraction = unknown / queries if queries else None
        metrics[robot['robot']] = (sweep.get('verified'), fraction, obstacles)
    return metrics


def masks(img):
    """Original RGB filter retained; servo consistently augments pale yellow."""
    r,g,b=[img[...,i].astype(int) for i in range(3)]
    return (b>r+60)&(b>g+60),(r>170)&(g>170)&(b<110)


def save_png(path,img):
    img=np.ascontiguousarray(img[...,:3],dtype=np.uint8)
    h,w=img.shape[:2]
    raw=b''.join(b'\x00'+img[y].tobytes() for y in range(h))
    def chunk(tag,data):
        content=tag+data
        return struct.pack('>I',len(data))+content+struct.pack('>I',zlib.crc32(content)&0xffffffff)
    with open(path,'wb') as stream:
        stream.write(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+
                     chunk(b'IDAT',zlib.compress(raw,6))+chunk(b'IEND',b''))


def image_signature(rgb):
    """Anh xam lay mau thua cua tung camera, dung lam moc so sanh."""
    sig=[]
    for im in rgb:
        a=np.asarray(im)[::IMAGE_CHANGE_STRIDE,::IMAGE_CHANGE_STRIDE].astype(np.int16)
        sig.append(a[...,:3].mean(axis=2) if a.ndim==3 else a)
    return sig


def changed_cameras(sig,ref):
    """Danh sach camera co ty le pixel doi >= IMAGE_CHANGE_FRACTION so voi anh da luu gan nhat."""
    if ref is None or len(ref)!=len(sig):
        return list(range(len(sig)))
    out=[]
    for i,(a,b) in enumerate(zip(sig,ref)):
        if a.shape!=b.shape or np.mean(np.abs(a-b)>IMAGE_CHANGE_PIXEL_DELTA)>=IMAGE_CHANGE_FRACTION:
            out.append(i)
    return out


def mark(img,x,y,color,size=5):
    h,w=img.shape[:2];x,y=int(round(x)),int(round(y))
    for d in (-1,0,1):
        if 0<=y+d<h:img[y+d,max(0,x-size):min(w,x+size+1)]=color
        if 0<=x+d<w:img[max(0,y-size):min(h,y+size+1),x+d]=color


def load_policy(checkpoint,observation_space,action_space):
    if checkpoint is not None:
        raise ValueError('Steps1+2 use public geometry, not a regression checkpoint')
    class Policy:
        def __init__(self):self.reset()

        def reset(self):
            self.dir=None;self.snap_t=-np.inf;self.error_log_t=-np.inf
            self.branch_losses=set()
            self.step3_shell=Step3Shell()
            self.lift_control=lift_trial_from_env(os.environ)
            self.branch_snap_t=-np.inf
            self.focused_snap_t=-np.inf
            self.snapshot_focus=False
            self.saved_roll=None
            self.saved_sweep={}
            self.saved_signature=None
            self.change_snap_t=-np.inf
            self.rgbd_servo=RGBDServo(masks,save_png,SNAP_DIR,SNAP_EVERY,SNAP)
            self.rgbd_servo.defer_roll = bool(self.lift_control and self.lift_control.defer_roll)
            print('[POLICY] '+self.rgbd_servo.VERSION,flush=True)
            if self.lift_control is None:
                print('[STEP3] '+Step3Shell.VERSION+' descent_enabled=false',flush=True)
            else:
                print(f'[STEP3] {STEP3_CONTROL_VERSION} mode={self.lift_control.mode}',flush=True)
            if SNAP:
                print(f'[SNAPSHOT] {SNAP_VERSION} focus_interval_s={FOCUSED_SNAP_EVERY:g}',flush=True)
                if IMAGE_CHANGE_SNAP:
                    print(f'[SNAPSHOT] image-change-v1 stride={IMAGE_CHANGE_STRIDE} '
                          f'pixel_delta={IMAGE_CHANGE_PIXEL_DELTA} fraction={IMAGE_CHANGE_FRACTION:g} '
                          f'cooldown_s={IMAGE_CHANGE_COOLDOWN:g}',flush=True)

        def snap(self,obs,stem):
            if not SNAP:return
            try:
                folder=self.rgbd_servo.folder(self)
                images=[np.array(x,dtype=np.uint8,copy=True) for x in obs['rgb']]
                self.rgbd_servo.annotate(images,mark)
                for robot in self.rgbd_servo.diag.get('step3',{}).get('robots',[]):
                    measured = robot.get('measured',{})
                    if 'depth_watch_pixel' in measured:
                        x, y = measured['depth_watch_pixel']
                        mark(images[measured['depth_watch_camera']],x,y,(255,40,40),size=3)
                    gap = measured.get('hem_gap_rgbd',{})
                    if gap and abs(self.rgbd_servo.t-gap['time_s']) < 1e-6:
                        for camera, result in gap['cameras'].items():
                            for sample in result['slices']:
                                if 'pixel' not in sample:
                                    continue
                                for x,y in sample['edge_pixels']:
                                    mark(images[camera],x,y,(100,255,100),size=1)
                                colour = (255,100,30) if sample['state']=='DEPTH_SEPARATES' else (200,70,255)
                                mark(images[camera],*sample['pixel'],colour,size=1)
                    pixels = measured.get('missing_table_pixels',{})
                    for index,coords in pixels.items():
                        for x,y in coords:
                            mark(images[index],x,y,(255,40,40),size=3)
                sep=np.full((256,4,3),255,np.uint8)
                parts=[]
                for i,im in enumerate(images):
                    if i:parts.append(sep)
                    parts.append(im)
                name=f'{stem}.png'
                save_png(str(folder/name),np.concatenate(parts,axis=1))
                print('[ANH] '+name,flush=True)
            except (OSError,ValueError,KeyError) as exc:
                print('[ANH] save failed: '+repr(exc),flush=True)

        def focused_snapshot(self, servo, status, obs):
            if not SNAP:
                return ()
            focus = servo.phase == 'ROLL' or status['phase'] != 'WAIT_STEP2'
            leaving = self.snapshot_focus and not focus
            entering = focus and not self.snapshot_focus
            self.snapshot_focus = focus
            if not (focus or leaving):
                return ()

            roll = (np.asarray(obs['joint_position'])[:, 10].copy()
                    if servo.phase == 'ROLL' or status['phase'] == 'S3_ROLL' else None)
            sweep = sweep_snapshot_metrics(status)
            tags = list(servo.events)
            if entering or leaving:
                tags.append('FOCUS_START' if entering else 'FOCUS_END')
            if servo.t - self.focused_snap_t >= FOCUSED_SNAP_COOLDOWN:
                if roll is not None and self.saved_roll is not None:
                    delta = roll - self.saved_roll
                    delta = np.arctan2(np.sin(delta), np.cos(delta))
                    if np.any(np.abs(delta) >= ROLL_SNAP_CHANGE_RAD):
                        tags.append('ROLL_PROGRESS')
                for robot, (verified, unknown, obstacles) in sweep.items():
                    if robot not in self.saved_sweep:
                        continue
                    old_verified, old_unknown, old_obstacles = self.saved_sweep[robot]
                    if obstacles - old_obstacles:
                        tags.append(f'SWEEP_OBSTACLE_APPEARED_R{robot}')
                    if old_obstacles - obstacles:
                        tags.append(f'SWEEP_OBSTACLE_LOST_R{robot}')
                    if verified != old_verified:
                        tags.append(f'SWEEP_STATUS_CHANGED_R{robot}')
                    if (unknown is not None and old_unknown is not None
                            and abs(unknown - old_unknown) >= SWEEP_UNKNOWN_CHANGE):
                        tags.append(f'SWEEP_COVERAGE_CHANGED_R{robot}')
            interval = (SETTLED_SNAP_EVERY if status['phase'] in ('S3_HOLD', 'S3_STOP', 'S3_PROBE_DONE')
                        else FOCUSED_SNAP_EVERY)
            if not tags and servo.t - self.focused_snap_t >= interval:
                tags.append(status['phase'] if status['phase'] != 'WAIT_STEP2' else servo.phase)
            if tags:
                self.focused_snap_t = servo.t
                self.saved_roll = roll
                self.saved_sweep = sweep
            return tuple(dict.fromkeys(tags))

        def __call__(self,obs):
            try:
                servo=self.rgbd_servo
                if self.lift_control is not None and self.lift_control.active:
                    # Once handed off, refresh measured geometry without
                    # reapplying the Step 2 high-air staging controller.
                    servo.events = []
                    servo.diag = {}
                    servo.update(obs, perception=False)
                    action, status = self.lift_control.advance(servo)
                else:
                    action=servo.step(obs)
                    if self.lift_control is None:
                        status=self.step3_shell.observe_servo(servo)
                    else:
                        self.lift_control.remember_table(servo)
                        if self.lift_control.start(servo):
                            action = self.lift_control.hold_bases(servo)
                            self.lift_control.phase = 'S3_PREFLIGHT'
                        status = self.lift_control.status('WAIT_STEP2', [])
                if self.lift_control is not None and self.lift_control.active:
                    servo.requested = action.copy()
                    servo.applied = action.copy()
                t=servo.t
                servo.diag['step3']=status
                if status['event']:
                    servo.events.append(status['previous_phase']+'_TO_'+status['phase'])
                    print('[STEP3] phase='+status['phase']+' stop_reason='+str(status['stop_reason']),flush=True)
                missing=servo.diag.get('align_evidence',{}).get('missing_patch_robots',[])
                losses=set(missing)
                new_losses=losses-self.branch_losses
                self.branch_losses=losses
                capture_loss=bool(SNAP and new_losses and t-self.branch_snap_t>=BRANCH_SNAP_COOLDOWN)
                if capture_loss:
                    servo.events.extend(f'STAGING_VIEW_LOST_R{r}' for r in sorted(new_losses))
                    self.branch_snap_t=t
                focused_tags = self.focused_snapshot(servo, status, obs)
                servo.finalize(self, capture_depth=capture_loss, snapshot_tags=focused_tags)
                tags=focused_tags or servo.events.copy()
                if not tags and t-self.snap_t>=SNAP_EVERY:tags=[servo.phase]
                signature=None
                if SNAP and IMAGE_CHANGE_SNAP and not tags and t-self.change_snap_t>=IMAGE_CHANGE_COOLDOWN:
                    signature=image_signature(obs['rgb'])
                    changed=changed_cameras(signature,self.saved_signature)
                    if changed:
                        tags=['IMAGE_CHANGED_C'+''.join(str(i) for i in changed)]
                        self.change_snap_t=t
                if tags:
                    stem = (f't{t:07.2f}_rgb' if focused_tags
                            else f't{t:07.2f}_{"__".join(tags)}')
                    self.snap_t=t;self.snap(obs,stem)
                    if SNAP and IMAGE_CHANGE_SNAP:
                        self.saved_signature=(signature if signature is not None
                                              else image_signature(obs['rgb']))
                return np.asarray(action,dtype=np.float32).reshape(2,9)
            except (ValueError,KeyError,IndexError,np.linalg.LinAlgError) as exc:
                self.rgbd_servo.stop('EXCEPTION_'+repr(exc))
                print('[RGBD] EXCEPTION_BRAKE '+repr(exc),flush=True)
                if self.lift_control is not None and self.lift_control.active:
                    if self.lift_control.failure is None:
                        self.lift_control.failure = 'S3_INVALID_OBSERVATION'
                    action = self.lift_control.stationary()
                    self.rgbd_servo.requested = action.copy()
                    self.rgbd_servo.applied = action.copy()
                    return action
                return np.zeros((2,9),np.float32)
    return Policy()
