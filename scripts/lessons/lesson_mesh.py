"""Build the closed, indexed mesh of a fluted handwheel with PYTHONPATH=app."""
from pathlib import Path
from uuid import uuid4

import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.snapshot import save_snapshot


def build(path):
    # Traverse the meridian counterclockwise, including the bore. Share the
    # indices at both seams so that a plane cut sees a single closed shell.
    rings = [(8, 0, 0), (26, 0, 0), (29, 1, 2), (30, 3, 3), (30, 15, 3), (29, 17, 2),
             (26, 18, 0), (23, 18, 0), (21, 15, 0), (15, 15, 0), (13, 17, 0),
             (13, 21, 0), (12, 22, 0), (9, 22, 0), (8, 21, 0)]
    count = 192
    theta = np.arange(count) * (2 * np.pi / count)
    sections = []
    for radius, z, depth in rings:
        r = radius + depth * np.cos(12 * theta - z * .085)
        sections.append(np.column_stack((r * np.cos(theta), r * np.sin(theta), np.full(count, z))))
    points = np.array(sections, dtype='<f8')
    ids = np.arange(count * len(rings), dtype='<u4').reshape(len(rings), count)
    right = np.roll(ids, -1, axis=1)
    above = np.roll(ids, -1, axis=0)
    diagonal = np.roll(right, -1, axis=0)
    triangles = np.stack((ids, right, diagonal, ids, diagonal, above), axis=-1)
    geometry = TriangleGeometry(points.tobytes(), triangles.tobytes())
    body = MeshBody(uuid4().hex, 'Маховик · 12 выступов', geometry)
    home = dict(position=[100, -130, 126], focal=[0, 0, 10], up=[0, 0, 1], parallel=True, scale=42., angle=30.)
    top = dict(home, position=[0, 0, 160], up=[0, 1, 0])
    view = {'camera': home, 'home': home, 'grid': False, 'axes': False, 'display': 'shaded',
            'expanded': ['Named Views', 'Meshes'], 'named': {'Маховик': home, 'Контур': top}}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, None, [], [], meshes=(body,), view=view)
    return body


if __name__ == '__main__':
    build('example/Lessons/03-Mesh.fcad')
