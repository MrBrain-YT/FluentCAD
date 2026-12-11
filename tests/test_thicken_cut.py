"""Single-target Thicken Cut: exact holes, stable witness and reversible UI."""
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.thicken_surface_dialog import ThickenSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (SurfaceBody, THICKEN_KIND, cut_thickened_surface, planar_face_reference,
                                   planar_thicken)


def _annulus():
    return cad.Face(cad.Wire.make_circle(5.), [cad.Wire.make_circle(2.)])


def _stock():
    return cad.Box(12., 12., 4.).translate((0., 0., 1.))


def _source_graph():
    pattern = cad.Solid.extrude(_annulus(), (0., 0., -2.))
    target = _stock()
    # This one deliberately also overlaps the future cutter.
    sibling = cad.Box(4., 4., 4.).translate((4., 0., 1.))
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([pattern, target, sibling]))})
    graph = FeatureGraph([stock])
    face = next(index for index, item in enumerate(graph.latest_solid.faces())
                if item.geom_type == cad.GeomType.PLANE and len(item.wires()) == 2
                and abs(item.center().Z) < 1.e-8)
    source_id, reference = planar_face_reference(graph, face)
    surface = Feature.create('Annular surface', 'offset_surface', {'face': reference, 'distance': 0.}, source_id)
    target_index = next(index for index, item in enumerate(graph.latest_solid.solids())
                        if math.isclose(item.volume, target.volume))
    identities = graph.body_names[stock.id]
    component = Feature.create('Carrier', 'component_create', new_component_parameters('Carrier'))
    transfer = Feature.create('Assign target', 'component_assign',
                              {'body_ids': [identities[target_index]], 'destination': component.id}, stock.id)
    return graph.inserting(1, [component, transfer, surface]), stock, surface, target_index


def _cut(graph, surface, target_id, thickness=2.):
    return Feature.create('Thicken Surface', THICKEN_KIND, {
        'base_id': graph.latest_solid_id, 'operation': 'cut', 'target_body': target_id,
        'thickness': thickness, 'symmetric': False,
    }, surface.id)


