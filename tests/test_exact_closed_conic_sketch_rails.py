"""Finite line rails in the exact intersection of two sketch curtains."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_exact_closed_conic_sketch_section import linked_fixture, linked_recipe
from UI.model.exact_closed_conic_sketch_section import (
    EXACT_CLOSED_CONIC_RAIL_ARCHIVE, EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_CLOSED_CONIC_SKETCH_SECTION,
    exact_closed_conic_sketch_mode, exact_closed_conic_sketch_rails,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def rail_fixture():
    graph, circle, line, receiver = linked_fixture()
    prior = graph.feature_step(line.id)
    graph.edit(line.id, parameters={**prior.parameters, 'points': {'a': [1., 4.], 'b': [1., 9.]}})
    return graph, circle, line, receiver


class ExactClosedConicSketchRailTest(TestCase):
    def test_exact_circle_rails_follow_both_finite_endpoints_and_line_direction(self):
        circle = cad.Edge.make_circle(3.)
        line = cad.Edge.make_line((1.5, 2., 4.), (1.5, 2., 9.))
        for reverse in (False, True):
            directed = line.reversed() if reverse else line
            for source, n, other, m in ((circle, (0, 0, 1), directed, (0, 1, 0)),
                                         (directed, (0, 1, 0), circle, (0, 0, 1))):
                self.assertEqual(exact_closed_conic_sketch_mode(source, n, other, m),
                                 EXACT_CLOSED_CONIC_RAIL_SECTION)
                rails = exact_closed_conic_sketch_rails(source, n, other, m)
                self.assertEqual(len(rails), 2)
                for side, rail in zip((-1., 1.), sorted(rails, key=lambda edge: edge.center().Y), strict=True):
                    self.assertEqual(rail.geom_type, cad.GeomType.LINE)
                    self.assertAlmostEqual(rail.length, 5.)
                    a, b = [tuple(rail.position_at(t)) for t in (0., 1.)]
                    begin, end = (9., 4.) if reverse else (4., 9.)
                    y = side * math.sqrt(9. - 1.5**2)
                    np.testing.assert_allclose((a, b), [(1.5, y, begin), (1.5, y, end)], atol=1.e-9)

    def test_oblique_nonperpendicular_sketch_planes_keep_ellipse_witness_and_line_trim(self):
        angle = math.radians(31.)
        ellipse = cad.Edge.make_ellipse(5., 2., plane=cad.Plane((.3, -1.5, 0.),
                                                                x_dir=(math.cos(angle), math.sin(angle), 0.)))
        m = cad.Vector(0., -.8, .6)
        direction = cad.Vector(0., .6, .8)
        start = cad.Vector(1., -4., 9.)
        end = start + 7. * direction
        line = cad.Edge.make_line(start, end)
        pose = cad.Pos(11., -7., 13.) * cad.Rot(23., 67., -41.)
        shift = cad.Vertex(0., 0., 0.).moved(pose).center()
        n = cad.Vertex(0., 0., 1.).moved(pose).center() - shift
        other_n = cad.Vertex(*tuple(m)).moved(pose).center() - shift
        rails = exact_closed_conic_sketch_rails(ellipse.moved(pose), n, line.moved(pose), other_n)
        self.assertEqual(len(rails), 2)
        transformed = ellipse.moved(pose)
        ellipse_center = cad.Vertex(.3, -1.5, 0.).moved(pose).center()
        for edge in rails:
            self.assertAlmostEqual(edge.length, 7. / .8, places=8)
            for station in (0., .17, .83, 1.):
                point = edge.position_at(station)
                evidence = point - n * (point - ellipse_center).dot(n)
                self.assertLess(cad.Vertex(*tuple(evidence)).distance_to(transformed), 2.e-7)
                expected = cad.Vertex(*tuple(start + station * (end - start))).moved(pose).center()
                foot = point - other_n * (point - expected).dot(other_n)
                self.assertLess((foot - expected).length, 2.e-7)

    def test_tangent_disjoint_and_new_oblique_shape_cannot_fake_a_rail(self):
        circle = cad.Edge.make_circle(3.)
        for x in (3., 3.00001, 4.):
            with self.subTest(x=x), self.assertRaisesRegex(ValueError, 'two transverse points'):
                exact_closed_conic_sketch_rails(circle, (0, 0, 1),
                                                cad.Edge.make_line((x, 0., 4.), (x, 0., 7.)), (0, 1, 0))
        crossing = cad.Edge.make_line((1., 0., 4.), (2., 0., 7.))
        self.assertEqual(exact_closed_conic_sketch_mode(circle, (0, 0, 1), crossing, (0, 1, 0)),
                         EXACT_CLOSED_CONIC_SKETCH_SECTION)
        with self.assertRaisesRegex(ValueError, 'no longer define'):
            exact_closed_conic_sketch_rails(circle, (0, 0, 1), crossing, (0, 1, 0))

    def test_rails_roundtrip_with_explicit_mode_and_fail_closed_when_station_changes(self):
        graph, circle, line, receiver = rail_fixture()
        link, geometry = linked_recipe(graph, circle, line)
        self.assertEqual(link['direction_mode'], EXACT_CLOSED_CONIC_RAIL_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE']}] * 2)
        with self.assertRaisesRegex(ValueError, 'two separate'):
            validate_surface_projection({**link, 'section_topology': link['section_topology'][:1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        names = tuple(name for name, _ in geometry.edges)
        with TemporaryDirectory() as folder:
            original, down = Path(folder, 'rails.fcad'), Path(folder, 'downgraded.fcad')
            save_snapshot(original, None, [], [], feature_graph=graph)
            replay = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_CLOSED_CONIC_RAIL_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 641}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(down)
        replay.set_parameters({'radius_control': '4 mm'})
        redone = replay.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in redone), names)
        self.assertFalse(lost_projections(replay, receiver.id))
        for _, piece in redone:
            x, y, z = piece.position_at(.43)
            self.assertAlmostEqual(x, 1., places=9)
            self.assertAlmostEqual(y*y, 15., places=8)
            self.assertAlmostEqual(z, 6.15, places=8)
        prior = replay.feature_step(line.id)
        replay.edit(line.id, parameters={**prior.parameters, 'points': {'a': [1., 4.], 'b': [2., 9.]}})
        stale, = lost_projections(replay, receiver.id)
        self.assertEqual(stale.identifier, link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves), set(names))
        replay.edit(line.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(replay, receiver.id))
        same, reopened = linked_recipe(replay, circle, line, link_id=link['id'],
                                        preserve_exact_mode=EXACT_CLOSED_CONIC_RAIL_SECTION)
        self.assertEqual(same, link)
        self.assertEqual(tuple(name for name, _ in reopened.edges), names)

    def test_exact_ribbon_review_applies_both_line_rails_in_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, circle, line, receiver = rail_fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = section_fixture.SectionReviewControlsTest.owner(self, manager)
        section_fixture.SectionReviewControlsTest.choose(self, owner, circle, line,
                                                          second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine').setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_CLOSED_CONIC_RAIL_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        self.assertEqual(graph.results[receiver.id].linked_edges, ())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual([edge.geom_type for _, edge in manager.history_edit_graph.results[receiver.id].linked_edges],
                         [cad.GeomType.LINE, cad.GeomType.LINE])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges, ())
