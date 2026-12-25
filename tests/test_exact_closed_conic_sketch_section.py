"""Exact periodic conic sections preserve native trims and finite sketch limits."""
import math
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.exact_closed_conic_sketch_section import (
    exact_closed_conic_sketch_intersection, is_closed_conic_line_pair,
)


class ExactClosedConicSketchSectionTest(TestCase):
    def line(self, lo, hi, *, tilt=.5, height=8.):
        return cad.Edge.make_line((lo, 2., height + tilt * lo), (hi, 2., height + tilt * hi))

    def test_inclined_sketch_line_keeps_a_periodic_exact_ellipse_in_either_order(self):
        circle = cad.Edge.make_circle(3.)
        line = self.line(-5., 5.)
        self.assertTrue(is_closed_conic_line_pair(circle, line))
        (first,) = exact_closed_conic_sketch_intersection(circle, (0, 0, 1), line, (0, 1, 0))
        (second,) = exact_closed_conic_sketch_intersection(line, (0, 1, 0), circle, (0, 0, 1))
        for edge in (first, second):
            self.assertTrue(edge.is_valid)
            self.assertTrue(edge.is_closed)
            self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
            adaptor = BRepAdaptor_Curve(edge.wrapped)
            ellipse = adaptor.Ellipse()
            self.assertAlmostEqual(ellipse.MajorRadius(), 3. * math.sqrt(1.25), places=9)
            self.assertAlmostEqual(ellipse.MinorRadius(), 3., places=9)
            np.testing.assert_allclose(ellipse.Location().Coord(), (0., 0., 8.), atol=1.e-9)
            np.testing.assert_allclose(tuple(edge.position_at(0.)), (3., 0., 9.5), atol=1.e-8)
            for position in np.linspace(0., 1., 15):
                x, y, z = edge.position_at(float(position))
                self.assertAlmostEqual(z, 8. + .5 * x, places=8)
                self.assertAlmostEqual(x*x + y*y, 9., places=8)

    def test_finite_line_clips_two_open_arcs_without_tessellating_them(self):
        circle = cad.Edge.make_circle(3.)
        arcs = exact_closed_conic_sketch_intersection(circle, (0, 0, 1), self.line(-1., 1.), (0, 1, 0))
        self.assertEqual(len(arcs), 2)
        signs = set()
        for edge in arcs:
            self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
            self.assertFalse(edge.is_closed)
            ends = [tuple(edge.position_at(t)) for t in (0., 1.)]
            np.testing.assert_allclose(sorted(point[0] for point in ends), [-1., 1.], atol=2.e-6)
            signs.add(math.copysign(1., ends[0][1]))
            for step in np.linspace(0., 1., 15):
                x, y, z = edge.position_at(float(step))
                self.assertLessEqual(abs(x), 1. + 2.e-6)
                self.assertAlmostEqual(z, 8. + .5 * x, places=8)
                self.assertAlmostEqual(x*x + y*y, 9., places=8)
        self.assertEqual(signs, {-1., 1.})

    def test_rigid_pose_preserves_both_clipped_branches_in_world_coordinates(self):
        source = cad.Edge.make_circle(3.)
        line = self.line(-1., 1.)
        pose = cad.Pos(11., -7., 13.) * cad.Rot(23., 67., -41.)
        shift = cad.Vertex(0., 0., 0.).moved(pose).center()
        n, m = (cad.Vertex(*axis).moved(pose).center() - shift for axis in ((0., 0., 1.), (0., 1., 0.)))
        result = exact_closed_conic_sketch_intersection(source.moved(pose), n, line.moved(pose), m)
        self.assertEqual(len(result), 2)
        for x in (-1., -.75, -.1, .4, 1.):
            for side in (-1., 1.):
                y = side * math.sqrt(9. - x*x)
                expected = cad.Vertex(x, y, 8. + .5*x).moved(pose)
                self.assertLess(min(edge.distance_to(expected) for edge in result), 2.e-6)

    def test_parallel_target_missing_finite_range_and_disconnected_tangency_fail(self):
        source = cad.Edge.make_circle(3.)
        parallel = cad.Edge.make_line((1., 2., 4.), (1., 2., 9.))
        with self.assertRaisesRegex(ValueError, 'parallel to the straight'):
            exact_closed_conic_sketch_intersection(source, (0, 0, 1), parallel, (0, 1, 0))
        for begin, end in ((4., 7.), (3., 6.)):
            with self.subTest(begin=begin), self.assertRaises(ValueError):
                exact_closed_conic_sketch_intersection(source, (0, 0, 1), self.line(begin, end), (0, 1, 0))

    def test_closed_ellipse_preserves_native_direction_after_translation(self):
        plane = cad.Plane((7., -4., 3.))
        conic = cad.Edge.make_ellipse(5., 2., plane=plane).reversed()
        (result,) = exact_closed_conic_sketch_intersection(conic, (0, 0, 1),
                                                            self.line(1., 13., tilt=0.), (0, 1, 0))
        self.assertTrue(result.is_closed)
        self.assertEqual(result.geom_type, cad.GeomType.ELLIPSE)
        for t in (0., .13, .45, .71):
            expected = conic.position_at(t)
            np.testing.assert_allclose(tuple(result.position_at(t)), (expected.X, expected.Y, 8.), atol=1.e-8)


