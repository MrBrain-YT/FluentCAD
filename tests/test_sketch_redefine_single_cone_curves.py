"""Stationary single native cone projections on a different earlier receiving datum."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_tilted_closest_paths as reference_fixture
import test_tilted_ellipse_cone_closest as cone_fixture
import test_tilted_ellipse_cone_sector as sector_fixture
import test_tilted_ellipse_cone_single_side as side_fixture
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_redefine_plane import compatible_redefine_face_supports, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


class RedefineSingleConeCurveTest(TestCase):
    assert_same_directed_edges = reference_fixture.RedefineTiltedClosestPathTest.assert_same_directed_edges

    def test_single_native_ellipse_loci_rim_and_generator_stay_world_fixed_on_either_datum(self):
        for create, expected_type, closed in (
                (cone_fixture.design, cad.GeomType.BSPLINE, False),
                (lambda: cone_fixture.design(closed=True), cad.GeomType.BSPLINE, True),
                (lambda: cone_fixture.design(altitude=-18.), cad.GeomType.CIRCLE, False),
                (lambda: cone_fixture.design(closed=True, altitude=26.), cad.GeomType.CIRCLE, True),
                (sector_fixture.design, cad.GeomType.BSPLINE, False),
                (side_fixture.design, cad.GeomType.LINE, False)):
            with self.subTest(kind=expected_type, closed=closed):
                graph, stock, source, receiver, station, raised, later, recipe, geometry = reference_fixture.design(create)
                name, edge = geometry.edges[0]
                self.assertEqual(edge.geom_type, expected_type)
                self.assertEqual(edge.is_closed, closed)
                initial = graph.to_data()
                before = graph.results[receiver.id]
                self.assertEqual(before.reference_section_curves, frozenset())
                self.assertIn(name, before.off_plane_edge_names)
                self.assertFalse(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True))
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, (name,))
                    self.assertFalse(plan.reprojected_links)
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertIn(name, after.off_plane_edge_names)
                    self.assertFalse(after.reference_section_curves)
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(set(feature_dependencies(step)), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                with self.assertRaisesRegex(ValueError, 'earlier'):
                    redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), initial)

    def test_coplanar_candidate_does_not_consume_a_fixed_round_curve_as_a_profile_boundary(self):
        graph, _, _, receiver, _, _, _, _, geometry = reference_fixture.design(
            lambda: cone_fixture.design(closed=True, altitude=26.))
        _, rim = geometry.edges[0]
        self.assertTrue(rim.is_closed)
        center = rim.arc_center
        datum = Feature.create('Плоскость самого края конуса', 'datum_plane', {'origin': [7., 8., center.Z]})
        position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
        graph = graph.inserting(position, [datum])
        before = graph.to_data()
        self.assertFalse(graph.results[receiver.id].reference_section_curves)
        with self.assertRaisesRegex(ValueError, 'fixed 3D curve into a planar profile boundary'):
            redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_reopened_single_quartic_cannot_treat_cached_curve_as_live_after_scope_change(self):
        graph, _, _, receiver, station, raised, _, _, _ = reference_fixture.design(cone_fixture.design)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Fixed exact single conical quartic.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        params = dict(reopened.parameters)
        reopened.set_parameters({**params, 'altitude': -18.})
        invalid = reopened.to_data()
        self.assertTrue(reopened.link_issues[receiver.id])
        with self.assertRaisesRegex(ValueError, 'Resolve the lost projections'):
            redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(reopened.to_data(), invalid)
        reopened.set_parameters(params)
        renewed = redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(renewed.graph.results[receiver.id].linked_edges,
                                        graph.results[receiver.id].linked_edges)

    def test_native_russian_review_explicitly_reports_stationary_single_curve(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, station, _, _, _, exact = reference_fixture.design(cone_fixture.design)
        from UI.main.shell_language import ShellLanguage
        from types import SimpleNamespace
        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language = ShellLanguage(SimpleNamespace(window=host))
        language.locale = 'Russian'
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, parent=host, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        baseline = graph.to_data()
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
        self.assertIsNotNone(dialog.plan, dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(), baseline)
