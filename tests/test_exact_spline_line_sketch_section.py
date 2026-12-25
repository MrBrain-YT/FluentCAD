"""Finite line curtains can clip a native spline even if station turns back."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from test_exact_closed_conic_sketch_section import linked_fixture, linked_recipe
from UI.model.exact_affine_sketch_section import EXACT_AFFINE_SKETCH_SECTION
from UI.model.exact_spline_line_sketch_section import (
    EXACT_SPLINE_LINE_SKETCH_ARCHIVE, EXACT_SPLINE_LINE_SKETCH_SECTION,
    exact_spline_line_sketch_intersection, is_open_spline_line_pair,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


N = (0., 0., 1.)
M = (0., -1., 0.)
POLES = ((-3., -4., 0.), (10., -1., 0.), (10., 2., 0.), (-3., 5., 0.))
WEIGHTS = (1., .8, 1.3, 1.)


def line_between(lo, hi):
    return cad.Edge.make_line((lo, 2., 8. + .5 * lo), (hi, 2., 8. + .5 * hi))


def spline_fixture(*, turning=True):
    graph, spline, line, receiver = linked_fixture()
    labels = ['a', 'b', 'c', 'd']
    if turning:
        points = list(zip((-3., 10., 10., -3.), (-4., -1., 'radius_control', 5.), strict=True))
        weights = list(WEIGHTS)
    else:
        points = [(x, y) for x, y in zip((-3., -1., 1., 3.), (-4., -1., 2., 5.), strict=True)]
        weights = [1.] * 4
    graph.edit(spline.id, parameters={
        'points': {name: list(pole) for name, pole in zip(labels, points, strict=True)},
        'entities': [{'type': 'nurbs', 'degree': 3, 'points': labels, 'weights': weights,
                      'knots': [0.] * 4 + [1.] * 4}],
    })
    return graph, spline, line, receiver


class ExactSplineLineSketchGeometryTest(TestCase):
    def test_exact_weighted_cubic_keeps_two_distinct_finite_branches(self):
        spline = cad.Edge.make_bezier(*POLES, weights=WEIGHTS)
        line = line_between(-1., 1.)
        self.assertTrue(is_open_spline_line_pair(spline, line))
        for first, n, second, m in ((spline, N, line, M), (line.reversed(), M, spline, N)):
            result = exact_spline_line_sketch_intersection(first, n, second, m)
            self.assertEqual(len(result), 2)
            result = sorted(result, key=lambda edge: edge.center().Y)
            for edge, bounds, side in zip(result, [(-1., 1.), (1., -1.)], [-1., 1.], strict=True):
                adaptor = BRepAdaptor_Curve(edge.wrapped)
                self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
                self.assertTrue(adaptor.Bezier().IsRational())
                self.assertEqual(adaptor.Degree(), 3)
                self.assertFalse(edge.is_closed)
                np.testing.assert_allclose([edge.position_at(t).X for t in (0., 1.)], bounds, atol=1.e-7)
                for t in np.linspace(0., 1., 17):
                    x, y, z = edge.position_at(float(t))
                    self.assertLessEqual(abs(x), 1. + 1.e-7)
                    self.assertGreater(y * side, 1.)
                    self.assertAlmostEqual(z, 8. + .5 * x, places=8)
                    self.assertLess(spline.distance_to(cad.Vertex(x, y, 0.)), 2.e-7)

    def test_whole_reversed_curve_retains_exact_rational_controls_and_direction(self):
        spline = cad.Edge.make_bezier(*POLES, weights=WEIGHTS).reversed()
        (result,) = exact_spline_line_sketch_intersection(spline, N, line_between(-5., 10.), M)
        native = BRepAdaptor_Curve(result.wrapped).Bezier()
        self.assertFalse(result.is_forward)
        self.assertEqual(native.NbPoles(), len(POLES))
        for i, (x, y, _z) in enumerate(POLES, 1):
            self.assertAlmostEqual(native.Weight(i), WEIGHTS[i - 1])
            np.testing.assert_allclose(native.Pole(i).Coord(), (x, y, 8. + .5 * x), atol=1.e-8)
        np.testing.assert_allclose(tuple(result.position_at(0.)), (-3., 5., 6.5), atol=1.e-8)

    def test_skew_rotated_bspline_keeps_the_native_crossings(self):
        spline = cad.Edge.make_spline([(-3., -4., 0.), (3., -1., 0.), (4., 2., 0.), (-3., 5., 0.)])
        m = cad.Vector(0., -.8, .6)
        start = cad.Vector(-1., 2., 7.5)
        line = cad.Edge.make_line(start, start + cad.Vector(2., .6, .8))
        pose = cad.Pos(11., -7., 13.) * cad.Rot(23., 67., -41.)
        shift = cad.Vertex(0., 0., 0.).moved(pose).center()

        def moved(vector):
            return cad.Vertex(*tuple(vector)).moved(pose).center()

        n_world, m_world = moved(N) - shift, moved(m) - shift
        source, target = spline.moved(pose), line.moved(pose)
        result = exact_spline_line_sketch_intersection(source, n_world, target, m_world)
        self.assertEqual(len(result), 2)
        for edge in result:
            self.assertEqual(edge.geom_type, cad.GeomType.BSPLINE)
            for t in (0., .3, .7, 1.):
                p = edge.position_at(t)
                source_point = p - n_world * (p - shift).dot(n_world)
                target_point = p - m_world * (p - moved(start)).dot(m_world)
                self.assertLess(source.distance_to(cad.Vertex(*tuple(source_point))), 2.e-7)
                self.assertLess(target.distance_to(cad.Vertex(*tuple(target_point))), 2.e-7)

    def test_rejects_parallel_curtain_absent_crossing_and_wrong_pair(self):
        spline = cad.Edge.make_bezier(*POLES, weights=WEIGHTS)
        parallel = cad.Edge.make_line((1., 2., 8.), (1., 2., 9.))
        with self.assertRaisesRegex(ValueError, 'parallel to the straight'):
            exact_spline_line_sketch_intersection(spline, N, parallel, M)
        with self.assertRaisesRegex(ValueError, 'must be nonparallel'):
            exact_spline_line_sketch_intersection(spline, N, cad.Edge.make_line((-1., 2., 8.), (1., 2., 8.)), N)
        with self.assertRaises(ValueError):
            exact_spline_line_sketch_intersection(spline, N, line_between(-8., -6.), M)
        with self.assertRaisesRegex(ValueError, 'open spline'):
            exact_spline_line_sketch_intersection(cad.Edge.make_circle(3.), N, line_between(-1., 1.), M)


class ExactSplineLineSketchLinkTest(TestCase):
    def test_named_pieces_roundtrip_rebuild_and_detect_a_lost_branch(self):
        graph, spline, line, receiver = spline_fixture()
        link, geometry = linked_recipe(graph, spline, line)
        self.assertEqual(link['direction_mode'], EXACT_SPLINE_LINE_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges), 2)
        self.assertEqual(len(link['section_topology']), 2)
        for illegal in ([{'closed': True, 'types': ['BEZIER']}], [{'closed': False, 'types': ['LINE']}]):
            with self.assertRaises(ValueError):
                validate_surface_projection({**link, 'section_topology': illegal})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        names = [name for name, _ in geometry.edges]
        with TemporaryDirectory() as folder:
            original, down = Path(folder, 'spline.fcad'), Path(folder, 'downgraded.fcad')
            save_snapshot(original, None, [], [], feature_graph=graph)
            replay = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_SPLINE_LINE_SKETCH_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 642}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(down)
        replay.set_parameters({'radius_control': '4 mm'})
        redone = replay.results[receiver.id].linked_edges
        self.assertEqual([name for name, _ in redone], names)
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertTrue(any(abs(old.length - new.length) > 1.e-5
                            for (_, old), (_, new) in zip(geometry.edges, redone, strict=True)))
        prior = replay.feature_step(line.id)
        replay.edit(line.id, parameters={**prior.parameters,
                    'points': {'a': [-5., 5.5], 'b': [10., 13.]}})
        (lost,) = lost_projections(replay, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves), set(names))
        for (_, last_good), (_, stale) in zip(redone, replay.results[receiver.id].linked_edges, strict=True):
            self.assertAlmostEqual(last_good.length, stale.length, places=8)
        replay.edit(line.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        restored, _ = linked_recipe(replay, spline, line, link_id=link['id'],
                                    preserve_exact_mode=EXACT_SPLINE_LINE_SKETCH_SECTION)
        self.assertEqual(restored, link)

    def test_historical_mode_is_preserved_instead_of_switching_on_relink(self):
        graph, spline, line, _ = spline_fixture()
        with self.assertRaisesRegex(ValueError, 'must advance'):
            linked_recipe(graph, spline, line, preserve_exact_mode=EXACT_AFFINE_SKETCH_SECTION)
        graph, spline, line, _ = spline_fixture(turning=False)
        old, geometry = linked_recipe(graph, spline, line)
        self.assertEqual(old['direction_mode'], EXACT_AFFINE_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges), 1)

    def test_exact_review_previews_two_finite_splines_and_commits_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, spline, line, receiver = spline_fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = section_fixture.SectionReviewControlsTest.owner(self, manager)
        section_fixture.SectionReviewControlsTest.choose(self, owner, spline, line,
                                                          second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        self.assertIn('spline', exact.toolTip())
        exact.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_SPLINE_LINE_SKETCH_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        self.assertFalse(graph.results[receiver.id].linked_edges)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(len(applied), 2)
        for _, piece in applied:
            self.assertFalse(piece.is_closed)
            self.assertEqual(piece.geom_type, cad.GeomType.BSPLINE)
            self.assertTrue(BRepAdaptor_Curve(piece.wrapped).BSpline().IsRational())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)
