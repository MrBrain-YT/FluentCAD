"""Move planar exterior supports while keeping exact tapered passage geometry."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.move_face_groups import MOVE_FACE_GROUPS
from UI.model.offset_tapered_passages import TAPERED_PASSAGE_STOCK_MOVE, TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_offset_tapered_passages import end_caps, stock
from test_round_face_modifications import _frozen
import test_zz_heal_blind_pockets as viewport_fixture

ZERO = [0., 0., 0.]


def stock_faces(graph, root):
    shape = graph.latest_solid
    body = shape.solids()[0]
    side, = [f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
    _, cap = end_caps(body)
    refs = []
    for face in (side, cap):
        index = shape.faces().index(face)
        ref = make_reference(root.id, shape, 'face', index, graph.body_names[root.id], body_frame=True)
        refs.append({**ref, 'track_survivors': False})
    return tuple(refs)


def witness():
    ring = cad.Wire.make_polygon(((-10., -9., 0.), (10.8, -9., 0.),
                                  (7.2, 9., 0.), (-10., 9., 0.)), close=True)
    blank = cad.Solid.extrude(cad.Face(ring), (0., 0., 11.4))
    old_blank = cad.Solid.make_box(20., 18., 11.4, cad.Plane(origin=(-10., -9., 0.)))
    return blank.cut(*old_blank.cut(stock(0., 11.4)).solids())


class MoveTaperedStockTest(unittest.TestCase):
    def assert_shape(self, actual, expected):
        self.assertAlmostEqual(actual.volume, expected.volume, delta=1.e-8 * expected.volume)
        common = cad.Compound(BRepAlgoAPI_Common(actual.wrapped, expected.wrapped).Shape())
        self.assertAlmostEqual(common.volume, expected.volume, delta=1.e-8 * expected.volume)

    def test_group_rotates_side_about_vertical_axis_and_translates_end_preserving_holes(self):
        neighbor = cad.Solid.make_box(2., 2., 2., cad.Plane(origin=(40., 0., 0.)))
        root = _frozen(stock(), neighbor)
        graph = FeatureGraph([root], {'turn': f'{math.degrees(math.atan(.2))} deg', 'lift': '1.4 mm'})
        side, cap = stock_faces(graph, root)
        rows = [{'target_faces': [side], 'translation': [-1., 0., 0.], 'rotation': [0., 0., 'turn'], 'pivot': [10., 0., 0.]},
                {'target_faces': [cap], 'translation': [0., 0., 'lift'], 'rotation': ZERO, 'pivot': ZERO}]
        step = Feature.create('Position reviewed stock walls', 'move_planar_faces',
                              {MOVE_FACE_GROUPS: rows, TAPERED_PASSAGE_STOCK_MOVE: True}, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assert_shape(built.latest_solid.solids()[0], witness())
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'moved-pierced-stock.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assert_shape(loaded.latest_solid.solids()[0], witness())
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tapered passage stock Move Faces archive'):
                load_snapshot(file)

    def test_angled_cap_or_lateral_plane_outside_valid_prism_fails_closed(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        side, cap = stock_faces(graph, root)
        for ref, movement, angles in ((side, [-4., 0., 0.], ZERO), (cap, [0., 0., 1.], [10., 0., 0.])):
            args = {'target_faces': [ref], 'translation': movement, 'rotation': angles,
                    'pivot': ZERO, TAPERED_PASSAGE_STOCK_MOVE: True}
            step = Feature.create('Invalid support move', 'move_planar_faces', args, root.id)
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features), [step])


class MoveTaperedStockViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_move_faces_preview_changes_stock_cap_not_native_passage_axes(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        index = part.faces().index(end_caps(part)[1])
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, panel)
        panel.move_openings.setChecked(True)
        panel.tapered_stock_move.setChecked(True)
        self.assertFalse(panel.move_openings.isChecked())
        panel.motion['translation'][2].setValue(1.2)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(end_caps(panel.result_shape)[1].center().Z, 11.2)
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[TAPERED_PASSAGE_STOCK_MOVE])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.tapered_stock_move.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
