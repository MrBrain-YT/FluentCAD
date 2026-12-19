"""Exact planar Untrim and the actual Browser, undo and archive workflow."""
from dataclasses import replace
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.TopoDS import TopoDS
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.thicken_surface_dialog import ThickenSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.selective_untrim import SELECTIVE_UNTRIM, circular_untrim_choices, untrim_one_circular_hole
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody, THICKEN_KIND, UNTRIM_KIND, planar_face_reference, planar_untrim_internal_holes, has_surface_manifest


def _plate_face():
    return cad.Face(cad.Wire.make_circle(5.), [
        cad.Wire.make_circle(1., cad.Plane((-2., 0., 0.))),
        cad.Wire.make_circle(.75, cad.Plane((2., 0., 0.))),
    ])


def _source_graph():
    plate = cad.Solid.extrude(_plate_face(), (0., 0., 2.))
    stock = Feature.create('Perforated plate', 'frozen_body', {'brep': encode_body(plate)})
    initial = FeatureGraph([stock])
    top = next(i for i, item in enumerate(initial.latest_solid.faces())
               if item.geom_type == cad.GeomType.PLANE and item.normal_at().Z > .9)
    source_id, reference = planar_face_reference(initial, top)
    offset = Feature.create('Perforated surface', 'offset_surface', {'face': reference, 'distance': 4.}, source_id)
    return initial.inserting(1, [offset]), stock, offset


def _brep(shape):
    stream = io.BytesIO()
    if not cad.export_brep(shape, stream):
        raise ValueError('Could not inspect B-rep.')
    return stream.getvalue()


