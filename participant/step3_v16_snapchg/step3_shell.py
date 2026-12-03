"""Step-3 preflight diagnostics and opt-in lift-only trials."""
import math
from copy import deepcopy
from dataclasses import dataclass
import numpy as np

import robot_depth


class Step3Shell:
    VERSION = 'step3-sweep-v2'
    PHASES = ('WAIT_STEP2', 'S3_PREFLIGHT', 'S3_HOLD', 'S3_LOWER',
              'S3_VERIFY', 'S3_RETREAT', 'S3_READY_FOR_INSERT', 'S3_STOP')

    def __init__(self):
        self.phase = 'WAIT_STEP2'
        self.started = None
        self.last_time = None
        self.stop_reason = None
        self.stop_time = None
        self.stop_snapshot = None
        self.latched_faults = []

    def tick(self, now, step2_ready, observations):
        previous = self.phase
        faults = []
        if not math.isfinite(now) or (self.last_time is not None and now <= self.last_time):
            faults.append('S3_TIME_INVALID')
        else:
            self.last_time = now
        if len(observations) != 2:
            faults.append('S3_PAIR_INPUT_INVALID')
        if faults:
            self.phase = 'S3_STOP'
        elif self.phase != 'S3_STOP':
            if self.started is None and step2_ready:
                self.started = now
                self.phase = 'S3_PREFLIGHT'
            elif self.started is not None:
                self.phase = 'S3_HOLD'
                if now - self.started >= 12.:
                    self.phase = 'S3_STOP'
                    faults.append('S3_PREFLIGHT_TIMEOUT')
        robots = []
        for robot, observation in enumerate(observations):
            blockers = []
            if not step2_ready:
                blockers.append('S3_STEP2_NOT_READY')
            for key, code in (
                ('region_visible', 'S3_REGION_MISSING'),
                ('plane_fresh', 'S3_PLANE_STALE'),
                ('pose_ok', 'S3_POSE_OUTSIDE_STAGING'),
                ('pair_clear', 'S3_PAIR_GUARD')):
                if not observation.get(key, False):
                    blockers.append(code)
            # None means this measurement/certificate has not been implemented.
            for key, code in (
                ('local_table_verified', 'S3_LOCAL_TABLE_UNVERIFIED'),
                ('swept_volume_verified', 'S3_SWEEP_UNVERIFIED'),
                ('stopping_distance_verified', 'S3_STOPPING_DISTANCE_UNVERIFIED')):
                if observation.get(key) is not True:
                    blockers.append(code)
            height = observation.get('hover_clearance_m')
            if height is None or not math.isfinite(height):
                blockers.append('S3_CLEARANCE_UNAVAILABLE')
            elif height < .080:
                blockers.append('S3_ENTRY_TOO_LOW')
            blockers.append('S3_EXECUTOR_PENDING')
            robots.append(dict(robot=robot, blockers=blockers,
                               measured=deepcopy(observation),
                               evidence_status={key: ('UNIMPLEMENTED' if observation.get(key) is None
                                   else 'VERIFIED' if observation.get(key) is True else 'REJECTED')
                                   for key in ('local_table_verified', 'swept_volume_verified',
                                               'stopping_distance_verified')}))
        # Preserve the first stop and its evidence. Later observations remain
        # visible under robots/current_faults without rewriting history.
        if self.phase == 'S3_STOP' and self.stop_snapshot is None:
            self.stop_reason = faults[0] if faults else 'S3_STOP_UNSPECIFIED'
            self.stop_time = now if math.isfinite(now) else None
            self.stop_snapshot = deepcopy(dict(step2_ready=bool(step2_ready), robots=robots,
                                               faults=faults, previous_phase=previous))
        for fault in faults:
            if fault not in self.latched_faults:
                self.latched_faults.append(fault)
        return dict(phase=self.phase, previous_phase=previous,
                    version=self.VERSION,
                    event=previous != self.phase, step2_ready=bool(step2_ready),
                    step3_complete=False, descent_authorized=False,
                    retreat_authorized=False, faults=self.latched_faults.copy(),
                    current_faults=faults, stop_reason=self.stop_reason,
                    stop_time_s=self.stop_time, stop_snapshot=deepcopy(self.stop_snapshot),
                    stop_age_s=(max(0., now-self.stop_time) if self.stop_time is not None
                                and math.isfinite(now) else None),
                    robots=robots, descent_enabled=False,
                    mode='diagnostic_shell')

    def observe_servo(self, servo):
        observations = []
        reports = servo.alignment_report or []
        age = servo.t - getattr(servo, 'alignment_report_time', -1e9)
        fresh = 0. <= age <= .15
        for robot in (0, 1):
            report = reports[robot] if len(reports) == 2 and fresh else {}
            observations.append(dict(
                region_visible=servo.patch_debug[robot].get('outcome') == 'STAGING_REGION_VISIBLE'
                    and not (robot in servo.diag.get('align_evidence', {}).get('missing_patch_robots', [])),
                plane_fresh=bool(servo.diag.get('align_evidence', {}).get('plane_fresh', False)),
                pose_ok=bool(fresh and report and not report.get('blockers')),
                pair_clear=bool(not servo.diag.get('base_guard_active', True) and servo.fault is None),
                hover_clearance_m=report.get('hover_clearance_m'),
                staging_report_fresh=bool(fresh),
                staging_blockers=list(report.get('blockers', [])),
                region_outcome=servo.patch_debug[robot].get('outcome'),
                servo_fault=servo.fault,
                local_table_verified=None, swept_volume_verified=None,
                stopping_distance_verified=None))
        if servo.phase == 'ALIGNED' and servo.finished:
            bodies = [servo.bodies(r) for r in (0, 1)] if servo.plane is not None else None
            for robot in (0, 1):
                result = observe_local_table(servo, robot, bodies)
                observations[robot]['local_table_verified'] = result['verified']
                observations[robot]['local_table'] = result
            sweeps = observe_sweeps(servo, bodies)
            for robot, result in enumerate(sweeps):
                observations[robot]['swept_volume_verified'] = result['verified']
                observations[robot]['sweep'] = result
        return self.tick(servo.t, servo.phase == 'ALIGNED' and servo.finished, observations)


STEP3_CONTROL_VERSION = 'step3-r0-roll-first-v16'
STEP3_LIFT_SPEED_M_S = .005
STEP3_ACTION_PERIOD_S = .05
STEP3_SURFACE_MARGIN_M = .012
STEP3_TARGET_CLEARANCE_M = .025
STEP3_PROBE_TRAVEL_M = .003
STEP3_PROBE_RESERVE_M = .015
STEP3_RETREAT_RESERVE_M = .015
STEP3_RETRY_LIMIT = 1
STEP3_SAMPLE_RADIUS_M = .012
STEP3_POSE_MARGIN_M = .005
STEP3_ROLL_RATE = .16
STEP3_ROLL_RESERVE_RAD = .035
STEP3_RETRACT_M = .018
STEP3_BOUNDARY_BAND_M = .0005
STEP3_RAY_RESIDUAL_M = .002


@dataclass
class LiftTrial:
    start_lift: float
    start_target: float | None = None
    phase: str = 'S3_PREFLIGHT'
    reason: str = 'S3_WAITING_FOR_SURFACE'
    retries: int = 0
    brake_at: float | None = None
    brake_lift: float | None = None
    extra_travel: float = 0.
    brake_direction: int = -1
    stop_velocity: float = 0.
    motion_reference: float | None = None
    motion_started: float | None = None
    quiet_ticks: int = 0
    terminal: bool = False
    rolled: bool = False
    retract_target: float | None = None
    observed_before_roll: dict | None = None
    roll_blocked_at: float | None = None
    resume_roll: bool = False
    roll_hold_range: tuple | None = None
    view_index: int = 0
    view_origin: object = None
    view_goal: tuple | None = None
    view_started: float = 0.
    view_reference: float = 0.
    view_settled: int = 0
    view_command_issued: bool = False
    view_resume: str = 'S3_PREFLIGHT'


# Absolute offsets from the observation episode's starting pose. One axis per tick.
# (axis, joint index, controller target index, action index, speed, stop reserve)
VIEW_AXES = {
    'arm': (None, 1, 4, .006, .006),
    'roll': (10, 4, 7, STEP3_ROLL_RATE, STEP3_ROLL_RESERVE_RAD),
    'yaw': (8, 2, 5, .08, STEP3_ROLL_RESERVE_RAD),
    'pitch': (9, 3, 6, .08, STEP3_ROLL_RESERVE_RAD),
}
VIEW_TRIALS = (('roll', -math.radians(3)), ('arm', -.002),
               ('roll', -math.radians(5)), ('arm', -.005), ('arm', -.010),
               ('yaw', math.radians(3)), ('pitch', math.radians(3)),
               ('yaw', -math.radians(3)), ('pitch', -math.radians(3)))


def axis_position(q, axis):
    joint = VIEW_AXES[axis][0]
    return float(q[4:8].sum() if joint is None else q[joint])


def view_segment(servo, robot, axis, endpoint, boxes, plane):
    """Enclose the one-axis segment including braking overshoot in each link frame."""
    q = servo.geo[robot][0].copy()
    delta = endpoint-axis_position(q, axis)
    joint = VIEW_AXES[axis][0]
    if joint is None:
        q[4:8] += delta/4
    else:
        q[joint] = endpoint
    current = servo.bodies(robot, protected=True)
    end = servo.bodies(robot, q=q, protected=True)
    hull = {}
    unknown = {}
    clearance = np.inf
    n, offset = plane
    cameras = [(servo.camera(i, servo.geo[owner]), servo.obs['depth'][i,...,0],
                servo.obs['depth_valid'][i,...,0]) for i,owner in ((1,0),(2,1),(3,0),(4,1))]
    for name, (frame, vertices, lo, hi) in boxes.items():
        displacement = np.linalg.norm(end[name]-current[name],axis=1).max()
        # For a single revolute joint each vertex traces a circular arc.
        sag = 0. if joint is None else displacement*math.tan(abs(delta)/4)/2
        world = np.vstack((current[name],end[name]))
        clearance = min(clearance, float((world@n+offset).min())-sag)
        hull[name] = np.stack((world.min(0)-sag, world.max(0)+sag))
        if displacement < 1e-10:
            continue
        local = (world-frame[:3,3])@frame[:3,:3]
        cells,radius = new_sweep_cells((local.min(0)-sag,local.max(0)+sag),[vertices])
        cells = cells@frame[:3,:3].T+frame[:3,3]
        seen = np.zeros(len(cells),bool)
        for (pose,spec),depth,valid in cameras:
            seen |= depth_free_cells(cells,radius,pose,spec,depth,valid)
        if not seen.all():
            unknown[name] = int((~seen).sum())
    return hull, clearance, unknown


def lift_trial_from_env(env):
    mode = env.get('STRETCH4_STEP3_MODE', 'diagnostic')
    choices = {
        'probe-r0': (0,), 'probe-r1': (1,),
        'lower-r0': (0,), 'lower-r1': (1,), 'lower-both': (0, 1),
        'roll-first-r0': (0,),
    }
    if mode == 'diagnostic':
        return None
    if mode not in choices:
        raise ValueError(f'Unknown STRETCH4_STEP3_MODE: {mode}')
    bounds = {}
    if mode.startswith('lower'):
        for robot in choices[mode]:
            raw = env.get(f'STRETCH4_STEP3_STOP_BOUND_R{robot}_M', '')
            bound = float(raw) if raw else math.nan
            if not math.isfinite(bound) or not .003 <= bound <= .020:
                raise ValueError(f'R{robot} needs a measured stop allowance with margin (0.003–0.020 m)')
            bounds[robot] = bound
    if mode == 'roll-first-r0':
        return RollFirstR0Control(mode, choices[mode], bounds)
    if mode == 'lower-r0':
        return ScannedR0Control(mode, choices[mode], bounds)
    return Step3LiftControl(mode, choices[mode], bounds)


