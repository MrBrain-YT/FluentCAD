"""Exact planar Thicken and its Browser, Timeline, history and archive workflow."""
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.thicken_surface_dialog import ThickenSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody, THICKEN_KIND, planar_face_reference, planar_thicken


def _annular_face():
    return cad.Face(cad.Wire.make_circle(5.), [cad.Wire.make_circle(2.)])


def _source_graph():
    annulus = cad.Solid.extrude(_annular_face(), (0, 0, 2))
    stock = Feature.create('Annular stock', 'frozen_body', {'brep': encode_body(annulus)})
    original = FeatureGraph([stock], {'t': '3'})
    top = next(i for i, face in enumerate(original.latest_solid.faces())
               if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .9)
    source_id, reference = planar_face_reference(original, top)
    surface = Feature.create('Annular surface', 'offset_surface', {'face': reference, 'distance': 4.}, source_id)
    return original.inserting(1, [surface]), stock, surface


def _thicken(graph, surface, thickness='t', symmetric=False):
    return Feature.create('Thicken Surface', THICKEN_KIND,
                          {'base_id': graph.latest_solid_id, 'thickness': thickness, 'symmetric': symmetric}, surface.id)


class ThickenModelTest(unittest.TestCase):
    def test_exact_prism_retains_the_open_hole_for_both_signed_directions_and_symmetric(self):
        source = SurfaceBody(_annular_face())
        for thickness, symmetric, interval in ((3., False, (0., 3.)), (-3., False, (-3., 0.)),
                                                (3., True, (-1.5, 1.5))):
            with self.subTest(thickness=thickness, symmetric=symmetric):
                solid = planar_thicken(source, thickness, symmetric)
                box = solid.bounding_box()
                self.assertEqual((box.min.Z, box.max.Z), interval)
                self.assertAlmostEqual(solid.volume, 63. * math.pi)
                z = sum(interval) / 2.
                self.assertFalse(solid.is_inside((0., 0., z)))
                self.assertTrue(solid.is_inside((3., 0., z)))
                caps = [face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE]
                self.assertEqual([len(face.wires()) for face in caps], [2, 2])
        self.assertEqual(source.face.center().Z, 0.)
        self.assertAlmostEqual(source.face.area, 21. * math.pi)

    def test_graph_dependency_and_thickness_change_keep_distinct_lineage_and_reject_boolean(self):
        graph, stock, surface = _source_graph()
        original = graph.latest_solid
        face = graph.results[surface.id].face
        thick = _thicken(graph, surface, -3.)
        edited = graph.inserting(2, [thick])
        existing, result = edited.latest_solid.solids()
        self.assertTrue(existing.is_same(original.solids()[0]))
        self.assertAlmostEqual(result.volume, 63. * math.pi)
        self.assertEqual((result.bounding_box().min.Z, result.bounding_box().max.Z), (3., 6.))
        self.assertIs(edited.results[surface.id].face, face)
        lineage = edited.body_names[thick.id]
        self.assertEqual(lineage, (*graph.body_names[stock.id], f'body:{thick.id}'))

        # The output follows its exact source when the source offset changes.
        changed = edited.replacing(replace(surface, parameters={**surface.parameters, 'distance': 6.}))
        skin, = changed.latest_solid.solids()[1:]
        self.assertEqual((skin.bounding_box().min.Z, skin.bounding_box().max.Z), (5., 8.))
        self.assertEqual(changed.body_names[thick.id], lineage)
        suppressed = edited.with_suppression([surface.id], True)
        self.assertIn(thick.id, suppressed.blocked)
        self.assertIs(suppressed.latest_solid, original)

        with self.assertRaisesRegex(ValueError, 'New Body'):
            edited.replacing(replace(thick, parameters={**thick.parameters, 'operation': 'cut'}))
        with self.assertRaisesRegex(ValueError, 'active solid'):
            edited.replacing(replace(thick, parameters={**thick.parameters, 'base_id': None}))
        with self.assertRaisesRegex(ValueError, 'positive'):
            planar_thicken(SurfaceBody(face), -2., symmetric=True)
        curved = next(item for item in original.faces() if item.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar surface'):
            planar_thicken(SurfaceBody(curved), 2.)
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            planar_thicken(SurfaceBody(face), 0.)

    def test_overlap_stays_a_separate_body_and_the_source_is_not_consumed(self):
        graph, stock, surface = _source_graph()
        zero = replace(surface, parameters={**surface.parameters, 'distance': 0.})
        graph = graph.replacing(zero)
        thick = _thicken(graph, zero, -1.)
        result = graph.inserting(2, [thick])
        stock_body, new_body = result.latest_solid.solids()
        self.assertTrue(stock_body.is_same(graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(new_body.volume, 21. * math.pi)
        self.assertEqual((new_body.bounding_box().min.Z, new_body.bounding_box().max.Z), (1., 2.))
        self.assertEqual(result.body_names[thick.id], (*graph.body_names[stock.id], f'body:{thick.id}'))
        self.assertIs(result.results[surface.id], graph.results[surface.id])

    def test_first_body_from_surface_only_document_and_archive_history(self):
        graph, stock, surface = _source_graph()
        name, = graph.body_names[stock.id]
        removal = Feature.create('Remove stock', 'delete_body', {'body_id': name}, stock.id)
        surface_only = graph.inserting(2, [removal])
        self.assertIsNone(surface_only.latest_solid)
        thick = _thicken(surface_only, surface, symmetric=True)
        based = surface_only.inserting(3, [thick])
        self.assertEqual(len(based.latest_solid.solids()), 1)
        self.assertEqual(based.body_names[thick.id], (f'body:{thick.id}',))
        self.assertAlmostEqual(based.latest_solid.volume, 63. * math.pi)
        based.set_parameters({'t': '4'})
        self.assertAlmostEqual(based.latest_solid.volume, 84. * math.pi)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'thick.fcad'
            save_snapshot(path, based.latest_solid, [], [], feature_graph=based,
                          graph_history={'undo': [surface_only.to_data()], 'redo': []})
            with zipfile.ZipFile(path) as archive:
                # An older v5 reader rejects the unknown feature instead of
                # silently dropping it; the stable graph encoding is reused.
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 5)
            current, _, _, loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(current.volume, 84. * math.pi)
        self.assertIsInstance(loaded.results[surface.id], SurfaceBody)
        self.assertEqual(loaded.body_names[thick.id], (f'body:{thick.id}',))
        self.assertEqual(history['undo'], [surface_only.to_data()])


class ThickenSurfaceWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_browser_cancel_create_and_edit_timeline_preserve_source_surface(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)
        graph, stock, surface = _source_graph()
        manager.install_parametric_graph(graph)
        manager.document_units = 'cm'
        browser.refresh(manager)
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)
        manager.timeline_callback = refresh
        refresh()
        plotter.show(auto_close=False)
        before = owner.document_fingerprint()
        actor = scene.actors[surface.id]
        skin = graph.results[surface.id]

        def browser_command():
            row = browser.groups['Surface Bodies'].child(0)
            menu = browser._object_menu(row)
            try:
                next(item for item in menu.actions() if item.text() == 'Thicken…').trigger()
            finally:
                menu.deleteLater()

        with patch.object(ThickenSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
            browser_command()
        self.assertEqual(owner.document_fingerprint(), before)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

        def accept(thickness, symmetric=False, check_zero=False):
            def edit(dialog):
                if check_zero:
                    dialog.thickness.setText('0')
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('non-zero', dialog.message.text())
                dialog.thickness.setText(thickness)
                dialog.direction.setCurrentIndex(int(symmetric))
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return edit

        with patch.object(ThickenSurfaceDialog, 'exec', accept('-0,2', check_zero=True)):
            browser_command()
        result_graph = manager.parametric_graph
        feature = result_graph.features[-1]
        self.assertEqual(feature.kind, THICKEN_KIND)
        self.assertEqual(feature.input_id, surface.id)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(browser.groups['Bodies'].childCount(), 2)
        self.assertIs(scene.actors[surface.id], actor)
        self.assertIs(result_graph.results[surface.id], skin)
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, 42. * math.pi)
        self.assertAlmostEqual(manager.current_part.solids()[-1].bounding_box().min.Z, 4.)

        editor = owner.timeline_feature_editor(feature, result_graph)
        self.assertIsNotNone(editor)
        with patch.object(ThickenSurfaceDialog, 'exec', accept('0.6', symmetric=True)):
            self.assertTrue(editor())
        latest = manager.parametric_graph
        self.assertEqual(latest.body_names[feature.id], result_graph.body_names[feature.id])
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertAlmostEqual(manager.current_part.solids()[-1].bounding_box().min.Z, 3.)
        self.assertAlmostEqual(manager.current_part.solids()[-1].bounding_box().max.Z, 9.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[-1].bounding_box().min.Z, 4.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[-1].bounding_box().max.Z, 9.)
        self.assertIs(scene.actors[surface.id], actor)


if __name__ == '__main__':
    unittest.main()
