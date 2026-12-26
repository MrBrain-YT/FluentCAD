"""Earlier receiver datums retain one exact cylindrical ellipse or rim as a 3D reference."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_tilted_closest_paths as reference_fixture
import test_tilted_ellipse_cylinder_closest as interior_fixture
import test_tilted_ellipse_cylinder_sector as sector_fixture
import test_tilted_ellipse_single_cylinder_rim as rim_fixture
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_face_supports, redefine_sketch_plane
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, TILTED_ELLIPSE_UPPER_RIM_CLOSEST,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def closed_fixture():
    graph, stock, sketch, receiver, key, index = interior_fixture.design()
    params = sketch.parameters
    entity, = params['entities']
    closed = {name: value for name, value in entity.items() if name not in ('start_angle', 'end_angle')}
    closed['is_closed'] = True
    graph.edit(sketch.id, parameters={**params, 'entities': [closed]})
    return graph, stock, sketch, receiver, key, index


class RedefineSingleCylinderCurveTest(TestCase):
    assert_same_directed_edges = reference_fixture.RedefineTiltedClosestPathTest.assert_same_directed_edges

    def test_complete_open_closed_sector_and_rim_keep_actual_names_kind_orientation_and_profile(self):
        for create, mode, native, closed in (
                (interior_fixture.design, TILTED_ELLIPSE_CYLINDER_CLOSEST, cad.GeomType.ELLIPSE, False),
                (closed_fixture, TILTED_ELLIPSE_CYLINDER_CLOSEST, cad.GeomType.ELLIPSE, True),
                (sector_fixture.fixture, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, cad.GeomType.ELLIPSE, False),
                (rim_fixture.fixture, TILTED_ELLIPSE_UPPER_RIM_CLOSEST, cad.GeomType.CIRCLE, False)):
            with self.subTest(mode=mode, closed=closed):
                graph, _, _, receiver, station, raised, _, link, exact = reference_fixture.design(create)
                before = graph.results[receiver.id]
                self.assertEqual(link['direction_mode'], mode)
                name, edge = exact.edges[0]
                self.assertEqual(name.rsplit(':', 1)[1], 'arc' if native == cad.GeomType.CIRCLE else 'line')
                self.assertEqual(edge.geom_type, native)
                self.assertEqual(edge.is_closed, closed)
                self.assertIn(name, before.off_plane_edge_names)
                self.assertFalse(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True))
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, (name,))
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertIn(name, after.off_plane_edge_names)
                    self.assertFalse(after.reference_section_curves)

    def test_saved_sector_arc_cannot_rebase_from_the_last_good_cache_after_angle_changes(self):
        graph, _, _, receiver, station, raised, _, _, geometry = reference_fixture.design(sector_fixture.fixture)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Fixed cylindrical sector ellipse.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'start': 17.})
        self.assertTrue(opened.link_issues[receiver.id])
        baseline = opened.to_data()
        self.assert_same_directed_edges(geometry.edges, opened.results[receiver.id].linked_edges)
        with self.assertRaisesRegex(ValueError, 'Resolve the lost projections'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), baseline)
        opened.set_parameters(params)
        renewed = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(geometry.edges, renewed.graph.results[receiver.id].linked_edges)

    def test_native_russian_review_of_a_single_cylindrical_rim_preserves_curve_on_cancel(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, station, _, _, _, geometry = reference_fixture.design(rim_fixture.fixture)
        from UI.main.shell_language import ShellLanguage
        from types import SimpleNamespace
        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language = ShellLanguage(SimpleNamespace(window=host))
        language.locale = 'Russian'
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, parent=host, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        initial = graph.to_data()
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
        self.assertIsNotNone(dialog.plan, dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_live_curves, (geometry.edges[0][0],))
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(), initial)
