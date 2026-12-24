"""Re-entrant Move Faces on a real previously tilted extrusion end."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS, review_prismatic_end_motions
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture
from test_move_prismatic_ends import cap_index, end_faces, move, pierced_stock
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


def _index(shape, face):
    index, = [i for i, candidate in enumerate(shape.faces()) if candidate.is_same(face)]
    return index


def _tilted(shape, *, sense=1, angle=12.):
    return review_prismatic_end_motions(shape, [
        move(cap_index(shape, sense), rotate=(0., angle, 0.), pivot=(8., 6., 10. if sense == 1 else 0.)),
    ])[0]


class InclinedEndGeometryTest(unittest.TestCase):
    def assert_bore(self, shape):
        bottom, top = end_faces(shape)
        self.assertEqual(len(bottom.inner_wires()), 1)
        self.assertEqual(len(top.inner_wires()), 1)
        self.assertFalse(shape.is_inside((4., 5., 5.)))
        self.assertTrue(shape.is_inside((8., 6., 5.)))
        wall, = [face for face in shape.faces() if face.geom_type == cad.GeomType.CYLINDER]
        diameter = math.pi*1.7**2
        for cap in (bottom, top):
            self.assertAlmostEqual(
                cad.Face(cap.inner_wires()[0]).area * abs(cap.normal_at().Z), diameter, places=6)
        self.assertTrue(wall.is_valid)

    def test_move_already_inclined_top_matches_one_combined_exact_motion(self):
        stock = pierced_stock()
        source = _tilted(stock)
        bottom, top = end_faces(source)
        vertical = 2.
        second, owners = review_prismatic_end_motions(source, [
            move(_index(source, top), translate=(0., 0., vertical), rotate=(0., -5., 0.), pivot=(8., 6., 10.)),
        ])
        combined, _ = review_prismatic_end_motions(stock, [
            move(cap_index(stock, 1), translate=(0., 0., vertical), rotate=(0., 7., 0.), pivot=(8., 6., 10.)),
        ])
        self.assertEqual(owners, (0,))
        self.assertAlmostEqual(second.volume, combined.volume, places=6)
        self.assertAlmostEqual(end_faces(second)[1].normal_at().Z, math.cos(math.radians(7.)), places=9)
        self.assertAlmostEqual(end_faces(second)[0].area, bottom.area, places=8)
        self.assert_bore(second)

    def test_original_perpendicular_footprint_can_be_the_upper_end(self):
        stock = pierced_stock()
        source = _tilted(stock, sense=-1, angle=9.)
        bottom, top = end_faces(source)
        output, owners = review_prismatic_end_motions(source, [
            move(_index(source, bottom), translate=(0., 0., -2.), rotate=(0., 3., 0.), pivot=(8., 6., 0.)),
        ])
        combined, _ = review_prismatic_end_motions(stock, [
            move(cap_index(stock, -1), translate=(0., 0., -2.), rotate=(0., 12., 0.), pivot=(8., 6., 0.)),
        ])
        self.assertEqual(owners, (0,))
        self.assertAlmostEqual(output.volume, combined.volume, places=6)
        self.assertAlmostEqual(end_faces(output)[0].normal_at().Z, -math.cos(math.radians(12.)))
        self.assertAlmostEqual(end_faces(output)[1].area, top.area)
        self.assert_bore(output)

    def test_move_both_ends_against_original_not_in_iteration_order(self):
        stock = pierced_stock()
        source = _tilted(stock, angle=10.)
        bottom, top = end_faces(source)
        motions = [
            move(_index(source, bottom), translate=(0., 0., -1.), rotate=(-4., 0., 0.), pivot=(8., 6., 0.)),
            move(_index(source, top), translate=(0., 0., 2.), rotate=(0., 4., 0.), pivot=(8., 6., 10.)),
        ]
        output, _ = review_prismatic_end_motions(source, motions)
        reverse, _ = review_prismatic_end_motions(source, motions[::-1])
        self.assertAlmostEqual(output.volume, reverse.volume, places=7)
        self.assertAlmostEqual(end_faces(output)[0].normal_at().Z, -math.cos(math.radians(4.)))
        self.assertAlmostEqual(end_faces(output)[1].normal_at().Z, math.cos(math.radians(14.)))
        self.assert_bore(output)
        self.assert_bore(reverse)

    def test_unproved_stock_and_top_plane_crossing_are_not_accepted(self):
        source = _tilted(pierced_stock())
        bottom, top = end_faces(source)
        with self.assertRaisesRegex(ValueError, 'cross or touch'):
            review_prismatic_end_motions(source, [move(_index(source, top), translate=(0., 0., -10.))])
        pocket = cad.Solid.make_cylinder(1.2, 1.8, cad.Plane((11., 6., 0.)))
        interrupted = source.cut(pocket)
        broken_top = end_faces(interrupted)[-1]
        with self.assertRaises(ValueError):
            review_prismatic_end_motions(interrupted, [
                move(_index(interrupted, broken_top), translate=(0., 0., 1.)),
            ])
        stock = pierced_stock()
        steep, _ = review_prismatic_end_motions(stock, [
            move(cap_index(stock, -1), rotate=(0., 45., 0.), pivot=(8., 6., 0.)),
            move(cap_index(stock, 1), rotate=(0., 45., 0.), pivot=(8., 6., 10.)),
        ])
        # These end planes do not intersect within the solid, but the
        # lower maximum station is above the upper minimum station.
        self.assertAlmostEqual(steep.volume, stock.volume, places=6)
        with self.assertRaises(ValueError):
            review_prismatic_end_motions(steep, [
                move(_index(steep, end_faces(steep)[-1]), translate=(0., 0., 1.)),
            ])
        self.assertAlmostEqual(end_faces(source)[0].center().Z, 0.)


def _first_graph():
    root = _frozen(pierced_stock())
    graph = FeatureGraph([root], {'turn': 12., 'lift': 2.})
    first_shape = graph.latest_solid
    first = Feature.create('Tilt original upper end', 'move_planar_faces', {
        **record(first_shape, root.id, graph.body_names[root.id],
                 FaceMotion((cap_index(first_shape, 1),), (0., 0., 0.), (0., 'turn', 0.), (8., 6., 10.))),
        MOVE_PRISMATIC_ENDS: True,
    }, root.id)
    return graph.inserting(1, [first]), first


class ReentrantEndHistoryTest(unittest.TestCase):
    def test_named_dependency_and_archive_replay_a_second_distinct_operation(self):
        graph, first = _first_graph()
        source = graph.latest_solid
        bottom, top = end_faces(source)
        rows = [record(source, first.id, graph.body_names[first.id], motion) for motion in (
            FaceMotion((_index(source, bottom),), (0., 0., -1.), (0., 0., 0.), (8., 6., 0.)),
            FaceMotion((_index(source, top),), (0., 0., 'lift'), (0., -4., 0.), (8., 6., 10.)),
        )]
        second = Feature.create('Second end-plane operation', 'move_planar_faces',
                                {MOVE_FACE_GROUPS: rows, MOVE_PRISMATIC_ENDS: True}, first.id)
        graph = graph.inserting(2, [second])
        self.assertEqual(graph.body_names[second.id], graph.body_names[first.id])
        self.assertAlmostEqual(end_faces(graph.latest_solid)[1].normal_at().Z, math.cos(math.radians(8.)))
        baseline = graph.latest_solid.volume
        graph.set_parameters({'turn': 12., 'lift': 4.})
        area = 16.*12. - math.pi*1.7**2
        self.assertAlmostEqual(graph.latest_solid.volume - baseline, 2.*area, places=6)
        with self.assertRaises(RebuildError):
            graph.replacing(replace(second, parameters={
                **second.parameters, MOVE_FACE_GROUPS: [rows[0], {**rows[1], 'translation': [0., 0., -20.]}],
            }))
        with TemporaryDirectory() as work:
            path = Path(work, 'Repeated inclined end.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(opened.body_names[second.id], graph.body_names[second.id])
            self.assertAlmostEqual(opened.latest_solid.volume, graph.latest_solid.volume, places=7)


class ReentrantEndViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_pick_prior_tilted_end_preview_commit_and_undo_to_first_tilt(self):
        owner, manager = self.owner, self.owner.action_manager
        graph, first = _first_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.prismatic_ends.setChecked(True)
        top = end_faces(dialog.source)[1]
        with patch.object(manager, '_get_face_under_mouse', return_value=(_index(dialog.source, top), None)):
            dialog.scene_click()
        dialog.motion['translation'][2].setValue(2.)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(dialog.feature.input_id, first.id)
        self.assertAlmostEqual(end_faces(dialog.result_shape)[1].normal_at().Z, top.normal_at().Z)
        dialog.ok.click()
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
