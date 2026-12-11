"""Exact native signed cylindrical offset with simple angular and axial trims."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
from unittest.mock import Mock, patch

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_arc_sweep_surface import model as arc_model, sweep
from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.offset_surface_dialog import CylindricalOffsetDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.cylindrical_surface_offset import cylindrical_offset, cylindrical_solid_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import CYLINDER_OFFSET_KIND


def stock():
    cylinder = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': ['radius', 'height']})
    graph = FeatureGraph([cylinder], {'radius': '5', 'height': '6', 'amount': '1'})
    return graph, cylinder


def cylinder_index(graph):
    return next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)


def radius(face):
    return BRepAdaptor_Surface(face.wrapped, True).Cylinder().Radius()


def step_from_stock(graph, distance='amount'):
    identity, reference = cylindrical_solid_reference(graph, cylinder_index(graph))
    return Feature.create('Cylindrical offset', CYLINDER_OFFSET_KIND,
                          {'distance': distance, 'face': reference}, identity)


class CylindricalOffsetModelTest(unittest.TestCase):
    def test_native_full_and_tilted_sector_both_normal_orientations_exact_curves(self):
        frame = gp_Ax3(gp_Pnt(1., 2., 3.), gp_Dir(1., 1., 2.), gp_Dir(1., -1., 0.))
        for low, high in ((.2, 1.5), (-1., 2.1), (0., math.tau)):
            original = cad.Face(BRepBuilderAPI_MakeFace(gp_Cylinder(frame, 5.), low, high, -1., 3.).Face())
            for sign, orient in ((1, original), (-1, -original)):
                evidence = _brep(orient)
                for amount in (0., -1., 1.):
                    with self.subTest(low=low, high=high, sign=sign, amount=amount):
                        expected = 5. + amount * sign
                        result = cylindrical_offset(orient, amount).face
                        self.assertEqual(result.geom_type, cad.GeomType.CYLINDER)
                        self.assertTrue(result.is_valid)
                        self.assertTrue(result.outer_wire().is_closed)
                        self.assertFalse(result.is_same(orient))
                        self.assertAlmostEqual(result.area, expected * (high - low) * 4.)
                        self.assertAlmostEqual(radius(result), expected)
                        self.assertEqual(sum(edge.geom_type == cad.GeomType.CIRCLE for edge in result.edges()), 2)
                        self.assertEqual(sum(edge.geom_type == cad.GeomType.LINE for edge in result.edges()),
                                         1 if high == math.tau else 2)
                        self.assertAlmostEqual(result.normal_at(.48, .53).dot(orient.normal_at(.48, .53)), 1.)
                self.assertEqual(_brep(orient), evidence)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            cylindrical_offset(-original, 5.)
        with self.assertRaisesRegex(ValueError, 'collapse'):
            cylindrical_offset(original, -6.)
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            cylindrical_offset(cad.Face.make_rect(10., 10.), 1.)
        side = next(face for face in cad.Cylinder(5., 6.).faces() if face.geom_type == cad.GeomType.CYLINDER)
        pierced = side.cut(cad.Box(3., 2., 2.).moved(cad.Pos(0., 4.8, 0.)))
        self.assertEqual(len(pierced.inner_wires()), 1)
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            cylindrical_offset(pierced, 1.)

    def test_actual_named_solid_and_arc_surface_follow_parameters_and_reopen(self):
        graph, cylinder = stock()
        original = graph.latest_solid
        evidence = _brep(original)
        step = step_from_stock(graph)
        built = graph.inserting(1, [step])
        self.assertEqual(step.parameters['face']['version'], 3)
        self.assertTrue(step.parameters['face']['body_frame'])
        self.assertIs(built.latest_solid, original)
        self.assertEqual(_brep(original), evidence)
        self.assertAlmostEqual(radius(built.results[step.id].face), 6.)
        built.set_parameters({'radius': '6', 'height': '8', 'amount': '2'})
        self.assertAlmostEqual(radius(built.results[step.id].face), 8.)
        self.assertAlmostEqual(built.results[step.id].face.area, math.tau * 8. * 8.)

        drawings, section, (guide, _alternative) = arc_model()
        sweep_step = sweep(drawings, section, guide)
        sector = drawings.inserting(len(drawings.features), [sweep_step])
        edit = Feature.create('Cylindrical offset of Arc Sweep', CYLINDER_OFFSET_KIND,
                              {'distance': -.5}, sweep_step.id)
        changed = sector.inserting(len(sector.features), [edit])
        self.assertIsNone(changed.latest_solid)
        self.assertAlmostEqual(radius(changed.results[edit.id].face), 3.5)
        self.assertAlmostEqual(changed.results[edit.id].face.area, 3.5 * 3. * math.pi / 2.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'offset.fcad'
            save_snapshot(path, None, [], [], feature_graph=changed,
                          graph_history={'undo': [sector.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 20)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(radius(reopened.results[edit.id].face), 3.5)
        self.assertEqual(history['undo'], [sector.to_data()])


class CylindricalOffsetRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_side_pick_live_preview_cancel_browser_source_and_timeline(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, _cylinder = stock()
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 0.)
        plotter.camera.SetPosition(15., 0., 0.)
        plotter.camera.SetViewUp(0., 0., 1.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(8.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('offset_cylindrical_surface', 'Offset Cylindrical Surface',
                                       owner.open_cylindrical_offset)])
        command = owner.command_actions['offset_cylindrical_surface']
        command.trigger()
        self.assertIn('Select one cylindrical side', owner.report_status.call_args.args[0])
        renderer = plotter.renderer
        manager.scene_priority = 'face'
        renderer.SetWorldPoint(5. * math.cos(.5), 5. * math.sin(.5), .5, 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        self.assertEqual(manager.selected_face_id, cylinder_index(graph))
        body_actor = plotter.actors['main_part']
        preview = 'cylindrical-offset-preview'

        def accept(amount, expected_radius, *, invalid=False, cancel=False):
            def interact(dialog):
                if invalid:
                    dialog.distance.setText('-5')
                    dialog.preview_button.click()
                    self.assertIn('collapse', dialog.message.text())
                    self.assertNotIn(preview, plotter.actors)
                dialog.distance.setText(str(amount))
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                actor = plotter.actors[preview]
                self.assertFalse(actor.GetPickable())
                self.assertAlmostEqual(actor.GetMapper().GetInput().GetBounds()[1], expected_radius, delta=.15)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return interact

        with patch.object(CylindricalOffsetDialog, 'exec', accept(1, 6., invalid=True, cancel=True)):
            command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        with patch.object(CylindricalOffsetDialog, 'exec', accept(1, 6.)):
            command.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, CYLINDER_OFFSET_KIND)
        self.assertIs(plotter.actors['main_part'], body_actor)
        self.assertIn(feature.id, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        more = next(item for item in context.actions() if item.text() == 'Offset Cylindrical Surface…')
        with patch.object(CylindricalOffsetDialog, 'exec', accept(-2, 4.)):
            more.trigger()
        extra = manager.parametric_graph.features[-1]
        self.assertEqual(extra.input_id, feature.id)
        self.assertAlmostEqual(radius(manager.parametric_graph.results[extra.id].face), 4.)
        with patch.object(CylindricalOffsetDialog, 'exec', accept(2, 7.)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(radius(manager.parametric_graph.results[extra.id].face), 5.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(radius(manager.parametric_graph.results[extra.id].face), 4.)
        self.assertNotIn(preview, plotter.actors)
