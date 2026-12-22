"""Projection and finite intersections can use authored independent surfaces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (FACE_PAIR_GROUP, SurfaceProjectionReferenceLost, make_face_pair_intersection,
                                         make_surface_projection, named_surface_projection_curves,
                                         rebuild_surface_projection, validate_surface_projection)
from UI.model.sketch_projection_support import (projection_support_faces, projection_support_shape,
                                                resolve_surface_support_reference, surface_support_reference)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot, _advanced_projection_archive_version
from UI.model.surface_body import PATCH_KIND, SurfaceBody, sew_open_shell


def rectangle_panel(graph, title, *, center=(0., 0., 0.), normal=(0., 0., 1.), width=10., height=8.):
    plane = Feature.create(title + ' plane', 'datum_plane', {
        'origin': list(center), 'normal': list(normal), 'x_dir': [1., 0., 0.],
    })
    points = {'a': [-width / 2., -height / 2.], 'b': [width / 2., -height / 2.],
              'c': [width / 2., height / 2.], 'd': [-width / 2., height / 2.]}
    sketch = Feature.create(title + ' perimeter', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)
    graph = graph.inserting(len(graph.features), [plane, sketch])
    surface = Feature.create(title, PATCH_KIND, {'profile_key': graph.results[sketch.id].profile_keys[0]}, sketch.id)
    return graph.inserting(len(graph.features), [surface]), plane, surface


def source_line(graph, *, start=(-3., 0.), end=(3., 0.), center=(0., 0., 3.)):
    plane = Feature.create('Source plane', 'datum_plane', {'origin': list(center)})
    source = Feature.create('Line', 'planar_sketch', {
        'points': {'p': list(start), 'q': list(end)}, 'entities': [{'type': 'line', 'points': ['p', 'q']}],
    }, plane.id)
    return graph.inserting(len(graph.features), [plane, source]), plane, source


def projection(graph, source, target, **kwargs):
    sketch = graph.results[source.id]
    (key, _), = named_surface_projection_curves(sketch)
    return make_surface_projection(source.id, sketch, key, target.id, graph.results[target.id],
                                   0, graph.body_names.get(target.id), **kwargs)


def dest_sketch(graph, plane, link):
    feature = Feature.create('Linked results', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
    return graph.inserting(len(graph.features), [feature]), feature


class IndependentSurfaceProjectionTest(unittest.TestCase):
    def test_open_panel_normal_projection_in_empty_solid_project_and_parameter_edit(self):
        graph, support_plane, panel = rectangle_panel(FeatureGraph(), 'Open panel')
        graph, plane, source = source_line(graph)
        link, geometry = projection(graph, source, panel)
        self.assertNotIn('body_id', link['target_face'])
        self.assertEqual(link['target_face'], {'kind': 'projection_surface_face',
                                              'feature_id': panel.id, 'geometry': 'PLANE'})
        self.assertAlmostEqual(geometry.edges[0][1].length, 6.)
        graph, dest = dest_sketch(graph, plane, link)
        self.assertIsNone(graph.latest_solid)
        self.assertIn(dest.id, [step.id for step in graph.deletion_order(panel.id)])
        with TemporaryDirectory() as loc:
            path = Path(loc, 'projection.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 321)
                downgraded = Path(loc, 'invalid.fcad')
                with ZipFile(downgraded, 'w') as lower:
                    for name in archive.namelist():
                        data = json.dumps({**manifest, 'version': 320}) if name == 'manifest.json' else archive.read(name)
                        lower.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(downgraded, include_feature_graph=True)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.edit(support_plane.id, parameters={**support_plane.parameters, 'origin': [0., 0., -2.]})
        ((name, edge),) = loaded.results[dest.id].linked_edges
        self.assertTrue(name.startswith(link['id']))
        np.testing.assert_allclose(tuple(edge.position_at(0.)), (-3., 0., -2.), atol=1e-8)
        np.testing.assert_allclose(tuple(edge.position_at(1.)), (3., 0., -2.), atol=1e-8)

    def test_two_independent_panels_intersect_and_preserve_supported_section_identity(self):
        graph, _, first = rectangle_panel(FeatureGraph(), 'Horizontal')
        graph, second_plane, second = rectangle_panel(graph, 'Vertical', center=(0., 1., 0.),
                                                       normal=(0., 1., 0.), width=6.)
        link, geometry = make_face_pair_intersection(first.id, graph.results[first.id], None, 0,
                                                       second.id, graph.results[second.id], None, 0)
        self.assertEqual(link['direction_mode'], FACE_PAIR_GROUP)
        self.assertEqual(geometry.edges[0][1].geom_type, cad.GeomType.LINE)
        self.assertAlmostEqual(geometry.edges[0][1].length, 6.)
        pane = Feature.create('Result plane', 'datum_plane', {})
        graph = graph.inserting(len(graph.features), [pane])
        graph, dest = dest_sketch(graph, pane, link)
        graph.edit(second_plane.id, parameters={**second_plane.parameters, 'origin': [0., -2., 0.]})
        ((name, edge),) = graph.results[dest.id].linked_edges
        self.assertEqual(name, geometry.edges[0][0])
        self.assertAlmostEqual(edge.length, 6.)
        self.assertAlmostEqual(edge.position_at(.4).Y, -2.)
        suppressed = graph.with_suppression([second.id], True)
        self.assertIn(link['id'], suppressed.link_issues[dest.id])
        self.assertTrue(suppressed.results[dest.id].linked_edges)
        restored = suppressed.with_suppression([second.id], False)
        self.assertFalse(restored.link_issues.get(dest.id))

    def test_shell_member_resolution_uses_source_identity_not_numeric_face_order(self):
        a = SurfaceBody(cad.Face.make_rect(4., 4., cad.Plane(origin=(0., 0., 0.))))
        b = SurfaceBody(cad.Face.make_rect(4., 4., cad.Plane(origin=(0., 2., 2.),
                                                     x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))))
        shell = sew_open_shell(a, b, source_ids=('base', 'wall'))
        index = next(i for i, face in enumerate(projection_support_faces(shell))
                     if face.is_same(shell.source_faces[1]))
        ref = surface_support_reference('shell', shell, index)
        self.assertEqual(ref['member'], 'wall')
        face, owner = resolve_surface_support_reference(ref, shell)
        self.assertTrue(face.is_same(shell.source_faces[1]))
        self.assertTrue(owner.is_same(shell.shell))
        swapped = sew_open_shell(b, a, source_ids=('wall', 'base'))
        face, _ = resolve_surface_support_reference(ref, swapped)
        np.testing.assert_allclose(tuple(face.center()), tuple(shell.source_faces[1].center()))
        from dataclasses import replace
        invalid = replace(shell, source_ids=('wall', 'wall'))
        self.assertIsNone(projection_support_shape(invalid))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            resolve_surface_support_reference(ref, invalid)

    def test_failed_identity_or_geometry_switch_is_not_silently_reinterpreted_as_solid(self):
        graph, _, panel = rectangle_panel(FeatureGraph(), 'Open panel')
        graph, plane, source = source_line(graph)
        link, _ = projection(graph, source, panel)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'surface body is no longer'):
            rebuild_surface_projection(link, graph.results[source.id], cad.Solid.make_box(4., 4., 4.), None)
        cylinder = cad.Solid.make_cylinder(4., 6.)
        curved = SurfaceBody(next(face for face in cylinder.faces() if face.geom_type == cad.GeomType.CYLINDER))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'changed native geometry'):
            rebuild_surface_projection(link, graph.results[source.id], curved, None)
        with self.assertRaisesRegex(ValueError, 'stable named curve'):
            validate_surface_projection({**link, 'target_face': {**link['target_face'], 'ordinal': 0}})

    def test_selector_uses_surface_bodies_and_preview_mesh_retains_pickable_face_id(self):
        graph, _, panel = rectangle_panel(FeatureGraph(), 'Open panel')
        graph, plane, source = source_line(graph)
        draft = Feature.create('Draft', 'planar_sketch', {'entities': []}, plane.id)
        graph = graph.inserting(len(graph.features), [draft])
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = graph, draft.id
        self.assertEqual([feature.id for feature in manager.sketch_link_sources('projection_face')], [panel.id])
        self.assertFalse(manager.sketch_link_sources('face'))
        actor = Mock()
        manager.plotter = Mock()
        manager.plotter.add_mesh.return_value = actor
        manager.draw_sketch_edge = Mock()
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager, source.id, panel.id, lambda: ('normal', None))
        self.assertEqual(set(session.target_mesh.cell_data['face_id']), {0})
        session.source = next(iter(session.lines))
        link, geometry = session._build_link(0, graph, 'normal', None)
        self.assertEqual(link['target_face']['feature_id'], panel.id)
        self.assertAlmostEqual(geometry.edges[0][1].length, 6.)
        session.close()
        manager.plotter.remove_actor.assert_any_call(actor, render=False)

    def test_highest_projection_archive_version_including_surface_history(self):
        def graph(*links):
            return {'features': [{'kind': 'planar_sketch', 'parameters': {'links': list(links)}}]}
        a = {'operation': 'project_surface', 'direction_mode': 'closest_ellipse_cylinder'}
        b = {'operation': 'project_surface', 'direction_mode': 'normal',
             'target_face': {'kind': 'projection_surface_face'}}
        c = {'operation': 'project_surface', 'direction_mode': 'vector_cone_enter'}
        self.assertEqual(_advanced_projection_archive_version({'feature_graph': graph(a, c)}), 320)
        self.assertEqual(_advanced_projection_archive_version({'feature_graph': graph(a),
                                                                'graph_history': {'redo': [graph(b)]}}), 321)
