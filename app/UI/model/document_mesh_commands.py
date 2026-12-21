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


def scale_mesh_copy(geometry, factors, *, center='bounds', ground=False):
    """Scale indexed coordinates around a deterministic pivot, never reflect or re-tessellate."""
    if (not isinstance(factors, (list, tuple)) or len(factors) != 3
            or any(type(value) not in (int, float) or not .000001 <= value <= 1.e6 for value in factors)):
        raise ValueError('Enter three positive mesh scale factors within the supported range.')
    if center not in ('bounds', 'origin') or type(ground) is not bool:
        raise ValueError('Choose the mesh bounds center or document origin.')
    points = geometry.points
    pivot = (points.min(axis=0) + points.max(axis=0)) / 2. if center == 'bounds' else np.zeros(3)
    scaled = points.copy() if tuple(factors) == (1., 1., 1.) else pivot + (points - pivot) * factors
    if ground:
        scaled[:, 2] -= scaled[:, 2].min()
    if np.array_equal(scaled, points):
        raise ValueError('The selected scale leaves the mesh unchanged.')
    old = points[geometry.faces]
    new = scaled[geometry.faces]
    old_nonzero = np.any(np.cross(old[:, 1] - old[:, 0], old[:, 2] - old[:, 0]) != 0., axis=1)
    new_nonzero = np.any(np.cross(new[:, 1] - new[:, 0], new[:, 2] - new[:, 0]) != 0., axis=1)
    if np.any(old_nonzero & ~new_nonzero):
        raise ValueError('The selected scale collapses one or more mesh triangles.')
    return TriangleGeometry(scaled.astype('<f8', copy=False).tobytes(), geometry.indices)


def export_mesh_obj(path, geometry, *, face_groups=b'', before_replace=None):
    """Write world millimeters as indexed OBJ, replacing only after full write."""
    if type(face_groups) is not bytes or face_groups and len(face_groups) != geometry.triangle_count * 4:
        raise ValueError('Invalid mesh face groups.')
    labels = np.frombuffer(face_groups, dtype='<u4')
    if labels.size and (int(labels.max()) >= labels.size or not np.bincount(labels).all()):
        raise ValueError('Invalid mesh face groups.')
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
            current = None
            for start in range(0, geometry.triangle_count, 8192):
                block = geometry.faces[start:start + 8192].astype(np.int64) + 1
                if not labels.size:
                    file.write(''.join(f'f {a} {b} {c}\n' for a, b, c in block))
                    continue
                rows = []
                for (a, b, c), label in zip(block, labels[start:start + len(block)], strict=True):
                    if label != current:
                        rows.append(f'g FluentCAD_{int(label):08d}\n')
                        current = label
                    rows.append(f'f {a} {b} {c}\n')
                file.write(''.join(rows))
        if before_replace is not None:
            before_replace()
        temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target