def linked_fixture(lo=-1., hi=1.):
    from UI.model.feature_graph import Feature, FeatureGraph

    xy = Feature.create('Circle plane', 'datum_plane', {})
    xz = Feature.create('Elevation plane', 'datum_plane', {
        'origin': [0., 2., 0.], 'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.],
    })
    support = Feature.create('Destination plane', 'datum_plane', {'origin': [0., 0., 20.]})
    circle = Feature.create('Plan circle', 'planar_sketch', {
        'points': {'center': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': 'radius_control'}],
    }, xy.id)
    line = Feature.create('Finite inclined straight curve', 'planar_sketch', {
        'points': {'a': [lo, 8. + .5 * lo], 'b': [hi, 8. + .5 * hi]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, xz.id)
    receiver = Feature.create('Receive exact native section', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([xy, xz, support, circle, line, receiver], {'radius_control': 3.}), circle, line, receiver


def linked_recipe(graph, circle, line, **kwargs):
    from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves

    source, target = graph.results[circle.id], graph.results[line.id]
    (a, _), = named_surface_projection_curves(source)
    (b, _), = named_surface_projection_curves(target)
    return make_sketch_curve_intersection(circle.id, source, a, line.id, target, b, exact_affine=True, **kwargs)


class ExactClosedConicSketchLinkTest(TestCase):
    def test_selected_recipe_roundtrips_and_rebuilds_both_finite_arcs_without_renaming(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        from UI.model.exact_closed_conic_sketch_section import (
            EXACT_CLOSED_CONIC_SKETCH_ARCHIVE, EXACT_CLOSED_CONIC_SKETCH_SECTION,
        )
        from UI.model.feature_graph import feature_dependencies
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, circle, line, receiver = linked_fixture()
        link, geometry = linked_recipe(graph, circle, line)
        self.assertEqual(link['direction_mode'], EXACT_CLOSED_CONIC_SKETCH_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['ELLIPSE']}] * 2)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        feature = graph.feature_step(receiver.id)
        self.assertTrue({circle.id, line.id} <= set(feature_dependencies(feature)))
        names = tuple(name for name, _ in geometry.edges)
        with TemporaryDirectory() as folder:
            original, down = Path(folder, 'conic.fcad'), Path(folder, 'downgraded.fcad')
            save_snapshot(original, None, [], [], feature_graph=graph)
            replay = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_CLOSED_CONIC_SKETCH_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 640}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(down)
        replay.set_parameters({'radius_control': '4 mm'})
        redone = replay.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual(tuple(name for name, _ in redone), names)
        for _, piece in redone:
            self.assertEqual(piece.geom_type, cad.GeomType.ELLIPSE)
            x, y, z = piece.position_at(.43)
            self.assertAlmostEqual(x*x + y*y, 16., places=8)
            self.assertAlmostEqual(z, 8. + .5*x, places=8)
        prior = replay.feature_step(line.id)
        replay.edit(line.id, parameters={**prior.parameters, 'points': {'a': [-6., 5.], 'b': [6., 11.]}})
        stale, = lost_projections(replay, receiver.id)
        self.assertEqual(stale.identifier, link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves), set(names))

    def test_whole_link_and_relink_keep_explicit_conic_recipe_and_native_seam(self):
        from UI.model.exact_closed_conic_sketch_section import EXACT_CLOSED_CONIC_SKETCH_SECTION
        from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan

        graph, circle, line, _ = linked_fixture(-5., 5.)
        link, geometry = linked_recipe(graph, circle, line)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['ELLIPSE']}])
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, ('intersection_exact_affine_sketch', None))
        same, replayed = linked_recipe(graph, circle, line, link_id=link['id'],
                                        preserve_exact_mode=EXACT_CLOSED_CONIC_SKETCH_SECTION)
        self.assertEqual(same, link)
        self.assertEqual(replayed.edges[0][0], geometry.edges[0][0])
        np.testing.assert_allclose(tuple(replayed.edges[0][1].position_at(0.)), (3., 0., 9.5), atol=1.e-8)

    def test_ribbon_exact_checkbox_reviews_both_arcs_and_one_undo_removes_them(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        from UI.model.exact_closed_conic_sketch_section import EXACT_CLOSED_CONIC_SKETCH_SECTION
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, circle, line, receiver = linked_fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = section_fixture.SectionReviewControlsTest.owner(self, manager)
        section_fixture.SectionReviewControlsTest.choose(self, owner, circle, line,
                                                          second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_CLOSED_CONIC_SKETCH_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        self.assertEqual(graph.results[receiver.id].linked_edges, ())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges, ())
