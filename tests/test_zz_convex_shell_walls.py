"""Sharp convex Shell walls retain explicit independent inside/outside distances."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.shell_dialog import ShellDialog
from UI.main.model_browser import ModelBrowser
from UI.model.convex_shell_walls import SHELL_FACE_WALLS, SHELL_FACE_WALLS_VERSION, independent_wall_shell
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.shell_operation import SHELL_TARGETS
from UI.model.snapshot import load_snapshot, save_snapshot


def stock():
    return cad.Solid.make_box(20., 18., 12.)


def sides(body):
    return {tuple(f.normal_at()):f for f in body.faces()}


class ConvexWallGeometryTest(unittest.TestCase):
    def test_exact_asymmetric_thicknesses_and_adjacent_openings(self):
        body = stock()
        faces = sides(body)
        wall = (faces[(1., 0., 0.)], 2., .5)
        for openings, volume in (
            ([], 20.5*18.*12. - 17.*16.*10.),
            ([faces[(0., 0., 1.)]], 20.5*18.*12. - 17.*16.*11.),
            ([faces[(0., 0., 1.)], faces[(0., 1., 0.)]], 20.5*18.*12. - 17.*17.*11.),
        ):
            with self.subTest(open_count=len(openings)):
                result = independent_wall_shell(body, openings, -1., 0., [wall])
                self.assertAlmostEqual(result.volume, volume, places=6)
                self.assertEqual(len(result.shells()), 1 if openings else 2)
                self.assertAlmostEqual(result.bounding_box().max.X, 20.5)
                self.assertTrue(result.is_inside((19., 8., 5.)))
                self.assertFalse(result.is_inside((17.8, 8., 5.)))
                self.assertTrue(result.is_inside((.4, 8., 5.)))
        self.assertAlmostEqual(body.bounding_box().max.X, 20.)

    def test_rotated_convex_varying_walls_work_without_world_axis_assumptions(self):
        body = stock()
        wall = sides(body)[(1., 0., 0.)]
        tilted = body.rotate(cad.Axis((1., 2., 3.), (2., 1., 1.)), 31.)
        tilted_wall = wall.rotate(cad.Axis((1., 2., 3.), (2., 1., 1.)), 31.)
        match = min(tilted.faces(), key=lambda face: (face.center()-tilted_wall.center()).length)
        shell = independent_wall_shell(tilted, [], 1., 0., [(match, 0., 3.)])
        self.assertAlmostEqual(shell.volume, 24.*20.*14.-20.*18.*12., places=6)

    def test_nonrectangular_planar_stock_and_invalid_cavity(self):
        polygon = cad.Face(cad.Wire.make_polygon([(0.,0.,0.),(15.,0.,0.),(0.,15.,0.)]))
        triangle = cad.Solid.extrude(polygon, (0.,0.,8.))
        bottom = sides(triangle)[(0., 0., -1.)]
        shell = independent_wall_shell(triangle, [], -1., 0., [(bottom, 2., 0.)])
        self.assertAlmostEqual(shell.volume, 900.-5.*(13.-2.**.5)**2/2., places=6)
        broken = stock()
        wall = sides(broken)[(1.,0.,0.)]
        with self.assertRaisesRegex(ValueError, 'collapse'):
            independent_wall_shell(broken, [], -1., 0., [(wall, 20., 0.)])
        with self.assertRaisesRegex(ValueError, 'not an opening'):
            independent_wall_shell(broken, [wall], -1., 0., [(wall, 2., 0.)])
        with self.assertRaisesRegex(ValueError, 'distinct retained'):
            independent_wall_shell(broken, [], -1., 0., [(wall, 2., 0.), (wall, 3., 0.)])
        pierced = broken.cut(cad.Solid.make_cylinder(2., 15., cad.Plane(origin=(5., 5., -1.))))
        with self.assertRaisesRegex(ValueError, 'holes|curved'):
            independent_wall_shell(pierced, [], -1., 0., [(wall, 2., 0.)])

    def test_graph_parameter_replay_and_snapshot_preserve_exact_named_bodies(self):
        root = _frozen(stock(), cad.Solid.make_box(5., 5., 5.).translate((40., 0., 0.)))
        prefix = FeatureGraph([root], {'wallsize':'2 mm'})
        names = prefix.body_names[root.id]
        source = prefix.latest_solid
        target = next(i for i, face in enumerate(source.faces())
                      if face.normal_at().X > .999 and face.center().X < 21.)
        ref = make_reference(root.id, source, 'face', target, names, body_frame=True)
        args = {'thickness':-1., 'outside':0., 'join':'sharp',
                SHELL_TARGETS:[{'target':names[0], 'faces':[],
                                SHELL_FACE_WALLS:[{'face':ref,'inside':'wallsize','outside':.5}]}]}
        step = Feature.create('Reviewed walls', 'shell', args, root.id)
        graph = prefix.inserting(1, [step])
        self.assertEqual(graph.reviewed_touched[step.id], names[:1])
        self.assertEqual(graph.body_names[step.id], names)
        self.assertTrue(source.solids()[1].is_same(graph.latest_solid.solids()[1]))
        graph.set_parameters({'wallsize':'3 mm'})
        self.assertEqual(graph.body_names[step.id], names)
        result = graph.latest_solid.solids()[0]
        self.assertAlmostEqual(result.volume, 20.5*18.*12. - 16.*16.*10., places=6)
        with TemporaryDirectory() as work:
            path = Path(work) / 'Independent walls.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], SHELL_FACE_WALLS_VERSION)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.solids()[0].volume, result.volume, places=6)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'independent Shell walls archive'):
                load_snapshot(path, include_feature_graph=True)


class ConvexWallViewportTest(unittest.TestCase):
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

    def test_shell_entry_from_face_edit_preview_wall_and_single_undo(self):
        root = _frozen(stock())
        graph = FeatureGraph([root], {'wallsize':'2 mm'})
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        top = next(i for i, f in enumerate(shape.faces()) if f.normal_at().Z > .999)
        side = next(i for i, f in enumerate(shape.faces()) if f.normal_at().X > .999)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        owner.command_actions['shell'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        with patch.object(manager, '_get_face_under_mouse', return_value=(top, None)):
            dialog.scene_click()
        dialog.picking_geometry = False
        dialog.update_preview()
        self.assertEqual(dialog.openings, [top])
        self.assertEqual(dialog.wall_face.findData(top), -1)
        dialog.wall_face.setCurrentIndex(dialog.wall_face.findData(side))
        self.assertIsNotNone(dialog.face_wall_actor)
        self.assertFalse(dialog.face_wall_actor.GetPickable())
        self.assertTrue(dialog.wall_inside.apply_input('wallsize'))
        self.assertTrue(dialog.wall_outside.apply_input('0.5 mm'))
        dialog.set_wall.click()
        self.assertIs(manager.current_part, shape)
        self.assertAlmostEqual(dialog.result_shape.solids()[0].volume, 20.5*18.*12. - 17.*16.*11., places=6)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step = manager.parametric_graph.features[-1]
        self.assertIn(SHELL_FACE_WALLS, step.parameters[SHELL_TARGETS][0])
        editor = ShellDialog(manager, owner.model_browser, owner.window, editing=step)
        owner.show_scene_operation(editor, 'Edit Shell')
        self.addCleanup(self.close_owned, editor)
        editor.wall_face.setCurrentIndex(editor.wall_face.findData(side))
        self.assertEqual(editor.wall_inside.stored_expression(), 'wallsize')
        editor.remove_wall.click()
        self.assertFalse(editor.face_walls)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
