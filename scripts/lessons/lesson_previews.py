"""Refresh the bundled catalog using FluentCAD's own thumbnail renderer."""
from pathlib import Path

from UI.main.project_drag_preview import render_project_thumb, render_triangle_thumb
from UI.model.snapshot import load_snapshot
from UI.model.surface_body import REVOLVE_SURFACE_KIND


def build(path):
    image = render_project_thumb(path)
    if image.isNull():
        # Surface-only projects store the design history without current.brep.
        # Evaluate the trusted lesson here, outside the user's thumbnail worker.
        graph = load_snapshot(path, include_feature_graph=True)[-1]
        points, triangles = [], []
        for feature in graph.features:
            if feature.kind == REVOLVE_SURFACE_KIND:
                mesh, faces = graph.results[feature.id].face.tessellate(.1, .2)
                offset = len(points)
                points.extend(mesh)
                triangles.extend((a + offset, b + offset, c + offset) for a, b, c in faces)
        image = render_triangle_thumb(points, triangles)
    if image.isNull() or not image.save(str(path.with_suffix('.png'))):
        raise RuntimeError(f'Could not generate the preview for {path.name}')


if __name__ == '__main__':
    for lesson in Path('example/Lessons').glob('*.fcad'):
        build(lesson)