class SelectiveUntrimTest(unittest.TestCase):
    def test_selected_circular_hole_keeps_other_hole_and_reopens_at_v191(self):
        graph, _stock, source = _source_graph()
        surface = graph.results[source.id]
        choices = circular_untrim_choices(surface)
        remove, _wire = max(choices, key=lambda pair: pair[0]['radius'])
        retained, _wire = min(choices, key=lambda pair: pair[0]['radius'])
        result, region = untrim_one_circular_hole(surface, remove)
        self.assertAlmostEqual(region.area, math.pi)
        self.assertAlmostEqual(result.face.area - surface.face.area, math.pi)
        self.assertEqual(len(result.face.inner_wires()), 1)
        self.assertAlmostEqual(circular_untrim_choices(result)[0][0]['radius'], retained['radius'])
        self.assertEqual(len(surface.face.inner_wires()), 2)
        with self.assertRaisesRegex(ValueError, 'changed or is ambiguous'):
            untrim_one_circular_hole(surface, {**remove, 'radius': 1.1})
        step = Feature.create('Restore circle', UNTRIM_KIND, {'remove': SELECTIVE_UNTRIM, 'hole': remove}, source.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertIs(built.latest_solid, graph.latest_solid)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'selected-untrim.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 191)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertAlmostEqual(restored.results[step.id].face.area, result.face.area)


class SurfaceUntrimModelTest(unittest.TestCase):
    def test_manifest_probe_tolerates_malformed_type_before_normal_loader_validation(self):
        self.assertFalse(has_surface_manifest({'feature_graph': {'features': [{'kind': []}]}}))

    def test_transformed_reversed_plane_retains_outer_geometry_and_does_not_mutate_source(self):
        moved = _plate_face().moved(cad.Location((5., 7., -4.), (0., 90., 12.)))
        original = cad.Face(TopoDS.Face_s(moved.wrapped.Reversed()))
        before = _brep(original)
        surface = SurfaceBody(original)
        filled = planar_untrim_internal_holes(surface)
        result = filled.face
        self.assertEqual(filled.operation, UNTRIM_KIND)
        self.assertEqual(len(original.inner_wires()), 2)
        self.assertAlmostEqual(original.area, (25. - 1. - .75**2) * math.pi)
        self.assertAlmostEqual(result.area, 25. * math.pi)
        self.assertAlmostEqual(result.normal_at().dot(original.normal_at()), 1.)
        self.assertEqual(len(result.inner_wires()), 0)
        self.assertEqual(result.solids(), [])
        self.assertAlmostEqual(result.outer_wire().length, original.outer_wire().length)
        self.assertAlmostEqual(result.outer_wire().distance_to(original.outer_wire()), 0.)
        self.assertEqual(result.outer_wire().edges()[0].geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(result.outer_wire().edges()[0].radius, 5.)
        self.assertFalse(result.outer_wire().is_same(original.outer_wire()))
        self.assertEqual(_brep(original), before)

    def test_rejects_planar_face_without_holes_and_nonplanar_face(self):
        with self.assertRaisesRegex(ValueError, 'no internal holes'):
            planar_untrim_internal_holes(SurfaceBody(cad.Face.make_rect(5., 6.)))
        curved = next(face for face in cad.Cylinder(3., 4.).faces() if face.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar'):
            planar_untrim_internal_holes(SurfaceBody(curved))

    def test_associative_result_thickens_with_holes_filled_and_reopens_with_history(self):
        initial, stock, offset = _source_graph()
        untrim = Feature.create('Untrim', UNTRIM_KIND, {'remove': 'all_internal'}, offset.id)
        expanded = initial.inserting(2, [untrim])
        self.assertIs(expanded.latest_solid, initial.latest_solid)
        self.assertEqual(tuple(item[1] for item in expanded.surface_body_steps()), (offset.id, untrim.id))
        self.assertEqual(len(expanded.results[offset.id].face.inner_wires()), 2)
        self.assertAlmostEqual(expanded.results[untrim.id].face.center().Z, 6.)

        thicken = Feature.create('Thicken', THICKEN_KIND,
                                 {'base_id': stock.id, 'thickness': 3., 'symmetric': False}, untrim.id)
        final = expanded.inserting(3, [thicken])
        body = final.latest_solid.solids()[-1]
        self.assertAlmostEqual(body.volume, 75. * math.pi)
        self.assertTrue(body.is_inside((-2., 0., 7.)))
        self.assertTrue(body.is_inside((2., 0., 7.)))
        moved = final.replacing(replace(offset, parameters={**offset.parameters, 'distance': 7.}))
        self.assertAlmostEqual(moved.results[untrim.id].face.center().Z, 9.)
        self.assertAlmostEqual(moved.latest_solid.solids()[-1].bounding_box().max.Z, 12.)
        suppressed = final.with_suppression([offset.id], True)
        self.assertIn(untrim.id, suppressed.blocked)
        self.assertIn(thicken.id, suppressed.blocked)
        self.assertEqual(suppressed.latest_solid_id, stock.id)
        with self.assertRaisesRegex(ValueError, 'all internal planar holes'):
            final.replacing(replace(untrim, parameters={'remove': 'outer'}))

        with tempfile.TemporaryDirectory() as temporary:
            file = Path(temporary) / 'untrim.fcad'
            save_snapshot(file, final.latest_solid, [], [], feature_graph=final,
                          graph_history={'undo': [expanded.to_data()], 'redo': []})
            current, _, _, reopened, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(current.solids()[-1].volume, 75. * math.pi)
        self.assertAlmostEqual(reopened.results[untrim.id].face.area, 25. * math.pi)
        self.assertEqual(reopened.results[untrim.id].operation, UNTRIM_KIND)
        self.assertEqual(history['undo'], [expanded.to_data()])


class SurfaceUntrimWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_browser_confirm_cancel_undo_and_follow_on_thicken_keep_source_actors(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def release_widgets():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(release_widgets)
        graph, _stock, offset = _source_graph()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)
        manager.timeline_callback = refresh
        refresh()
        plotter.show(auto_close=False)
        initial_body_actor = plotter.actors['main_part']
        initial_surface_actor = scene.actors[offset.id]

        def choose(index, label):
            row = browser.groups['Surface Bodies'].child(index)
            menu = browser._object_menu(row)
            try:
                next(action for action in menu.actions() if action.text() == label).trigger()
            finally:
                menu.deleteLater()

        label = 'Untrim All Internal Holes…'
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.No) as confirm:
            choose(0, label)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertIn('2 internal trim loop(s)', confirm.call_args.args[2])

        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            choose(0, label)
        untrim = manager.parametric_graph.features[-1]
        self.assertEqual(untrim.kind, UNTRIM_KIND)
        self.assertEqual(untrim.input_id, offset.id)
        self.assertFalse(owner.can_edit_feature(untrim))  # Fixed all-inner scope, no fake edit setting.
        self.assertIs(initial_body_actor, plotter.actors['main_part'])
        self.assertIs(initial_surface_actor, scene.actors[offset.id])
        self.assertFalse(scene.actors[untrim.id].GetPickable())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(untrim.id, scene.actors)
        self.assertIs(initial_body_actor, plotter.actors['main_part'])
        self.assertTrue(manager.redo_solid())
        self.assertIn(untrim.id, scene.actors)
        self.assertIs(scene.actors[offset.id], initial_surface_actor)
        row = browser.groups['Surface Bodies'].child(1)
        menu = browser._object_menu(row)
        try:
            self.assertNotIn('Edit Offset Surface…', [item.text() for item in menu.actions()])
        finally:
            menu.deleteLater()
        with patch.object(QtWidgets.QMessageBox, 'question') as unnecessary:
            choose(1, label)
        unnecessary.assert_not_called()
        self.assertIn('no internal holes', owner.report_status.call_args.args[0])

        def accept(dialog):
            dialog.thickness.setText('3')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(ThickenSurfaceDialog, 'exec', accept):
            choose(1, 'Thicken…')
        self.assertEqual(manager.parametric_graph.features[-1].input_id, untrim.id)
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, 75. * math.pi)
        self.assertIs(scene.actors[offset.id], initial_surface_actor)


if __name__ == '__main__':
    unittest.main()
