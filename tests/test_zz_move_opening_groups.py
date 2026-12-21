"""Complete through openings move independently against a shared exact prism."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.move_face_groups import (
    FaceMotion, MOVE_FACE_GROUPS, MOVE_OPENING_GROUPS, MOVE_OPENING_GROUPS_VERSION, review_move_opening_groups,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def two_holes(radii=(1.5, 2.5), blind=False):
    plate = cad.Solid.make_box(28.,16.,7.,cad.Plane(origin=(-14.,-8.,0.)))
    tools = tuple(cad.Solid.make_cylinder(radius, 5. if blind and i == 1 else 11.,
                                        cad.Plane(origin=(x,0.,4. if blind and i == 1 else -2.)))
                  for i, (x, radius) in enumerate(zip((-6.,6.),radii,strict=True)))
    return plate.cut(*tools)


def circles(shape):
    result = {}
    for i, face in enumerate(shape.faces()):
        if face.geom_type == cad.GeomType.CYLINDER:
            model = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
            result[round(model.Location().X(), 7)] = (i, model.Radius())
    return result


def motions(source, left=(12.,0.,0.), right=(-12.,0.,0.)):
    holes = circles(source)
    return [FaceMotion((holes[-6.][0],), left, (0.,0.,0.), (0.,0.,0.)),
            FaceMotion((holes[6.][0],), right, (0.,0.,0.), (0.,0.,0.))]


class OpeningGroupsGeometryTest(unittest.TestCase):
    def test_swap_different_radius_openings_without_sequential_collision(self):
        body = two_holes()
        before = _brep(body)
        untouched = cad.Solid.make_box(4.,4.,4.).translate((40.,0.,0.))
        model = cad.Part([body, untouched])
        groups = motions(model)
        output, touched = review_move_opening_groups(model, groups)
        swapped = circles(output)
        self.assertAlmostEqual(swapped[-6.][1], 2.5)
        self.assertAlmostEqual(swapped[6.][1], 1.5)
        self.assertEqual(touched, (0,))
        self.assertTrue(output.solids()[1].is_same(untouched))
        self.assertAlmostEqual(output.volume, model.volume, places=7)
        self.assertEqual(_brep(body), before)

    def test_overlap_nested_no_motion_blind_stock_and_axial_translation_are_rejected(self):
        body = two_holes()
        for first, second, message in (
            ((6.,0.,0.),(-6.,0.,0.), 'intersect|overlap'),
            ((30.,0.,0.),(-3.,0.,0.), 'outside boundary'),
            ((0.,0.,1.),(-5.,0.,0.), 'cap plane'),
            ((0.,0.,0.),(-5.,0.,0.), 'unchanged'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_move_opening_groups(body, motions(body, first, second))
        equal = two_holes((1.5,1.5))
        with self.assertRaisesRegex(ValueError, 'original opening layout unchanged'):
            review_move_opening_groups(equal, motions(equal))
        blind = two_holes(blind=True)
        with self.assertRaisesRegex(ValueError, 'uniform extrusion|pierced caps'):
            review_move_opening_groups(blind, motions(blind))

    def test_archive_replay_drives_openings_by_independent_expressions(self):
        root = _frozen(two_holes())
        start = FeatureGraph([root], {'lefttravel':'12 mm','righttravel':'-12 mm'})
        names = start.body_names[root.id]
        rows = [record(start.latest_solid, root.id, names, motion) for motion in motions(start.latest_solid)]
        rows[0]['translation'][0], rows[1]['translation'][0] = 'lefttravel','righttravel'
        step = Feature.create('Move drilled apertures', 'move_planar_faces',
                              {MOVE_FACE_GROUPS:rows, MOVE_OPENING_GROUPS:True}, root.id)
        built = start.inserting(1, [step])
        self.assertEqual(built.body_names[step.id], names)
        built.set_parameters({'lefttravel':'11 mm','righttravel':'-11 mm'})
        self.assertAlmostEqual(circles(built.latest_solid)[5.][1], 1.5)
        self.assertAlmostEqual(circles(built.latest_solid)[-5.][1], 2.5)
        with TemporaryDirectory() as work:
            path = Path(work)/'Independent opening moves.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_OPENING_GROUPS_VERSION)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(circles(restored.latest_solid), circles(built.latest_solid))
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'grouped Move Openings archive'):
                load_snapshot(path, include_feature_graph=True)


class OpeningGroupsViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_finish_second_move_recovers_invalid_intermediate_layout(self):
        root = _frozen(two_holes())
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        native = circles(source)
        panel = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, panel)
        panel.move_openings.setChecked(True)
        with patch.object(manager, '_get_face_under_mouse', return_value=(native[-6.][0],None)):
            panel.scene_click()
        panel.motion['translation'][0].setValue(12.)
        self.assertFalse(panel.ok.isEnabled())  # would coincide with the untouched right opening
        panel.set_list.add_button.click()
        with patch.object(manager, '_get_face_under_mouse', return_value=(native[6.][0],None)):
            panel.scene_click()
        panel.motion['translation'][0].setValue(-12.)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIs(manager.current_part, source)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[MOVE_OPENING_GROUPS])
        self.assertAlmostEqual(circles(manager.current_part)[-6.][1], 2.5)
        editor = owner.open_face_edit('move_planar_faces', editing=step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.move_openings.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
