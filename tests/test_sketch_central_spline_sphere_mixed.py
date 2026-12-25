"""Directed nearest paths with a native face arc and one or both latitude rims."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_central_conic_sphere import sphere
from test_sketch_central_spline_sphere import POINTS, fixture, point3, selection, source_curve
from test_sketch_central_spline_sphere_rim import LOWER_POINTS
from test_sketch_central_spline_sphere_trim import central_plane, sector_body
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_MIXED, CENTRAL_SPLINE_SPHERE_MIXED_ARCHIVE, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
    closest_central_spline_on_sphere_mixed,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


CROSS_BOTH = ((2., -2.), (3., -1.), (3., 1.), (2., 2.))


def mixed_fixture(points=POINTS, *, lower=-15., upper=16., angle=360.):
    graph, former, spline, receiver = fixture()
    band = _frozen(sector_body(start=0., width=angle, lower=lower, upper=upper))
    graph = FeatureGraph([step if step.id != former.id else band for step in graph.features], graph.parameters)
    graph.edit(spline.id, parameters={**spline.parameters, 'points': {f'p{i}': list(point)
                                                                  for i, point in enumerate(points)}})
    return graph, band, spline, receiver


def angular_foot(ray, lower, upper):
    rho = math.hypot(ray.X, ray.Y)
    v = min(math.radians(upper), max(math.radians(lower), math.atan2(ray.Z, rho)))
    return 5. * math.cos(v) / rho * cad.Vector(ray.X, ray.Y, 0.) + cad.Vector(0., 0., 5. * math.sin(v))


class CentralSplineSphereMixedTest(TestCase):
    def assert_true_directed_nearest(self, source, support, path, lower=-15., upper=16.):
        self.assertTrue(all(edge.is_valid and not edge.is_closed and edge.geom_type == cad.GeomType.CIRCLE
                            for edge in path.edges))
        for t in np.linspace(0., 1., 31):
            ray = source.position_at(float(t))
            expected = angular_foot(ray, lower, upper)
            nearest = min(edge.distance_to(point3(expected)) for edge in path.edges)
            self.assertLess(nearest, 2.e-8)
            self.assertLess(support.distance_to(point3(expected)), 2.e-8)
            self.assertAlmostEqual(support.distance_to(point3(ray)), (expected - ray).length, places=7)
        self.assertLess((path.edges[0].position_at(0.) - angular_foot(source.position_at(0.), lower, upper)).length, 2.e-8)
        self.assertLess((path.edges[-1].position_at(1.) - angular_foot(source.position_at(1.), lower, upper)).length, 2.e-8)
        for left, right in zip(path.edges, path.edges[1:]):
            self.assertLess((left.position_at(1.) - right.position_at(0.)).length, 2.e-8)

    def test_faces_and_lower_upper_rims_form_one_directed_nearest_path(self):
        support = sphere(lower=-15., upper=16.)
        for points, roles in ((POINTS, ('inside-middle', 'inside-bottom')),
                              (tuple((x, -y) for x, y in POINTS), ('inside-middle', 'inside-top')),
                              (CROSS_BOTH, ('inside-top', 'inside-middle', 'inside-bottom'))):
            curve = source_curve(points)
            for source, expected in ((curve, roles), (curve.reversed(), roles[::-1])):
                with self.subTest(roles=expected):
                    path = closest_central_spline_on_sphere_mixed(source, central_plane(), support)
                    self.assertEqual(path.roles, expected)
                    self.assert_true_directed_nearest(source, support, path)
                    for left, right in zip(path.edges, path.edges[1:]):
                        transition = left.position_at(1.).Z
                        self.assertLess(min(abs(transition - 5. * math.sin(math.radians(angle)))
                                            for angle in (-15., 16.)), 2.e-8)
                        self.assertAlmostEqual(transition, right.position_at(0.).Z, places=8)

    def test_mixed_mode_refuses_only_interior_only_rim_or_partial_longitude(self):
        curve = source_curve()
        band = sphere(lower=-15., upper=16.)
        with self.assertRaisesRegex(ValueError, 'both a spherical face arc'):
            closest_central_spline_on_sphere_mixed(source_curve(LOWER_POINTS), central_plane(), band)
        with self.assertRaisesRegex(ValueError, 'latitude rim'):
            closest_central_spline_on_sphere_mixed(curve, central_plane(), sphere(lower=-75., upper=70.))
        with self.assertRaisesRegex(ValueError, 'full-longitude'):
            closest_central_spline_on_sphere_mixed(curve, central_plane(), sphere(angle=320., lower=-15., upper=16.))

    def test_archive_replay_keeps_roles_and_blocks_fallback_after_topology_changes(self):
        graph, body, source, receiver = mixed_fixture()
        args = selection(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CENTRAL_SPLINE_SPHERE_MIXED)
        self.assertEqual(link['section_roles'], ['inside-middle', 'inside-bottom'])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE', 'CIRCLE']}])
        repeated, _ = make_surface_projection(*args, closest=True, preserve_central_sphere_spline_mixed=True, link_id=link['id'])
        self.assertEqual(repeated, link)
        malformed = {**link, 'section_roles': ['inside-bottom', 'inside-bottom']}
        with self.assertRaisesRegex(ValueError, 'both a spherical face arc'):
            validate_surface_projection(malformed)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = Path(work, 'Face and lower rim.fcad'), Path(work, 'Before mixed latitude.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive, ZipFile(old, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_MIXED_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 649}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        prior = opened.feature_step(source.id)
        opened.edit(source.id, parameters={**prior.parameters,
                    'points': {f'p{i}': list(point) for i, point in enumerate(CROSS_BOTH)}})
        current, _ = make_surface_projection(*selection(opened, body, source), closest=True)
        self.assertEqual(current['section_roles'], ['inside-top', 'inside-middle', 'inside-bottom'])
        (lost,) = lost_projections(opened, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        exposed = dict(named_surface_projection_curves(opened.results[receiver.id]))
        self.assertFalse(any(f'derived:{name}' in exposed for name in names))
        opened.edit(source.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)

    def test_preserved_interior_recipe_cannot_opt_in_to_mixed_boundary_pieces(self):
        graph, body, source, receiver = mixed_fixture(points=((2., 0.), (3., .06), (3., .13), (2., .20)))
        args = selection(graph, body, source)
        link, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        prior = graph.feature_step(source.id)
        graph.edit(source.id, parameters={**prior.parameters,
                    'points': {f'p{i}': list(point) for i, point in enumerate(POINTS)}})
        args = selection(graph, body, source)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'latitude bounds'):
            make_surface_projection(*args, closest=True, preserve_central_sphere_spline_trim=True)
        current, _ = make_surface_projection(*args, closest=True)
        self.assertEqual(current['direction_mode'], CENTRAL_SPLINE_SPHERE_MIXED)
        self.assertTrue(lost_projections(graph, receiver.id))

    def test_interactive_relink_rejects_opposite_rim_even_with_same_native_types(self):
        from PySide6 import QtWidgets
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, receiver = mixed_fixture()
        link, _ = make_surface_projection(*selection(graph, body, source), closest=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        prior = graph.feature_step(source.id)
        graph.edit(source.id, parameters={**prior.parameters,
                    'points': {f'p{i}': [x, -y] for i, (x, y) in enumerate(POINTS)}})
        current, _ = make_surface_projection(*selection(graph, body, source), closest=True)
        self.assertEqual(current['section_topology'], link['section_topology'])
        self.assertEqual(current['section_roles'], ['inside-middle', 'inside-top'])
        self.assertTrue(lost_projections(graph, receiver.id))
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        active = editor.history_edit_graph
        before = active.to_data()
        session = SketchSurfaceProjectionSession(editor, source.id, body.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        self.addCleanup(session.close)
        args = selection(active, body, source)
        with self.assertRaisesRegex(ValueError, 'original round boundary roles'):
            session._build_link(args[5], active, 'closest', None, source=args[2])
        self.assertEqual(active.to_data(), before)

    def test_review_displays_ordered_mixed_pieces_and_commits_as_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_independent_sketch_projection as panel_fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, receiver = mixed_fixture(CROSS_BOTH)
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, editor)
        owner.choose_sketch_link_source = lambda kind, _title, *, allowed: (source.id if kind == 'sketch_curve' else body.id)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        picker = panel.findChild(QtWidgets.QComboBox)
        picker.setCurrentIndex(picker.findData('closest'))
        args = selection(graph, body, source)
        session = editor.sketch_modifier
        session._picked_source = lambda: args[2]
        session._picked_target = lambda: args[5]
        editor._on_click()
        editor._on_click()
        self.assertEqual(session.preview_link['direction_mode'], CENTRAL_SPLINE_SPHERE_MIXED)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        row = review.rows.topLevelItem(0)
        self.assertEqual(row.childCount(), 3)
        labels = [row.child(i).text(0) for i in range(3)]
        self.assertIn('Upper boundary', labels[0])
        self.assertIn('Face interior', labels[1])
        self.assertIn('Lower boundary', labels[2])
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(editor.history_edit_graph.results[receiver.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
