"""Model-space detached points remain fixed; independent planar points move with the sketch."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_tilted_closest_paths as reference_fixture
import test_tilted_ellipse_cone_corner_point as point_fixture
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.sketch_links import LinkedSketchGeometry, freeze_sketch_geometry
from UI.model.sketch_lost_projections import detach_sketch_links
from UI.model.sketch_redefine_plane import compatible_redefine_face_supports, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, planar=True):
    graph, _, _, receiver, station, raised, _, recipe, exact = reference_fixture.design(point_fixture.design)
    native_point, = exact.points
    plane = graph.results[receiver.id].plane
    local_point = (13., -1.75, 0.)
    if planar:
        step = graph.feature_step(receiver.id)
        point = plane.from_local_coords(local_point)
        saved = freeze_sketch_geometry(LinkedSketchGeometry((), (point,)), plane)
        graph.edit(receiver.id, parameters={**step.parameters, 'detached_links': [{'id': 'local-point', 'geometry': saved}]})
    graph = detach_sketch_links(graph, receiver.id, (recipe['id'],))
    return graph, receiver, station, raised, native_point, local_point, recipe['id']


class RedefineDetachedWorldPointTest(TestCase):
    def test_exact_world_point_stays_while_planar_companion_and_profile_follow_receiver_datum(self):
        graph, receiver, station, raised, world, local, identifier = design()
        baseline = graph.to_data()
        self.assertFalse(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True))
        before = graph.results[receiver.id]
        local_before, world_before = before.detached_points
        self.assertLess((world_before-world).length, 2.e-8)
        self.assertLess((local_before-before.plane.from_local_coords(local)).length, 2.e-8)
        record = graph.feature_step(receiver.id).parameters['detached_links']
        for target in (station, raised):
            plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
            after = plan.graph.results[receiver.id]
            self.assertEqual(plan.fixed_detached_points, (identifier,))
            self.assertFalse(plan.fixed_live_points)
            self.assertFalse(after.linked_points)
            self.assertEqual(after.profile_keys, before.profile_keys)
            self.assertEqual(plan.graph.feature_step(receiver.id).parameters['detached_links'], record)
            next_local, next_world = after.detached_points
            self.assertLess((next_world-world_before).length, 2.e-8)
            self.assertLess((next_local-after.plane.from_local_coords(local)).length, 2.e-8)
            self.assertGreater((next_local-local_before).length, 1.)
            self.assertFalse(after.detached_edges)
        self.assertEqual(graph.to_data(), baseline)

    def test_world_point_reopens_on_second_receiver_plane_without_any_source_dependency(self):
        graph, receiver, station, raised, world, _, identifier = design(planar=False)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Detached exact world point after rebase.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        step = reopened.feature_step(receiver.id)
        self.assertEqual(step.input_id, station.id)
        self.assertFalse(step.parameters.get('links'))
        self.assertEqual(step.parameters['detached_links'][0]['geometry']['space'], 'model')
        revised = redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(revised.fixed_detached_points, (identifier,))
        point, = revised.graph.results[receiver.id].detached_points
        self.assertLess((point-world).length, 2.e-8)

    def test_russian_native_review_distinguishes_detached_point_and_cancel_is_nonmutating(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, station, _, _, _, identifier = design()
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        language = ShellLanguage(SimpleNamespace(window=window))
        language.locale = 'Russian'
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, parent=window, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        before = graph.to_data()
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
        self.assertIsNotNone(dialog.plan, dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_detached_points, (identifier,))
        self.assertIn('Независимые 3D-точки останутся', dialog.review_label.text())
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        self.assertEqual(graph.to_data(), before)
