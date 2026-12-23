"""Exact trim events separate all native line-curtain branches."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_spline_section import exact_opened_line_curtain_section
from UI.model.exact_spline_section_openings import EXACT_OPENED_CURTAIN_ARCHIVE, EXACT_OPENED_WEIGHTED_CURTAIN
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_conic_spline_vector_projection import ellipse_features
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_spline_iso_vector import patch
from test_spline_projection_openings import with_native_conic_hole, with_native_polygon_hole, with_openings
from test_weighted_spline_projection import weighted_patch
from test_zz_split_face_projected_edges import start_line


_WINDOWS = ((.40, .44, .47, .53), (.56, .62, .46, .54))


def opened_section_fixture():
    graph, root, plane, _, cap = ellipse_features(with_openings(weighted_patch(knots=True), _WINDOWS))
    cutter = start_line(plane, [(1., 3.), (5., 3.)])
    graph = graph.inserting(len(graph.features), [cutter])
    return graph, root, plane, cutter, cap


class ExactOpenedSplineSectionTest(unittest.TestCase):
    def assert_intervals(self, parts, windows, face, expected_y):
        self.assertEqual(len(parts), len(windows))
        surface = BRepAdaptor_Surface(face.wrapped, True)
        for part, (left, right) in zip(parts, windows, strict=True):
            self.assertTrue(part.is_valid)
            self.assertFalse(part.is_closed)
            self.assertAlmostEqual(part.position_at(0.).X, 6.*left, places=7)
            self.assertAlmostEqual(part.position_at(1.).X, 6.*right, places=7)
            for i in range(11):
                u = left+(right-left)*i/10.
                expected = surface.Value(u, expected_y)
                self.assertLess(part.distance_to(cad.Vertex(*expected.Coord())), 2.e-7)

    def test_two_independent_uv_windows_split_native_trace_into_three_oriented_branches(self):
        for weighted, face in ((False, with_openings(patch(True), _WINDOWS)),
                               (True, with_openings(weighted_patch(knots=True), _WINDOWS))):
            with self.subTest(weighted=weighted):
                prior = _brep(face)
                seed = cad.Edge.make_line((1., 3., 5.), (5., 3., 5.))
                sections = exact_opened_line_curtain_section(seed, (0., 0., 1.), face, weighted=weighted)
                self.assert_intervals(sections, ((.3, .40), (.44, .56), (.62, .7)), face, .5)
                reverse = exact_opened_line_curtain_section(seed.reversed(), (0., 0., -1.), face, weighted=weighted)
                self.assert_intervals(reverse, ((.7, .62), (.56, .44), (.40, .3)), face, .5)
                self.assertEqual(_brep(face), prior)

    def test_rotated_elliptical_hole_produces_exact_two_endpoints_without_fitting(self):
        a, b, angle = .12, .064, .43
        face = with_native_conic_hole(weighted_patch(knots=True), radii=(a, b), rotation=angle)
        half = 1. / math.hypot(math.cos(angle)/a, math.sin(angle)/b)
        seed = cad.Edge.make_line((1., 3., 5.), (5., 3., 5.))
        parts = exact_opened_line_curtain_section(seed, (0., 0., 1.), face, weighted=True)
        self.assert_intervals(parts, ((.3, .5-half), (.5+half, .7)), face, .5)
        incident = cad.Edge.make_line((3., 3., 5.), (5., 3., 5.))
        self.assert_intervals(exact_opened_line_curtain_section(incident, (0., 0., 1.), face, weighted=True),
                              ((.5+half, .7),), face, .5)
        # A horizontal line at the ellipse's exact top support station is tangent.
        top = .5 + math.hypot(a*math.sin(angle), b*math.cos(angle))
        tangent = cad.Edge.make_line((1., 6.*top, 5.), (5., 6.*top, 5.))
        with self.assertRaisesRegex(ValueError, 'tangentially'):
            exact_opened_line_curtain_section(tangent, (0., 0., 1.), face, weighted=True)

    def test_concave_hole_has_all_crossings_and_coincidence_is_rejected(self):
        vertices = ((.40, .40), (.60, .40), (.60, .54), (.55, .54),
                    (.55, .47), (.45, .47), (.45, .54), (.40, .54))
        face = with_native_polygon_hole(patch(False), vertices)
        seed = cad.Edge.make_line((1., 3., 5.), (5., 3., 5.))
        parts = exact_opened_line_curtain_section(seed, (0., 0., 1.), face, weighted=False)
        self.assert_intervals(parts, ((.3, .40), (.45, .55), (.60, .7)), face, .5)
        coincident = cad.Edge.make_line((1., 6.*.47, 5.), (5., 6.*.47, 5.))
        with self.assertRaisesRegex(ValueError, 'tangentially touches or follows'):
            exact_opened_line_curtain_section(coincident, (0., 0., 1.), face, weighted=False)

    def test_saved_multi_branch_section_does_not_keep_an_edited_single_branch_as_if_resolved(self):
        graph, root, plane, cutter, cap = opened_section_fixture()
        src = graph.results[cutter.id]
        (name, _), = named_surface_projection_lines(src)
        link, geometry = make_surface_projection(cutter.id, src, name, root.id, graph.latest_solid, cap,
                                                 graph.body_names[root.id], intersection=True, exact_spline_section=True)
        self.assertEqual(link['direction_mode'], EXACT_OPENED_WEIGHTED_CURTAIN)
        self.assertEqual(len(link['section_topology']), 3)
        dest = Feature.create('Three exact branches', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        built = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'opened-section.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), EXACT_OPENED_CURTAIN_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        names = tuple(name for name, _ in geometry.edges)
        self.assertEqual(tuple(name for name, _ in loaded.results[dest.id].linked_edges), names)
        loaded.edit(cutter.id, parameters={**cutter.parameters, 'points': {'0': [1., 3.8], '1': [5., 3.8]}})
        self.assertEqual([issue.identifier for issue in lost_projections(loaded, dest.id)], [link['id']])
        self.assertEqual(tuple(name for name, _ in loaded.results[dest.id].linked_edges), names)
        loaded.edit(cutter.id, parameters=cutter.parameters)
        self.assertFalse(lost_projections(loaded, dest.id))
        self.assertEqual(tuple(name for name, _ in loaded.results[dest.id].linked_edges), names)


class OpenedExactSectionViewportTest(unittest.TestCase):
    def test_exact_section_review_lists_all_three_branches_and_commits_them_atomically(self):
        from unittest.mock import patch as picked

        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, root, plane, cutter, cap = opened_section_fixture()
        dest = Feature.create('Three reviewed branches', 'planar_sketch', {'entities': []}, plane.id)
        graph = graph.inserting(len(graph.features), [dest])
        manager, _ = SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(dispose_viewport_test_widget, panel)

        def choose(kind, _title, *, allowed):
            item = cutter.id if kind == 'sketch_curve' else root.id
            self.assertIn(item, allowed)
            return item

        owner.show_sketch_modifier_panel = show
        owner.choose_sketch_link_source = choose
        status = []
        owner.report_status = status.append
        self.assertTrue(owner.start_sketch_surface_projection(intersection=True), status)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        picker = panel.findChild(QtWidgets.QComboBox, 'sketchIntersectionMode')
        picker.setCurrentIndex(picker.findData('intersection_exact_spline'))
        with picked.object(session, '_picked_source', return_value=next(iter(session.lines))), \
                picked.object(session, '_picked_target', return_value=cap):
            session.apply()
            session.apply()
            self.assertEqual(len(session.review_rows), 3)
            self.assertTrue(all(not row.closed and row.pieces == 1 for row in session.review_rows))
            self.assertEqual(session.preview_link['direction_mode'], EXACT_OPENED_WEIGHTED_CURTAIN)
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            panel.apply_button.click()
        result = manager.history_edit_graph
        self.assertEqual(len(result.results[dest.id].linked_edges), 3)
        self.assertEqual(len(result.feature_step(dest.id).parameters['links']), 1)