class ThickenCutModelTest(unittest.TestCase):
    def test_annular_tool_cuts_one_overlapping_body_and_preserves_the_hole(self):
        target = _stock()
        sibling = cad.Box(4., 4., 4.).translate((4., 0., 1.))
        base = cad.Part([target, sibling])
        tool = planar_thicken(SurfaceBody(_annulus()), 2.)
        result = cut_thickened_surface(tool, base, ('target', 'sibling'), 'target')
        cut, unmodified = result.solids()
        self.assertTrue(unmodified.is_same(base.solids()[1]))
        self.assertAlmostEqual(cut.volume, target.volume - 42. * math.pi)
        self.assertTrue(cut.is_inside((0., 0., 1.)))   # Annulus hole did not cut the central core.
        self.assertFalse(cut.is_inside((3., 0., 1.)))  # Ring cut.
        self.assertTrue(cut.is_inside((3., 0., 2.5)))
        self.assertTrue(unmodified.is_inside((4., 0., 1.)))

    def test_no_op_full_removal_split_and_ambiguous_target_are_rejected(self):
        base = cad.Part([cad.Box(10., 10., 6.), cad.Box(2., 2., 2.).translate((30., 0., 0.))])
        face = cad.Face.make_rect(12., 12.)
        shape = base.solids()[0]
        no_op = planar_thicken(SurfaceBody(face.translate((0., 0., 3.))), 1.)
        full = planar_thicken(SurfaceBody(face.translate((0., 0., -4.))), 8.)
        split = planar_thicken(SurfaceBody(face), 1.)
        for tool, message in ((no_op, 'does not remove'), (full, 'entire'), (split, 'split')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                cut_thickened_surface(tool, base, ('target', 'other'), 'target')
        for names, wanted in ((('ambiguous', 'ambiguous'), 'ambiguous'), (('target', 'other'), 'missing')):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
                cut_thickened_surface(full, base, names, wanted)
        self.assertIsNotNone(shape)
        self.assertAlmostEqual(shape.volume, 600.)

    def test_associative_cut_retains_lineage_component_owner_and_reopens(self):
        graph, stock, surface, index = _source_graph()
        names = graph.body_names[stock.id]
        target_id = names[index]
        thickness = _cut(graph, surface, target_id)
        derived = graph.inserting(len(graph.features), [thickness])
        self.assertEqual(derived.body_names[thickness.id], names)
        self.assertIs(derived.results[surface.id], graph.results[surface.id])
        original_ownership = component_projection(graph)[1]
        self.assertIn(target_id, original_ownership)
        self.assertEqual(component_projection(derived)[1], original_ownership)
        for i, pair in enumerate(zip(graph.latest_solid.solids(), derived.latest_solid.solids())):
            if i != index:
                self.assertTrue(pair[0].is_same(pair[1]))
        self.assertAlmostEqual(derived.latest_solid.solids()[index].volume, 576. - 42. * math.pi)

        shifted_surface = replace(surface, parameters={**surface.parameters, 'distance': 1.})
        shifted = derived.replacing(shifted_surface)
        self.assertEqual(shifted.body_names[thickness.id], names)
        self.assertTrue(shifted.latest_solid.solids()[index].is_inside((3., 0., .5)))
        self.assertFalse(derived.latest_solid.solids()[index].is_inside((3., 0., .5)))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            derived.replacing(replace(thickness, parameters={**thickness.parameters, 'target_body': 'unresolved'}))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'surface-cut.fcad'
            save_snapshot(path, derived.latest_solid, [], [], feature_graph=derived,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            _, _, _, loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(loaded.body_names[thickness.id], names)
        self.assertEqual(loaded.features[-1].parameters['target_body'], target_id)
        self.assertAlmostEqual(loaded.latest_solid.solids()[index].volume, 576. - 42. * math.pi)
        self.assertEqual(history['undo'], [graph.to_data()])


class ThickenCutWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_cut_requires_exact_target_and_keeps_witness_on_timeline_edit_and_undo(self):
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
        graph, stock, surface, index = _source_graph()
        target_id = graph.body_names[stock.id][index]
        manager.install_parametric_graph(graph)
        manager.document_units = 'cm'
        browser.refresh(manager)
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)
        manager.timeline_callback = refresh
        refresh()
        plotter.show(auto_close=False)
        actor = scene.actors[surface.id]
        original_solids = manager.current_part.solids()
        before = owner.document_fingerprint()

        def from_browser():
            row = browser.groups['Surface Bodies'].child(0)
            menu = browser._object_menu(row)
            try:
                next(item for item in menu.actions() if item.text() == 'Thicken…').trigger()
            finally:
                menu.deleteLater()

        def choose(dialog, select, original_cut=False, value='0.2'):
            if original_cut:
                self.assertEqual(dialog.operation.currentData(), 'cut')
                self.assertEqual(dialog.target.currentData(), target_id)
            else:
                self.assertEqual(dialog.operation.currentData(), 'new_body')
                self.assertFalse(dialog.target.isEnabled())
                dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
                self.assertTrue(dialog.target.isEnabled())
                if select:
                    # Existing real solid selection supplies the one target.
                    self.assertEqual(dialog.target.currentData(), target_id)
                else:
                    self.assertIsNone(dialog.target.currentData())
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('Choose one solid target', dialog.message.text())
                    return QtWidgets.QDialog.Rejected
            dialog.thickness.setText(value)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(ThickenSurfaceDialog, 'exec', lambda dialog: choose(dialog, False)):
            from_browser()
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(owner.document_fingerprint(), before)

        manager.project_selection.select([('body', index)])
        with patch.object(ThickenSurfaceDialog, 'exec', lambda dialog: choose(dialog, True)):
            from_browser()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['operation'], 'cut')
        self.assertEqual(feature.parameters['target_body'], target_id)
        self.assertEqual(len(manager.current_part.solids()), len(original_solids))
        self.assertIs(scene.actors[surface.id], actor)
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 576. - 42. * math.pi)
        for i, (original, revised) in enumerate(zip(original_solids, manager.current_part.solids())):
            if i != index:
                self.assertTrue(original.is_same(revised))

        editor = owner.timeline_feature_editor(feature, manager.parametric_graph)
        with patch.object(ThickenSurfaceDialog, 'exec', lambda dialog: choose(dialog, True, True, '0.1')):
            self.assertTrue(editor())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 576. - 21. * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 576. - 42. * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 576.)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 576. - 21. * math.pi)
        self.assertIs(scene.actors[surface.id], actor)


if __name__ == '__main__':
    unittest.main()
