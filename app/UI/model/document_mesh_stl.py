"""Exact indexed mesh bodies as STL, without regenerating or merging faces."""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from UI.model.document_mesh import mesh_document
from UI.model.mesh_component_document import placed_mesh_export_inputs
from UI.model.mesh_export import _geometry, _write_constrained_stl


MAX_STL_TRIANGLES = 800_000


@dataclass(frozen=True)
class NativeSTL:
    meshes: tuple
    triangle_count: int
    max_quantization_mm: float
    ascii_mode: bool


def prepare_native_stl(meshes, *, ascii_mode=False, cancelled=None):
    """Review representable facets before opening a file or writing any bytes."""
    if type(ascii_mode) is not bool:
        raise ValueError('Choose a valid STL encoding.')
    stopped = cancelled or (lambda: False)
    native = mesh_document(meshes)
    count = sum(mesh.geometry.triangle_count for mesh in native)
    if not 1 <= count <= MAX_STL_TRIANGLES:
        raise ValueError('Export 1–800,000 mesh triangles per STL file.')
    records, loss = [], 0.
    for entry in native:
        if stopped():
            return None
        if entry.attachment is not None:
            raise ValueError('Resolve the mesh to its current world position before export.')
        points, facets = entry.geometry.points, entry.geometry.faces
        output = points if ascii_mode else points.astype(np.float32)
        for start in range(0, len(facets), 16384):
            if stopped():
                return None
            indices = facets[start:start + 16384]
            original = points[indices]
            emitted = output[indices].astype(np.float64, copy=False)
            oa, ob, oc = original.transpose(1, 0, 2)
            a, b, c = emitted.transpose(1, 0, 2)
            old_normals = np.cross(ob - oa, oc - oa)
            new_normals = np.cross(b - a, c - a)
            dot = np.einsum('ij,ij->i', old_normals, new_normals)
            if np.any(dot <= 0.) or not np.isfinite(dot).all():
                if np.any(np.linalg.norm(old_normals, axis=1) == 0.):
                    raise ValueError('Remove degenerate mesh triangles before exporting STL.')
                raise ValueError('Binary STL would collapse or reverse triangles. Use ASCII STL or a local coordinate system.')
            if not ascii_mode:
                loss = max(loss, float(np.linalg.norm(emitted - original, axis=2).max()))
        records.append(_geometry(output, facets, dtype=output.dtype))
    return None if stopped() else NativeSTL(tuple(records), count, loss, ascii_mode)


def prepare_placed_stl(meshes, frames, *, local_owner=None, ascii_mode=False, cancelled=None):
    """Use authored coordinates for local output; never roundtrip through world."""
    reviewed = placed_mesh_export_inputs(meshes, frames, local_owner, cancelled=cancelled)
    return None if reviewed is None else prepare_native_stl(reviewed, ascii_mode=ascii_mode, cancelled=cancelled)


def save_native_stl(path, prepared, *, before_replace=None):
    if (not isinstance(prepared, NativeSTL) or not prepared.meshes
            or sum(len(mesh.facets) for mesh in prepared.meshes) != prepared.triangle_count
            or not isfinite(prepared.max_quantization_mm)):
        raise ValueError('Review the current mesh export settings again.')
    target = Path(path).absolute()
    if target.suffix.casefold() != '.stl':
        target = target.with_suffix('.stl')
    with TemporaryDirectory(prefix='.fluentcad-stl-', dir=target.parent) as directory:
        staged = Path(directory) / 'meshes.stl'
        _write_constrained_stl(staged, prepared.meshes, ascii_mode=prepared.ascii_mode)
        if before_replace is not None:
            before_replace()
        staged.replace(target)
    return target
