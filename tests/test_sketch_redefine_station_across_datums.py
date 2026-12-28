"""Exact paired sketches can cross just an auditable run of independent datum planes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_AFFINE_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_redefine_exact_station_pair as exact
import test_sketch_redefine_tracked_two_sketch_pair as tracked
from test_sketch_planar_datum_projection import point_params


def independent_planes(graph, *, tilted=False):
    first = Feature.create('First intermediate datum', 'datum_plane', {'origin': [2., 0., 'level + 2 mm']})
    second = Feature.create('Second intermediate datum', 'datum_plane', {
        'origin': [0., 3., 13.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    data = {'origin': [1., 3., 'target_level']}
    if tilted:
        data.update(normal=[0., 1., 1.], x_dir=[1., 0., 0.])
    following = Feature.create('Destination datum', 'datum_plane', data)
    graph.set_parameters({**graph.parameters, 'target_level': '10 mm', 'level': '16 mm'})
    return graph.inserting(len(graph.features), [first, second, following]), first, second, following


def frame(graph, datum):
    obj = graph.results[datum.id]
    return tuple(tuple(getattr(obj, field)) for field in ('origin', 'x_dir', 'y_dir', 'z_dir'))


class RedefineStationAcrossDatumsTest(TestCase):
    def test_exact_receiver_moves_one_datum_across_two_roots_and_round_trips(self):
        graph, source, other, receiver, _, _ = exact.receive(EXACT_AFFINE_SKETCH_SECTION)
        graph, first, second, target = independent_planes(graph)
        baseline = graph.to_data()
        choices = compatible_redefine_later_datums(graph, receiver.id, allow_reorient=True)
        self.assertEqual([p.identifier for p in choices], [first.id, second.id, target.id])
        plan = redefine_sketch_plane_from_later_datum(graph, receiver.id, target.id)
        result = plan.graph
        self.assertEqual(plan.advanced_datum.affected_ids, (receiver.id, first.id, second.id, target.id))
        self.assertEqual(plan.advanced_datum.old_position - plan.advanced_datum.new_position, 3)
        self.assertEqual([step.id for step in result.features[-4:]], [target.id, receiver.id, first.id, second.id])
        self.assertEqual(result.feature_step(receiver.id).input_id, target.id)
        self.assertEqual(result.feature_step(receiver.id).parameters['links'], graph.feature_step(receiver.id).parameters['links'])
        for datum in (first, second, target):
            self.assertEqual(frame(graph, datum), frame(result, datum))
            self.assertEqual(graph.feature_step(datum.id), result.feature_step(datum.id))
        for sketch in (source, other):
            self.assertEqual(graph.feature_step(sketch.id), result.feature_step(sketch.id))
        exact.RedefineExactStationPairTest.assert_same_section(self, graph.results[receiver.id], result.results[receiver.id])
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            path = Path(work) / 'Independent sequence.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.to_data())
        reopened.set_parameters({**reopened.parameters, 'level': '18 mm', 'target_level': '12 mm'})
        self.assertEqual(frame(reopened, first)[0][2], 20.)
        self.assertEqual(frame(reopened, second), frame(result, second))
        self.assertFalse(lost_projections(reopened, receiver.id))
        exact.RedefineExactStationPairTest.assert_same_section(self, result.results[receiver.id], reopened.results[receiver.id])

    def test_crossing_other_datum_type_suppressed_or_protected_plane_is_refused_without_edit(self):
        for blocker in ('point', 'inactive', 'protected'):
            graph, _, _, receiver, _, _ = tracked.receive()
            graph, first, second, target = independent_planes(graph)
            if blocker == 'point':
                point = Feature.create('Unreviewed intervening construction point', 'datum_point', point_params(0., 1., 4.))
                graph = graph.inserting(len(graph.features) - 1, [point])
            elif blocker == 'inactive':
                graph = graph.with_suppression([second.id], True)
            protected = (second.id,) if blocker == 'protected' else ()
            baseline = graph.to_data()
            choices = compatible_redefine_later_datums(graph, receiver.id, protected_ids=protected)
            self.assertIn(first.id, [item.identifier for item in choices])
            self.assertNotIn(target.id, [item.identifier for item in choices])
            with self.subTest(blocker=blocker), self.assertRaisesRegex(
                    ValueError, 'active independent datum planes|Timeline group'):
                redefine_sketch_plane_from_later_datum(graph, receiver.id, target.id, protected_ids=protected)
            self.assertEqual(graph.to_data(), baseline)

    def test_heavily_separated_root_datum_is_not_offered_or_advanced(self):
        graph, _, _, receiver, _, _ = tracked.receive()
        datums = [Feature.create(f'Plane {i}', 'datum_plane', {'origin': [0., 0., 10. + i]}) for i in range(9)]
        graph = graph.inserting(len(graph.features), datums)
        before = graph.to_data()
        self.assertEqual([p.identifier for p in compatible_redefine_later_datums(graph, receiver.id)],
                         [item.id for item in datums[:8]])
        with self.assertRaisesRegex(ValueError, 'eight Timeline steps'):
            redefine_sketch_plane_from_later_datum(graph, receiver.id, datums[-1].id)
        self.assertEqual(graph.to_data(), before)

    def test_dialog_tracks_tilted_destination_beyond_two_datums_and_cancel_is_atomic(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked.receive()
        graph, first, second, target = independent_planes(graph, tilted=True)
        before = graph.to_data()
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        dialog.use_later.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(target.id)
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertEqual(dialog.plan.advanced_datum.affected_ids, (receiver.id, first.id, second.id, target.id))
        self.assertAlmostEqual(dialog.plan.tilt, 45.)
        tracked.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)
