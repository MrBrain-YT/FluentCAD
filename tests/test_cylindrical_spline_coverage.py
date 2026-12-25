"""A retraced, transverse spline projects to the exact unique cylindrical image."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_spline_cylinder_closest import (
    SPLINE_CYLINDER_COVERAGE, SPLINE_CYLINDER_COVERAGE_ARCHIVE, closest_spline_coverage_on_cylinder,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_project_ellipse_cylinder import side


def folding(z=3.):
    return cad.Edge.make_bezier((8., -2., z), (8., 4., z), (8., -3., z))


class CylindricalSplineCoverageTest(unittest.TestCase):
    def test_certified_turning_station_reversed_input_and_native_rim_clamp(self):
        face = side()
        source = folding(12.)
        first, last = math.atan2(-3., 8.), math.atan2(10. / 13., 8.)
        projected = closest_spline_coverage_on_cylinder(source, face)
        self.assertEqual(projected.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(projected.is_closed)
        self.assertAlmostEqual(projected.length, 5. * (last - first), places=8)
        for fraction, angle in ((0., first), (1., last)):
            np.testing.assert_allclose(tuple(projected.position_at(fraction)),
                                       [5. * math.cos(angle), 5. * math.sin(angle), 8.], atol=1.e-8)
        reversed_result = closest_spline_coverage_on_cylinder(source.reversed(), face)
        pose = cad.Pos(31., -14., 29.) * cad.Rot(17., -38., 44.)
        moved = closest_spline_coverage_on_cylinder(source.moved(pose), face.moved(pose))
        for t in np.linspace(0., 1., 33):
            self.assertAlmostEqual(projected.distance_to(source.position_at(t)),
                                   face.distance_to(source.position_at(t)), places=7)
            self.assertLess((projected.position_at(t) - reversed_result.position_at(t)).length, 1.e-8)
            self.assertLess((projected.moved(pose).position_at(t) - moved.position_at(t)).length, 1.e-8)

    def test_rational_source_with_coincident_endpoints_has_one_nonzero_image(self):
        original = cad.Edge.make_bezier((8., -3., 3.), (8., 4., 3.), (8., -3., 3.), weights=[1., 2., 1.])
        face = side()
        lo, hi = math.atan2(-3., 8.), math.atan2(5. / 3., 8.)
        image = closest_spline_coverage_on_cylinder(original, face)
        self.assertTrue(original.is_closed)
        self.assertFalse(image.is_closed)
        self.assertAlmostEqual(image.length, 5. * (hi - lo), places=8)
        for t in (.1, .25, .5, .75, .95):
            self.assertAlmostEqual(image.distance_to(original.position_at(t)),
                                   face.distance_to(original.position_at(t)), places=8)

    def test_closed_one_turn_uses_one_circle_with_stable_seam_under_reversal(self):
        points = [(8. * math.cos(t) + .5, 4. * math.sin(t) - .3, 3.)
                  for t in np.linspace(0., math.tau, 9)[:-1]]
        spline = cad.Edge.make_spline(points, periodic=True)
        face = side()
        forward = closest_spline_coverage_on_cylinder(spline, face)
        backward = closest_spline_coverage_on_cylinder(spline.reversed(), face)
        self.assertTrue(forward.is_closed)
        self.assertAlmostEqual(forward.length, 10. * math.pi)
        for t in (0., .12, .42, .89):
            self.assertLess((forward.position_at(t) - backward.position_at(t)).length, 1.e-8)

    def test_axis_sector_and_height_rejections_are_not_repaired_by_sampling(self):
        face = side()
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            closest_spline_coverage_on_cylinder(folding(), side(angle=90.))
        with self.assertRaisesRegex(ValueError, 'cylinder axis'):
            closest_spline_coverage_on_cylinder(cad.Edge.make_bezier((-4., 0., 3.), (4., 0., 3.)), face)
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            closest_spline_coverage_on_cylinder(cad.Edge.make_bezier((8., -2., 3.), (8., 4., 4.), (8., -3., 3.)), face)
        with self.assertRaisesRegex(ValueError, 'collapses'):
            closest_spline_coverage_on_cylinder(cad.Edge.make_bezier((4., 0., 3.), (8., 0., 3.)), face)

    def test_named_graph_relink_replay_save_and_old_archive_reject(self):
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [5., 8.]})
        datum = Feature.create('Curve plane', 'datum_plane', {'origin': [0., 0., 3.]})
        sketch = Feature.create('Transverse spline that changes direction', 'planar_sketch', {
            'points': {'a': [8., -2.], 'b': [8., 4.], 'c': [8., -3.]},
            'entities': [{'type': 'nurbs', 'degree': 2, 'points': ['a', 'b', 'c'],
                          'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., 1., 1.]}],
        }, datum.id)
        graph = FeatureGraph([cylinder, datum, sketch])
        cylinder_result = graph.latest_solid
        (key, _), = named_surface_projection_curves(graph.results[sketch.id])
        side_index = next(i for i, face in enumerate(cylinder_result.faces()) if face.geom_type == cad.GeomType.CYLINDER)

        def link_at(model, **kwargs):
            return make_surface_projection(sketch.id, model.results[sketch.id], key, cylinder.id, model.latest_solid,
                                           side_index, model.body_names[cylinder.id], closest=True, **kwargs)

        link, original = link_at(graph)
        self.assertEqual(link['direction_mode'], SPLINE_CYLINDER_COVERAGE)
        self.assertEqual(len(original.edges), 1)
        new_link, _ = link_at(graph, link_id=link['id'], preserve_transverse_spline=SPLINE_CYLINDER_COVERAGE)
        self.assertEqual(new_link, link)
        receiver = Feature.create('Closest coverage', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        revised = graph.inserting(len(graph.features), [receiver])
        name = original.edges[0][0]
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = revised, receiver.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *args, **kwargs: Mock())
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager, sketch.id, cylinder.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        try:
            session.source = next(iter(session.lines))
            session.face = side_index
            session.closest_guides = True
            session._preview_faces((side_index,))
            self.assertEqual(session.preview_link['direction_mode'], SPLINE_CYLINDER_COVERAGE)
            self.assertEqual(session.preview_link['id'], link['id'])
            self.assertGreater(len(session.preview), 1)
        finally:
            session.close()
        revised.edit(datum.id, parameters={'origin': [0., 0., 4.]})
        revised.edit(cylinder.id, parameters={'type': 'cylinder', 'dimensions': [6., 8.]})
        self.assertFalse(revised.link_issues)
        selected = dict(revised.results[receiver.id].linked_edges)[name]
        self.assertAlmostEqual(selected.radius, 6.)
        self.assertAlmostEqual(selected.position_at(.3).Z, 4.)
        with TemporaryDirectory() as folder:
            old, new = (Path(folder, name) for name in ('before.fcad', 'coverage.fcad'))
            save_snapshot(old, graph.latest_solid, [], [], feature_graph=graph)
            save_snapshot(new, revised.latest_solid, [], [], feature_graph=revised)
            restored = load_snapshot(new, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), revised.to_data())
            with ZipFile(old) as saved:
                older = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(new) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SPLINE_CYLINDER_COVERAGE_ARCHIVE)
            with ZipFile(new, 'w') as saved:
                for key, value in entries.items():
                    saved.writestr(key, json.dumps({**meta, 'version': older}) if key == 'manifest.json' else value)
            with self.assertRaises(ValueError):
                load_snapshot(new, include_feature_graph=True)
