"""Operations on imported indexed meshes, without re-tessellating solid geometry."""

from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.transforms import _move_placement


def rigid_mesh_copy(geometry, translation, rotation, *, center='bounds', ground=False):
    """Use the solid Move axes and preserve indices and winding exactly."""
    if center not in ('bounds', 'origin'):
        raise ValueError('Choose the mesh bounds center or document origin.')
    points = geometry.points
    pivot = (points.min(axis=0) + points.max(axis=0)) / 2 if center == 'bounds' else (0., 0., 0.)
    native = _move_placement(translation, rotation, pivot).wrapped.Transformation()
    linear = np.asarray([[native.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    offset = np.asarray([native.Value(i, 4) for i in (1, 2, 3)])
    moved = points @ linear.T + offset
    if ground:
        moved[:, 2] -= moved[:, 2].min()
    if np.array_equal(moved, points):
        return geometry
    return TriangleGeometry(moved.astype('<f8', copy=False).tobytes(), geometry.indices)


def export_mesh_obj(path, geometry):
    """Write world millimeters as indexed OBJ, replacing only after full write."""
    target = Path(path)
    if target.suffix.casefold() != '.obj':
        raise ValueError('Choose an .obj file for the indexed mesh.')
    temp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='ascii', newline='\n',
                                prefix='.fluentcad-mesh-', suffix='.tmp', dir=target.parent,
                                delete=False) as file:
            temp = Path(file.name)
            file.write('# FluentCAD indexed mesh; coordinates in millimeters\n')
            for start in range(0, geometry.point_count, 8192):
                block = geometry.points[start:start + 8192]
                file.write(''.join(f'v {x:.17g} {y:.17g} {z:.17g}\n' for x, y, z in block))
            for start in range(0, geometry.triangle_count, 8192):
                block = geometry.faces[start:start + 8192].astype(np.int64) + 1
                file.write(''.join(f'f {a} {b} {c}\n' for a, b, c in block))
        temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target
