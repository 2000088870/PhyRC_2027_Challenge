"""Sparse optical-Z rendering of static robot visuals using measured joint poses."""
import base64
import zlib

import numpy as np


DEPTH_TOLERANCE_M = .002
CANDIDATE_MARGIN_M = .008
PIXEL_NEIGHBORS = np.array([(u, v) for v in (-1, 0, 1) for u in (-1, 0, 1) if u or v])


def calibrated_meshes(spec, vertices, digest):
    if (spec.get('schema') != 1 or spec.get('asset_sha256') != digest
            or set(spec['triangles_u16']) != set(vertices)):
        raise ValueError('R0 self-depth visual calibration mismatch')
    meshes = {}
    for name, xyz in vertices.items():
        data = zlib.decompress(base64.b64decode(spec['triangles_u16'][name], validate=True))
        faces = np.frombuffer(data, dtype='<u2').reshape(-1, 3)
        if not faces.size or faces.max() >= len(xyz):
            raise ValueError('Invalid visual triangle indices on ' + name)
        bounds = np.stack(np.meshgrid(*zip(xyz.min(0), xyz.max(0)), indexing='ij'), -1).reshape(-1, 3)
        meshes[name] = xyz, faces, bounds
    return meshes


def camera_pixels(xyz, pose, shape, focal):
    h, w = shape
    optical = (xyz - pose[:3, 3]) @ pose[:3, :3]
    uv = np.floor(optical[:, :2] * focal / optical[:, 2:3] + [w/2, h/2]).astype(int)
    return uv, optical[:, 2]


def project_bounds(xyz, principal, focal, near):
    return xyz[..., :2] * focal / np.maximum(xyz[..., 2:3], near) + principal - .5


def raster_link(vertices, faces, pixels, principal, focal, clip, nearest):
    """Rasterize only requested pixels. Intersect in 3D, including near-plane crossings."""
    near, far = clip
    screen = project_bounds(vertices, principal, focal, near)
    projected = screen[faces]
    lo = np.ceil(projected.min(1)-1e-7).astype(int)
    hi = np.floor(projected.max(1)+1e-7).astype(int)
    z = vertices[:, 2][faces]
    roi_min, roi_max = pixels.min(0), pixels.max(0)
    # Bound a crossing triangle by its clipped polygon. This matters for
    # the wrist camera, which is mounted inside the tool assembly.
    crossing = np.flatnonzero((z.min(1) < near) & (z.max(1) >= near))
    if len(crossing):
        tri = vertices[faces[crossing]]
        other = np.roll(tri, 1, axis=1)
        valid = tri[:, :, 2] >= near
        cut = valid != np.roll(valid, 1, axis=1)
        delta = other-tri
        fraction = (near-tri[:, :, 2])/np.where(cut, delta[:, :, 2], 1.)
        clipped = np.concatenate((tri, tri+fraction[:, :, None]*delta), axis=1)
        usable = np.concatenate((valid, cut), axis=1)[:, :, None]
        uv = project_bounds(clipped, principal, focal, near)
        lo[crossing] = np.ceil(np.where(usable, uv, np.inf).min(1)-1e-7).astype(int)
        hi[crossing] = np.floor(np.where(usable, uv, -np.inf).max(1)+1e-7).astype(int)
    lo, hi = np.maximum(lo, roi_min), np.minimum(hi, roi_max)
    active = np.flatnonzero((hi >= lo).all(1) & (z.max(1) >= near) & (z.min(1) <= far))
    if not len(active):
        return
    width, height = roi_max-roi_min+1
    lookup = np.full((height, width), -1, dtype=int)
    lookup[pixels[:, 1]-roi_min[1], pixels[:, 0]-roi_min[0]] = np.arange(len(pixels))
    # Bound temporary arrays even for a face crossing the camera near plane.
    spans = hi[active]-lo[active]+1
    sizes = spans.prod(1)
    ends = np.cumsum(sizes)
    a, b, c = vertices[faces[active]].transpose(1, 0, 2)
    ab, ac = b-a, c-a
    # Moller-Trumbore numerators are linear in the optical ray (x,y,1).
    determinant = np.cross(ac, ab)
    s_coeff = np.cross(ac, -a)
    t_coeff = np.cross(-a, ab)
    depth_num = np.einsum('ij,ij->i', ac, t_coeff)
    start = 0
    while start < len(active):
        offset0 = ends[start]-sizes[start]
        stop = max(start+1, np.searchsorted(ends, offset0+65536, side='right'))
        face = np.repeat(np.arange(start, stop), sizes[start:stop])
        offset = np.arange(offset0, ends[stop-1]) - ends[face] + sizes[face]
        u = lo[active[face], 0] + offset % spans[face, 0]
        v = lo[active[face], 1] + offset // spans[face, 0]
        idx = lookup[v-roi_min[1], u-roi_min[0]]
        keep = idx >= 0
        idx, face = idx[keep], face[keep]
        x, y = ((pixels[idx]+.5-principal)/focal).T
        def evaluate(coeff):
            return coeff[face,0]*x + coeff[face,1]*y + coeff[face,2]
        det = evaluate(determinant)
        valid = abs(det) > 1e-14
        divisor = np.where(valid, det, 1.)
        s, t = evaluate(s_coeff)/divisor, evaluate(t_coeff)/divisor
        depth = depth_num[face]/divisor
        valid &= (s >= -1e-8) & (t >= -1e-8) & (s+t <= 1+1e-8)
        valid &= (depth >= near) & (depth <= far)
        np.minimum.at(nearest, idx[valid], depth[valid])
        start = stop


