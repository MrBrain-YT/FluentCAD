"""Bind the receiver to an earlier planar face without retargeting the two source sketches."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_REDUCED_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, redefine_sketch_plane_from_face,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_redefine_exact_station_pair as exact_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


def with_stock(graph, kind='box'):
    stock = Feature.create('Earlier face stock', 'primitive', {
        'type': kind, 'dimensions': [12., 10., 5.] if kind == 'box' else [6., 5.],
    })
    placement = Feature.create('Independent stock translation', 'move', {
        'translation': [30., 0., 8.],
    }, stock.id)
    future = Feature.create('Later unrelated body', 'primitive', {
        'type': 'box', 'dimensions': [3., 4., 6.],
    })
    graph = graph.inserting(len(graph.features)-1, [stock, placement])
    graph = graph.inserting(len(graph.features), [future])
    return graph, placement, future


def face_in_direction(graph, body, direction):
    return next(index for index, face in enumerate(graph.results[body.id].faces())
                if face.geom_type == cad.GeomType.PLANE
                and face.normal_at().dot(cad.Vector(direction)) > .9999)


class RedefineStationToFaceTest(TestCase):
    def test_exact_section_and_its_sources_stay_while_pinned_face_follows_stock(self):
        graph, first, second, receiver, _, _ = exact_fixture.receive(EXACT_REDUCED_SKETCH_SECTION)
        graph, stock, later = with_stock(graph)
        before = graph.to_data()
        choose = face_in_direction(graph, stock, (0., 0., 1.))
        options = compatible_redefine_face_supports(graph, receiver.id)
        self.assertIn((stock.id, choose), {(item.source_id, item.index) for item in options})
        self.assertTrue(all(item.source_id != later.id for item in options))
        plan = redefine_sketch_plane_from_face(graph, receiver.id, stock.id, choose)
        candidate = plan.graph
        moved = candidate.results[receiver.id]
        support = candidate.feature_step(candidate.feature_step(receiver.id).input_id)
        reference = support.parameters['face']
        self.assertEqual(support.input_id, stock.id)
        self.assertEqual(reference['version'], 3)
        self.assertTrue(reference['body_frame'])
        self.assertFalse(reference['track_survivors'])
        self.assertEqual(resolve_reference(reference, candidate.results[stock.id], stock.id,
                                           body_names=candidate.body_names[stock.id]), choose)
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, graph.results[receiver.id], moved)
        for item in (first, second, later):
            self.assertEqual(candidate.feature_step(item.id), graph.feature_step(item.id))
        self.assertEqual(candidate.feature_step(receiver.id).parameters['links'],
                         graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(graph.to_data(), before)

        with TemporaryDirectory() as work:
            path = Path(work)/'Station with pinned face.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), candidate.to_data())
        opened.edit(stock.id, parameters={'translation': [30., 0., 11.]})
        result = opened.results[receiver.id]
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertAlmostEqual(result.plane.origin.Z - moved.plane.origin.Z, 3., places=8)
        self.assertAlmostEqual(result.profiles[0].center().Z - moved.profiles[0].center().Z, 3., places=8)
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, moved, result)

    def test_tracked_branches_on_side_face_keep_direction_and_reject_a_future_body(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, stock, later = with_stock(graph)
        choose = face_in_direction(graph, stock, (1., 0., 0.))
        before = graph.to_data()
        self.assertNotIn(choose, {item.index for item in compatible_redefine_face_supports(graph, receiver.id)})
        for source, index, error in (
                (later, 0, 'evaluated before this sketch'),
                (stock, True, 'evaluated before this sketch'),
                (stock, choose, 'allow rotated or tilted supports')):
            with self.subTest(source=source.name, index=index), self.assertRaisesRegex(ValueError, error):
                redefine_sketch_plane_from_face(graph, receiver.id, source.id, index)
        plan = redefine_sketch_plane_from_face(graph, receiver.id, stock.id, choose, allow_reorient=True)
        self.assertAlmostEqual(plan.tilt, 90.)
        self.assertEqual(tuple(plan.graph.results[receiver.id].plane.z_dir), (1., 0., 0.))
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], plan.graph.results[receiver.id])
        self.assertEqual(graph.to_data(), before)

    def test_curved_face_cannot_create_a_support_for_a_live_pair(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, stock, _ = with_stock(graph, 'cylinder')
        choose = next(index for index, face in enumerate(graph.results[stock.id].faces())
                      if face.geom_type == cad.GeomType.CYLINDER)
        self.assertNotIn(choose, {item.index for item in compatible_redefine_face_supports(
            graph, receiver.id, allow_reorient=True)})
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'nondegenerate planar face'):
            redefine_sketch_plane_from_face(graph, receiver.id, stock.id, choose, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_face_review_is_available_to_the_dialog_and_previews_without_writing(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, stock, _ = with_stock(graph)
        choose = face_in_direction(graph, stock, (0., 0., 1.))
        baseline = graph.to_data()
        snapshots = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, preview=snapshots.append)
        self.addCleanup(dialog.deleteLater)
        dialog.use_face.setChecked(True)
        option = dialog.plane.findData(f'face:{stock.id}:{choose}')
        self.assertGreaterEqual(option, 0)
        dialog.plane.setCurrentIndex(option)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(snapshots[-1], dialog.plan)
        self.assertEqual(dialog.plan.support_face.index, choose)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(snapshots[-1])
        self.assertEqual(graph.to_data(), baseline)

    def test_a_matching_body_face_does_not_offer_a_rebind_for_lost_tracked_branches(self):
        graph, _, second, receiver, _, _ = tracked_fixture.receive()
        graph, stock, _ = with_stock(graph)
        feature = graph.feature_step(second.id)
        graph.edit(second.id, parameters={
            **feature.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]},
        })
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 2)
        choose = face_in_direction(graph, stock, (0., 0., 1.))
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_face(graph, receiver.id, stock.id, choose, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
