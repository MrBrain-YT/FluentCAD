"""Sample exact CAD derivatives at canonical render vertices, never mesh curvature.

The renderer carries only UV provenance; differential properties are fetched
lazily for Curvature Map and cached independently of graphics settings.
"""
from collections import defaultdict

import numpy as np
from OCP.Standard import Standard_Failure

from UI.model.cad_curvature import SurfaceEvaluator
from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, CAD_UV

CURVATURE = 'FluentCAD_Curvature'


def curvature_field(part, mesh):
    """Return minimum, maximum, Gaussian, and validity for each mesh point."""
    count = mesh.n_points
    provenance = mesh.point_data.get(CAD_NODE)
    params = mesh.point_data.get(CAD_UV)
    source = mesh.field_data.get(CAD_SOURCE)
    if (source is None or source.shape != (1,) or int(source[0]) != id(part)
            or provenance is None or provenance.shape != (count, 2)
            or params is None or params.shape != (count, 2)):
        return np.zeros((count, 4), dtype=np.float32)
    refs, first, inverse = np.unique(provenance, axis=0, return_index=True, return_inverse=True)
    by_face = defaultdict(list)
    for position, (face_id, _node_id) in enumerate(refs):
        by_face[int(face_id)].append(position)
    exact = np.zeros((len(refs), 4), dtype=np.float32)
    faces = tuple(part.faces())
    points = mesh.points
    maximum = np.finfo(np.float32).max
    for face_id, indices in by_face.items():
        if not 0 <= face_id < len(faces):
            continue
        evaluator = SurfaceEvaluator(faces[face_id])
        for out in indices:
            idx = first[out]
            u, v = params[idx]
            if not np.isfinite(u) or not np.isfinite(v):
                continue
            try:
                sample = evaluator.sample(u, v)
                point = evaluator.properties.Value().Coord() if sample is not None else None
            except Standard_Failure:
                continue
            if point is None or any(abs(a - b) > max(1., abs(a)) * 2.e-6 for a, b in zip(point, points[idx])):
                continue
            row = (sample.minimum_per_mm, sample.maximum_per_mm, sample.gaussian_per_mm2)
            if max(map(abs, row)) <= maximum:
                exact[out] = (*row, 1.)
    return exact[inverse]
