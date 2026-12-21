"""Construct aligned VTK base-color and PBR maps without changing triangle IDs."""
from dataclasses import dataclass

import numpy as np
import pyvista as pv

from UI.model.appearance_finish import DEFAULT_FINISH
from UI.model.cylindrical_appearance_pattern import CylinderPatternFrame, effective_cylinder_pattern
from UI.model.planar_appearance_pattern import MAX_PATTERN_TILES, plan_pattern_sampling, sample_planar_pattern
from UI.model.round_appearance_pattern import ConePatternFrame, SpherePatternFrame, TorusPatternFrame


ATLAS_SIDE_LIMIT = 2048
_BUDGET_ERROR = 'Too many planar pattern pixels. Increase pitch or reduce the number of patterned faces.'


@dataclass(frozen=True)
class _PatternTile:
    face: int
    frame: object
    plan: object
    settings: dict
    finish: tuple
    periodic_x: float | None = None

    @property
    def size(self):
        return self.plan.padded_shape


def _native_texture(image, *, srgb, smooth):
    texture = pv.numpy_to_texture(image[::-1].copy())
    texture.SetUseSRGBColorSpace(srgb)
    texture.SetInterpolate(smooth)
    texture.RepeatOff()
    texture.EdgeClampOn()
    return texture


def _pack(dimensions, *, limit=ATLAS_SIDE_LIMIT):
    """Small deterministic shelf atlas, with fixed graphics and memory bounds."""
    if not dimensions or any(not 0 < w <= limit or not 0 < h <= limit for w, h in dimensions):
        raise ValueError(_BUDGET_ERROR)
    ranked = sorted(range(len(dimensions)), key=lambda i: (-dimensions[i][1], -dimensions[i][0], i))
    min_width = max(w for w, _h in dimensions)
    trials = []
    width = min_width
    while True:
        x = y = height = 0
        slots = {}
        for index in ranked:
            w, h = dimensions[index]
            if x + w > width:
                x, y, height = 0, y + height, 0
            slots[index] = (x, y)
            x += w
            height = max(height, h)
        actual_height = y + height
        if actual_height <= limit:
            actual_width = max(slots[i][0]+w for i, (w, _h) in enumerate(dimensions))
            trials.append((actual_width * actual_height, max(actual_width, actual_height),
                           actual_width, actual_height, slots))
        if width == limit:
            break
        width = min(limit, width * 2)
    if not trials:
        raise ValueError(_BUDGET_ERROR)
    _, _, width, height, slots = min(trials, key=lambda trial: trial[:4])
    return (width, height), slots


def _orm_rgb(settings):
    roughness, metalness = settings
    return 255, (roughness * 255 + 50) // 100, (metalness * 255 + 50) // 100


def _display_layer(mesh, points, tile_ids, seam=None):
    """Duplicate display vertices by point/tile/seam; keep all triangle IDs."""
    stride = int(np.max(seam)) + 1 if seam is not None else 1
    tile_count = (int(np.max(tile_ids)) + 1) * stride
    if mesh.n_points * tile_count > np.iinfo(np.int64).max:
        raise ValueError('Too many distinct texture vertices.')
    keys = points.ravel().astype(np.int64, copy=False) * tile_count + stride * np.repeat(tile_ids.astype(np.int64), 3)
    if seam is not None:
        keys += seam.ravel()
    pair_keys, inverse = np.unique(keys, return_inverse=True)
    ids, corner_styles = divmod(pair_keys, tile_count)
    tiles, seam_side = divmod(corner_styles, stride)
    _, first = np.unique(ids, return_index=True)
    extra = np.ones(len(pair_keys), dtype=bool)
    extra[first] = False
    remapped = ids.copy()
    remapped[extra] = mesh.n_points + np.arange(np.count_nonzero(extra))
    if np.any(extra):
        indices = np.concatenate((np.arange(mesh.n_points), ids[extra]))
        faces = pv.CellArray.from_regular_cells(remapped[inverse].reshape((-1, 3)), deep=True)
        layer = pv.PolyData(np.asarray(mesh.points)[indices], faces=faces)
        source, target = mesh.GetPointData(), layer.GetPointData()
        for name, values in mesh.point_data.items():
            layer.point_data[name] = np.asarray(values)[indices]
        # Keep the native roles used by the stock renderer. Active texture
        # coordinates become the projection coordinates below.
        for role in range(source.NUM_ATTRIBUTES):
            if (array := source.GetAttribute(role)) is not None and array.GetName():
                target.SetActiveAttribute(array.GetName(), role)
        layer.GetCellData().ShallowCopy(mesh.GetCellData())
        layer.GetFieldData().ShallowCopy(mesh.GetFieldData())
    else:
        layer = mesh.copy(deep=False)
    return layer, ids, tiles, remapped, seam_side