def expected_depth(meshes, frames, camera, pixels, shape, focal, clip, *,
                   return_links=False):
    """First visible modeled R0 surface on each ray, or infinity on a miss."""
    if not len(pixels):
        return (np.empty(0), np.empty(0, int)) if return_links else np.empty(0)
    keys, inverse_pixels = np.unique(pixels[:, 1]*shape[1]+pixels[:, 0], return_inverse=True)
    pixels = np.column_stack((keys % shape[1], keys // shape[1]))
    nearest = np.full(len(pixels), np.inf)
    links = np.full(len(pixels), -1, int) if return_links else None
    principal = np.array(shape[::-1]) / 2
    low, high = pixels.min(0), pixels.max(0)
    inverse = np.linalg.inv(camera)
    visible = []
    for link_id, (name, (_, _, corners)) in enumerate(meshes.items()):
        transform = inverse @ frames[name]
        rotation, origin = transform[:3, :3].T, transform[:3, 3]
        bounds = corners @ rotation + origin
        if bounds[:, 2].max() < clip[0] or bounds[:, 2].min() > clip[1]:
            continue
        if bounds[:, 2].min() >= clip[0]:
            uv = project_bounds(bounds, principal, focal, clip[0])
            if np.any(uv.max(0) < low-1e-7) or np.any(uv.min(0) > high+1e-7):
                continue
        visible.append((bounds[:, 2].min(), link_id, name, rotation, origin))
    rays = np.column_stack(((pixels+.5-principal)/focal, np.ones(len(pixels))))
    for _, link_id, name, rotation, origin in sorted(visible, key=lambda link:link[0]):
        xyz, faces, corners = meshes[name]
        # Restrict each render to rays that can enter this link before the
        # first surface already found. Slabs are in the measured link frame.
        directions = rays @ rotation.T
        eye = -origin @ rotation.T
        parallel = abs(directions) < 1e-12
        divisor = np.where(parallel, 1., directions)
        low, high = corners.min(0)-1e-8, corners.max(0)+1e-8
        a, b = (low-eye)/divisor, (high-eye)/divisor
        enter = np.maximum(clip[0], np.where(parallel, -np.inf, np.minimum(a,b)).max(1))
        leave = np.minimum(np.minimum(nearest, clip[1]),
                           np.where(parallel, np.inf, np.maximum(a,b)).min(1))
        use = (enter <= leave) & ~np.any(parallel & ((eye < low) | (eye > high)),axis=1)
        if use.any():
            depths = nearest[use]
            raster_link(xyz @ rotation + origin, faces, pixels[use], principal, focal, clip, depths)
            if return_links:
                links[np.flatnonzero(use)[depths < nearest[use]]] = link_id
            nearest[use] = depths
    indices = inverse_pixels.ravel()
    return (nearest[indices], links[indices]) if return_links else nearest[indices]


def classify_depth(measured, expected):
    hit = np.isfinite(expected)
    return hit & (abs(measured-expected) <= DEPTH_TOLERANCE_M), hit & (measured < expected-DEPTH_TOLERANCE_M)


def edge_depth_matches(render, uv, measured, depth, valid):
    """Recover center misses with a visible same-link witness beside the pixel."""
    neighbors = uv[:, None, :] + PIXEL_NEIGHBORS
    limits = np.array(depth.shape[::-1])
    inside = ((neighbors >= 0) & (neighbors < limits)).all(axis=-1)
    x, y = np.clip(neighbors, 0, limits-1).transpose(2, 0, 1)
    observed = depth[y, x]
    # Screen out unsupported pixels before casting extra rays.
    near = (inside & valid[y, x] & np.isfinite(observed)
            & (abs(observed-measured[:, None]) <= 2*DEPTH_TOLERANCE_M))
    row, column = np.nonzero(near)
    nearest = np.full(len(uv), np.inf)
    links = np.full(len(uv), -1, int)
    candidates = np.unique(row)
    # A 3x projected grid evaluates the eight rays within each original
    # pixel in one pass, at offsets of a third of a pixel from its center.
    samples = 3*uv[candidates, None, :] + 1 + PIXEL_NEIGHBORS
    predicted, found = render(samples.reshape(-1, 2), grid_scale=3, return_links=True)
    predicted = predicted.reshape(len(candidates), len(PIXEL_NEIGHBORS))
    first = predicted.argmin(axis=1)
    nearest[candidates] = predicted[np.arange(len(candidates)), first]
    links[candidates] = found.reshape(predicted.shape)[np.arange(len(candidates)), first]
    match, foreground = classify_depth(measured, nearest)
    supported = np.zeros(len(uv), bool)
    use = match[row]
    row, column = row[use], column[use]
    modeled, names = render(neighbors[row, column], return_links=True)
    witnessed = (names == links[row]) & (abs(observed[row, column]-modeled) <= DEPTH_TOLERANCE_M)
    supported[row[witnessed]] = True
    return supported, foreground, nearest


def sweep_depth(servo, meshes, boxes, current, hull, clouds, evidence):
    """Crop to jaw sweep, then identify self only by first-hit optical depth."""
    world = servo.geo[0][1] @ servo.geo[0][2]
    frames = {name: world @ servo.geo[0][3][name] for name in meshes}
    bounds = []
    for name, vertices in current.items():
        swept = np.vstack((vertices, hull[name]))
        bounds.append((swept.min(0)-CANDIDATE_MARGIN_M, swept.max(0)+CANDIDATE_MARGIN_M))
    filtered, front = {}, []
    counts = dict(tested=0, self_matches=0, foreground=0, ray_misses=0, behind=0,
                  edge_self_matches=0, edge_foreground=0)
    examples = {}
    for camera, (xyz, rgb) in clouds.items():
        cropped = np.zeros(len(xyz), bool)
        for low, high in bounds:
            cropped |= np.all((xyz >= low) & (xyz <= high), axis=1)
        xyz, rgb = xyz[cropped], rgb[cropped]
        nearby = np.zeros(len(xyz), bool)
        for pose, _, low, high in boxes.values():
            local = (xyz-pose[:3, 3]) @ pose[:3, :3]
            nearby |= np.all((local >= low-CANDIDATE_MARGIN_M) & (local <= high+CANDIDATE_MARGIN_M), axis=1)
        idx = np.flatnonzero(nearby)
        own, foreground = np.zeros(len(xyz), bool), np.zeros(len(xyz), bool)
        if len(idx):
            pose, spec = servo.camera(camera, servo.geo[0 if camera in (1, 3) else 1])
            shape = servo.obs['depth'][camera].shape[:2]
            focal = shape[1] / (2*np.tan(np.radians(spec['horizontal_fov_deg'])/2))
            uv, measured = camera_pixels(xyz[idx], pose, shape, focal)
            valid = (uv >= 0).all(1) & (uv < shape[::-1]).all(1)
            valid &= (measured >= spec['clip_m'][0]) & (measured <= spec['clip_m'][1])
            idx, uv, measured = idx[valid], uv[valid], measured[valid]
            def render(pixels, *, grid_scale=1, return_links=False):
                grid_shape = (shape[0]*grid_scale, shape[1]*grid_scale)
                return expected_depth(meshes, frames, pose, pixels, grid_shape,
                                      focal*grid_scale, spec['clip_m'], return_links=return_links)

            expected = render(uv)
            match, closer = classify_depth(measured, expected)
            missed = np.flatnonzero(~np.isfinite(expected))
            if len(missed):
                edge_self, edge_front, edge_expected = edge_depth_matches(
                    render, uv[missed], measured[missed], servo.obs['depth'][camera, ..., 0],
                    servo.obs['depth_valid'][camera, ..., 0].astype(bool, copy=False))
                match[missed] = edge_self
                closer[missed] = edge_front
                decided = edge_self | edge_front
                expected[missed[decided]] = edge_expected[decided]
                counts['edge_self_matches'] += int(edge_self.sum())
                counts['edge_foreground'] += int(edge_front.sum())
                if decided.any():
                    i = np.flatnonzero(decided)[0]
                    examples[f'{camera}_edge'] = dict(pixel=uv[missed[i]].tolist(),
                        observed_m=float(measured[missed[i]]), expected_m=float(edge_expected[i]),
                        foreground=bool(edge_front[i]))
            own[idx], foreground[idx] = match, closer
            counts['tested'] += len(idx)
            counts['self_matches'] += int(match.sum())
            counts['foreground'] += int(closer.sum())
            counts['ray_misses'] += int(np.isinf(expected).sum())
            counts['behind'] += int((np.isfinite(expected) & ~closer & ~match).sum())
            for label, mask in (('self', match), ('foreground', closer)):
                if mask.any():
                    i = np.flatnonzero(mask)[0]
                    examples[f'{camera}_{label}'] = dict(pixel=uv[i].tolist(), observed_m=float(measured[i]),
                                                         expected_m=float(expected[i]))
        filtered[camera] = xyz[~own], rgb[~own]
        front.append(foreground[~own])
    evidence['self_depth'] = dict(**counts, tolerance_m=DEPTH_TOLERANCE_M, examples=examples)
    return filtered, np.concatenate(front) if front else np.empty(0, bool)

