"""Interior-section proofs for previously tilted top and bottom extrusion caps."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS, review_prismatic_end_motions
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture
from test_move_prismatic_ends import cap_index, end_faces, move, pierced_stock
from test_move_prismatic_inclined_stock import _index
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


def _initial_motions(stock):
    return (
        move(cap_index(stock, -1), rotate=(-5., 0., 0.), pivot=(8., 6., 0.)),
        move(cap_index(stock, 1), rotate=(0., 13., 0.), pivot=(8., 6., 10.)),
    )


def _tilted_stock(stock):
    result, _ = review_prismatic_end_motions(stock, _initial_motions(stock))
    return result


class ObliqueSectionGeometryTest(unittest.TestCase):
    def test_two_prior_oblique_caps_can_move_again_without_losing_eccentric_bore(self):
        stock = pierced_stock()
        source = _tilted_stock(stock)
        bottom, top = end_faces(source)
        motions = [
            move(_index(source, top), translate=(0., 0., 2.)),
            move(_index(source, bottom), translate=(0., 0., -1.)),
        ]
        forward, owners = review_prismatic_end_motions(source, motions)
        reverse, reverse_owners = review_prismatic_end_motions(source, motions[::-1])
        self.assertEqual(owners, (0,))
        self.assertEqual(reverse_owners, owners)
        area = 16.*12.-math.pi*1.7**2
        self.assertAlmostEqual(forward.volume-source.volume, 3.*area, places=6)
        self.assertAlmostEqual(forward.volume, reverse.volume, places=7)
        self.assertFalse(forward.is_inside((4., 5., 5.)))
        self.assertTrue(forward.is_inside((8., 7., 5.)))
        self.assertEqual(len(forward.faces()), len(source.faces()))
        for new, old in zip(end_faces(forward), (bottom, top), strict=True):
            self.assertLess((new.normal_at()-old.normal_at()).length, 2.e-8)
            self.assertEqual(len(new.inner_wires()), 1)
            self.assertAlmostEqual(new.area*abs(new.normal_at().Z), area, places=6)

    def test_no_circular_walls_uses_the_native_planar_wall_directions_after_rigid_rotation(self):
        stock = cad.Solid.make_box(16., 12., 10.)
        original = _tilted_stock(stock)
        top = end_faces(original)[1]
        rotation_axis = cad.Axis((0., 0., 0.), (1., 3., 2.))
        solid = original.rotate(rotation_axis, 28.)
        expected_center = top.rotate(rotation_axis, 28.).center()
        face = min(solid.faces(), key=lambda candidate: (candidate.center()-expected_center).length)
        direction = cad.Vertex(0., 0., 1.).rotate(rotation_axis, 28.).center()
        delta = cad.Vector(.4, -.1, 1.3)
        normal = face.normal_at()
        expected_height_change = delta.dot(normal)/direction.dot(normal)
        new, _ = review_prismatic_end_motions(solid, [move(_index(solid, face), translate=tuple(delta))])
        self.assertAlmostEqual(new.volume-solid.volume, 16.*12.*expected_height_change, places=6)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in new.faces()))

    def test_an_imported_skewed_uniform_extrusion_uses_its_real_side_direction(self):
        region = cad.Face(cad.Wire.make_polygon(((0., 0., 0.), (12., 0., 0.), (12., 8., 0.), (0., 8., 0.))))
        original = cad.Solid.extrude(region, (4., -2., 10.))
        cap = cap_index(original, 1)
        geometry, owners = review_prismatic_end_motions(original, [move(cap, translate=(0., 0., 2.))])
        self.assertEqual(owners, (0,))
        self.assertAlmostEqual(geometry.volume, region.area*12., places=6)
        top = end_faces(geometry)[1]
        self.assertAlmostEqual(top.center().Z, 12.)
        # A two-millimeter Z change extends the original sweep by one
        # fifth of its original vector, not along the cap's Z normal.
        self.assertLess((top.center()-cad.Vector(10.8, 1.6, 12.)).length, 2.e-7)

    def test_only_one_changed_end_keeps_other_oblique_end_exact_and_crossing_fails(self):
        source = _tilted_stock(pierced_stock())
        bottom, top = end_faces(source)
        new, _ = review_prismatic_end_motions(source, [move(_index(source, top), rotate=(0., 4., 0.),
                                                          pivot=(8., 6., 10.))])
        fixed, moved = end_faces(new)
        self.assertAlmostEqual(fixed.area, bottom.area, places=7)
        self.assertLess((fixed.center()-bottom.center()).length, 2.e-7)
        self.assertLess((fixed.normal_at()-bottom.normal_at()).length, 2.e-8)
        self.assertAlmostEqual(moved.normal_at().Z, math.cos(math.radians(17.)), places=9)
        self.assertEqual(len(moved.inner_wires()), 1)
        with self.assertRaisesRegex(ValueError, 'cross or touch'):
            review_prismatic_end_motions(source, [move(_index(source, top), translate=(0., 0., -10.))])


def _tilted_graph():
    root = _frozen(pierced_stock())
    graph = FeatureGraph([root], {'lift': 2.})
    shape = graph.latest_solid
    rows = [record(shape, root.id, graph.body_names[root.id], FaceMotion((m.index,), m.translation, m.rotation, m.pivot))
            for m in _initial_motions(shape)]
    initial = Feature.create('Two pre-existing end inclinations', 'move_planar_faces',
                             {MOVE_FACE_GROUPS: rows, MOVE_PRISMATIC_ENDS: True}, root.id)
    return graph.inserting(1, [initial]), initial


class ObliqueSectionHistoryTest(unittest.TestCase):
    def test_parametric_next_operation_and_archive_keep_pinned_caps(self):
        graph, source = _tilted_graph()
        shape = graph.latest_solid
        target = _index(shape, end_faces(shape)[1])
        settings = record(shape, source.id, graph.body_names[source.id],
                          FaceMotion((target,), (0., 0., 'lift'), (0., 0., 0.), (8., 6., 10.)))
        second = Feature.create('Raise the already oblique cap', 'move_planar_faces',
                                {**settings, MOVE_PRISMATIC_ENDS: True}, source.id)
        final = graph.inserting(2, [second])
        area = 16.*12.-math.pi*1.7**2
        self.assertAlmostEqual(final.latest_solid.volume-shape.volume, area*2., places=6)
        final.set_parameters({'lift': 3.})
        self.assertAlmostEqual(final.latest_solid.volume-shape.volume, area*3., places=6)
        self.assertEqual(final.body_names[second.id], graph.body_names[source.id])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Interior section Move Faces.fcad')
            save_snapshot(snapshot, final.latest_solid, [], [], feature_graph=final)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), final.to_data())
            self.assertAlmostEqual(reopened.latest_solid.volume, final.latest_solid.volume, places=7)


class ObliqueSectionViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_native_preview_and_undo_restore_both_prior_inclinations(self):
        owner, manager = self.owner, self.owner.action_manager
        graph, _ = _tilted_graph()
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
        self.assertEqual(len(end_faces(dialog.result_shape)[1].inner_wires()), 1)
        dialog.ok.click()
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