def live_clouds(servo, center=None, *, pixel_offset=0.):
    """Back-project public RGB-D, retaining the colour of each measured point."""
    from rgbd_servo import points

    result = {}
    for index, owner in ((1, 0), (2, 1), (3, 0), (4, 1)):
        pose, spec = servo.camera(index, servo.geo[owner])
        depth = np.asarray(servo.obs['depth'])[index, ..., 0]
        valid = np.asarray(servo.obs['depth_valid'])[index, ..., 0].astype(bool)
        near, far = spec['clip_m']
        h, w = depth.shape
        f = w / (2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
        x0,y0,x1,y1 = 0,0,w,h
        if center is not None:
            # Project the complete local_surface_clouds box, retaining every pixel.
            corners = np.array([[dx,dy,dz] for dx in (-.32,.32) for dy in (-.32,.32)
                                for dz in (-.30,.30)]) + center
            optical = (corners-pose[:3,3])@pose[:3,:3]
            if np.all(optical[:,2] > near):
                uv = optical[:,:2]*f/optical[:,2:3]+[w/2,h/2]-pixel_offset
                x0,y0 = np.clip(np.floor(uv.min(0)).astype(int),0,[w,h])
                x1,y1 = np.clip(np.ceil(uv.max(0)).astype(int)+1,0,[w,h])
        window = depth[y0:y1,x0:x1]
        y, x = np.nonzero(valid[y0:y1,x0:x1] & np.isfinite(window)
                          & (window >= near) & (window <= far))
        x, y = x+x0, y+y0
        z = depth[y, x]
        local = np.column_stack(((x+pixel_offset-w/2)*z/f, (y+pixel_offset-h/2)*z/f, z))
        rgb = np.asarray(servo.obs['rgb'])[index, y, x].astype(np.float32)
        result[index] = points(pose, local), rgb
    return result


def local_surface_clouds(clouds, indices, center, boxes):
    result = {}
    for index in indices:
        xyz, rgb = clouds[index]
        near = np.all(np.abs(xyz - center) <= [.32, .32, .30], axis=1)
        xyz, rgb = xyz[near], rgb[near]
        keep = np.ones(len(xyz), bool)
        for pose, _, lo, hi in boxes.values():
            local = (xyz - pose[:3, 3]) @ pose[:3, :3]
            keep &= ~np.all((local >= lo) & (local <= hi), axis=1)
        result[index] = xyz[keep], rgb[keep]
    return result


def estimate_table_colours(camera_clouds, normal, offset, edge, outward):
    """Sample observed plane points on the outside of the estimated garment edge."""
    colours = {}
    for index, (xyz, rgb) in camera_clouds.items():
        outside_dist = (xyz - edge) @ outward
        mask = (np.abs(xyz @ normal + offset) <= .006)
        mask &= (outside_dist >= .025) & (outside_dist <= .13)
        if np.count_nonzero(mask) >= 24:
            samples = rgb[mask]
            median = np.median(samples, axis=0)
            spread = np.median(np.abs(samples-median), axis=0)
            colours[index] = median, np.clip(3 * spread + 10, 12, 35)
    return colours


def footprint_cells(queries, vertices, half_width):
    # Separating-axis test of each XY cell against the projected convex hull.
    # Every hull edge joins two projected vertices. Interior pairs are harmless.
    xy = np.unique(vertices[:, :2], axis=0)
    i,j = np.triu_indices(len(xy),1)
    edges = xy[j]-xy[i]
    axes = np.vstack((np.eye(2), np.column_stack((-edges[:,1],edges[:,0]))))
    axes = axes[np.linalg.norm(axes,axis=1)>1e-10]
    bounds = xy@axes.T
    pad = half_width@np.abs(axes.T)+1e-10
    projected = queries@axes.T
    return np.all((projected >= bounds.min(0)-pad) & (projected <= bounds.max(0)+pad),axis=1)


def landing_grid(queries, vertices, half_width):
    # Keep boundary cells, but look for surface evidence beneath the actual
    # footprint instead of just beyond a corner of the tilted fingertip.
    cells = queries[footprint_cells(queries,vertices,half_width)].copy()
    inside = footprint_cells(cells,vertices,np.zeros(2))
    xy = np.unique(vertices[:,:2],axis=0)
    i,j = np.triu_indices(len(xy),1)
    edges = xy[j]-xy[i]
    lengths = (edges**2).sum(axis=1)
    for k in np.flatnonzero(~inside):
        fractions = np.sum((cells[k]-xy[i])*edges,axis=1)/lengths
        projections = xy[i]+np.clip(fractions,0,1)[:,None]*edges
        cells[k] = projections[np.argmin(np.sum((projections-cells[k])**2,axis=1))]
    return cells


def check_landing_corridor(current, predicted, camera_clouds, colours, normal, offset):
    """Check local surface witnesses under the low tips and report their gaps."""
    tips = [name for name in current if 'fingertip' in name]
    min_tip = min(float((current[name] @ normal + offset).min()) for name in tips)
    reports = {}
    for name in tips:
        start, end = current[name], predicted[name]
        tip_height = float((start @ normal + offset).min())
        # Always check the lowest finger. A higher finger enters the surface
        # check when its projected path gets close enough to a local surface.
        if tip_height > min_tip + .005 and float((end @ normal + offset).min()) > .05:
            continue
        lo = np.minimum(start.min(0), end.min(0))[:2]
        hi = np.maximum(start.max(0), end.max(0))[:2]
        axes = [np.linspace(a, b, max(2, int(np.ceil((b-a)/.01))+1)) for a, b in zip(lo, hi)]
        queries = np.stack(np.meshgrid(*axes, indexing='ij'), axis=-1).reshape(-1, 2)
        half_width = np.array([a[1]-a[0] for a in axes])/2
        queries = landing_grid(queries,np.vstack((start,end)),half_width)
        seen = np.zeros(len(queries), bool)
        non_table = np.zeros(len(queries), bool)
        top = np.full(len(queries), -np.inf)
        tip_end_height = float((end @ normal + offset).min())
        for index, (xyz, rgb) in camera_clouds.items():
            h = xyz @ normal + offset
            local = np.all((xyz[:, :2] >= lo - STEP3_SAMPLE_RADIUS_M)
                           & (xyz[:, :2] <= hi + STEP3_SAMPLE_RADIUS_M), axis=1)
            local &= (h >= -.008) & (h <= .24)
            xy, heights, colour = xyz[local, :2], h[local], rgb[local]
            if not len(xy):
                continue
            near_plane = np.abs(heights) <= .008
            table_like = np.zeros(len(xy), bool)
            if index in colours:
                median, spread = colours[index]
                table_like = near_plane & np.all(np.abs(colour-median) <= spread, axis=1)
            # An elevated surface or a surface not matching the learned table
            # colour remains a candidate obstruction, never evidence of air.
            for j, query in enumerate(queries):
                close = np.sum((xy - query)**2, axis=1) <= STEP3_SAMPLE_RADIUS_M**2
                if not np.any(close):
                    continue
                seen[j] |= bool(np.any(close & table_like))
                # Tall returns sharing this XY are evaluated by the 3D
                # swept boxes. They do not describe the landing surface.
                possible = close & ~table_like & (heights <= tip_height + .008)
                non_table[j] |= bool(np.any(possible))
                if np.any(close & table_like):
                    top[j] = max(top[j], .008)
                if np.any(possible):
                    top[j] = max(top[j], float(heights[possible].max()))
        known = np.isfinite(top)
        reports[name] = dict(
            queries=len(queries), table_witnesses=int(seen.sum()),
            unknown=int((~known).sum()), non_table_witnesses=int(non_table.sum()),
            missing_xy=queries[~seen].tolist(), witness_xy=queries[seen],
            end_clearance_m=tip_end_height,
            min_surface_gap_m=float(tip_height - top[known].max()) if np.any(known) else None,
            min_non_table_gap_m=(float(tip_height - top[non_table].max())
                                 if np.any(non_table) else None),
        )
    return reports


def boundary_ray_echo(local, lower, upper, shift, eye):
    """Identify a grazing side return during almost axial translation.

    The main advancing face and material ahead of it stay checked. A return
    is accepted only at a side within 0.5 mm, away from both axial faces,
    with a matching ray entry/exit at the current box silhouette.
    This identifies a numerical boundary case, not ground-truth object identity.
    """
    accepted = np.zeros(len(local), bool)
    if not len(local) or eye is None or np.linalg.norm(shift) < 1e-7:
        return accepted
    main = int(np.argmax(abs(shift)))
    side = np.arange(3) != main
    if np.max(abs(shift[side])) > STEP3_BOUNDARY_BAND_M:
        return accepted
    outside = np.maximum(np.maximum(lower-local, local-upper), 0.)
    near_side = (np.linalg.norm(outside, axis=1) <= STEP3_BOUNDARY_BAND_M)
    near_side &= np.any(outside[:, side] > 0., axis=1)
    near_side &= ((local[:, main] > lower[main]+STEP3_RAY_RESIDUAL_M)
                  & (local[:, main] < upper[main]-STEP3_RAY_RESIDUAL_M))
    direction = local-eye
    length = np.linalg.norm(direction, axis=1)
    unit = direction/np.maximum(length[:, None], 1e-12)
    parallel = abs(unit) < 1e-12
    denominator = np.where(parallel, 1., unit)
    ray_lower = lower-STEP3_BOUNDARY_BAND_M
    ray_upper = upper+STEP3_BOUNDARY_BAND_M
    a, b = (ray_lower-eye)/denominator, (ray_upper-eye)/denominator
    entry = np.where(parallel, -np.inf, np.minimum(a, b)).max(axis=1)
    exit = np.where(parallel, np.inf, np.maximum(a, b)).min(axis=1)
    misses = np.any(parallel & ((eye < ray_lower) | (eye > ray_upper)), axis=1)
    ray_residual = np.minimum(abs(length-entry), abs(length-exit))
    accepted = (near_side & ~misses & (entry > 0.) & (exit >= entry)
                & (ray_residual <= STEP3_RAY_RESIDUAL_M))
    return accepted


def observed_sweep_obstacles(current, predicted, boxes, camera_clouds, *, poses=None,
                             camera_origins=None, diagnostics=None, ambiguous_returns=None,
                             table_returns=None, table_plane_checked=False, foreground=None,
                             occupied_indices=None):
    """Distinguish external depth returns from returns near the robot silhouette."""
    cloud = np.vstack([xyz for xyz, _ in camera_clouds.values()])
    camera_ids = np.concatenate([np.full(len(xyz), index, int)
                                 for index, (xyz, _) in camera_clouds.items()])
    near_robot = np.zeros(len(cloud), bool)
    in_pose_margin = np.zeros(len(cloud), bool)
    for pose, _, lower, upper in boxes.values():
        local = (cloud-pose[:3, 3]) @ pose[:3, :3]
        distance = np.linalg.norm(local-np.clip(local, lower, upper), axis=1)
        near_robot |= distance <= .002
        in_pose_margin |= np.all((local >= lower-STEP3_POSE_MARGIN_M)
                                 & (local <= upper+STEP3_POSE_MARGIN_M), axis=1)
    hits = 0
    uncertain = 0
    boundary_count = 0
    table_margin_count = 0
    table_core_count = 0
    links = {}
    for link, start in current.items():
        end = predicted[link]
        pose, _, lower, upper = boxes[link]
        if poses is None:
            lo, hi = sweep_bounds(start, end)
            within = np.all((cloud >= lo-STEP3_POSE_MARGIN_M) & (cloud <= hi+STEP3_POSE_MARGIN_M), axis=1)
            local = (cloud[within] - pose[:3, 3]) @ pose[:3, :3]
            shift = (end[0] - start[0]) @ pose[:3, :3]
            occupied = translated_box_contains(local, lower, upper, shift, padding=STEP3_POSE_MARGIN_M)
            core = translated_box_contains(local, lower, upper, shift)
            boundary = np.zeros(len(local), bool)
            if camera_origins is not None:
                ids = camera_ids[within]
                for index, origin in camera_origins.items():
                    same_camera = ids == index
                    eye = (origin-pose[:3, 3]) @ pose[:3, :3]
                    boundary[same_camera] = boundary_ray_echo(
                        local[same_camera], lower, upper, shift, eye)
        else:
            lo, hi = end.min(0), end.max(0)
            within = np.all((cloud >= lo) & (cloud <= hi), axis=1)
            occupied = np.zeros(int(within.sum()), bool)
            core = occupied.copy()
            boundary = occupied.copy()
            samples, padding = poses
            for frames in samples:
                frame = frames[link]
                local = (cloud[within]-frame[:3, 3]) @ frame[:3, :3]
                occupied |= np.all((local >= lower-padding) & (local <= upper+padding), axis=1)
                core |= np.all((local >= lower) & (local <= upper), axis=1)
        if occupied_indices is not None:
            occupied_indices.update(np.flatnonzero(within)[occupied])
        external = core & ~near_robot[within]
        ambiguous = ((core & near_robot[within])
                     | (occupied & ~core & ~in_pose_margin[within])) & ~boundary
        if foreground is not None:
            # The optical test has removed all verified self hits. Padded
            # current boxes can no longer hide a remaining candidate.
            ambiguous = occupied & ~external
        if table_returns is not None:
            # A verified post-roll visual plane replaces table clearance from
            # the padded boxes. Keep all non-table returns in the sweep test.
            if table_plane_checked:
                table_core = core & table_returns[within]
                table_core_count += int(table_core.sum())
                external &= ~table_core
                ambiguous &= ~table_core
            table_margin = ambiguous & ~core & table_returns[within]
            table_margin_count += int(table_margin.sum())
            ambiguous &= ~table_margin
        if foreground is not None:
            front = foreground[within] & occupied
            external |= front
            ambiguous &= ~front
        if ambiguous_returns is not None and ambiguous.any():
            for i in np.flatnonzero(within)[ambiguous]:
                ambiguous_returns[i] = (int(camera_ids[i]), cloud[i], bool(near_robot[i]))
        hits += int(external.sum())
        uncertain += int(ambiguous.sum())
        boundary_count += int(np.count_nonzero(core & boundary))
        if diagnostics is not None and (external.any() or ambiguous.any() or (core & boundary).any()):
            examples = np.flatnonzero(external | ambiguous | (core & boundary))[:3]
            links[link] = dict(obstacle_points=int(external.sum()),
                               ambiguous_points=int(ambiguous.sum()),
                               boundary_ray_matches=int(np.count_nonzero(core & boundary)),
                               examples=[dict(camera=int(camera_ids[within][i]),
                                              point_world_m=cloud[within][i].tolist(),
                                              external=bool(external[i]), boundary_ray_match=bool(boundary[i]))
                                         for i in examples])
    if diagnostics is not None:
        diagnostics.update(boundary_ray_matches=boundary_count, sweep_returns=links)
        if table_returns is not None:
            diagnostics['table_margin_returns'] = table_margin_count
            if table_plane_checked:
                diagnostics['table_core_returns'] = table_core_count
    return hits, uncertain


def current_camera_origins(servo, indices):
    return {index: servo.camera(index, servo.geo[0 if index in (1, 3) else 1])[0][:3, 3]
            for index in indices}


def fully_open_q(servo, q):
    result = q.copy()
    for name in ('gripper_finger_left_joint', 'gripper_finger_right_joint'):
        index = servo.kin.names.index(name)
        result[index] = servo.kin.data['joint_limits'][name][1]
    return result


def gripper_open_state(servo, robot):
    names = ('gripper_finger_left_joint', 'gripper_finger_right_joint')
    positions = [float(servo.geo[robot][0][servo.kin.names.index(name)]) for name in names]
    limits = [float(servo.kin.data['joint_limits'][name][1]) for name in names]
    target = float(servo.obs['controller_target'][robot, 5])
    closed = servo.obs.get('gripper_close_command')
    ready = (closed is not None and not bool(np.asarray(closed)[robot].item())
             and all(abs(value-limit) <= .020 for value, limit in zip(positions, limits))
             and abs(target-max(limits)) <= .010)
    return dict(verified=bool(ready), finger_position_rad=positions,
                open_limit_rad=limits, grip_target_rad=target,
                close_intent=None if closed is None else bool(np.asarray(closed)[robot].item()))


def roll_sweep(servo, robot, q, goal, normal, offset, *, diagnostics=None):
    """Sample the live wrist axis and bound motion between adjacent samples."""
    q = fully_open_q(servo, q)
    center, axis = servo.roll_geometry(robot, q)
    current = servo.bodies(robot, q=q, protected=True)
    radial = np.vstack(list(current.values()))-center
    radius = float(np.linalg.norm(radial-np.outer(radial@axis, axis), axis=1).max())
    intervals = max(1, math.ceil(abs(goal-q[10])/np.deg2rad(4.)))
    step = abs(goal-q[10])/intervals
    if diagnostics is not None:
        diagnostics.update(roll_radius_m=radius, roll_axis_world=axis.tolist(),
                           roll_start_rad=float(q[10]), roll_checked_goal_rad=float(goal),
                           roll_sample_count=intervals+1,
                           roll_finger_open_q=q[11:13].tolist())
    poses, bodies = [], []
    trial = q.copy()
    for angle in np.linspace(q[10], goal, intervals+1):
        trial[10] = angle
        poses.append(servo.body_frames(robot, q=trial, protected=True))
        bodies.append(servo.bodies(robot, q=trial, protected=True))
    pad = radius*step/2 + STEP3_POSE_MARGIN_M
    hull = {name: np.vstack([state[name] for state in bodies]) for name in current}
    clearance = {name: float((vertices@normal+offset).min())-pad
                 for name, vertices in hull.items()}
    # Pair tracking consumes these conservative bounds at all intermediate angles.
    hull = {name: np.vstack((verts.min(0)-pad, verts.max(0)+pad)) for name, verts in hull.items()}
    return hull, (poses, pad), clearance


def table_view(servo, robot, queries, boxes):
    """Classify fixed world points with fresh table/foreground depth rays."""
    from rgbd_servo import points

    result = {}
    for index, owner in ((1+robot, robot), (1+(1-robot), 1-robot),
                         (3+robot, robot), (4-robot, 1-robot)):
        pose, spec = servo.camera(index, servo.geo[owner])
        camera = (queries-pose[:3, 3])@pose[:3, :3]
        depth = servo.obs['depth'][index, ..., 0]
        valid = servo.obs['depth_valid'][index, ..., 0]
        h, w = depth.shape
        focal = w/(2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
        x, y = np.rint(camera[:, :2]*focal/np.maximum(camera[:, 2:3], 1e-6)
                      + [w/2, h/2]).astype(int).T
        use = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (camera[:, 2] > 0)
        x, y = x[use], y[use]
        z = depth[y, x]
        near, far = spec['clip_m']
        good = valid[y, x] & np.isfinite(z) & (z >= near) & (z <= far)
        expected = camera[use, 2]
        foreground = good & (z < expected-.008)
        fx, fy, fz = x[foreground], y[foreground], z[foreground]
        returns = points(pose, np.column_stack(((fx-w/2)*fz/focal, (fy-h/2)*fz/focal, fz)))
        own = np.zeros(len(returns), bool)
        for frame, _, lo, hi in boxes.values():
            local = (returns-frame[:3, 3]) @ frame[:3, :3]
            own |= np.all((local >= lo) & (local <= hi), axis=1)
        result[index] = dict(table=int(np.count_nonzero(good & (abs(z-expected) <= .008))),
                             self_occluded=int(own.sum()),
                             other_foreground=int(foreground.sum()-own.sum()),
                             missing=int(len(queries)-good.sum()))
    return result


def landing_ray_patch(uv, pose, spec, depth, valid, rgb, colour, plane, boxes):
    """Classify the first return and the eight surrounding rays for missing queries."""
    h, w = depth.shape
    offsets = np.array([(dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
    pixels = uv[:, None, :] + offsets
    inside = ((pixels >= 0) & (pixels < [w, h])).all(axis=2)
    x, y = np.clip(pixels, [0, 0], [w-1, h-1]).transpose(2, 0, 1)
    z = depth[y, x]
    near, far = spec['clip_m']
    good = inside & valid[y, x].astype(bool) & np.isfinite(z) & (z >= near) & (z <= far)
    z = np.where(good, z, 0.)
    f = w / (2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
    local = np.stack(((x-w/2)*z/f, (y-h/2)*z/f, z), axis=-1)
    world = local @ pose[:3, :3].T + pose[:3, 3]
    normal, offset = plane
    height = world @ normal + offset
    own = np.zeros_like(good)
    for frame, _, lo, hi in boxes.values():
        body = (world-frame[:3, 3]) @ frame[:3, :3]
        own |= ((body >= lo) & (body <= hi)).all(axis=2)
    surface = good & ~own & (abs(height) <= .008)
    if colour is None:
        surface[:] = False
    else:
        median, spread = colour
        surface &= (abs(rgb[y, x].astype(float)-median) <= spread).all(axis=2)
    below = good & ~own & (height < -.008)
    ring = np.arange(9) != 4
    labels = np.full(len(uv), 'unresolved', dtype=object)
    labels[below[:, 4]] = 'below_plane_edge_or_gap'
    labels[below[:, 4] & below[:, ring].any(axis=1)] = 'below_plane_cluster'
    labels[below[:, 4] & surface[:, ring].all(axis=1)] = 'isolated_low_return'
    labels[good[:, 4] & own[:, 4]] = 'self_occluded'
    return labels


def free_above_missing(servo, corridor, normal, offset, evidence, recent=()):
    """A far depth return can see past the landing plane beyond a table edge.
    Check the entire cell column from the plane to the end of the next step.
    """
    if abs(normal[2]) < .9:
        return False
    cameras = [(servo.camera(i,servo.geo[o]),servo.obs['depth'][i,...,0],
                servo.obs['depth_valid'][i,...,0]) for i,o in ((1,0),(2,1),(3,0),(4,1))]
    cameras.extend(((pose,spec),depth,valid) for pose,spec,depth,valid in recent)
    results = {}
    for name,row in corridor.items():
        xy = np.asarray(row['missing_xy'])
        if not len(xy):
            continue
        h = max(0.,row['end_clearance_m'])
        dz = .008
        heights = np.linspace(0.,h,max(2,math.ceil(h/dz)+1))
        cols = np.empty((len(xy),len(heights),3))
        cols[:,:,:2] = xy[:,None,:]
        cols[:,:,2] = (heights[None,:]-offset-(xy@normal[:2])[:,None])/normal[2]
        cells = cols.reshape(-1,3)
        visible = np.zeros(len(cells),bool)
        for (pose,spec),depth,valid in cameras:
            visible |= depth_free_cells(cells,.010,pose,spec,depth,valid)
        results[name] = visible.reshape(cols.shape[:2]).all(1).tolist()
    evidence['empty_column_verified'] = results
    return bool(results) and all(all(v) for v in results.values())


def retreat_visibility(servo, robot, current, predicted, boxes, *, recent=()):
    """Recheck the full retreat segment with the current calibrated views."""
    camera_indices = ((1 + robot, robot), (3 + robot, robot),
                      (4 - robot, 1 - robot), (2 - robot, 1 - robot))
    cameras = []
    for index, owner in camera_indices:
        pose, spec = servo.camera(index, servo.geo[owner])
        cameras.append((pose, spec, servo.obs['depth'][index, ..., 0],
                        servo.obs['depth_valid'][index, ..., 0]))
    cameras.extend(recent)
    for name, box in boxes.items():
        query, radius, _, _ = oriented_sweep_cells(
            box, predicted[name][0] - current[name][0],
            [other for link, other in boxes.items() if link != name],
        )
        seen = np.zeros(len(query), bool)
        for camera in cameras:
            seen |= depth_free_cells(query, radius, *camera)
        if not seen.all():
            return False
    return True


class Step3LiftControl:
    """Opt-in constrained trials. Step 2 owns actions until the ALIGNED handoff."""

    def __init__(self, mode, robots, bounds):
        self.mode = mode
        self.allow_unobserved_roll = False
        self.robots = robots
        self.bounds = bounds
        self.probe = mode.startswith('probe')
        self.defer_roll = not self.probe
        self.active = False
        self.phase = 'WAIT_STEP2'
        self.trials = {}
        self.free_frames = []
        self.table_frames = []
        self.last_table_frame = -np.inf
        self.colours = {}
        self.failure = None

    def remember_table(self, servo):
        """Keep recent measured table points in world space during high staging."""
        if (self.mode != 'lower-r0' or servo.phase not in ('ALIGN_MOVE','ALIGN_VERIFY','ALIGNED')
                or servo.plane is None or not 0 <= servo.t-servo.plane_time < 1.
                or servo.plan is None or servo.t-self.last_table_frame < .45):
            return
        self.last_table_frame = servo.t
        # Only use fixed-time, world-calibrated head observations from this episode.
        self.free_frames = [(t,n0,d0,views) for t,n0,d0,views in self.free_frames if servo.t-t<=8.]
        heads = []
        for index,owner in ((3,0),(4,1)):
            pose,spec = servo.camera(index,servo.geo[owner])
            heads.append((pose.copy(),spec,servo.obs['depth'][index,...,0].copy(),
                          servo.obs['depth_valid'][index,...,0].copy()))
        self.free_frames.append((servo.t,servo.plane[0].copy(),servo.plane[1],heads))
        n,d,_ = servo.plane
        boxes = envelope_boxes(servo,0,servo.bodies(0,protected=True))
        cloud = local_surface_clouds(live_clouds(servo),(1,3,4,2),servo.geo[0][4],boxes)
        edge = servo.plan['surface'][0]
        refs = estimate_table_colours(cloud,n,d,edge,servo.plan['outward'][0])
        measured = []
        for cam,(median,spread) in refs.items():
            xyz,rgb = cloud[cam]
            use = (np.abs(xyz@n+d)<=.008) & np.all(abs(rgb-median)<=spread,axis=1)
            measured.append(xyz[use])
        if measured:
            self.table_frames = [(t,xyz) for t,xyz in self.table_frames if servo.t-t <= 3.]
            self.table_frames.append((servo.t,np.vstack(measured)))

    def save_missing_views(self,servo,robot,corridor,boxes,evidence):
        xy = np.asarray([p for row in corridor.values() for p in row['missing_xy']])
        normal, offset = self.plane
        if len(xy) and abs(normal[2])>.9:
            xyz = np.column_stack((xy,-(xy@normal[:2]+offset)/normal[2]))
            evidence['missing_views'] = table_view(servo,robot,xyz,boxes)
            pixels = {}
            supported = np.zeros(len(xy), bool)
            conflicting = np.zeros(len(xy), bool)
            # A neighbouring missing footprint query must also be resolved.
            # Check adjacency in table coordinates, independent of image scale.
            distances = np.linalg.norm(xy[:, None]-xy[None, :], axis=2)
            isolated = ~((distances > 0) & (distances <= STEP3_SAMPLE_RADIUS_M)).any(axis=1)
            classifications = {}
            for i,owner in ((1,0),(2,1),(3,0),(4,1)):
                pose,spec = servo.camera(i,servo.geo[owner])
                local = (xyz-pose[:3,3])@pose[:3,:3]
                h,w = servo.obs['depth'][i,...,0].shape
                focal = w/(2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
                front = local[local[:,2]>1e-6]
                uv = np.rint(front[:,:2]*focal/front[:,2:3]+[w/2,h/2]).astype(int)
                inside = np.all((uv>=0)&(uv<[w,h]),axis=1)
                pixels[i] = uv[inside].tolist()
                ids = np.flatnonzero(local[:,2]>1e-6)[inside]
                labels = landing_ray_patch(uv[inside],pose,spec,servo.obs['depth'][i,...,0],
                                           servo.obs['depth_valid'][i,...,0],servo.obs['rgb'][i],
                                           self.colours.get(robot,{}).get(i),self.plane,boxes)
                classifications[i] = labels.tolist()
                supported[ids] |= labels == 'isolated_low_return'
                x, y = uv[inside].T
                z = servo.obs['depth'][i, y, x, 0]
                near, far = spec['clip_m']
                good = servo.obs['depth_valid'][i, y, x, 0].astype(bool) & (z >= near) & (z <= far)
                conflicting[ids] |= ((good & (z < local[ids, 2]-.008) & (labels != 'self_occluded'))
                                     | (labels == 'below_plane_cluster'))
            evidence['missing_pixel_classes'] = classifications
            evidence['isolated_table_support'] = (supported & isolated & ~conflicting).tolist()
            evidence['missing_table_pixels'] = pixels

    def remembered_support(self, now, missing):
        xy = np.asarray(missing,float)
        if not len(xy):
            return False
        n,d = self.plane
        seen = np.zeros(len(xy),bool)
        for t,xyz in self.table_frames:
            if 0 <= now-t <= 3.:
                surface = xyz[np.abs(xyz@n+d)<=.008,:2]
                for i in np.flatnonzero(~seen):
                    seen[i] = np.any(np.sum((surface-xy[i])**2,axis=1)<=STEP3_SAMPLE_RADIUS_M**2)
        return bool(seen.all())

    @staticmethod
    def stationary():
        action = np.zeros((2, 9), dtype=np.float32)
        action[:, 8] = -1.
        return action

    def hold_bases(self, servo):
        from rgbd_servo import yaw

        action = self.stationary()
        for r in (0, 1):
            if not np.isfinite(np.r_[servo.obs['base_pose_world'][r],
                                     self.pose[r], servo.base_velocity[r]]).all():
                continue
            servo.base_servo(r, action, self.pose[r], yaw(self.pose[r, 3:]), .005)
            # Preserve the measured orientation used by the motion checks.
            action[r, 2] = 0.
        return action

    def start(self, servo):
        if servo.phase != 'ALIGNED' or not servo.finished:
            return False
        if (servo.plane is None or not 0 <= servo.t-servo.plane_time <= 1.
                or servo.diag.get('base_guard_active', True) or servo.fault):
            return False
        self.plane = servo.plane[0].copy(), float(servo.plane[1])
        self.pose = np.asarray(servo.obs['base_pose_world'], float).copy()
        self.joints = np.asarray(servo.obs['joint_position'], float).copy()
        self.edges = np.asarray(servo.edge_reference, float).copy()
        self.outward = np.asarray(servo.plan['outward'], float).copy()
        self.roll_goals = np.asarray(servo.plan['roll'], float).copy()
        if (self.edges.shape != (2, 3) or self.outward.shape != (2, 3)
                or self.roll_goals.shape != (2,)
                or not np.isfinite(np.r_[self.edges.ravel(), self.outward.ravel(), self.roll_goals]).all()
                or (self.defer_roll and np.max(np.abs(self.joints[:, 10])) > .04)):
            return False
        self.active = True
        servo.step3_control_active = True
        self.started = servo.t
        self.last_frame_time = servo.t
        self.previous_lift = self.joints[:, 3].copy()
        self.previous_roll = self.joints[:, 10].copy()
        targets = np.asarray(servo.obs['controller_target'], float)
        self.trials = {r: LiftTrial(float(self.joints[r, 3]), start_target=float(targets[r, 0]))
                       for r in self.robots}
        servo.events.append('S3_CONTROL_HANDOFF')
        return True

    def event(self, servo, robot, phase, reason):
        trial = self.trials[robot]
        if (trial.phase, trial.reason) != (phase, reason):
            servo.events.append(f'{reason}_R{robot}')
        trial.phase, trial.reason = phase, reason

    def brake(self, servo, robot, reason, q, velocity, direction=-1):
        trial = self.trials[robot]
        trial.brake_at, trial.brake_lift = servo.t, q
        trial.stop_velocity = velocity
        trial.brake_direction = direction
        trial.extra_travel = 0.
        trial.quiet_ticks = 0
        self.event(servo, robot, 'S3_BRAKE', reason)

    def clearance_state(self, servo, robot, current, boxes, camera_clouds, q, target, speed):
        normal, offset = self.plane
        if speed > 0:
            reserve = max(STEP3_RETREAT_RESERVE_M, self.bounds.get(robot, 0.))
        else:
            reserve = STEP3_PROBE_RESERVE_M if self.probe else self.bounds[robot]
        advance = speed * STEP3_ACTION_PERIOD_S
        # With a zero command the simulator can still track the previous target.
        # Protect through the new target and the separate empirical allowance.
        horizon = ((min(q, target) + min(0., advance) - reserve) if speed <= 0
                   else (max(q, target) + max(0., advance) + reserve))
        trial_q = servo.geo[robot][0].copy()
        trial_q[3] = horizon
        lo, hi = servo.kin.data['joint_limits']['lift_joint']
        measured_clearance = min(float((v @ normal + offset).min()) for v in current.values())
        evidence = dict(
            clearance_m=measured_clearance, next_target_m=target + advance,
            checked_lift_m=horizon, stop_allowance_m=reserve,
            table_colour_cameras=sorted(self.colours.get(robot, {})),
        )
        if not lo + .005 <= horizon <= hi - .005:
            return {}, evidence, 'S3_LIFT_LIMIT'
        predicted = servo.bodies(robot, q=trial_q, protected=True)
        part_clearance = {name: float((v@normal+offset).min()) for name, v in predicted.items()}
        table_clearance = min(part_clearance.values())
        evidence['predicted_clearance_m'] = table_clearance
        evidence['limiting_link'] = min(part_clearance, key=part_clearance.get)
        if table_clearance < STEP3_SURFACE_MARGIN_M or measured_clearance < STEP3_SURFACE_MARGIN_M:
            return predicted, evidence, 'S3_CLEARANCE_LOW'
        hits, uncertain = observed_sweep_obstacles(
            current, predicted, boxes, camera_clouds,
            camera_origins=current_camera_origins(servo, camera_clouds), diagnostics=evidence)
        evidence['obstacle_points'] = hits
        evidence['ambiguous_points'] = uncertain
        if hits:
            return predicted, evidence, ('S3_CLOTH_OR_OBJECT_BELOW_JAW' if speed <= 0
                                         else 'S3_CORRIDOR_OBSTACLE')
        if uncertain:
            return predicted, evidence, 'S3_CORRIDOR_UNOBSERVED'
        if speed > 0:
            return predicted, evidence, None if retreat_visibility(
                servo, robot, current, predicted, boxes) else 'S3_RETREAT_UNOBSERVED'
        corridor = check_landing_corridor(current, predicted, camera_clouds,
                                          self.colours.get(robot, {}), normal, offset)
        evidence['corridor'] = {name: {k: v for k, v in row.items() if k != 'witness_xy'}
                                for name, row in corridor.items()}
        if any(x['table_witnesses'] != x['queries'] for x in corridor.values()):
            if self.mode == 'lower-r0':
                self.save_missing_views(servo,robot,corridor,boxes,evidence)
            if self.mode == 'lower-r0' and table_clearance > .065:
                # Known cloth/other surfaces far below the protected step are
                # valid height evidence even when they do not match table RGB.
                # clearance_state has already screened 3D returns at the tool.
                drop = abs(horizon-q)
                gaps = [row['min_surface_gap_m'] for row in corridor.values()]
                if all(row['unknown'] == 0 for row in corridor.values()) and all(
                        gap is not None and gap-drop > STEP3_SURFACE_MARGIN_M+STEP3_POSE_MARGIN_M
                        for gap in gaps):
                    evidence['high_surface_gap_after_step_m'] = min(gaps)-drop
                    return predicted,evidence,None
                # High above the plane, prove the immediate swept volume directly.
                missing = [xy for row in corridor.values() for xy in row['missing_xy']]
                remembered = self.remembered_support(servo.t,missing)
                evidence['recent_table_support'] = remembered
                if remembered and not any(row['min_non_table_gap_m'] is not None and
                                          row['min_non_table_gap_m'] < .025 for row in corridor.values()):
                    return predicted, evidence, None
                recent = [view for t,n0,d0,views in self.free_frames
                          if 0 <= servo.t-t <= 8. and np.linalg.norm(n0-normal)<.001
                          and abs(d0-offset)<.002 for view in views]
                if free_above_missing(servo,corridor,normal,offset,evidence,recent):
                    return predicted,evidence,None
                # Only the high approach may bridge one isolated low sample.
                # Every other missing column needs independent free-space evidence.
                support = np.asarray(evidence.get('isolated_table_support', []), dtype=bool)
                columns = [ok for name in corridor
                           for ok in evidence.get('empty_column_verified', {}).get(name, [])]
                if (support.any() and len(columns) == len(support)
                        and np.all(support | columns)
                        and all(gap is not None and gap-drop > STEP3_SURFACE_MARGIN_M+STEP3_POSE_MARGIN_M
                                for gap in gaps)):
                    evidence['high_local_table_support'] = True
                    return predicted,evidence,None
                visible = retreat_visibility(servo, robot, current, predicted, boxes,recent=recent)
                evidence['high_segment_depth_verified'] = visible
                if visible:
                    return predicted, evidence, None
            return predicted, evidence, 'S3_CORRIDOR_UNOBSERVED'
        if self.probe and table_clearance < .065:
            return predicted, evidence, 'S3_PROBE_REQUIRES_HIGH_CLEARANCE'
        return predicted, evidence, None

    def is_still(self, q, target, velocity, trial):
        still = abs(velocity) <= .001 and abs(q-target) <= .004
        trial.quiet_ticks = trial.quiet_ticks + 1 if still else 0
        return trial.quiet_ticks >= 3

    def brake_frame(self, servo, robot, trial, q, target, velocity, evidence):
        trial.extra_travel = max(trial.extra_travel, trial.brake_direction * (q-trial.brake_lift))
        evidence.update(stop_extra_m=trial.extra_travel, velocity_at_stop_m_s=trial.stop_velocity)
        still = self.is_still(q, target, velocity, trial)
        bound = STEP3_PROBE_RESERVE_M if self.probe else self.bounds[robot]
        if trial.brake_direction > 0:
            bound = max(bound, STEP3_RETREAT_RESERVE_M)
        if trial.extra_travel > bound:
            trial.terminal = True
            self.event(servo, robot, 'S3_HOLD', 'S3_STOP_ALLOWANCE_EXCEEDED')
        elif not still and servo.t-trial.brake_at > 1.5:
            trial.terminal = True
            self.event(servo, robot, 'S3_HOLD', 'S3_STOP_NOT_CONFIRMED')
        elif still and trial.reason == 'S3_PROBE_BRAKE':
            if -trial.stop_velocity < STEP3_LIFT_SPEED_M_S * .8:
                trial.terminal = True
                self.event(servo, robot, 'S3_HOLD', 'S3_PROBE_SPEED_NOT_REACHED')
            else:
                self.event(servo, robot, 'S3_PROBE_DONE', 'S3_PROBE_MEASURED')
        elif still and trial.reason == 'S3_TARGET_BRAKE':
            self.event(servo, robot, 'S3_VERIFY', 'S3_TARGET_SETTLED')
        elif still and trial.reason == 'S3_PRE_ROLL_BRAKE':
            trial.motion_started = None
            trial.quiet_ticks = 0
            self.event(servo, robot, 'S3_ROLL', 'S3_PRE_ROLL_HEIGHT_SETTLED')
        elif still and trial.reason == 'S3_RETREAT_BRAKE':
            trial.motion_started = None
            self.event(servo, robot, 'S3_PREFLIGHT', 'S3_RETRY_PREFLIGHT')
        elif still:
            if not self.probe and trial.brake_direction < 0 and trial.retries < STEP3_RETRY_LIMIT:
                trial.retries += 1
                trial.quiet_ticks = 0
                if self.mode == 'lower-r0' and trial.reason == 'S3_CORRIDOR_UNOBSERVED':
                    trial.motion_started = None
                    trial.view_resume = 'S3_PREFLIGHT'
                    self.event(servo,robot,'S3_VIEW','S3_VIEW_AFTER_BRAKE')
                    return
                retract = self.defer_roll and trial.reason != 'S3_TABLE_CONTACT_SUSPECTED'
                self.event(servo, robot, 'S3_RETRACT' if retract else 'S3_RETREAT',
                           'S3_RETREAT_REQUESTED')
            else:
                trial.terminal = True
                self.event(servo, robot, 'S3_HOLD', 'S3_RETRY_LIMIT_OR_PROBE_ABORTED')

    def check_insert_pose(self, servo, robot, current, evidence, patch=None):
        if patch is None:
            patch = servo.patch(robot)
        if patch is None:
            evidence['insert_pose_reason'] = 'S3_HEM_UNOBSERVED'
            return False
        normal, offset = self.plane
        tips = [v for name, v in current.items() if 'fingertip' in name]
        tip, upper = sorted(tips, key=lambda v: (v@normal+offset).min())
        outward = patch['outward']
        sagittal = (tip-patch['edge'])@outward
        lip = tip[sagittal <= sagittal.min()+.008].mean(0)
        tangent = float((lip-patch['edge'])@patch['tangent'])
        gap = float(sagittal.min())
        roll_error = float(abs(servo.geo[robot][0][10]-self.roll_goals[robot]))
        evidence.update(tip_outside_hem_m=gap, tip_tangent_error_m=tangent,
                        edge_uncertainty_m=patch['uncertainty_m'], roll_error_rad=roll_error,
                        hem_height_range_m=patch['height_range_m'])
        remainder = abs(tangent) <= .023 and .005+patch['uncertainty_m'] <= gap <= .055
        if not remainder or roll_error > .025:
            evidence['insert_pose_reason'] = 'S3_HEM_POSE_MISMATCH'
            return False
        near_lip = abs((patch['samples']-lip)@patch['tangent']) <= .012
        local_hem = patch['samples'][near_lip]@normal+offset
        if len(local_hem) < 4:
            evidence['insert_pose_reason'] = 'S3_HEM_APERTURE_UNVERIFIED'
            return False
        low_lip = float((tip[sagittal <= gap+.008]@normal+offset).max())
        upper_sagittal = (upper-patch['edge'])@outward
        high_lip = float((upper[upper_sagittal <= upper_sagittal.min()+.008]@normal+offset).min())
        hem_min, hem_max = np.quantile(local_hem, [.10, .90])
        evidence.update(lower_lip_top_m=low_lip, upper_lip_bottom_m=high_lip,
                        local_hem_band_m=[float(hem_min), float(hem_max)])
        if not low_lip+.003 <= hem_min <= hem_max <= high_lip-.003:
            evidence['insert_pose_reason'] = 'S3_HEM_APERTURE_UNVERIFIED'
            return False
        return True

    def roll_command(self, servo, robot, current, boxes, camera_clouds, targets, evidence):
        trial = self.trials[robot]
        q = servo.geo[robot][0]
        normal, offset = self.plane
        goal = self.roll_goals[robot]
        error = goal-targets[4]
        direction = np.sign(goal-q[10])
        rate = float(np.clip(error/STEP3_ACTION_PERIOD_S, -STEP3_ROLL_RATE, STEP3_ROLL_RATE))
        # Cover the retained target and a small extra angular distance even
        # when the next command is zero.
        limit = goal + direction*STEP3_ROLL_RESERVE_RAD
        predicted = min(limit, max(q[10], targets[4])+rate*.05+STEP3_ROLL_RESERVE_RAD) if direction > 0 else (
            max(limit, min(q[10], targets[4])+rate*.05-STEP3_ROLL_RESERVE_RAD))
        hull, poses, clearance = roll_sweep(servo, robot, q, predicted, normal, offset)
        # Check the endpoint together with the retained roll target and
        # overshoot, even while the next command is close to zero.
        _, _, full_clearance = roll_sweep(servo, robot, q,
                                          goal+np.sign(goal)*STEP3_ROLL_RESERVE_RAD, normal, offset,
                                          diagnostics=evidence)
        limiting = min(clearance, key=clearance.get)
        hits, uncertain = observed_sweep_obstacles(current, hull, boxes, camera_clouds, poses=poses)
        evidence.update(roll_rad=float(q[10]), roll_target_rad=float(targets[4]),
                        roll_open_limit_q=fully_open_q(servo, q)[11:13].tolist(),
                        full_roll_clearance_m=float(min(full_clearance.values())),
                        roll_limit_rad=float(predicted), limiting_link=limiting,
                        predicted_clearance_m=clearance[limiting],
                        obstacle_points=hits, ambiguous_points=uncertain)
        if abs(q[10]-targets[4]) > .045:
            return self.hold_roll(servo, robot, 'S3_ROLL_TRACKING_ERROR', hull)
        if trial.observed_before_roll is None:
            corridor = check_landing_corridor(current, current, camera_clouds,
                                               self.colours.get(robot, {}), normal, offset)
            xy = np.unique(np.vstack([x['witness_xy'] for x in corridor.values()]), axis=0)
            if not len(xy) or abs(normal[2]) < .9:
                return self.hold_roll(servo, robot, 'S3_ROLL_TABLE_UNOBSERVED', hull)
            xyz = np.column_stack((xy, -(xy@normal[:2]+offset)/normal[2]))
            trial.observed_before_roll = dict(points=xyz, views=table_view(servo, robot, xyz, boxes))
            servo.events.append(f'S3_BEFORE_ROLL_R{robot}')
        before = trial.observed_before_roll
        views = table_view(servo, robot, before['points'], boxes)
        evidence.update(pre_roll_view=before['views'], current_roll_view=views)

        patch = servo.patch(robot)
        if min(min(clearance.values()), min(full_clearance.values())) < (
                STEP3_SURFACE_MARGIN_M+self.bounds[robot]):
            return self.hold_roll(servo, robot, 'S3_ROLL_CLEARANCE_LOW', hull)
        if hits or uncertain:
            return self.hold_roll(servo, robot,
                                  'S3_ROLL_OBSTACLE' if hits else 'S3_CORRIDOR_UNOBSERVED', hull)
        # A fixed pre-roll point set explains changes of visibility only.
        # Continue outside the hem using live region and table measurements.
        if patch is None or not any(view['table'] for view in views.values()):
            return self.hold_roll(servo, robot, 'S3_ROLL_REGION_UNOBSERVED', hull)
        end_q = q.copy()
        end_q[10] = predicted
        end = servo.bodies(robot, q=end_q, protected=True)
        support = check_landing_corridor(current, end, camera_clouds,
                                         self.colours.get(robot, {}), normal, offset)
        evidence['roll_table_queries'] = sum(row['queries'] for row in support.values())
        evidence['roll_table_witnesses'] = sum(row['table_witnesses'] for row in support.values())
        if evidence['roll_table_witnesses'] != evidence['roll_table_queries']:
            return self.hold_roll(servo, robot, 'S3_ROLL_TABLE_UNOBSERVED', hull)
        for frames in poses[0]:
            for name, frame in frames.items():
                _, _, lo, hi = boxes[name]
                # Projection of an oriented box onto the measured outward axis.
                direction_local = frame[:3, :3].T@patch['outward']
                edge = float((frame[:3, 3]-patch['edge'])@patch['outward'])
                if edge + np.minimum(lo*direction_local, hi*direction_local).sum() < (
                        patch['uncertainty_m']+poses[1]):
                    return self.hold_roll(servo, robot, 'S3_ROLL_TOO_CLOSE_TO_HEM', hull)
        trial.roll_blocked_at = None
        if (abs(goal-q[10]) <= .018 and abs(error) <= .005
                and abs(self.measured_roll_velocity[robot]) <= .020):
            trial.quiet_ticks += 1
            if trial.quiet_ticks >= 3:
                trial.rolled = True
                trial.motion_started = None
                self.event(servo, robot, 'S3_PREFLIGHT', 'S3_AFTER_ROLL')
            return 0., hull
        trial.quiet_ticks = 0
        self.event(servo, robot, 'S3_ROLL', 'S3_ROLL_STARTED')
        return rate, hull

    def hold_roll(self, servo, robot, reason, hull):
        trial = self.trials[robot]
        trial.quiet_ticks = 0
        if trial.roll_blocked_at is None:
            trial.roll_blocked_at = servo.t
        roll_settled = (abs(servo.obs['controller_target'][robot, 4]-servo.geo[robot][0][10]) <= .008
                        and abs(self.measured_roll_velocity[robot]) <= .020)
        if (servo.t-trial.roll_blocked_at >= .4 and roll_settled
                and (self.mode == 'lower-r0' or trial.retries < STEP3_RETRY_LIMIT) and reason != 'S3_ROLL_CLEARANCE_LOW'):
            trial.retries += 1
            if self.mode == 'lower-r0':
                trial.view_resume = 'S3_ROLL'
                trial.roll_blocked_at = None
                trial.observed_before_roll = None
                self.event(servo,robot,'S3_VIEW',reason)
                return 0., hull
            trial.resume_roll = True
            trial.observed_before_roll = None
            self.event(servo, robot, 'S3_RETRACT', reason)
            return 0., hull
        self.event(servo, robot, 'S3_ROLL', reason)
        return 0., hull

    def view_command(self, servo, robot, boxes, current, targets, evidence, action):
        trial = self.trials[robot]
        q = servo.geo[robot][0]
        if trial.view_origin is None:
            trial.view_origin = q.copy()
        if trial.view_goal is None:
            if trial.view_index == len(VIEW_TRIALS):
                trial.terminal = True
                self.event(servo, robot, 'S3_HOLD', 'S3_VIEW_EXHAUSTED')
                return current
            axis, increment = VIEW_TRIALS[trial.view_index]
            trial.view_index += 1
            goal = axis_position(trial.view_origin,axis)+increment
            if axis == 'roll':
                goal = max(self.roll_goals[robot],goal)
                if goal >= q[10]:
                    return current
            trial.view_goal = (axis, goal)
            trial.view_command_issued = False
            trial.view_started = servo.t
            trial.view_reference = axis_position(q,axis)
            trial.view_settled = 0
        axis, goal = trial.view_goal
        joint, target_index, channel, speed, reserve = VIEW_AXES[axis]
        actual = axis_position(q,axis)
        target = targets[target_index]
        tolerance = .0006 if axis == 'arm' else .006
        rate = float(np.clip((goal-target)/STEP3_ACTION_PERIOD_S,-speed,speed))
        direction = np.sign(goal-trial.view_reference)
        endpoint = (max(goal,target,actual) if direction > 0 else min(goal,target,actual))+direction*reserve
        evidence.update(view_axis=axis, view_goal=goal, view_actual=actual, view_target=float(target),
                        view_attempt=trial.view_index)
        limits = (.015, .50) if axis == 'arm' else servo.kin.data['joint_limits'][servo.kin.names[joint]]
        if not limits[0] <= endpoint <= limits[1]:
            trial.view_goal = None
            self.event(servo, robot, 'S3_VIEW', 'S3_VIEW_JOINT_LIMIT')
            return current
        hull, clearance, unknown = view_segment(servo, robot, axis, endpoint, boxes, self.plane)
        evidence.update(view_clearance_m=clearance, view_unknown_cells=unknown)
        unobserved_roll = self.allow_unobserved_roll and robot == 0 and axis == 'roll'
        evidence['unobserved_roll_trial'] = bool(unobserved_roll)
        evidence['unknown_gate_bypassed'] = bool(unobserved_roll and unknown)
        reason = None
        if clearance < STEP3_SURFACE_MARGIN_M+STEP3_POSE_MARGIN_M:
            reason = 'S3_VIEW_TABLE_MARGIN'
        elif unknown and not unobserved_roll:
            reason = 'S3_VIEW_SWEEP_UNOBSERVED'
        elif abs(actual-target) > 3*tolerance or servo.t-trial.view_started > abs(goal-trial.view_reference)/speed+1.:
            reason = 'S3_VIEW_TRACKING_ERROR'
        if reason:
            started = trial.view_command_issued
            trial.terminal = started or reason == 'S3_VIEW_TRACKING_ERROR'
            self.event(servo, robot, 'S3_HOLD' if trial.terminal else 'S3_VIEW', reason)
            if not trial.terminal:
                trial.view_goal = None
            return hull
        if abs(goal-actual) <= tolerance and abs(goal-target) < 1e-5:
            trial.view_settled += 1
            if trial.view_settled >= 3:
                if joint is None:
                    self.joints[robot,4:8] = q[4:8]
                else:
                    self.joints[robot,joint] = q[joint]
                trial.view_goal = None
                trial.motion_started = None
                self.event(servo, robot, trial.view_resume, 'S3_VIEW_REMEASURE')
            return hull
        trial.view_settled = 0
        trial.view_command_issued |= abs(rate) > 1e-9
        action[channel] = rate/servo.rates['ARM_RATE' if joint is None else 'WRIST_RATE']
        self.event(servo, robot, 'S3_VIEW', 'S3_VIEW_MOVING')
        return hull

    def retract_command(self, servo, robot, current, boxes, camera_clouds, targets, evidence):
        trial = self.trials[robot]
        q = servo.geo[robot][0]
        extension = float(q[4:8].sum())
        if trial.retract_target is None:
            trial.retract_target = max(.025, extension-STEP3_RETRACT_M)
        goal = trial.retract_target
        rate = float(np.clip((goal-targets[1])/STEP3_ACTION_PERIOD_S, -.006, 0.))
        if abs(extension-targets[1]) > .004:
            self.event(servo, robot, 'S3_RETRACT', 'S3_RETRACT_TRACKING_ERROR')
            return 0., current
        if abs(extension-goal) <= .004 and abs(targets[1]-goal) <= .001:
            trial.quiet_ticks += 1
            if trial.quiet_ticks >= 3:
                self.joints[robot, 4:8] = q[4:8]
                trial.motion_started = None
                phase = 'S3_ROLL' if trial.resume_roll else 'S3_PREFLIGHT'
                trial.resume_roll = False
                self.event(servo, robot, phase, 'S3_RETRY_PREFLIGHT')
            return 0., current
        trial.quiet_ticks = 0
        next_q = q.copy()
        bound = min(extension, targets[1]+rate*STEP3_ACTION_PERIOD_S)-.006
        if bound <= .015:
            self.event(servo, robot, 'S3_RETRACT', 'S3_RETRACT_LIMIT')
            return 0., current
        next_q[4:8] += (bound-extension)/4
        predicted = servo.bodies(robot, q=next_q, protected=True)
        normal, offset = self.plane
        clearance = min(float((v@normal+offset).min()) for v in predicted.values())
        hits, uncertain = observed_sweep_obstacles(current, predicted, boxes, camera_clouds)
        evidence.update(predicted_clearance_m=clearance, obstacle_points=hits, ambiguous_points=uncertain)
        if (clearance < STEP3_SURFACE_MARGIN_M+STEP3_POSE_MARGIN_M or hits or uncertain
                or not retreat_visibility(servo, robot, current, predicted, boxes)):
            self.event(servo, robot, 'S3_RETRACT', 'S3_RETRACT_UNVERIFIED')
            return 0., predicted
        self.event(servo, robot, 'S3_RETRACT', 'S3_RETRACT_STARTED')
        return rate, predicted

    def robot_command(self, servo, robot, current, boxes, camera_clouds, target, velocity):
        trial = self.trials[robot]
        q = float(servo.geo[robot][0][3])
        normal, offset = self.plane
        clearance = min(float((v @ normal + offset).min()) for v in current.values())
        goal_clearance = max(STEP3_TARGET_CLEARANCE_M,
                             STEP3_SURFACE_MARGIN_M+self.bounds.get(robot, 0.)+.007)
        evidence = dict(lift_m=q, target_m=target, lift_velocity_m_s=velocity,
                        lift_target_error_m=target-q,
                        velocity_control_source='position_delta_20hz',
                        min_table_clearance_m=clearance, retries=trial.retries)
        if trial.brake_lift is not None:
            evidence.update(stop_extra_m=trial.extra_travel, velocity_at_stop_m_s=trial.stop_velocity)
        contact_suspected = (trial.motion_started is not None and clearance <= .020
                             and abs(velocity) <= .001 and target < q-.002
                             and trial.phase in ('S3_LOWER', 'S3_BRAKE'))
        if contact_suspected and trial.reason != 'S3_TABLE_CONTACT_SUSPECTED':
            if trial.phase == 'S3_BRAKE':
                self.event(servo, robot, 'S3_BRAKE', 'S3_TABLE_CONTACT_SUSPECTED')
            else:
                self.brake(servo, robot, 'S3_TABLE_CONTACT_SUSPECTED', q, velocity)
            return 0., current, evidence
        if trial.phase == 'S3_BRAKE':
            self.brake_frame(servo, robot, trial, q, target, velocity, evidence)
            return 0., current, evidence
        if trial.terminal or trial.phase == 'S3_PROBE_DONE':
            return 0., current, evidence
        if trial.phase in ('S3_VERIFY', 'S3_READY_FOR_INSERT'):
            same_pose = check_landing_corridor(current, current, camera_clouds,
                                               self.colours.get(robot, {}), normal, offset)
            evidence['corridor'] = {name: {k: v for k, v in row.items() if k != 'witness_xy'}
                                    for name, row in same_pose.items()}
            edge_ok = not self.defer_roll or self.check_insert_pose(servo, robot, current, evidence)
            confirmed = (goal_clearance-.006 <= clearance <= goal_clearance+.006
                         and abs(velocity) <= .001 and abs(q-target) <= .004 and edge_ok
                         and all(item['table_witnesses'] == item['queries']
                                 for item in same_pose.values()))
            if confirmed:
                self.event(servo, robot, 'S3_READY_FOR_INSERT', 'S3_TARGET_VERIFIED')
            else:
                self.event(servo, robot, 'S3_VERIFY',
                           evidence.get('insert_pose_reason', 'S3_TARGET_NOT_VERIFIED'))
            return 0., current, evidence

        going_up = trial.phase == 'S3_RETREAT'
        if going_up:
            if q >= trial.start_lift-.001:
                self.brake(servo, robot, 'S3_RETREAT_BRAKE', q, velocity, 1)
                return 0., current, evidence
            speed = min(STEP3_LIFT_SPEED_M_S, max(0., trial.start_lift-target)/STEP3_ACTION_PERIOD_S)
        else:
            if self.probe and target <= trial.start_target-STEP3_PROBE_TRAVEL_M+1e-7:
                self.brake(servo, robot, 'S3_PROBE_BRAKE', q, velocity)
                return 0., current, evidence
            if self.defer_roll and not trial.rolled:
                # Stop the first descent as soon as the planned rotated
                # assembly would approach its final clearance plus lift reserve.
                _, _, arc = roll_sweep(servo, robot, servo.geo[robot][0],
                                       self.roll_goals[robot]+np.sign(self.roll_goals[robot])*STEP3_ROLL_RESERVE_RAD,
                                       normal, offset, diagnostics=evidence)
                roll_clearance = min(arc.values())
                limit = goal_clearance + self.bounds[robot] + .020
                evidence.update(roll_path_clearance_m=roll_clearance,
                                pre_roll_threshold_m=limit, limiting_roll_link=min(arc, key=arc.get))
                if roll_clearance <= limit:
                    self.brake(servo, robot, 'S3_PRE_ROLL_BRAKE', q, velocity)
                    return 0., current, evidence
            if not self.probe and clearance <= goal_clearance:
                self.brake(servo, robot, 'S3_TARGET_BRAKE', q, velocity)
                return 0., current, evidence
            speed = -STEP3_LIFT_SPEED_M_S

        phase = 'S3_RETREAT' if going_up else 'S3_PROBE' if self.probe else 'S3_LOWER'
        if servo.t-self.started > 45.:
            self.brake(servo, robot, 'S3_TRIAL_TIMEOUT', q, velocity, 1 if going_up else -1)
            trial.retries = STEP3_RETRY_LIMIT
            return 0., current, evidence
        if trial.motion_started is not None and not going_up:
            if servo.t-trial.motion_started >= .8:
                if trial.motion_reference-q < .00075:
                    self.brake(servo, robot, 'S3_LIFT_NO_PROGRESS', q, velocity)
                    return 0., current, evidence
                trial.motion_reference, trial.motion_started = q, servo.t
        max_velocity = .012 if self.probe else .006
        if (abs(velocity) > max_velocity or abs(target - q) > .004):
            self.brake(servo, robot, 'S3_LIFT_TRACKING_ERROR', q, velocity, 1 if going_up else -1)
            return 0., current, evidence
        if speed == 0.:
            if servo.t-self.started > 43.:
                trial.terminal = True
            return 0., current, evidence

        predicted, checks, reason = self.clearance_state(
            servo, robot, current, boxes, camera_clouds, q, target, speed)
        evidence.update(checks)
        if reason is not None:
            if going_up or trial.motion_started is not None:
                self.brake(servo, robot, reason, q, velocity, 1 if going_up else -1)
            elif self.mode == 'lower-r0' and reason == 'S3_CORRIDOR_UNOBSERVED':
                trial.view_resume = 'S3_PREFLIGHT'
                self.event(servo, robot, 'S3_VIEW', reason)
            elif self.defer_roll and trial.retries < STEP3_RETRY_LIMIT and reason in (
                    'S3_CORRIDOR_UNOBSERVED', 'S3_CLOTH_OR_OBJECT_BELOW_JAW'):
                trial.retries += 1
                self.event(servo, robot, 'S3_RETRACT', reason)
            else:
                self.event(servo, robot, 'S3_HOLD', reason)
            return 0., current, evidence
        self.event(servo, robot, phase, 'S3_RETREAT_STARTED' if going_up else 'S3_LOWER_STARTED')
        if not going_up and trial.motion_started is None:
            trial.motion_started, trial.motion_reference = servo.t, q
        return speed, predicted, evidence

    def advance(self, servo):
        action = self.stationary()
        reports = []
        previous = self.phase
        if not self.active:
            return action, self.status(previous, reports)
        dt = servo.t - self.last_frame_time
        self.last_frame_time = servo.t
        raw_velocity = np.asarray(servo.obs['joint_velocity'], float)[:, 3]
        controller = np.asarray(servo.obs['controller_target'], float)
        targets = controller[:, 0]
        pose = np.asarray(servo.obs['base_pose_world'], float)
        joints = np.asarray(servo.obs['joint_position'], float)
        velocity = (joints[:, 3]-self.previous_lift)/max(dt, 1e-6)
        self.measured_roll_velocity = (joints[:, 10]-self.previous_roll)/max(dt, 1e-6)
        self.previous_lift = joints[:, 3].copy()
        self.previous_roll = joints[:, 10].copy()
        self.velocity_disagreement = ((np.abs(raw_velocity) > .002) & (np.abs(velocity) > .002)
                                      & (np.sign(raw_velocity) != np.sign(velocity)))
        self.base_hold_report = [
            dict(robot=r, waiting=r not in self.robots,
                 position_error_m=float(np.linalg.norm(pose[r, :2]-self.pose[r, :2])),
                 target_joint_change_m=float(joints[r, 3]-self.joints[r, 3]))
            for r in (0, 1)]
        if not .025 <= dt <= .075 and self.failure is None:
            servo.events.append('S3_FRAME_INTERVAL_INVALID')
            self.failure = 'S3_FRAME_INTERVAL_INVALID'
        wrist_error = np.abs(joints[:, 8:10]-self.joints[:, 8:10]) > .035
        roll_error = np.abs(joints[:, 10]-self.joints[:, 10]) > .035
        arm_error = np.abs((joints[:, 4:8]-self.joints[:, 4:8]).sum(axis=1)) > .008
        for r, trial in self.trials.items():
            if self.defer_roll and (trial.phase == 'S3_ROLL' or trial.rolled or trial.resume_roll):
                lo, hi = sorted((self.joints[r, 10], self.roll_goals[r]))
                roll_error[r] = not lo-.045 <= joints[r, 10] <= hi+.045
            if trial.roll_hold_range is not None:
                lo, hi = trial.roll_hold_range
                roll_error[r] = not lo <= joints[r, 10] <= hi
            if trial.view_origin is not None:
                # Only commanded axes acquire a new reference after settling.
                if trial.view_goal:
                    axis, goal = trial.view_goal
                    j = VIEW_AXES[axis][0]
                    ref = axis_position(self.joints[r],axis)
                    lo,hi = sorted((ref,goal))
                    value = axis_position(joints[r],axis)
                    outside = not lo-.006 <= value <= hi+.006
                    if axis == 'arm':
                        arm_error[r] = outside
                    elif axis == 'roll':
                        roll_error[r] = outside
                    else:
                        wrist_error[r,j-8] = outside
            if trial.phase == 'S3_RETRACT':
                extension = joints[r, 4:8].sum()
                anchor = self.joints[r, 4:8].sum()
                arm_error[r] = not anchor-STEP3_RETRACT_M-.008 <= extension <= anchor+.008
        orientation_dot = np.abs(np.sum(pose[:, 3:]*self.pose[:, 3:], axis=1))
        if isinstance(self, ScannedR0Control):
            from rgbd_servo import yaw, wrap
            # R0 pitch/roll have a separate contact response. Keep yaw and R1 guards.
            orientation_dot[0] = np.cos(wrap(yaw(pose[0,3:])-yaw(self.pose[0,3:]))/2)
        invalid_feedback = not np.isfinite(
            np.r_[pose.ravel(), joints.ravel(), velocity, raw_velocity, controller.ravel()]).all()
        handoff_deviation = (np.min(orientation_dot) < np.cos(np.deg2rad(2)/2)
                or np.max(np.linalg.norm(pose[:, :3]-self.pose[:, :3], axis=1)) > .008
                or np.any(wrist_error)
                or np.any(roll_error) or np.any(arm_error))
        roll_first = isinstance(self, RollFirstR0Control)
        if invalid_feedback or servo.fault or (handoff_deviation and not roll_first):
            if self.failure is None:
                servo.events.append('S3_HANDOFF_POSE_LOST')
                self.failure = 'S3_HANDOFF_POSE_LOST'
        if self.failure:
            self.phase = 'S3_STOP'
            return self.hold_bases(servo), self.status(previous, reports)

        action = self.hold_bases(servo)
        open_states = [dict(robot=r, **gripper_open_state(servo, r)) for r in (0, 1)]
        if not all(state['verified'] for state in open_states):
            moving = any(t.motion_started is not None or t.phase in ('S3_ROLL','S3_VIEW')
                         for t in self.trials.values())
            if moving:
                self.failure = 'S3_GRIPPER_OPEN_LOST'
                self.phase = 'S3_STOP'
                return self.hold_bases(servo), self.status(previous, [
                    dict(robot=r, phase='S3_STOP', reason=self.failure,
                         measured=dict(grippers=open_states)) for r in self.robots])
            self.phase = 'S3_PREFLIGHT'
            return action, self.status(previous, [
                dict(robot=r, phase='S3_PREFLIGHT', reason='S3_GRIPPER_OPEN_PENDING',
                     measured=dict(grippers=open_states)) for r in self.robots])
        if roll_first:
            return self.advance_roll_first(servo, previous, action, controller[0],
                                           dt, velocity[0], bool(handoff_deviation))
        bodies = [servo.bodies(r, protected=True) for r in (0, 1)]
        boxes = [envelope_boxes(servo, r, bodies[r]) for r in (0, 1)]
        clouds = live_clouds(servo, servo.geo[0][4], pixel_offset=.5) if isinstance(self, ScannedR0Control) else live_clouds(servo)
        directions = [0., 0.]
        predicted = bodies.copy()
        for robot in self.robots:
            camera_clouds = local_surface_clouds(
                clouds, (1+robot, 3+robot, 4-robot, 2-robot), servo.geo[robot][4], boxes[robot])
            refs = estimate_table_colours(camera_clouds, *self.plane,
                                          self.edges[robot], self.outward[robot])
            self.colours.setdefault(robot, {}).update(refs)
            evidence = {}
            trial = self.trials[robot]
            if isinstance(self, ScannedR0Control):
                directions[robot], predicted[robot] = self.scan_tick(
                    servo, bodies[robot], boxes[robot], camera_clouds, controller[robot],
                    velocity[robot], action[robot], evidence, sweep_clouds=clouds)
            elif servo.t-self.started > 45. and trial.phase in ('S3_ROLL', 'S3_RETRACT','S3_VIEW'):
                trial.terminal = True
                self.event(servo, robot, 'S3_HOLD', 'S3_TRIAL_TIMEOUT')
            elif trial.phase == 'S3_VIEW':
                predicted[robot] = self.view_command(servo, robot, boxes[robot], bodies[robot],
                                                      controller[robot], evidence, action[robot])
            elif trial.phase == 'S3_ROLL':
                rate, predicted[robot] = self.roll_command(
                    servo, robot, bodies[robot], boxes[robot], camera_clouds, controller[robot], evidence)
                action[robot, 7] = rate/servo.rates['WRIST_RATE']
            elif trial.phase == 'S3_RETRACT':
                rate, predicted[robot] = self.retract_command(
                    servo, robot, bodies[robot], boxes[robot], camera_clouds, controller[robot], evidence)
                action[robot, 4] = rate/servo.rates['ARM_RATE']
            else:
                directions[robot], predicted[robot], evidence = self.robot_command(
                    servo, robot, bodies[robot], boxes[robot], camera_clouds,
                    float(targets[robot]), float(velocity[robot]))
            evidence['lift_velocity_observed_m_s'] = float(raw_velocity[robot])
            evidence['command_yaw_rad_s'] = float(action[robot,5]*servo.rates['WRIST_RATE'])
            evidence['command_pitch_rad_s'] = float(action[robot,6]*servo.rates['WRIST_RATE'])
            evidence['grippers'] = open_states
            evidence['probe_start_lift_m'] = trial.start_lift
            evidence['probe_start_target_m'] = trial.start_target
            evidence['probe_target_travel_m'] = float(trial.start_target-targets[robot])
            evidence['lift_velocity_position_delta_m_s'] = float(velocity[robot])
            evidence['velocity_sign_disagreement'] = bool(self.velocity_disagreement[robot])
            evidence['observation_interval_s'] = float(dt)
            evidence['base_hold_error_m'] = float(np.linalg.norm(pose[robot, :2]-self.pose[robot, :2]))
            from rgbd_servo import rotation
            evidence['base_tilt_deg'] = float(np.degrees(np.arccos(
                np.clip(rotation(pose[robot, 3:])[2, 2], -1., 1.))))
            reports.append(dict(robot=robot, phase=trial.phase, reason=trial.reason, measured=evidence))

        # Pair test includes every combination of lift progress, even if one
        # robot has just braked and is still following its controller target.
        pair_hulls = []
        limits = servo.kin.data['joint_limits']['lift_joint']
        for r in (0, 1):
            trial_q = servo.geo[r][0].copy()
            reserve = self.bounds.get(r, STEP3_PROBE_RESERVE_M if r in self.robots else .005)
            retreat_reserve = max(reserve, STEP3_RETREAT_RESERVE_M) if r in self.robots else reserve
            low_q = trial_q.copy()
            high_q = trial_q.copy()
            low_q[3] = max(limits[0], min(trial_q[3], targets[r]) - reserve)
            high_q[3] = min(limits[1], max(trial_q[3], targets[r]) + retreat_reserve)
            pairs = [servo.bodies(r, q=low_q, protected=True), servo.bodies(r, q=high_q, protected=True)]
            hulls = {}
            for name, body in bodies[r].items():
                verts = np.vstack([body, predicted[r].get(name, body), *(pair[name] for pair in pairs)])
                hulls[name] = verts.min(0)-STEP3_POSE_MARGIN_M, verts.max(0)+STEP3_POSE_MARGIN_M
            pair_hulls.append(hulls)
        pair_gap = min(bounds_gap(a, b) for a in pair_hulls[0].values() for b in pair_hulls[1].values())
        if pair_gap < .045 or np.linalg.norm(pose[1, :2]-pose[0, :2]) < .38:
            self.failure = 'S3_PAIR_GUARD'
            self.phase = 'S3_STOP'
            action = self.hold_bases(servo)
            directions = [0., 0.]
        for report in reports:
            r = report['robot']
            trial = self.trials[r]
            report.update(phase=trial.phase, reason=trial.reason)
            report['measured'].update(pair_min_gap_m=pair_gap, command_lift_m_s=directions[r],
                                      command_roll_rad_s=float(action[r, 7]*servo.rates['WRIST_RATE']),
                                      command_arm_m_s=float(action[r, 4]*servo.rates['ARM_RATE']))
        if self.failure:
            return action, self.status(previous, reports)
        action[:, 3] = np.asarray(directions) / servo.rates['LIFT_RATE']
        phases = {t.phase for t in self.trials.values()}
        self.phase = next((p for p in ('S3_SCAN', 'S3_RELEASE', 'S3_BRAKE', 'S3_VIEW', 'S3_RETRACT', 'S3_RETREAT', 'S3_ROLL',
                                      'S3_LOWER', 'S3_PROBE', 'S3_VERIFY',
                                      'S3_HOLD', 'S3_PREFLIGHT') if p in phases),
                          'S3_PROBE_DONE' if self.probe else 'S3_READY_FOR_INSERT')
        return action, self.status(previous, reports, directions)

    def status(self, previous, reports, directions=()):
        ready = (self.active and len(self.robots) == 2 and
                 self.phase == 'S3_READY_FOR_INSERT')
        return dict(
            version=STEP3_CONTROL_VERSION, phase=self.phase, previous_phase=previous,
            event=previous != self.phase, step2_ready=self.active, step3_complete=ready,
            descent_authorized=any(v < 0 for v in directions),
            retreat_authorized=(any(v > 0 for v in directions)
                                 or any(r['measured'].get('command_arm_m_s', 0) < 0 for r in reports)),
            descent_enabled=True,
            stop_reason=self.failure, current_faults=[self.failure] if self.failure else [],
            waiting_robots=[r for r in (0, 1) if r not in self.robots],
            base_hold=getattr(self, 'base_hold_report', []),
            mode=self.mode, robots=reports,
        )


TABLE_SUPPORT_RADIUS_M = .015
TABLE_PLANE_BAND_M = .008
TABLE_MIN_POINTS = 12
TABLE_LOG_SAMPLE_LIMIT = 4


def nearest_table_samples(support, queries, normal, offset):
    """Return usable sample count and nearest planar distance per query."""
    support = np.asarray(support, dtype=float).reshape(-1, 3)
    support = support[np.all(np.isfinite(support), axis=1)]
    heights = np.sum(support * normal, axis=1)
    support = support[np.abs(heights + offset) <= TABLE_PLANE_BAND_M]
    if not len(support):
        return 0, np.full(len(queries), np.inf)

    # Project into two orthonormal axes on the table for metric distances.
    tangent = np.cross(normal, np.eye(3)[np.argmin(np.abs(normal))])
    tangent /= np.linalg.norm(tangent)
    bitangent = np.cross(normal, tangent)
    points_2d = np.column_stack([np.sum(support * axis, axis=1)
                                 for axis in (tangent, bitangent)])
    queries_2d = queries @ np.column_stack([tangent, bitangent])
    x, y = points_2d.T
    nearest = [np.sqrt(np.min((x-qx)**2 + (y-qy)**2)) for qx, qy in queries_2d]
    return len(support), np.asarray(nearest)


def check_table_coverage(support, queries, normal, offset, plane_age, *,
                         head_support=(), partner_head_support=()):
    """Fuse current observed samples; unobserved queries remain unknown."""
    result = dict(verified=False, reason=None, support_points=0, query_count=0,
                  uncovered_count=None, uncovered_indices=[], max_nearest_m=None)
    queries = np.asarray(queries, dtype=float).reshape(-1, 3)
    normal = np.asarray(normal, dtype=float)
    if (normal.shape != (3,) or not np.all(np.isfinite(normal))
            or abs(np.linalg.norm(normal)-1.) > .001 or not np.isfinite(offset)):
        result['reason'] = 'S3_TABLE_PLANE_INVALID'
        return result
    if not np.isfinite(plane_age) or not 0 <= plane_age <= 1.:
        result['reason'] = 'S3_TABLE_PLANE_STALE'
        return result
    if not len(queries) or not np.all(np.isfinite(queries)):
        result['reason'] = 'S3_TABLE_FOOTPRINT_INVALID'
        return result

    wrist_count, wrist_nearest = nearest_table_samples(support, queries, normal, offset)
    head_count, head_nearest = nearest_table_samples(head_support, queries, normal, offset)
    partner_count, partner_nearest = nearest_table_samples(partner_head_support, queries, normal, offset)
    partner_seen = partner_nearest <= TABLE_SUPPORT_RADIUS_M
    wrist_seen = wrist_nearest <= TABLE_SUPPORT_RADIUS_M
    head_seen = head_nearest <= TABLE_SUPPORT_RADIUS_M
    nearest = np.minimum(np.minimum(wrist_nearest, head_nearest), partner_nearest)
    missing = np.flatnonzero(~(wrist_seen | head_seen | partner_seen))
    result.update(
        support_points=wrist_count + head_count + partner_count, query_count=len(queries),
        wrist_support_points=wrist_count, head_support_points=head_count,
        wrist_covered_count=int(wrist_seen.sum()), head_covered_count=int(head_seen.sum()),
        head_added_count=int((head_seen & ~wrist_seen).sum()),
        partner_head_support_points=partner_count,
        partner_head_covered_count=int(partner_seen.sum()),
        partner_head_added_count=int((partner_seen & ~(wrist_seen | head_seen)).sum()),
        uncovered_count=len(missing), uncovered_indices=missing.tolist(),
        max_nearest_m=float(nearest.max()) if np.all(np.isfinite(nearest)) else None,
    )
    if result['support_points'] < TABLE_MIN_POINTS:
        result['reason'] = 'S3_TABLE_POINTS_INSUFFICIENT'
    else:
        result['verified'] = not len(missing)
        result['reason'] = 'S3_TABLE_OBSERVED' if result['verified'] else 'S3_TABLE_COVERAGE_GAP'
    return result


# Bug 2 is a diagnostic for the NEXT segment, not a descent executor or a
# braking certificate. All positions come from the current public observation.
SWEEP_LIFT_DELTA_M = .010
SWEEP_TABLE_MARGIN_M = .012
SWEEP_PAIR_MARGIN_M = .020
SWEEP_GRID_M = .005
SWEEP_DEPTH_MARGIN_M = .005
SWEEP_MAX_CELLS = 30000
SWEEP_BODY_NAMES = {'gripper_finger_left_link', 'gripper_finger_right_link',
                    'gripper_fingertip_left_link', 'gripper_fingertip_right_link',
                    'quick_connect_interface_link'}


def sweep_bounds(start, end):
    """Conservative continuous AABB hull for a rigid translation."""
    a, b = np.asarray(start, float), np.asarray(end, float)
    if (a.ndim != 2 or a.shape[1:] != (3,) or len(a) < 4 or a.shape != b.shape
            or not np.isfinite(a).all() or not np.isfinite(b).all()
            or np.any(np.ptp(a, axis=0) <= 0)):
        raise ValueError('INVALID_ENVELOPE')
    delta = b-a
    if not np.allclose(delta, delta[0], atol=1e-7, rtol=0):
        raise ValueError('NON_TRANSLATIONAL_SWEEP')
    return np.minimum(a.min(0), b.min(0)), np.maximum(a.max(0), b.max(0))


def bounds_gap(a, b):
    return float(np.linalg.norm(np.maximum(np.maximum(a[0]-b[1], b[0]-a[1]), 0.)))


def new_sweep_cells(bounds, current_boxes):
    """Partition a hull minus known occupied boxes in the same frame.

    Initial envelopes are already occupied by the robot. This does not certify
    their interior or contacts at the starting pose. Each remaining slab is
    completely covered; no small remainder is silently dropped.
    """
    slabs = [(bounds[0].copy(), bounds[1].copy())]
    for box in current_boxes:
        remaining = []
        for lo, hi in slabs:
            cut_lo, cut_hi = np.maximum(lo, box.min(0)), np.minimum(hi, box.max(0))
            if np.any(cut_hi <= cut_lo):
                remaining.append((lo, hi)); continue
            # Six disjoint slabs around the removed intersection.
            a, b = lo.copy(), hi.copy()
            for k in range(3):
                if a[k] < cut_lo[k]:
                    end = b.copy(); end[k] = cut_lo[k]
                    remaining.append((a.copy(), end)); a[k] = cut_lo[k]
                if b[k] > cut_hi[k]:
                    start = a.copy(); start[k] = cut_hi[k]
                    remaining.append((start, b.copy())); b[k] = cut_hi[k]
        slabs = remaining
    cells, total = [], 0
    for lo, hi in slabs:
        counts = np.maximum(1, np.ceil((hi-lo)/SWEEP_GRID_M).astype(int))
        total += int(np.prod(counts))
        if total > SWEEP_MAX_CELLS:
            raise ValueError('SWEEP_GRID_TOO_LARGE')
        width = (hi-lo)/counts
        axes = [lo[k]+(np.arange(counts[k])+.5)*width[k] for k in range(3)]
        cells.append(np.stack(np.meshgrid(*axes, indexing='ij'), axis=-1).reshape(-1, 3))
    return (np.vstack(cells) if cells else np.empty((0, 3))), float(np.sqrt(3)*SWEEP_GRID_M/2)


def translated_box_contains(points, lo, hi, translation, padding=0.):
    """Test intersection with the box at a common progress in [0, 1].

    Input coordinates are in the box frame. Padding by the cell radius on
    every axis encloses all cells that could touch the padded visual envelope.
    Zero padding tests individual observed surface points against the sweep.
    """
    lo = lo - padding - 1e-9
    hi = hi + padding + 1e-9
    earliest = np.zeros(len(points))
    latest = np.ones(len(points))
    valid = np.isfinite(points).all(axis=1)
    for axis, displacement in enumerate(translation):
        coordinate = points[:, axis]
        if abs(displacement) <= 1e-12:
            valid &= (coordinate >= lo[axis]) & (coordinate <= hi[axis])
        else:
            a = (coordinate - lo[axis]) / displacement
            b = (coordinate - hi[axis]) / displacement
            earliest = np.maximum(earliest, np.minimum(a, b))
            latest = np.minimum(latest, np.maximum(a, b))
    return valid & (earliest <= latest)


def envelope_boxes(servo, robot, current):
    """Return measured frames and local bounds of the padded visual envelopes."""
    if 'wrist_pitch_link' in current:
        frames = servo.body_frames(robot, protected=True)
    else:
        frames = servo.body_frames(robot)
    if frames.keys() != current.keys():
        raise ValueError('INCOMPLETE_ENVELOPE_FRAMES')
    boxes = {}
    for name, frame in frames.items():
        frame = np.asarray(frame, float)
        if frame.shape != (4, 4) or not np.isfinite(frame).all():
            raise ValueError('INVALID_ENVELOPE_FRAME')
        rotation = frame[:3, :3]
        if (not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6, rtol=0)
                or not np.isclose(np.linalg.det(rotation), 1.)):
            raise ValueError('INVALID_ENVELOPE_ROTATION')
        vertices = (current[name] - frame[:3, 3]) @ rotation
        lo, hi = vertices.min(0), vertices.max(0)
        if np.any(hi <= lo):
            raise ValueError('INVALID_LOCAL_ENVELOPE')
        boxes[name] = (frame, vertices, lo, hi)
    return boxes


def oriented_sweep_cells(box, shift, other_boxes):
    frame, vertices, lo, hi = box
    rotation, origin = frame[:3, :3], frame[:3, 3]
    translation = shift @ rotation
    bounds = (np.minimum(lo, lo + translation), np.maximum(hi, hi + translation))
    local, radius = new_sweep_cells(bounds, [vertices])
    keep = translated_box_contains(local, lo, hi, translation, padding=radius)
    queries = local[keep] @ rotation.T + origin
    outside_count = int((~keep).sum())
    # Exclude another starting envelope only when it contains the whole
    # cell's enclosing sphere, so partially overlapping cells stay checked.
    occupied = np.zeros(len(queries), bool)
    for other, _, lower, upper in other_boxes:
        coords = (queries - other[:3, 3]) @ other[:3, :3]
        occupied |= np.all((coords >= lower + radius) & (coords <= upper - radius), axis=1)
    return queries[~occupied], radius, outside_count, int(occupied.sum())


def depth_free_cells(centers, radius, transform, spec, depth, valid):
    """A cell is observed free only if its entire projected bounding rectangle
    has valid depth BEHIND its enclosing sphere plus the depth margin.
    Foreground/occlusion is unknown, never evidence of free space.
    """
    transform = np.asarray(transform, float)
    if (transform.shape != (4, 4) or not np.isfinite(transform).all()
            or not np.allclose(transform[3], [0, 0, 0, 1])
            or not np.allclose(transform[:3, :3].T@transform[:3, :3], np.eye(3), atol=1e-5)
            or not np.isclose(np.linalg.det(transform[:3, :3]), 1.)):
        raise ValueError('INVALID_CAMERA_TRANSFORM')
    depth, valid = np.asarray(depth), np.asarray(valid, bool)
    if depth.ndim != 2 or depth.shape != valid.shape:
        raise ValueError('INVALID_DEPTH_SHAPE')
    h, w = depth.shape
    fov = float(spec['horizontal_fov_deg'])
    near, far = spec['clip_m']
    if not 0 < fov < 180 or not 0 < near < far:
        raise ValueError('INVALID_CAMERA_SPEC')
    f = w/(2*np.tan(np.radians(fov)/2))
    camera = (centers-transform[:3, 3])@transform[:3, :3]
    free = np.zeros(len(centers), bool)
    usable = valid & np.isfinite(depth) & (depth >= near) & (depth <= far)
    r = radius + SWEEP_DEPTH_MARGIN_M
    indices = np.flatnonzero(np.isfinite(camera).all(1) & (camera[:, 2]-r > near) & (camera[:, 2]+r < far))
    if not len(indices):
        return free
    x, y, z = camera[indices].T
    # Project enclosing cubes in a batch. Deduplicate pixel rectangles, while
    # retaining each cell's own depth threshold (no subsampling of cells).
    u = np.stack([f*(x+dx)/(z+dz)+w/2 for dx in (-r, r) for dz in (-r, r)], axis=1)
    v = np.stack([f*(y+dy)/(z+dz)+h/2 for dy in (-r, r) for dz in (-r, r)], axis=1)
    rects = np.column_stack([np.floor(u.min(1)), np.ceil(u.max(1)),
                            np.floor(v.min(1)), np.ceil(v.max(1))]).astype(int)
    inside = (rects[:, 0] >= 0) & (rects[:, 1] < w) & (rects[:, 2] >= 0) & (rects[:, 3] < h)
    indices, rects = indices[inside], rects[inside]
    unique, inverse = np.unique(rects, axis=0, return_inverse=True)
    minima = np.full(len(unique), -np.inf)
    for i, (x0, x1, y0, y1) in enumerate(unique):
        region = np.s_[y0:y1+1, x0:x1+1]
        if usable[region].all():
            minima[i] = depth[region].min()
    free[indices] = minima[inverse] > camera[indices, 2]+r
    return free


def sweep_camera_evidence(servo, robot):
    """Current wrist + own head + partner head; no RGB colour exclusion.
    Cloth and any other visible surface can be an obstacle.
    """
    result = []
    for owner, index in ((robot, 1+robot), (robot, 3+robot), (1-robot, 4-robot)):
        try:
            T, spec = servo.camera(index, servo.geo[owner])
            depth = np.asarray(servo.obs['depth'])[index, ..., 0]
            valid = np.asarray(servo.obs['depth_valid'])[index, ..., 0].astype(bool)
            if depth.shape != valid.shape or depth.ndim != 2:
                raise ValueError('INVALID_DEPTH_SHAPE')
            cloud = servo.cloud(index, servo.geo[owner], np.ones_like(valid), limit=depth.size)
            result.append(dict(index=index, owner=owner, T=T, spec=spec,
                               depth=depth, valid=valid, cloud=cloud, error=None))
        except (ValueError, KeyError, IndexError, np.linalg.LinAlgError) as exc:
            result.append(dict(index=index, owner=owner, error=str(exc)))
    return result


def build_sweep(servo, robot, current):
    q = np.asarray(servo.geo[robot][0], float).copy()
    if q.shape != (13,) or not np.isfinite(q).all():
        raise ValueError('INVALID_JOINTS')
    low, high = servo.kin.data['joint_limits']['lift_joint']
    if not low <= q[3]-SWEEP_LIFT_DELTA_M <= q[3] <= high:
        raise ValueError('LIFT_LIMIT')
    q[3] -= SWEEP_LIFT_DELTA_M
    end = servo.bodies(robot, q=q)
    q[3] += SWEEP_LIFT_DELTA_M/2
    middle = servo.bodies(robot, q=q)
    if set(current) != SWEEP_BODY_NAMES or set(current) != set(end) or set(current) != set(middle):
        raise ValueError('INCOMPLETE_ENVELOPES')
    hulls = {}
    for name, start in current.items():
        hulls[name] = sweep_bounds(start, end[name])
        if not np.allclose(middle[name], (start+end[name])/2, atol=1e-6, rtol=0):
            raise ValueError('NONLINEAR_LIFT')
    return end, hulls


def observe_sweeps(servo, bodies):
    """Independent per-robot diagnosis; no command or authorization is emitted.

    Pair hulls include every combination of progress in [0, 10 mm], including
    one stationary robot. Thus a local visibility failure need not invalidate
    the other's diagnosis; a shared pair conflict invalidates both.
    """
    reports = [dict(verified=False, reasons=[], scope='next_10mm_lift_segment',
                    lift_delta_m=SWEEP_LIFT_DELTA_M, body_reports={},
                    pair_min_gap_m=None, geometry_scope='five_visual_gripper_envelopes',
                    stopping_distance_included=False, descent_authorized=False,
                    time=servo.t) for _ in (0, 1)]
    paths = [None, None]
    boxes = [None, None]
    if servo.plane is None:
        for report in reports: report['reasons'] = ['S3_SWEEP_PLANE_MISSING']
        return reports
    try:
        n, d, _ = servo.plane
        n = np.asarray(n, float)
        if n.shape != (3,) or not np.isfinite(n).all() or abs(np.linalg.norm(n)-1)>1e-3 or n[2]<.9 or not np.isfinite(d):
            raise ValueError('PLANE_INVALID')
    except (ValueError, TypeError):
        for report in reports: report['reasons'] = ['S3_SWEEP_PLANE_INVALID']
        return reports
    age = servo.t-servo.plane_time
    if not np.isfinite(age) or not 0 <= age <= 1.:
        for report in reports: report['reasons'] = ['S3_SWEEP_EVIDENCE_STALE']
        return reports
    for r, report in enumerate(reports):
        report['plane_age_s'] = float(age)
        try:
            path = build_sweep(servo, r, bodies[r])
            boxes[r] = envelope_boxes(servo, r, bodies[r])
            paths[r] = path
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            report['reasons'].append('S3_SWEEP_GEOMETRY_INVALID')
            report['geometry_error'] = str(exc)
    if all(path is not None for path in paths):
        gap = min(bounds_gap(a, b) for a in paths[0][1].values() for b in paths[1][1].values())
        for report in reports:
            report['pair_min_gap_m'] = gap
            report['pair_progress_scope'] = 'all_independent_progress_0_to_10mm'
            if gap < SWEEP_PAIR_MARGIN_M:
                report['reasons'].append('S3_SWEEP_PAIR_CLEARANCE_LOW')
    else:
        for report in reports: report['reasons'].append('S3_SWEEP_PAIR_UNKNOWN')
    for r, report in enumerate(reports):
        if paths[r] is None:
            continue
        evidence = sweep_camera_evidence(servo, r)
        for name, hull in paths[r][1].items():
            start, end = bodies[r][name], paths[r][0][name]
            box = boxes[r][name]
            frame, _, lo, hi = box
            rotation, origin = frame[:3, :3], frame[:3, 3]
            shift = end[0] - start[0]
            clearance = float(min(np.min(start@n+d), np.min(end@n+d)))
            item = dict(min_table_clearance_m=clearance, reasons=[], cameras=[])
            if clearance < SWEEP_TABLE_MARGIN_M:
                item['reasons'].append('S3_SWEEP_CLEARANCE_LOW')
            try:
                queries, radius, outside_count, occupied_cells = oriented_sweep_cells(
                    box, shift, [other for link, other in boxes[r].items() if link != name])
            except ValueError as exc:
                item['reasons'].append('S3_SWEEP_GEOMETRY_INVALID')
                item['error'] = str(exc)
                report['body_reports'][name] = item
                report['reasons'].extend(item['reasons'])
                continue
            seen = np.zeros(len(queries), bool)
            occupied_count = 0
            for camera in evidence:
                entry = dict(camera=camera['index'], owner=camera['owner'], error=camera['error'])
                if camera['error'] is None:
                    try:
                        cloud = np.asarray(camera['cloud'], float).reshape(-1, 3)
                        broad = np.all((cloud >= hull[0] - 1e-9) & (cloud <= hull[1] + 1e-9), axis=1)
                        candidates = cloud[broad]
                        inside = translated_box_contains(
                            (candidates - origin) @ rotation, lo, hi, shift @ rotation)
                        candidates = candidates[inside]
                        is_self = np.zeros(len(candidates), bool)
                        for initial, _, lower, upper in boxes[r].values():
                            local = (candidates - initial[:3, 3]) @ initial[:3, :3]
                            is_self |= np.all((local >= lower) & (local <= upper), axis=1)
                        hits = int((~is_self).sum())
                        occupied_count += hits
                        free = depth_free_cells(queries, radius, camera['T'], camera['spec'], camera['depth'], camera['valid'])
                        entry.update(free_cells=int(free.sum()), added_cells=int((free & ~seen).sum()), obstacle_points=hits)
                        seen |= free
                    except (ValueError, KeyError, np.linalg.LinAlgError) as exc:
                        entry['error'] = str(exc)
                item['cameras'].append(entry)
            if occupied_count:
                item['reasons'].append('S3_SWEEP_OBSTACLE_OBSERVED')
            if not len(queries) or not seen.all():
                item['reasons'].append('S3_SWEEP_OBSERVATION_MISSING')
            item.update(query_cells=len(queries), unknown_cells=int((~seen).sum()),
                        outside_sweep_cells=outside_count, initial_occupied_cells=occupied_cells,
                        obstacle_points=occupied_count, cell_radius_m=radius,
                        unknown_examples=queries[~seen][:4].round(4).tolist())
            report['body_reports'][name] = item
            report['reasons'].extend(item['reasons'])
        report['reasons'] = list(dict.fromkeys(report['reasons']))
        report['verified'] = not report['reasons']
    return reports


def table_cloud(servo, robot, camera_index, boxes):
    from rgbd_servo import geometry_masks, dilate

    image = np.asarray(servo.obs['rgb'])[camera_index]
    blue, yellow = geometry_masks(image, servo.masks)
    neutral = (np.ptp(image.astype(float), axis=2) < 35) & (image.mean(axis=2) > 50)
    mask = neutral & ~dilate(blue | yellow, 3)
    support = servo.cloud(camera_index, servo.geo[robot], mask, limit=65536)
    for box in boxes:
        inside = np.all((support >= box.min(0)-.005) & (support <= box.max(0)+.005), axis=1)
        support = support[~inside]
    return support


def observe_local_table(servo, robot, bodies):
    """Project each fingertip visual envelope along world lift Z."""
    if servo.plane is None:
        return dict(verified=False, reason='S3_TABLE_PLANE_MISSING')
    normal, offset, _ = servo.plane
    normal = np.asarray(normal, float)
    if (normal.shape != (3,) or not np.all(np.isfinite(normal)) or normal[2] < .9
            or abs(np.linalg.norm(normal)-1.) > .001 or not np.isfinite(offset)):
        return dict(verified=False, reason='S3_TABLE_PLANE_INVALID')
    plane_age = servo.t - servo.plane_time
    if not np.isfinite(plane_age) or not 0 <= plane_age <= 1.:
        return dict(verified=False, reason='S3_TABLE_PLANE_STALE')
    if bodies is None or len(bodies) != 2:
        return dict(verified=False, reason='S3_TABLE_FOOTPRINT_INVALID')
    for gripper in bodies:
        if any('gripper_fingertip_'+side+'_link' not in gripper for side in ('left', 'right')):
            return dict(verified=False, reason='S3_TABLE_FOOTPRINT_INVALID')
        for box in gripper.values():
            points = np.asarray(box)
            if (points.ndim != 2 or points.shape[1] != 3 or not len(points)
                    or not np.all(np.isfinite(points))):
                return dict(verified=False, reason='S3_TABLE_FOOTPRINT_INVALID')

    wrist_index, head_index = 1 + robot, 3 + robot
    boxes = [box for gripper in bodies for box in gripper.values()]
    wrist = table_cloud(servo, robot, wrist_index, boxes)
    head = table_cloud(servo, robot, head_index, boxes)
    partner_index = 4 - robot
    partner = table_cloud(servo, 1-robot, partner_index, boxes)
    footprints = []
    for side in ('left', 'right'):
        tip = bodies[robot]['gripper_fingertip_'+side+'_link']
        low, high = tip[:, :2].min(0)-.005, tip[:, :2].max(0)+.005
        axes = [np.linspace(a, b, max(2, int(np.ceil((b-a)/.01))+1))
                for a, b in zip(low, high)]
        queries = np.array([[x, y, -(normal[0]*x+normal[1]*y+offset)/normal[2]]
                            for x in axes[0] for y in axes[1]])
        footprints.append((side, low, high, queries))

    diagnostics = {}
    heights = {}
    for side, low, high, queries in footprints:
        tip = bodies[robot]['gripper_fingertip_'+side+'_link']
        heights[side] = float(np.min(tip @ normal + offset))
        coverage = check_table_coverage(
            wrist, queries, normal, offset, plane_age,
            head_support=head, partner_head_support=partner,
        )
        missing = np.asarray(coverage.pop('uncovered_indices'), dtype=int)
        coverage.update(
            min_clearance_m=heights[side],
            uncovered_world_examples=queries[missing[:TABLE_LOG_SAMPLE_LIMIT]].round(4).tolist(),
            footprint_min_xy=low.round(4).tolist(), footprint_max_xy=high.round(4).tolist(),
        )
        diagnostics[side] = coverage

    # Near-equal low surfaces both need coverage. Avoid arbitrary left/right tie.
    lower = min(heights, key=heights.get)
    required = [side for side in heights if heights[side]-heights[lower] <= .005]
    verified = all(diagnostics[side]['verified'] for side in required)
    result = dict(
        verified=verified, reason='S3_TABLE_LOWER_OBSERVED' if verified else 'S3_TABLE_LOWER_UNVERIFIED',
        lower_jaw=lower, required_jaws=required,
        coverage_scope='current_lower_fingertip_footprint',
        upper_clearance_verification_pending=True,
        wrist_camera=wrist_index, head_camera=head_index,
        partner_head_camera=partner_index, partner_head_owner=1-robot,
        time=servo.t, source='current_wrist_own_head_partner_head_rgbd',
        plane_age_s=plane_age, fingertips=diagnostics,
    )
    return result

class ScannedR0Control(Step3LiftControl):
    """R0 uses a world-space RGB-D scan while the open jaws occlude the hem."""
    roll_marks = np.radians([-3., -5., -15., -25., -35., -45.])
    # Only applies to an already stationary pose, never to a motion prediction.
    settle_band_m = .0005
    final_clearance_m = .005
    visual_geometry_margin_m = .002
    roll_settled_error_rad = .008
    roll_final_hold_error_rad = .010
    roll_settled_speed_rad_s = .02
    lip_depth_m = .002
    lip_height_tolerance_m = .003

    @staticmethod
    def load_surfaces(servo):
        import base64
        import zlib

        def unpack(data, dtype, columns):
            raw = zlib.decompress(base64.b64decode(data, validate=True))
            return np.frombuffer(raw, dtype=dtype).reshape(-1, columns)

        calibration = servo.kin.data.get('fingertip_visual_surfaces')
        if calibration is None:
            raise ValueError('R0 v8 requires the matching static_robot_camera.json with fingertip visual surfaces')
        surfaces = {}
        for side in ('left', 'right'):
            name = f'gripper_fingertip_{side}_link'
            packed = calibration[name]
            vertices = unpack(packed['vertices_f32_m'], '<f4', 3).astype(float)
            edges = unpack(packed['edges_u16'], '<u2', 2)
            if (not len(edges) or edges.max() >= len(vertices) or not np.isfinite(vertices).all()
                    or not np.all(vertices >= servo.envelopes[name].min(0))
                    or not np.all(vertices <= servo.envelopes[name].max(0))):
                raise ValueError('Invalid fingertip surface calibration: ' + name)
            surfaces[name] = vertices, edges
        return surfaces

    def lip_surfaces(self, boxes, patch):
        """Clip the actual triangular surfaces at the leading lip, including cut edges."""
        lips = []
        normal, offset = self.plane
        for name, (vertices, edges) in self.surfaces.items():
            frame = boxes[name][0]
            world = vertices @ frame[:3, :3].T + frame[:3, 3]
            distance = (world - patch['edge']) @ patch['outward']
            gap = float(distance.min())
            cut = gap + self.lip_depth_m
            inside = distance <= cut
            a, b = edges[inside[edges[:, 0]] != inside[edges[:, 1]]].T
            ratio = (cut - distance[a]) / (distance[b] - distance[a])
            front = np.vstack((world[inside], world[a] + ratio[:, None] * (world[b] - world[a])))
            lips.append((float((world @ normal + offset).min()), name, gap, front))
        return sorted(lips, key=lambda lip: lip[0])

    @staticmethod
    def load_clearance_surfaces(servo):
        import base64
        import zlib

        spec = servo.kin.data.get('table_clearance_surfaces', {})
        if (spec.get('schema') != 1 or spec.get('asset_sha256') !=
                servo.kin.data['gripper_visual_envelopes']['asset_sha256']):
            raise ValueError('R0 v12 requires the matching table clearance surfaces')
        surfaces = {}
        for name, packed in spec['vertices_f32_m'].items():
            raw = zlib.decompress(base64.b64decode(packed, validate=True))
            vertices = np.frombuffer(raw, dtype='<f4').reshape(-1, 3).astype(float)
            if not len(vertices) or not np.isfinite(vertices).all():
                raise ValueError('Invalid table clearance surface: ' + name)
            surfaces[name] = vertices
        required = set(servo.envelopes) | {'lift_link', 'wrist_yaw_link',
                                           'wrist_pitch_link', 'wrist_roll_link'}
        if not required <= surfaces.keys():
            raise ValueError('Incomplete table clearance surfaces')
        return surfaces

    def roll_settled(self, q, targets, goal, *, angle_tolerance=None):
        tolerance = self.roll_settled_error_rad if angle_tolerance is None else angle_tolerance
        return (abs(goal-q[10]) < tolerance
                and abs(goal-targets[4]) < .001
                and abs(self.measured_roll_velocity[0]) < self.roll_settled_speed_rad_s)

    def visual_table_clearances(self, servo, q):
        """Project each lift-moving link on the measured table normal."""
        _, base, calibration = servo.geo[0][:3]
        world = base @ calibration
        n, d = self.plane
        normal = world[:3, :3].T @ n
        offset = world[:3, 3] @ n + d
        frames = servo.kin.frames(q)
        return {name: float(np.einsum('ij,j->i', vertices, frames[name][:3, :3].T @ normal).min()
                            + frames[name][:3, 3] @ normal + offset)
                for name, vertices in self.clearance_surfaces.items()}

    def final_plane_floor(self):
        return self.plane_uncertainty + self.visual_geometry_margin_m

    def final_plane_goal(self):
        return max(self.final_clearance_m, self.bounds[0] + self.final_plane_floor())

    @staticmethod
    def lip_depth_view(servo, surface):
        """Depth corroboration at distinct lip pixels. Occluded rays give no height."""
        counts = {}
        for cam in (1, 3):
            pose, spec = servo.camera(cam, servo.geo[0])
            depth = servo.obs['depth'][cam, ..., 0]
            valid = servo.obs['depth_valid'][cam, ..., 0]
            h, w = depth.shape
            camera_points = (surface-pose[:3, 3]) @ pose[:3, :3]
            z = camera_points[:, 2]
            visible = (z >= spec['clip_m'][0]) & (z <= spec['clip_m'][1])
            camera_points, z = camera_points[visible], z[visible]
            focal = w/(2*np.tan(np.deg2rad(spec['horizontal_fov_deg'])/2))
            uv = np.rint(camera_points[:, :2]*focal/z[:, None] + [w/2, h/2]).astype(int)
            u, v = uv.T
            inside = (u>=0) & (u<w) & (v>=0) & (v<h)
            pixels, inverse = np.unique(v[inside]*w+u[inside], return_inverse=True)
            first = np.full(len(pixels), np.inf)
            np.minimum.at(first, inverse, z[inside])
            observed = depth.flat[pixels]
            matches = valid.flat[pixels].astype(bool) & np.isfinite(observed) & (abs(observed-first)<=.003)
            counts[cam] = int(matches.sum())
            if counts[cam] >= 3:
                return cam, counts
        return None, counts

    def insert_at_lip(self, servo, boxes, evidence):
        patch = self.patch
        normal, offset = self.plane
        lower, upper = self.lip_surfaces(boxes, patch)
        lowest, link, gap, front = lower
        heights = front @ normal + offset
        top = float(heights.max())
        bottom = float((upper[3] @ normal + offset).min())
        # Center on the load-bearing side of the leading strip.
        lip = front[heights >= top - .001].mean(0)
        lip_cam, matches = self.lip_depth_view(servo, front[heights >= top-.001])
        tangent = float((lip - patch['edge']) @ patch['tangent'])
        angle_error = abs(float(servo.geo[0][0][10] - self.roll_goals[0]))
        evidence.update(lower_lip_link=link, visual_tip_lowest_m=lowest, lower_lip_top_m=top,
                        lip_depth_camera=lip_cam, lip_matching_pixels=matches,
                        upper_lip_bottom_m=bottom, lip_above_visual_lowest_m=top-lowest,
                        tip_outside_hem_m=gap, tip_tangent_error_m=tangent, roll_error_rad=angle_error,
                        hem_camera=patch['camera'], edge_uncertainty_m=patch['uncertainty_m'])
        if angle_error > .025 or abs(tangent) > .023 or not .005+patch['uncertainty_m'] <= gap <= .055:
            return 'S3_HEM_POSE_MISMATCH'
        if servo.t-patch['time'] > .9:
            return 'S3_HEM_REOBSERVE'
        samples = patch['samples']
        local = samples[np.abs((samples-lip) @ patch['tangent']) <= .012]
        if len(local) < 4:
            return 'S3_HEM_APERTURE_UNVERIFIED'
        h10, h90 = np.quantile(local @ normal + offset, [.10, .90])
        evidence.update(local_hem_band_m=[float(h10), float(h90)],
                        lip_minus_hem_m=top-float(np.median(local @ normal + offset)))
        tolerance = self.lip_height_tolerance_m
        if h90-h10 > 2*tolerance:
            return 'S3_HEM_HEIGHT_SPREAD'
        if top < h90-tolerance:
            return 'S3_LIP_BELOW_HEM'
        if top > h10+tolerance or bottom < h90+tolerance:
            return 'S3_HEM_APERTURE_UNVERIFIED'
        return None

    @staticmethod
    def hem_gap_slice(pixels, cloth, light, depth, valid, point_height):
        """Find a dark interval bounded on both sides by observed cloth."""
        u, v = pixels.T
        cloth_indices = np.flatnonzero(cloth[v,u])
        for first, last in zip(cloth_indices[:-1], cloth_indices[1:]):
            if not 2 <= last-first <= 10:
                continue
            midpoint = (first+last)//2
            x, y = pixels[midpoint]
            edge_u, edge_v = u[[first,last]], v[[first,last]]
            if light[y,x]+18. > min(light[edge_v,edge_u]):
                continue
            sample = dict(pixel=[int(x),int(y)], edge_pixels=pixels[[first,last]].tolist())
            if not valid[y,x] or not valid[edge_v,edge_u].all():
                return dict(sample, state='DEPTH_MISSING')
            hem_heights = point_height[edge_v,edge_u]
            if np.any((hem_heights < -.002) | (hem_heights > .065)):
                return dict(sample, state='EDGE_OUTSIDE_HEIGHT_BAND')
            # Use the region to the right in the image at a comparable optical Z.
            window = np.s_[max(0,y-3):y+4, x+5:x+45]
            reference = (valid[window] & ~cloth[window]
                         & (abs(depth[window]-depth[y,x]) <= .012)
                         & (abs(point_height[window]-point_height[y,x]) <= .008)
                         & (point_height[window] >= -.002))
            sample.update(height_m=float(point_height[y,x]), edge_heights_m=hem_heights.tolist(),
                          optical_depth_m=float(depth[y,x]), right_reference_pixels=int(reference.sum()),
                          depth_behind_edges_m=float(depth[y,x]-max(depth[edge_v,edge_u])))
            if point_height[y,x] < -.002:
                return dict(sample, state='RETURN_BELOW_TABLE')
            if point_height[y,x] > .065:
                return dict(sample, state='RETURN_ABOVE_HEIGHT_BAND')
            if reference.sum() < 4:
                return dict(sample, state='RIGHT_REFERENCE_MISSING')
            contrast = float(np.median(light[window][reference])-light[y,x])
            state = ('DEPTH_SEPARATES' if sample['depth_behind_edges_m'] >= .004 and contrast >= 18.
                     else 'RGB_DARK_DEPTH_NOT_SEPARATED')
            return dict(sample, state=state, right_contrast=contrast)
        return dict(state='NO_BRACKETED_DARK_BAND')

    def hem_gap_views(self, servo):
        from rgbd_servo import geometry_masks

        patch = self.patch
        normal, offset = self.plane
        # Nine sections over the local 32 mm of the tracked hem. Project each
        # section along the measured table normal into the current image.
        origin = patch['edge']-normal*(patch['edge']@normal+offset)
        centers = origin + np.linspace(-.016,.016,9)[:,None]*patch['tangent']
        sections = centers[:,None,:]+np.linspace(0.,.055,56)[None,:,None]*normal
        reports = {}
        for cam in (1,3):
            image = servo.obs['rgb'][cam]
            blue, yellow = geometry_masks(image, servo.masks)
            light = image @ np.array([.2126,.7152,.0722], dtype=np.float32)
            depth = servo.obs['depth'][cam,...,0]
            h,w = depth.shape
            pose, spec = servo.camera(cam, servo.geo[0])
            near,far = spec['clip_m']
            valid = servo.obs['depth_valid'][cam,...,0] & np.isfinite(depth) & (depth>=near) & (depth<=far)
            focal = w/(2*np.tan(np.radians(spec['horizontal_fov_deg'])/2))
            image_normal = pose[:3,:3].T@normal
            yy,xx = np.ogrid[:h,:w]
            point_height = (pose[:3,3]@normal+offset +
                            depth*(image_normal[2]+image_normal[0]*(xx-w/2)/focal+
                                   image_normal[1]*(yy-h/2)/focal))
            reports[cam] = self.hem_gap_sections(sections, pose, focal, near, blue|yellow,
                                                 light, depth, valid, point_height)
        return reports

    def hem_gap_sections(self, sections, pose, focal, near, cloth, light, depth, valid, point_height):
        h,w = depth.shape
        slices = []
        for section in sections:
            optical = (section-pose[:3,3]) @ pose[:3,:3]
            if np.any(optical[:,2]<near):
                slices.append(dict(state='SLICE_OUT_OF_VIEW'))
                continue
            uv = np.rint(optical[:,:2]*focal/optical[:,2:3]+[w/2,h/2]).astype(int)
            inside = np.all((uv>=0) & (uv<[w,h]), axis=1)
            if not inside.all():
                slices.append(dict(state='SLICE_OUT_OF_VIEW'))
                continue
            pixels = uv[np.r_[True,np.any(np.diff(uv,axis=0)!=0,axis=1)]]
            slices.append(self.hem_gap_slice(pixels, cloth, light, depth, valid, point_height))
        # Neighboring slices must contribute distinct pixels. Missing slices
        # break the run and are retained in the report.
        longest = run = 0
        seen = set()
        for sample in slices:
            if sample['state'] != 'DEPTH_SEPARATES':
                run = 0
                seen.clear()
                continue
            pixel = tuple(sample['pixel'])
            if pixel not in seen:
                seen.add(pixel)
                run += 1
                longest = max(longest,run)
        return dict(depth_supported_run=longest, candidate=longest>=3, slices=slices)

    def start(self, servo):
        if (servo.plan is None or not servo.step1_complete
                or not np.isclose(servo.plan['roll'][0], self.roll_marks[-1], atol=.01)):
            return False
        if not super().start(servo):
            return False
        self.surfaces = self.load_surfaces(servo)
        self.clearance_surfaces = self.load_clearance_surfaces(servo)
        self.depth_meshes = robot_depth.calibrated_meshes(
            servo.kin.data.get('self_depth_visual_faces', {}), self.clearance_surfaces,
            servo.kin.data['gripper_visual_envelopes']['asset_sha256'])
        self.depth_tracks = []
        self.depth_track_stamp = None
        self.depth_track_phase = None
        self.depth_recheck_since = None
        self.depth_recheck_points = []
        self.depth_clear_frames = 0
        self.baseline = []
        self.measured_roll_velocity = np.zeros(2)
        self.scan_residuals = []
        self.plane_uncertainty = .005
        self.patch = None
        self.last_scan = -np.inf
        self.mark = 0
        self.tilt_ticks = 0
        self.stall_sample = None
        self.last_speed = 0.
        self.release_start = None
        self.quiet_since = None
        self.release_goal = None
        self.recovered = False
        self.roll_hem_anchor = None
        self.hem_hold_started = None
        self.hem_clear_frames = 0
        self.final_stop = None
        self.final_last_prediction = None
        self.gap_diagnostic = {}
        return True

    def stop(self, servo, reason, current):
        if self.trials[0].phase == 'S3_ROLL':
            self.capture_roll_hold(servo)
        self.trials[0].terminal = True
        self.event(servo, 0, 'S3_HOLD', reason)
        return 0., current

    def capture_roll_hold(self, servo):
        trial = self.trials[0]
        if trial.roll_hold_range is None:
            actual = float(servo.geo[0][0][10])
            target = float(servo.obs['controller_target'][0, 4])
            lo, hi = sorted((actual, target))
            start, goal = sorted((self.joints[0,10], self.roll_goals[0]))
            trial.roll_hold_range = (max(start-.045, lo-STEP3_ROLL_RESERVE_RAD),
                                     min(goal+.045, hi+STEP3_ROLL_RESERVE_RAD))

    @staticmethod
    def project_watch(servo, camera, point):
        owner = 0 if camera in (1, 3) else 1
        pose, spec = servo.camera(camera, servo.geo[owner])
        x, y, z = (point-pose[:3, 3]) @ pose[:3, :3]
        h, w = servo.obs['depth'][camera].shape[:2]
        if not spec['clip_m'][0] <= z <= spec['clip_m'][1]:
            return None
        f = w/(2*np.tan(np.radians(spec['horizontal_fov_deg'])/2))
        u, v = math.floor(w/2+f*x/z), math.floor(h/2+f*y/z)
        return (u, v, z) if 0 <= u < w and 0 <= v < h else None

    def depth_cluster(self, servo, returns, evidence, phase):
        """Only unresolved near-robot rays enter spatial and temporal checks."""
        prefix = 'S3_ROLL' if phase == 'S3_ROLL' else 'S3_LOWER'
        pixels = {}
        for camera, point, near in returns.values():
            if not near:
                return prefix + '_SWEEP_UNCERTAIN'
            projection = self.project_watch(servo, camera, point)
            if projection is None:
                return prefix + '_SWEEP_UNCERTAIN'
            u, v, _ = projection
            key = camera, u, v
            if key in pixels:
                continue
            depth = servo.obs['depth'][camera, ..., 0]
            valid = servo.obs['depth_valid'][camera, ..., 0].astype(bool, copy=False)
            window = np.s_[max(0,v-1):v+2, max(0,u-1):u+2]
            neighbors = depth[window][valid[window] & np.isfinite(depth[window])]
            evidence.update(depth_watch_camera=camera, depth_watch_pixel=[u,v],
                            depth_edge_jump_m=float(np.ptp(neighbors)) if len(neighbors) else None)
            for du, dv in ((-1,-1), (-1,0), (-1,1), (0,-1), (0,1), (1,-1), (1,0), (1,1)):
                other = pixels.get((camera, u+du, v+dv))
                if other is not None and np.linalg.norm(point-other) <= .010:
                    return prefix + '_DEPTH_CLUSTER'
            pixels[key] = point
        # Persistence requests remeasurement. It is not evidence of an obstacle.
        if self.depth_track_stamp == servo.t:
            return None
        previous = self.depth_tracks if (self.depth_track_stamp is not None
                                         and self.depth_track_phase == phase
                                         and 0 < servo.t-self.depth_track_stamp <= .075) else []
        self.depth_track_stamp = servo.t
        self.depth_track_phase = phase
        self.depth_tracks = []
        for (camera, _, _), point in pixels.items():
            nearby = [(anchor, count) for source, anchor, _, count in previous
                      if source == camera and np.linalg.norm(point-anchor) <= .005]
            anchor, count = max(nearby, key=lambda entry: entry[1], default=(point.copy(), 0))
            self.depth_tracks.append((camera, anchor, point, count+1))
        evidence['depth_watch_frames'] = max((n for _, _, _, n in self.depth_tracks), default=0)
        return None

    def depth_recheck(self, servo, jaws, boxes, hull, poses, rate, targets, evidence):
        """Pause before entering an unresolved region within stopping distance."""
        active = self.depth_recheck_since is not None
        points = [point for _, _, point, count in self.depth_tracks if active or count >= 3]
        if not active and not points:
            return False
        trial = self.trials[0]
        prefix = 'S3_ROLL' if poses is not None else 'S3_LOWER'
        if poses is not None:
            # Only the next increment and retained travel determine whether
            # an isolated observation requires a pause on this tick.
            q = servo.geo[0][0]
            endpoint = min(q[10], targets[4] + rate*.05)-STEP3_ROLL_RESERVE_RAD
            hull, poses, _ = roll_sweep(servo, 0, q, endpoint, *self.plane)

        def in_stop_sweep(candidates):
            if not candidates:
                return []
            xyz = np.asarray(candidates)
            occupied = set()
            observed_sweep_obstacles(jaws, hull, boxes, {1:(xyz, None)}, poses=poses,
                                      occupied_indices=occupied)
            return [point for i, point in enumerate(candidates) if i in occupied]

        close = in_stop_sweep(points)
        if not active and not close:
            return False
        if not active:
            self.depth_recheck_since = servo.t
        # Keep the original unresolved location even if its source depth is
        # later invalid. Clear only with a view through it, or a changed sweep.
        outstanding = in_stop_sweep(self.depth_recheck_points)
        for point in close:
            if all(np.linalg.norm(point-other) > .002 for other in outstanding):
                outstanding.append(point)
        self.depth_recheck_points = outstanding
        free = np.zeros(len(outstanding), bool)
        if outstanding:
            xyz = np.asarray(outstanding)
            for camera, owner in ((1, 0), (3, 0), (4, 1)):
                pose, spec = servo.camera(camera, servo.geo[owner])
                depth = servo.obs['depth'][camera, ..., 0]
                valid = servo.obs['depth_valid'][camera, ..., 0]
                free |= depth_free_cells(xyz, .002, pose, spec, depth, valid)
        if not close and free.all():
            self.depth_clear_frames += 1
            if self.depth_clear_frames >= 3:
                self.depth_recheck_since = None
                self.depth_recheck_points = []
                self.depth_clear_frames = 0
                return False
        else:
            self.depth_clear_frames = 0
        evidence.update(depth_recheck_points=len(outstanding),
                        depth_recheck_visible_free=int(free.sum()),
                        depth_recheck_clear_frames=self.depth_clear_frames)
        trial.quiet_ticks = 0
        if servo.t-self.depth_recheck_since >= 1.:
            self.stop(servo, prefix+'_DEPTH_UNRESOLVED', jaws)
        else:
            self.event(servo, 0, trial.phase, prefix+'_DEPTH_RECHECK')
        return True

    @staticmethod
    def same_hem(reference, candidate):
        tolerance = .010 + reference['uncertainty_m'] + candidate['uncertainty_m']
        return np.linalg.norm(candidate['edge']-reference['edge']) <= tolerance

    def read_hem(self, servo, evidence, boxes):
        views = [servo.staging_view(0, i, 0, {}) for i in (1, 3)]
        usable = [v for v in views if v is not None]
        evidence['hem_cameras'] = [v['camera'] for v in usable]
        rolling = self.trials[0].phase == 'S3_ROLL'
        if rolling and self.roll_hem_anchor is None:
            self.roll_hem_anchor = self.patch
        if self.patch is not None:
            matches = [view for view in usable if self.same_hem(self.patch, view)
                       and (not rolling or self.same_hem(self.roll_hem_anchor, view))]
        else:
            matches = usable
        self.last_scan = servo.t
        matching_cameras = {view['camera'] for view in matches}
        evidence['hem_rejected_cameras'] = [v['camera'] for v in usable
                                            if v['camera'] not in matching_cameras]
        if not matches:
            return not rolling and not usable
        if usable:
            patch = min(matches, key=lambda v: (
                rolling and self.patch is not None and v['camera'] != self.patch['camera'],
                v['uncertainty_m']))
            if self.trials[0].rolled:
                # Wrist first once rolled. A visible patch elsewhere on the sleeve
                # cannot replace an observation at the leading lip.
                for view in matches:
                    lower, _ = self.lip_surfaces(boxes, view)
                    front = lower[3]
                    height = front @ self.plane[0]
                    lip = front[height >= height.max()-.001].mean(0)
                    stripe = abs((view['samples']-lip) @ view['tangent']) <= .012
                    if stripe.sum() >= 4:
                        band = np.quantile(view['samples'][stripe] @ self.plane[0], [.1, .9])
                        if band[1]-band[0] <= 2*self.lip_height_tolerance_m:
                            patch = view
                            break
            self.patch = patch
            evidence['hem_selected_camera'] = patch['camera']
        return True

    @staticmethod
    def angle(a, b):
        return float(np.degrees(np.arccos(np.clip(np.dot(a,b), -1., 1.))))

    def contact(self, t, lift, target, tilt, absolute):
        self.tilt_ticks = self.tilt_ticks + 1 if tilt >= .5 else 0
        if absolute >= 2. or tilt >= 1. or self.tilt_ticks >= 2:
            return 'S3_BASE_TILT'
        if self.last_speed > -.00099:
            self.stall_sample = None
        elif self.stall_sample is None:
            self.stall_sample = (t, lift, lift-target)
        else:
            start, q0, error = self.stall_sample
            if t-start >= .30-1e-8:
                self.stall_sample = (t, lift, lift-target)
                if q0-lift < abs(self.last_speed)*(t-start)*.2 and lift-target > error:
                    return 'S3_LIFT_STALLED'
        return None

    def scan_tick(self, servo, current, boxes, clouds, targets, velocity, action, evidence, *, sweep_clouds=None):
        trial = self.trials[0]
        final_phase = trial.rolled and trial.phase in ('S3_LOWER','S3_VERIFY',
                                                        'S3_READY_FOR_INSERT','S3_RELEASE','S3_HOLD')
        if not final_phase:
            return self._scan_tick(servo, current, boxes, clouds, targets, velocity, action, evidence, sweep_clouds=sweep_clouds)
        was_lowering = trial.phase == 'S3_LOWER'
        prior_rate = self.last_speed
        rate, predicted = self._scan_tick(servo, current, boxes, clouds, targets, velocity, action, evidence, sweep_clouds=sweep_clouds)
        lift = float(servo.geo[0][0][3])
        target = float(targets[0])
        normal, offset = self.plane
        clearances = evidence.get('table_plane_clearances_m')
        if not clearances:
            clearances = self.visual_table_clearances(servo, servo.geo[0][0])
            evidence['table_plane_clearances_m'] = clearances
        source = 'ROLLED_VISUAL_SURFACES'
        lowest = min(clearances, key=clearances.get)
        gap = clearances[lowest]
        first_stop = (self.final_stop is None and was_lowering and rate >= 0.
                      and trial.phase != 'S3_LOWER')
        if rate < 0.:
            self.final_last_prediction = evidence.get('predicted_clearance_m')
        if first_stop:
            self.final_stop = dict(reason=trial.reason, time_s=servo.t, lift_m=lift,
                                   clearance_m=gap, prior_rate_m_s=prior_rate, extra_m=0.,
                                   lowest_link=lowest, clearance_source=source, retained_target_m=target,
                                   predicted_clearance_m=evidence.get('predicted_clearance_m',
                                                                     self.final_last_prediction))
        if self.final_stop is not None:
            stop = self.final_stop
            stop['extra_m'] = max(stop['extra_m'], stop['lift_m']-lift)
            evidence['final_stop'] = dict(stop)
            evidence['final_stop_reserve_exceeded'] = stop['extra_m'] > self.bounds[0]
        evidence.update(final_clearance_goal_m=self.final_plane_goal(),
                        final_clearance_source=source,
                        final_lowest_link=lowest, final_clearance_m=gap,
                        final_lift_target_error_m=lift-target,
                        final_plane_uncertainty_m=self.plane_uncertainty,
                        final_stop_reserve_m=self.bounds[0])
        if self.patch is not None and (first_stop or not self.gap_diagnostic or
                                      servo.t-self.gap_diagnostic['time_s'] >= .45):
            self.gap_diagnostic = dict(time_s=servo.t, cameras=self.hem_gap_views(servo))
        evidence['hem_gap_rgbd'] = self.gap_diagnostic
        return rate, predicted

    def final_table_returns(self, clouds):
        normal,offset = self.plane
        matches = []
        for camera,(xyz,rgb) in clouds.items():
            colour = self.colours.get(0,{}).get(camera)
            if colour is None:
                matches.append(np.zeros(len(xyz),bool))
            else:
                median,spread = colour
                matches.append((abs(xyz@normal+offset) <= .001)
                               & ((xyz-self.patch['edge'])@self.patch['outward'] >=
                                  self.patch['uncertainty_m'])
                               & np.all(abs(rgb-median)<=spread,axis=1))
        return np.concatenate(matches) if matches else np.empty(0, dtype=bool)

    def _scan_tick(self, servo, current, boxes, clouds, targets, velocity, action, evidence, *, sweep_clouds=None):
        from rgbd_servo import rotation
        trial = self.trials[0]
        q = servo.geo[0][0]
        lift, target = q[3], targets[0]
        normal, offset = self.plane
        up = rotation(servo.obs['base_pose_world'][0,3:])[:,2]
        absolute = self.angle(up, [0.,0.,1.])
        if trial.terminal:
            return 0., current
        if trial.phase == 'S3_RELEASE':
            action[:3] = 0.
        if servo.t-self.started > 120.:
            return self.stop(servo, 'S3_TRIAL_TIMEOUT', current)
        scan_interval = .15 if self.hem_hold_started is not None else .45
        if trial.phase != 'S3_RELEASE' and servo.t-self.last_scan >= scan_interval-1e-8:
            found = self.read_hem(servo, evidence, boxes)
            if trial.phase != 'S3_ROLL' and not found:
                return self.stop(servo, 'S3_HEM_MOVED_RESCAN', current)
            if trial.phase == 'S3_ROLL':
                if not found:
                    if self.hem_hold_started is None:
                        self.hem_hold_started = servo.t
                        self.capture_roll_hold(servo)
                    self.hem_clear_frames = trial.quiet_ticks = 0
                elif self.hem_hold_started is not None:
                    self.hem_clear_frames += 1
                    if self.hem_clear_frames >= 3:
                        self.hem_hold_started = None
                        trial.roll_hold_range = None
                        self.event(servo,0,'S3_ROLL','S3_HEM_TRACK_RECOVERED')
        if trial.phase in ('S3_PREFLIGHT','S3_SCAN'):
            self.event(servo,0,'S3_SCAN','S3_HIGH_SCAN')
            if not self.baseline or self.angle(up,self.baseline[0]) < .2:
                self.baseline.append(up.copy())
            else:
                self.baseline = [up.copy()]
            if absolute >= 2. or servo.t-self.started > 3.:
                return self.stop(servo,'S3_SCAN_UNSTABLE',current)
            # Refine the handoff plane locally on visible table outside the hem.
            residuals = []
            for cam in (1,3):
                if cam not in self.colours.get(0,{}) or cam not in clouds:
                    continue
                xyz,rgb = clouds[cam]
                height = xyz@normal+offset
                outward = (xyz-self.edges[0])@self.outward[0]
                median,spread = self.colours[0][cam]
                use = ((abs(height) <= .008) & (outward >= .025) & (outward <= .13)
                       & np.all(abs(rgb-median)<=spread,axis=1))
                if use.sum() >= 24:
                    residuals.append(height[use])
            if residuals:
                heights = np.concatenate(residuals)
                self.scan_residuals.append(float(np.median(heights)))
                self.plane_uncertainty = max(.005,float(np.quantile(abs(heights),.95)))
            evidence['scan_table_frames'] = len(self.scan_residuals)
            if len(self.baseline) < 11 or self.patch is None or len(self.scan_residuals)<3:
                return 0., current
            offset -= float(np.median(self.scan_residuals))
            self.plane = normal,offset
            self.up0 = np.mean(self.baseline,axis=0)
            self.up0 /= np.linalg.norm(self.up0)
            self.event(servo,0,'S3_LOWER','S3_SCAN_COMPLETE')
        tilt = self.angle(up,self.up0)
        gap = {k: float(np.min(v@normal+offset)) for k,v in current.items()}
        use_visual_plane = trial.rolled and trial.phase in ('S3_LOWER', 'S3_VERIFY', 'S3_READY_FOR_INSERT')
        if use_visual_plane:
            goal = self.roll_marks[-1]
            evidence.update(final_roll_error_rad=float(q[10]-goal),
                            final_roll_target_error_rad=float(targets[4]-goal),
                            final_roll_velocity_rad_s=float(self.measured_roll_velocity[0]))
            if not self.roll_settled(q, targets, goal, angle_tolerance=self.roll_final_hold_error_rad):
                return self.stop(servo, 'S3_FINAL_ROLL_NOT_SETTLED', current)
            gap = self.visual_table_clearances(servo, q)
            limiting_link = min(gap, key=gap.get)
            evidence.update(table_plane_clearances_m=gap, table_plane_lowest_link=limiting_link,
                            table_plane_jaw_limited='fingertip' in limiting_link,
                            table_plane_margin_m=self.final_plane_floor())
        tips = [k for k in current if 'fingertip' in k]
        low = min(gap[k] for k in tips)
        evidence.update(tilt_delta_deg=tilt, tip_clearance_m=low,
                        min_table_clearance_m=min(gap.values()), roll_rad=float(q[10]),
                        hem_age_s=servo.t-self.patch['time'])
        if trial.phase == 'S3_RELEASE':
            action[:3] = 0.
            if (servo.t-self.release_time > 5. or tilt > self.release_tilt+.25
                    or lift-self.release_start > .0055):
                return self.stop(servo,'S3_RELEASE_UNRESOLVED',current)
            stable = tilt <= .2 and lift > self.release_start+.0003
            if stable:
                if self.quiet_since is None:
                    self.quiet_since = servo.t
                    self.release_goal = lift
                if servo.t-self.quiet_since >= .5 and abs(velocity) <= .001:
                    self.recovered = True
                    self.stall_sample = None
                    self.tilt_ticks = 0
                    self.event(servo,0,'S3_VERIFY','S3_CONTACT_RELEASED')
                    return 0., current
            else:
                self.quiet_since = None
                self.release_goal = self.release_start+.005
            # Unwind the retained downward target via the public rate channel.
            rate = float(np.clip((self.release_goal-target)/.05, 0., .002))
            end = q.copy()
            end[3] = max(lift,target+.05*rate)+self.bounds[0]
            if end[3] >= servo.kin.data['joint_limits']['lift_joint'][1]:
                return self.stop(servo,'S3_RELEASE_LIMIT',current)
            future = servo.bodies(0,q=end,protected=True)
            hits, uncertain = observed_sweep_obstacles(current,future,boxes,clouds)
            if hits or uncertain:
                return self.stop(servo,'S3_RELEASE_PATH_BLOCKED',current)
            return rate, future
        contact = self.contact(servo.t,lift,target,tilt,absolute)
        if contact:
            if self.last_speed >= 0. and trial.phase != 'S3_LOWER':
                return self.stop(servo,contact,current)
            self.release_start = lift
            self.release_goal = lift+.005
            self.release_tilt = tilt
            self.release_time = servo.t
            self.last_speed = 0.
            action[:3] = 0.
            self.event(servo,0,'S3_RELEASE',contact)
            return 0., current
        self.last_speed = 0.
        margin = self.bounds[0]+self.plane_uncertainty
        if trial.phase in ('S3_VERIFY','S3_READY_FOR_INSERT'):
            if self.recovered and self.patch['time'] < self.release_time:
                self.event(servo,0,'S3_VERIFY','S3_RESCAN_AFTER_CONTACT')
                return 0.,current
            if self.recovered and not trial.rolled:
                return self.stop(servo,'S3_CONTACT_BEFORE_ROLL_RESTAGE',current)
            settled_floor = (max(self.final_plane_floor(), self.final_plane_goal()-self.settle_band_m)
                             if trial.rolled else margin-self.settle_band_m)
            evidence['stationary_verify_floor_m'] = settled_floor
            if min(gap.values()) < settled_floor:
                return self.stop(servo,'S3_CLEARANCE_LOW',current)
            if not trial.rolled or abs(velocity)>.001 or abs(lift-target)>.004:
                self.event(servo,0,'S3_VERIFY','S3_VERIFY_POSE')
                return 0., current
            reason = self.insert_at_lip(servo, boxes, evidence)
            if reason is None:
                self.event(servo,0,'S3_READY_FOR_INSERT','S3_TARGET_VERIFIED')
            else:
                evidence['insert_pose_reason'] = reason
                self.event(servo,0,'S3_VERIFY',reason)
            return 0., current
        end = q.copy()
        poses = None
        settling_at_waypoint = False
        if trial.phase == 'S3_ROLL':
            goal = self.roll_marks[self.mark]
            evidence['roll_waypoint_deg'] = float(np.degrees(goal))
            if abs(targets[4]-q[10]) > .045:
                return self.stop(servo,'S3_ROLL_TRACKING_ERROR',current)
            endpoint = min(goal,q[10],targets[4])-STEP3_ROLL_RESERVE_RAD
            hull,poses,clear = roll_sweep(servo,0,q,endpoint,normal,offset)
            if min(clear.values()) <= margin:
                return self.stop(servo,'S3_ROLL_CLEARANCE_LOW',current)
            rate = float(np.clip((goal-targets[4])/.05,-STEP3_ROLL_RATE,0.))
        else:
            if abs(target-lift) > .004:
                return self.stop(servo,'S3_LIFT_TRACKING_ERROR',current)
            if not trial.rolled:
                # A short initial descent, bounded by clearance over the entire roll.
                _,_,arc = roll_sweep(servo,0,q,self.roll_marks[-1]-STEP3_ROLL_RESERVE_RAD,normal,offset)
                if trial.start_lift-lift >= .005 or min(arc.values()) <= margin+.006:
                    settling_at_waypoint = True
                    if self.depth_recheck_since is None:
                        if abs(velocity)<=.001:
                            self.roll_hem_anchor = self.patch
                            self.event(servo,0,'S3_ROLL','S3_PRE_ROLL_SETTLED')
                        return 0.,current
            if use_visual_plane and min(gap.values()) <= self.final_plane_floor():
                return self.stop(servo,'S3_CLEARANCE_LOW',current)
            if use_visual_plane and min(gap.values()) <= self.final_plane_goal()+.0002:
                settling_at_waypoint = True
                if self.depth_recheck_since is None:
                    self.event(servo,0,'S3_VERIFY','S3_FINAL_HEIGHT')
                    return 0.,current
            rate = -.001 if use_visual_plane and min(gap.values()) <= self.final_plane_goal()+.013 else -.003
            if settling_at_waypoint:
                rate = 0.
            next_target = target+rate*.05
            # At final lower, the reserve covers total travel from the measured
            # pose after stop. Also cover the retained target when it lies lower.
            end[3] = (min(lift-self.bounds[0], next_target) if trial.rolled else
                      min(lift,next_target)-self.bounds[0])
            if end[3] < servo.kin.data['joint_limits']['lift_joint'][0]:
                return self.stop(servo,'S3_LIFT_LIMIT',current)
            hull = servo.bodies(0,q=end,protected=True)
            predicted_gap = (self.visual_table_clearances(servo, end) if use_visual_plane else
                             {k:float((v@normal+offset).min()) for k,v in hull.items()})
            limiting = min(predicted_gap, key=predicted_gap.get)
            predicted_floor = self.final_plane_floor() if use_visual_plane else self.plane_uncertainty
            evidence.update(limiting_link=limiting, predicted_clearance_m=predicted_gap[limiting],
                            predicted_clearance_floor_m=predicted_floor)
            if predicted_gap[limiting] <= predicted_floor:
                return self.stop(servo,'S3_CLEARANCE_LOW',current)
        # Check only the jaws for image returns; all links contribute to table clearance.
        jaws = {k:v for k,v in current.items() if 'finger' in k}
        returns = {}
        sweep_clouds, foreground = robot_depth.sweep_depth(
            servo, self.depth_meshes, boxes, jaws, hull,
            clouds if sweep_clouds is None else sweep_clouds, evidence)
        table_returns = self.final_table_returns(sweep_clouds) if trial.rolled and poses is None else None
        hits, unclear = observed_sweep_obstacles(jaws, hull, boxes, sweep_clouds, poses=poses,
                                                 foreground=foreground, ambiguous_returns=returns,
                                                 table_returns=table_returns,
                                                 table_plane_checked=use_visual_plane,
                                                 diagnostics=evidence)
        evidence.update(obstacle_points=hits, ambiguous_points=unclear)
        if hits:
            for link in evidence.get('sweep_returns', {}).values():
                sample = next((p for p in link['examples'] if p.get('external')), None)
                if sample:
                    watch = self.project_watch(servo, sample['camera'], np.array(sample['point_world_m']))
                    if watch:
                        evidence.update(depth_watch_camera=sample['camera'], depth_watch_pixel=list(watch[:2]))
                    break
        if hits or (unclear and not returns):
            return self.stop(servo,'S3_JAW_SWEEP_BLOCKED',current)
        reason = self.depth_cluster(servo, returns, evidence, trial.phase)
        if reason:
            return self.stop(servo,reason,current)
        if self.depth_recheck(servo, jaws, boxes, hull, poses, rate, targets, evidence):
            return 0., hull
        if settling_at_waypoint:
            return 0., hull
        outward,edge = self.patch['outward'],self.patch['edge']
        if poses is None:
            outside = min(((hull[k]-edge)@outward).min() for k in jaws)
        else:
            outside = np.inf
            for frames in poses[0]:
                for k in jaws:
                    frame,(_,_,lo,hi) = frames[k],boxes[k]
                    axis = frame[:3,:3].T@outward
                    outside = min(outside,(frame[:3,3]-edge)@outward
                                  +np.minimum(lo*axis,hi*axis).sum()-poses[1])
        evidence['jaw_outside_hem_m'] = float(outside)
        if outside < self.patch['uncertainty_m']:
            return self.stop(servo,'S3_JAW_HEM_MARGIN',current)
        if poses is None:
            self.last_speed = rate
            self.event(servo,0,'S3_LOWER','S3_FINAL_LOWER' if trial.rolled else 'S3_INITIAL_LOWER')
            return rate,hull
        if self.hem_hold_started is not None:
            if servo.t-self.hem_hold_started >= 1.:
                return self.stop(servo,'S3_HEM_TRACK_UNRESOLVED',current)
            evidence['hem_clear_frames'] = self.hem_clear_frames
            self.event(servo,0,'S3_ROLL','S3_HEM_TRACK_RECHECK')
            return 0.,hull
        action[7] = rate/servo.rates['WRIST_RATE']
        if self.roll_settled(q, targets, goal):
            trial.quiet_ticks += 1
            if trial.quiet_ticks >= 3:
                trial.quiet_ticks = 0
                self.mark += 1
                if self.mark == len(self.roll_marks):
                    trial.rolled = True
                    self.event(servo,0,'S3_LOWER','S3_ROLL_COMPLETE')
        else:
            trial.quiet_ticks = 0
        return 0.,hull


class RollFirstR0Control(ScannedR0Control):
    """VM trial: roll in high staging, then servo the tip to the observed hem."""

    roll_tolerance_rad = math.radians(1.)
    height_tolerance_m = .0007

    def start(self, servo):
        if servo.plan is None or not servo.step1_complete:
            return False
        surfaces = np.asarray(servo.plan['surface'], float)
        tangents = np.asarray(servo.plan['tangents'], float)
        if (surfaces.shape != (2, 3) or tangents.shape != (2, 3)
                or not np.isfinite(surfaces).all() or not np.isfinite(tangents).all()):
            return False
        if not super().start(servo):
            return False
        normal, offset = self.plane
        self.handoff_height = float(surfaces[0]@normal + offset)
        edge = self.edges[0]
        self.patch = dict(edge=edge-normal*(edge@normal+offset),
                          outward=self.outward[0].copy(),
                          tangent=tangents[0].copy(),
                          uncertainty_m=.010)
        self.height_target = None
        return True

    def measure_height_target(self, servo):
        """Choose the midpoint of measured edges or a recorded hem height."""
        normal, offset = self.plane
        fallback = dict(target_height_m=self.handoff_height, hem_height_source='STEP2_SURFACE',
                        hem_edge_heights_m=None, hem_height_camera=None)
        views = [servo.staging_view(0, camera, owner, {}) for camera, owner in ((1,0),(3,0),(4,1))]
        matches = [view for view in views if view is not None and self.same_hem(self.patch, view)]
        for view in sorted(matches, key=lambda view: (view['camera'] == 4, view['uncertainty_m'])):
            samples = view['samples']
            heights = samples@normal + offset
            local = abs((samples-view['edge'])@view['tangent']) <= .016
            # Reject table-plane returns when estimating a single visible
            # rim. An unresolved rim still leaves the Step2 cloth target.
            local &= np.isfinite(heights) & (heights > .001)
            if np.count_nonzero(local) >= 4:
                self.patch = view
                fallback = dict(target_height_m=float(np.median(heights[local])),
                                hem_height_source='LOCAL_HEM_HEIGHT', hem_edge_heights_m=None,
                                hem_height_camera=view['camera'])
                break
        reports = self.hem_gap_views(servo)
        for camera in sorted(reports, key=lambda index: -reports[index]['depth_supported_run']):
            report = reports[camera]
            if not report['candidate']:
                continue
            pairs = {tuple(sample['pixel']): sorted(sample['edge_heights_m'])
                     for sample in report['slices'] if sample['state'] == 'DEPTH_SEPARATES'
                     and abs(np.diff(sample['edge_heights_m'])[0]) >= .001}
            if len(pairs) >= 3:
                edges = np.median(list(pairs.values()), axis=0)
                return dict(target_height_m=float(edges.mean()), hem_height_source='HEM_MIDPOINT',
                            hem_edge_heights_m=edges.tolist(), hem_height_camera=camera)
        return fallback

    def lower_tip_height(self, servo):
        _, base, calibration, frames = servo.geo[0][:4]
        normal, offset = self.plane
        world = base @ calibration
        heights = {}
        for name, (vertices, _) in self.surfaces.items():
            frame = world @ frames[name]
            heights[name] = float((vertices @ (frame[:3, :3].T@normal)).min()
                                  + frame[:3, 3] @ normal + offset)
        lowest_link = min(heights, key=heights.get)
        return lowest_link, heights[lowest_link]

    def advance_roll_first(self, servo, previous, action, targets, dt, velocity, handoff_deviation):
        trial = self.trials[0]
        q = servo.geo[0][0]
        goal = self.roll_marks[-1]
        lift_rate = roll_rate = 0.
        evidence = dict(roll_rad=float(q[10]), roll_goal_rad=float(goal),
                        roll_error_rad=float(q[10]-goal), lift_m=float(q[3]),
                        lift_change_from_handoff_m=float(q[3]-trial.start_lift),
                        lift_velocity_position_delta_m_s=float(velocity),
                        base_hold_error_m=self.base_hold_report[0]['position_error_m'],
                        handoff_pose_deviation=handoff_deviation)
        if trial.phase == 'S3_PREFLIGHT':
            trial.motion_started = servo.t
            self.event(servo, 0, 'S3_ROLL', 'S3_HIGH_ROLL_STARTED')
        if trial.phase == 'S3_ROLL':
            roll_rate = float(np.clip((goal-targets[4])/dt, -STEP3_ROLL_RATE, STEP3_ROLL_RATE))
            if self.roll_settled(q, targets, goal, angle_tolerance=self.roll_tolerance_rad):
                trial.quiet_ticks += 1
                if trial.quiet_ticks == 3:
                    self.height_target = self.measure_height_target(servo)
                    trial.quiet_ticks = 0
                    trial.rolled = True
                    roll_rate = 0.
                    self.event(servo, 0, 'S3_LOWER', 'S3_ROLL_COMPLETE')
            else:
                trial.quiet_ticks = 0
        if self.height_target is not None:
            link, height = self.lower_tip_height(servo)
            error = height-self.height_target['target_height_m']
            evidence.update(self.height_target, lower_tip_link=link, lower_tip_height_m=height,
                            lower_tip_height_error_m=error)
        if previous == 'S3_LOWER' and trial.phase == 'S3_LOWER':
            if abs(error) <= self.height_tolerance_m:
                trial.quiet_ticks = trial.quiet_ticks+1 if abs(velocity) <= .0005 else 0
                if trial.quiet_ticks >= 3:
                    self.event(servo, 0, 'S3_VERIFY', 'S3_TIP_HEIGHT_REACHED')
            else:
                trial.quiet_ticks = 0
                down_speed = .003 if error > .010 else .001
                low, high = servo.kin.data['joint_limits']['lift_joint']
                lift_rate = float(np.clip(-2.*error, -down_speed, .001))
                lift_rate = float((np.clip(targets[0]+lift_rate*dt, low, high)-targets[0])/dt)
                if abs(lift_rate) < 1e-8:
                    self.stop(servo, 'S3_LIFT_LIMIT', None)
                else:
                    self.event(servo, 0, 'S3_LOWER', 'S3_FINAL_LOWER')
        action[0, 3] = lift_rate/servo.rates['LIFT_RATE']
        action[0, 7] = roll_rate/servo.rates['WRIST_RATE']
        evidence.update(command_lift_m_s=lift_rate, command_roll_rad_s=roll_rate)
        self.phase = trial.phase
        report = dict(robot=0, phase=trial.phase, reason=trial.reason, measured=evidence)
        return action, self.status(previous, [report], [lift_rate])