def build_planar_pattern_layer(mesh, finishes, patterns):
    """Return display mesh and aligned ORM/albedo maps, or no texture layer.

    patterns: per-face (native planar or round coordinates, validated settings).
    Cell IDs are stable even where ray picking sees a projected face.
    """
    if not patterns or not mesh.n_cells:
        return mesh, None, None
    if not isinstance(mesh, pv.PolyData) or not mesh.is_all_triangles:
        raise ValueError('A face pattern requires a triangulated solid.')
    faces = np.asarray(mesh.cell_data['face_id'])
    points = mesh.faces.reshape((-1, 4))[:, 1:].astype(np.intp, copy=False)
    coords = np.asarray(mesh.points)
    unique_faces, indices = np.unique(faces, return_inverse=True)
    present = set(unique_faces)
    use = sorted(present & patterns.keys())
    if not use:
        return mesh, None, None
    if len(use) > MAX_PATTERN_TILES:
        raise ValueError(_BUDGET_ERROR)

    neutral = sorted(({finishes.get(i, DEFAULT_FINISH) for i in present - set(use)} |
                      {DEFAULT_FINISH}))
    neutral_index = {finish: i for i, finish in enumerate(neutral)}
    projection, seam, pole_values, next_pole = [], None, [], 4
    for face in use:
        frame, settings = patterns[face]
        selected = faces == face
        periodic_x = None
        if isinstance(frame, (CylinderPatternFrame, ConePatternFrame, SpherePatternFrame, TorusPatternFrame)):
            settings, periodic_x = effective_cylinder_pattern(frame, settings)
            triangles = coords[points[selected]]
            if isinstance(frame, SpherePatternFrame):
                branches, pole, pole_angles = frame.branch_data(triangles)
                if (count := np.count_nonzero(pole)):
                    branches = branches.astype(np.int64)
                    branches[pole] = np.arange(next_pole, next_pole + count, dtype=np.int64)
                    pole_values.append(pole_angles[pole])
                    next_pole += count
            else:
                branches = frame.seam_branches(triangles)
            if branches.any():
                if seam is None:
                    seam = np.zeros_like(points, dtype=np.int64)
                seam[selected] = branches
            domain = frame.extent_samples
        else:
            domain = frame.project(coords[np.unique(points[selected])])
        plan = plan_pattern_sampling(domain, settings)
        projection.append(_PatternTile(face, frame, plan, settings, finishes.get(face, DEFAULT_FINISH), periodic_x))
    index_for_face = {tile.face: i for i, tile in enumerate(projection, len(neutral))}
    tile_ids = np.array([index_for_face[face] if face in index_for_face else
                         neutral_index[finishes.get(face, DEFAULT_FINISH)] for face in unique_faces],
                        dtype=np.intp)[indices]
    dimensions = [(3, 3)] * len(neutral) + [tile.size for tile in projection]
    (width,height), slots = _pack(dimensions)
    layer, source, which, dest, seam_side = _display_layer(mesh, points, tile_ids, seam)
    poles = np.concatenate(pole_values) if pole_values else None
    uv = np.zeros((layer.n_points, 2), dtype=np.float32)
    albedo = np.full((height,width,3), 255, dtype=np.uint8)
    orm = np.empty((height,width,3), dtype=np.uint8)
    orm[:] = _orm_rgb(DEFAULT_FINISH)
    # Linear ORM samples need uniform settings within each projected face;
    # neutral albedo patches multiply the untouched cell colors by white.
    for i, (w,h) in enumerate(dimensions):
        x,y = slots[i]
        mask = which == i
        if i < len(neutral):
            uv[dest[mask]] = ((x+1.5)/width,(y+1.5)/height)
            finish = neutral[i]
        else:
            tile = projection[i-len(neutral)]
            xyz = coords[source[mask]]
            if isinstance(tile.frame, SpherePatternFrame):
                codes = seam_side[mask]
                longs = np.zeros(len(codes), dtype=np.float64)
                special = codes >= 4
                if np.any(special):
                    longs[special] = poles[codes[special] - 4]
                xy = tile.frame.project(xyz, codes == 1, longs)
            elif isinstance(tile.frame, TorusPatternFrame):
                xy = tile.frame.project(xyz, seam_side[mask])
            elif isinstance(tile.frame, (CylinderPatternFrame, ConePatternFrame)):
                xy = tile.frame.project(xyz, seam_side[mask] == 1)
            else:
                xy = tile.frame.project(xyz)
            uv[dest[mask]] = (tile.plan.local_pixels(xy) + (x,y)) / (width,height)
            sample = sample_planar_pattern(tile.plan, tile.settings, periodic_x=tile.periodic_x)
            albedo[y:y+h, x:x+w] = sample[..., None] if sample.ndim == 2 else sample
            finish = tile.finish
        orm[y:y+h,x:x+w] = _orm_rgb(finish)
    layer.active_texture_coordinates = uv
    return layer, _native_texture(orm,srgb=False,smooth=False), _native_texture(albedo,srgb=True,smooth=True)
