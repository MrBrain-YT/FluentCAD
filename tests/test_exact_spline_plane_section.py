"""Exact spline/plane native branches clipped by both finite supports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_spline_plane_section import (
    EXACT_AFFINE_FACE_PAIR, EXACT_SPLINE_FACE_PAIR_ARCHIVE, EXACT_WEIGHTED_FACE_PAIR, exact_plane_spline_face_pair,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, same_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
from test_spline_iso_vector import patch
from test_spline_projection_openings import with_openings
from test_weighted_spline_projection import weighted_patch
from test_exact_opened_spline_section import _WINDOWS


def finite_plane(*, z0=-1., z1=4., x0=0., x1=6., skew=.0, y=3.):
    return cad.Face(cad.Wire.make_polygon(
        [(x0, y, z0), (x1, y, z0 + skew), (x1, y, z1), (x0, y, z1)], close=True))


def exact_pair_fixture(weighted=True):
    top = with_openings(weighted_patch(knots=True) if weighted else patch(False), _WINDOWS)
    first = _frozen(cad.Solid.extrude(top, (0., 0., -3.)))
    second = _frozen(cad.Solid.extrude(finite_plane(), (0., .6, 0.)))
    datum = Feature.create('Section sketch frame', 'datum_plane', {'origin': [0., 0., 7.]})
    dest = Feature.create('Native pair section results', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([first, second, datum, dest])
    faces = graph.results[first.id].faces()
    cap = max((i for i, face in enumerate(faces) if face.geom_type == top.geom_type), key=lambda i: faces[i].center().Z)
    blade = next(i for i, face in enumerate(graph.results[second.id].faces())
                 if face.geom_type == cad.GeomType.PLANE and abs(face.center().Y - 3.) < 1.e-9)
    return graph, first, second, dest, cap, blade


class ExactSplinePlaneSectionTest(unittest.TestCase):
    def assert_end_ranges(self, parts, windows, surface, plane):
        self.assertEqual(len(parts), len(windows))
        ranges = sorted((min(part.position_at(0.).X, part.position_at(1.).X),
                         max(part.position_at(0.).X, part.position_at(1.).X)) for part in parts)
        for actual, expected in zip(ranges, windows, strict=True):
            for x, y in zip(actual, expected, strict=True):
                self.assertAlmostEqual(x, y, places=7)
        for part in parts:
            self.assertTrue(part.is_valid)
            self.assertFalse(part.is_closed)
            for i in range(17):
                witness = cad.Vertex(*part.position_at(i/16.))
                self.assertLess(witness.distance_to(surface), 2.e-7)
                self.assertLess(witness.distance_to(plane), 2.e-7)

    def test_native_section_honors_both_trim_windows_and_support_order(self):
        for weighted, target in ((False, with_openings(patch(True), _WINDOWS)),
                                 (True, with_openings(weighted_patch(knots=True), _WINDOWS))):
            with self.subTest(weighted=weighted):
                prior = _brep(target)
                cutter = finite_plane(x0=2.15, x1=3.95)
                parts = exact_plane_spline_face_pair(target, cutter, weighted=weighted)
                self.assert_end_ranges(parts, ((2.15, 2.4), (2.64, 3.36), (3.72, 3.95)), target, cutter)
                reverse = exact_plane_spline_face_pair(cutter, target, weighted=weighted)
                for edge in parts:
                    witness = edge.position_at(0.)
                    sibling = min(reverse, key=lambda p: (p.position_at(1.) - witness).length)
                    self.assertLess((sibling.position_at(1.) - witness).length, 2.e-7)
                self.assertEqual(_brep(target), prior)

    def test_oblique_convex_cutter_boundary_clips_a_branch_at_its_exact_native_root(self):
        target = with_openings(weighted_patch(knots=True), _WINDOWS)
        cutter = finite_plane(z0=1.5, z1=2.4, skew=.20)
        independent = BRepAdaptor_Surface(target.wrapped, True)
        low, high = 2.8, 3.3
        for _ in range(55):
            mid = (low+high)*.5
            if independent.Value(mid/6., .5).Z() < 1.5+.2*mid/6.:
                low = mid
            else:
                high = mid
        bound = (low+high)*.5
        parts = exact_plane_spline_face_pair(target, cutter, weighted=True)
        self.assert_end_ranges(parts, ((bound, 3.36), (3.72, 4.2)), target, cutter)

    def test_rigidly_transformed_pair_keeps_parameter_station_and_rejects_nontransverse_plane(self):
        moved = cad.Location((21., -6., 2.), (17., -32., 24.))
        face = weighted_patch()
        plane = finite_plane(x0=2.15, x1=3.95)
        baseline, = exact_plane_spline_face_pair(face, plane, weighted=True)
        actual, = exact_plane_spline_face_pair(face.moved(moved), plane.moved(moved), weighted=True)
        self.assertLess((actual.position_at(0.)-baseline.moved(moved).position_at(0.)).length, 2.e-7)
        self.assertLess((actual.position_at(1.)-baseline.moved(moved).position_at(1.)).length, 2.e-7)
        with self.assertRaisesRegex(ValueError, 'does not contain'):
            exact_plane_spline_face_pair(face, cad.Face.make_rect(10., 10.).moved(cad.Pos(3., 3., 1.6)), weighted=True)
        with self.assertRaisesRegex(ValueError, 'must cross'):
            exact_plane_spline_face_pair(face, finite_plane(z0=4., z1=6.), weighted=True)
        with self.assertRaisesRegex(ValueError, 'weighted chart is not affine'):
            exact_plane_spline_face_pair(weighted_patch(warped=True), plane, weighted=True)

    def test_exact_face_pair_archive_pins_sources_and_reports_suppressed_support(self):
        for weighted, mode in ((False, EXACT_AFFINE_FACE_PAIR), (True, EXACT_WEIGHTED_FACE_PAIR)):
            with self.subTest(weighted=weighted), TemporaryDirectory() as loc:
                graph, first, second, dest, cap, blade = exact_pair_fixture(weighted)
                link, direct = make_face_pair_intersection(
                    first.id, graph.results[first.id], graph.body_names[first.id], cap,
                    second.id, graph.results[second.id], graph.body_names[second.id], blade, exact_spline=True)
                self.assertEqual(link['direction_mode'], mode)
                self.assertEqual(len(link['section_topology']), 3)
                reverse, _ = make_face_pair_intersection(
                    second.id, graph.results[second.id], graph.body_names[second.id], blade,
                    first.id, graph.results[first.id], graph.body_names[first.id], cap, exact_spline=True)
                self.assertTrue(same_surface_projection(link, reverse))
                graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
                file, downgrade = Path(loc, 'exact-face-pair.fcad'), Path(loc, 'older-header.fcad')
                save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
                with ZipFile(file) as original, ZipFile(downgrade, 'w') as archive:
                    manifest = json.loads(original.read('manifest.json'))
                    self.assertEqual(manifest['version'], EXACT_SPLINE_FACE_PAIR_ARCHIVE)
                    manifest['version'] = 387
                    for member in original.namelist():
                        archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
                with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                    load_snapshot(downgrade)
                restored = load_snapshot(file, include_feature_graph=True)[-1]
                names = tuple(name for name, _ in direct.edges)
                self.assertEqual(tuple(name for name, _ in restored.results[dest.id].linked_edges), names)
                suppressed = restored.with_suppression([second.id], True)
                self.assertEqual(tuple(name for name, _ in suppressed.results[dest.id].linked_edges), names)
                self.assertFalse(lost_projections(suppressed, dest.id))  # deliberately suppressed, not lost
                missing = restored.without_features([second])
                issues = lost_projections(missing, dest.id)
                self.assertEqual([issue.identifier for issue in issues], [link['id']])
                self.assertTrue(issues[0].can_relink)
                self.assertEqual(tuple(name for name, _ in missing.results[dest.id].linked_edges), names)
                restored = suppressed.with_suppression([second.id], False)
                self.assertFalse(lost_projections(restored, dest.id))


class ExactSplinePlaneSectionViewportTest(unittest.TestCase):
    def test_actual_face_pair_picker_can_review_three_exact_native_branches(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, dest, cap, blade = exact_pair_fixture()
        manager, _ = SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(dispose_viewport_test_widget, panel)

        def choose(kind, title, *, allowed):
            item = second.id if title == 'Choose the Second Solid' else first.id
            self.assertIn(item, allowed)
            return item

        owner.show_sketch_modifier_panel = show
        owner.choose_sketch_link_source = choose
        status = []
        owner.report_status = status.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True), status)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        checkbox = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpline')
        self.assertIsNotNone(checkbox)
        checkbox.setChecked(True)
        wrong_support = next(i for i, face in enumerate(graph.results[first.id].faces())
                           if face.geom_type == cad.GeomType.EXTRUSION)
        session._picked_source = lambda: wrong_support
        manager._on_click()
        self.assertIsNone(session.source)
        self.assertTrue(session.source_actor.GetPickable())
        self.assertFalse(session.target_actor.GetPickable())
        session._picked_source = lambda: cap
        session._picked_target = lambda: blade
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows), 3)
        self.assertEqual(session.preview_link['direction_mode'], EXACT_WEIGHTED_FACE_PAIR)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.apply_button.click()
        result = manager.history_edit_graph
        self.assertEqual(len(result.results[dest.id].linked_edges), 3)
        self.assertEqual(len(result.feature_step(dest.id).parameters['links']), 1)

    def test_exact_picker_rejects_incompatible_second_face_without_discarding_valid_review(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, spline, plane, dest, cap, blade = exact_pair_fixture()
        manager, _ = SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(dispose_viewport_test_widget, panel)

        def choose(kind, title, *, allowed):
            item = spline.id if title == 'Choose the Second Solid' else plane.id
            self.assertIn(item, allowed)
            return item

        owner.show_sketch_modifier_panel = show
        owner.choose_sketch_link_source = choose
        statuses = []
        owner.report_status = statuses.append
        manager.status_callback = statuses.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True), statuses)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpline').setChecked(True)
        session._picked_source = lambda: blade
        wrong = next(i for i, face in enumerate(graph.results[spline.id].faces()) if face.geom_type == cad.GeomType.EXTRUSION)
        session._picked_target = lambda: wrong
        manager._on_click()
        manager._on_click()
        self.assertIsNone(session.face)
        self.assertIn('one planar face and one compatible native spline face', statuses[-1])
        session._picked_target = lambda: cap
        manager._on_click()
        self.assertEqual(session.face, cap)
        self.assertEqual(len(session.review_rows), 3)
        prior = session.preview_link.copy()
        session._picked_target = lambda: wrong
        manager._on_click()
        self.assertEqual(session.face, cap)
        self.assertEqual(session.preview_link, prior)
        self.assertEqual(len(session.review_rows), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
