"""Cylindrical Thicken Cut changes exactly one persistent native solid."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.body_coloring import COLOR_ARRAY
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.offset_surface_dialog import CylindricalThickenDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.body_appearance import edit_body_appearances
from UI.model.cylindrical_surface_offset import cylindrical_solid_reference
from UI.model.cylindrical_surface_thicken import CYLINDRICAL_THICKEN_CUT_KIND, cylindrical_thicken
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import CYLINDER_OFFSET_KIND, SurfaceBody, cut_thickened_surface


def source_graph():
    cylinder = cad.Solid.make_cylinder(5., 6.)
    target = cad.Box(18., 18., 10.).translate((0., 0., 4.))
    sibling = cad.Box(2., 2., 2.).translate((6., 0., 3.))
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([cylinder, target, sibling]))})
    graph = FeatureGraph([stock], {'t': '2', 'shift': '0'})
    cylindrical_index = next(i for i, face in enumerate(graph.latest_solid.faces())
                             if face.geom_type == cad.GeomType.CYLINDER)
    identity, witness = cylindrical_solid_reference(graph, cylindrical_index)
    skin = Feature.create('Cylindrical skin', CYLINDER_OFFSET_KIND,
                          {'distance': 'shift', 'face': witness}, identity)
    target_index = next(i for i, body in enumerate(graph.latest_solid.solids())
                        if math.isclose(body.volume, target.volume))
    return graph.inserting(1, [skin]), stock, skin, target_index


def cut_feature(graph, skin, index, thickness='t'):
    return Feature.create('Thicken Cylindrical Surface Cut', CYLINDRICAL_THICKEN_CUT_KIND,
                          {'base_id': graph.latest_solid_id, 'thickness': thickness,
                           'target_body': graph.body_names[graph.latest_solid_id][index]}, skin.id)


class CylindricalThickenCutModelTest(unittest.TestCase):
    def test_preserves_center_bore_axial_limits_neighbor_topology_and_associative_archive(self):
        graph, stock, skin, index = source_graph()
        source = graph.results[skin.id]
        evidence = _brep(source.face)
        step = cut_feature(graph, skin, index)
        built = graph.inserting(2, [step])
        self.assertEqual(built.body_names[step.id], graph.body_names[stock.id])
        self.assertEqual(len(built.latest_solid.solids()), 3)
        for i, (before, after) in enumerate(zip(graph.latest_solid.solids(), built.latest_solid.solids())):
            if i != index:
                self.assertTrue(before.is_same(after))
        result = built.latest_solid.solids()[index]
        self.assertAlmostEqual(result.volume, 3240. - math.pi * 24 * 6)
        self.assertTrue(result.is_inside((4., 0., 3.)))
        self.assertFalse(result.is_inside((6., 0., 3.)))
        self.assertTrue(result.is_inside((8., 0., 3.)))
        self.assertTrue(result.is_inside((6., 0., 7.)))
        self.assertTrue(result.is_inside((6., 0., -.5)))
        self.assertIs(built.results[skin.id], source)
        self.assertEqual(_brep(source.face), evidence)
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(step, parameters={**step.parameters, 'target_body': 'missing'}))
        with self.assertRaisesRegex(ValueError, 'identified solid target'):
            built.replacing(replace(step, parameters={**step.parameters, 'symmetric': True}))
        self.assertIn(step.id, built.with_suppression([skin.id], True).blocked)

        built.set_parameters({'t': '1', 'shift': '1'})
        updated = built.latest_solid.solids()[index]
        self.assertAlmostEqual(updated.volume, 3240. - math.pi * 13 * 6)
        self.assertTrue(updated.is_inside((5.5, 0., 3.)))
        self.assertFalse(updated.is_inside((6.5, 0., 3.)))
        inward = built.replacing(replace(step, parameters={**step.parameters, 'thickness': -2.}))
        self.assertAlmostEqual(inward.latest_solid.solids()[index].volume, 3240. - math.pi * 20 * 6)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cylindrical-cut.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': [inward.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.features[-1].parameters['target_body'], step.parameters['target_body'])
        self.assertEqual(reopened.body_names[step.id], built.body_names[step.id])
        self.assertAlmostEqual(reopened.latest_solid.solids()[index].volume, updated.volume)
        self.assertEqual(history, {'undo': [graph.to_data()], 'redo': [inward.to_data()]})

    def test_capability_detected_in_live_undo_redo_and_never_silently_dropped(self):
        original, _, skin, index = source_graph()
        cut = original.inserting(2, [cut_feature(original, skin, index)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cut.fcad'
            forged = Path(directory) / 'wrong-version.fcad'
            for location in ('plain', 'live', 'undo', 'redo'):
                graph = cut if location == 'live' else original
                history = {key: [cut.to_data()] if location == key else [] for key in ('undo', 'redo')}
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)
                with ZipFile(path) as archive, ZipFile(forged, 'w') as output:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            manifest = json.loads(value)
                            self.assertEqual(manifest['version'], 20 if location == 'plain' else 27)
                            manifest['version'] = 27 if location == 'plain' else 20
                            value = json.dumps(manifest)
                        output.writestr(name, value)
                load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                with self.assertRaisesRegex(ValueError, 'alignment or cylindrical Thicken Cut'):
                    load_snapshot(forged)

    def test_native_annulus_rejects_tangent_no_op_full_removal_split_and_ambiguous_identity(self):
        cylinder = cad.Solid.make_cylinder(5., 6.)
        side = next(f for f in cylinder.faces() if f.geom_type == cad.GeomType.CYLINDER)
        tube = cylindrical_thicken(SurfaceBody(side), 2.)
        cases = (
            (cad.Box(2., 2., 2.).translate((8., 0., 3.)), 'does not remove'),
            (cad.Box(.4, .4, .4).translate((6., 0., 3.)), 'entire target'),
            (cad.Box(8., .4, .4).translate((6., 0., 3.)), 'split the target'),
        )
        for target, message in cases:
            before = _brep(target)
            with self.assertRaisesRegex(ValueError, message):
                cut_thickened_surface(tube, target, ('named',), 'named')
            self.assertEqual(_brep(target), before)
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            cut_thickened_surface(tube, cad.Part([cases[0][0], cases[1][0]]), ('named', 'named'), 'named')


class CylindricalThickenCutRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_explicit_target_restorable_preview_appearance_and_timeline_edit(self):
        plotter = pv.Plotter(off_screen=True, window_size=(520, 420))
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
        graph, stock, skin, index = source_graph()
        identities = graph.body_names[stock.id]
        target_id = identities[index]
        sibling = next(i for i, b in enumerate(graph.latest_solid.solids()) if math.isclose(b.volume, 8.))
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        manager.document_units = 'cm'
        plotter.show(auto_close=False)
        bodies = list(manager.current_part.solids())
        appearances = edit_body_appearances([], bodies, identities, [sibling], color='#00A2FE')
        browser.set_body_appearances(appearances)
        before = _brep(manager.current_part)
        preview = 'cylindrical-thicken-preview'
        skin_actor = scene.actors[skin.id]

        def invoke():
            context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
            try:
                next(a for a in context.actions() if a.text() == 'Thicken…').trigger()
            finally:
                context.deleteLater()

        def interact(*, initial_cut=False, cancel=False, thickness='0.2'):
            def run(dialog):
                stock_mesh = plotter.actors['main_part'].GetMapper().GetInput()
                if initial_cut:
                    self.assertEqual(dialog.operation.currentData(), 'cut')
                    self.assertEqual(dialog.target.currentData(), target_id)
                else:
                    dialog.direction.setCurrentIndex(1)
                    dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
                    self.assertIsNone(dialog.target.currentData())
                    dialog.preview_button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('Choose one solid target', dialog.message.text())
                    dialog.target.setCurrentIndex(dialog.target.findData(target_id))
                self.assertFalse(dialog.direction.isEnabled())
                self.assertFalse(dialog.direction.currentData())
                dialog.distance.setText(thickness)
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                self.assertFalse(plotter.actors[preview].GetPickable())
                neighbor_mesh = pv.wrap(plotter.actors['main_part'].GetMapper().GetInput())
                self.assertNotEqual(neighbor_mesh.n_cells, stock_mesh.GetNumberOfCells())
                visible = set(np.asarray(neighbor_mesh['face_id']))
                self.assertFalse(visible.intersection(manager.solid_body_face_ids(index)))
                self.assertEqual(visible.intersection(manager.solid_body_face_ids(sibling)),
                                 manager.solid_body_face_ids(sibling))
                neighbor_ids = tuple(manager.solid_body_face_ids(sibling))
                sibling_triangles = np.isin(np.asarray(neighbor_mesh['face_id']), neighbor_ids)
                self.assertTrue(sibling_triangles.any())
                self.assertTrue((np.asarray(neighbor_mesh.cell_data[COLOR_ARRAY])[sibling_triangles, :3]
                                 == [0, 162, 254]).all())
                self.assertEqual(browser.body_appearance_snapshot(), appearances)
                self.assertIs(scene.actors[skin.id], skin_actor)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                return dialog.result()
            return run

        original_mapper = plotter.actors['main_part'].GetMapper()
        original_input = original_mapper.GetInput()
        with patch.object(CylindricalThickenDialog, 'exec', interact(cancel=True)):
            invoke()
        self.assertIs(original_mapper.GetInput(), original_input)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(_brep(manager.current_part), before)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn(preview, plotter.actors)

        with patch.object(CylindricalThickenDialog, 'exec', interact()):
            invoke()
        applied = manager.parametric_graph.features[-1]
        self.assertEqual(applied.kind, CYLINDRICAL_THICKEN_CUT_KIND)
        self.assertTrue(manager.current_part.solids()[sibling].is_same(bodies[sibling]))
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 3240. - math.pi * 24 * 6)
        self.assertEqual(browser.body_appearance_snapshot(), appearances)

        with patch.object(CylindricalThickenDialog, 'exec', interact(initial_cut=True, thickness='0.1')):
            self.assertTrue(owner.timeline_feature_editor(applied, manager.parametric_graph)())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 3240. - math.pi * 11 * 6)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 3240. - math.pi * 24 * 6)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[index].volume, 3240.)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(browser.body_appearance_snapshot(), appearances)
        self.assertIs(scene.actors[skin.id], skin_actor)
        self.assertNotIn(preview, plotter.actors)
