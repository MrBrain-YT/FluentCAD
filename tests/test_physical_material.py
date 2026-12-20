"""Physical Material command, exact Properties, undo ordering and saved graph state."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_material import edit_body_materials, material_for_body
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class MaterialValidationTest(unittest.TestCase):
    def test_demo_cut_retains_material_targets(self):
        path = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        graph = load_snapshot(path, include_feature_graph=True)[-1]
        names = graph.body_names[graph.latest_solid_id]
        self.assertTrue(names)
        self.assertTrue(all(names))
        self.assertEqual(len(names), len(set(names)))
        material = {'name': 'Steel', 'density_kg_m3': 7850}
        updated = graph.edit_body_material(range(len(names)), material)
        self.assertTrue(updated.is_material_only_edit_of(graph))
        self.assertTrue(all(updated.body_material(i) == material for i in range(len(names))))

    def test_legacy_multibody_conversion_preserves_the_reviewed_target(self):
        import build123d as cad

        from UI.model.legacy_material import prepare_legacy_material
        from UI.model.legacy_conversion import restore_snapshot

        left = cad.Solid.make_box(4, 2, 3)
        right = cad.Solid.make_box(4, 2, 3).moved(cad.Pos(20, 0, 0))
        part = cad.Compound([left, right])
        selected = max(range(2), key=lambda index: part.solids()[index].center().X)
        saved, (index,) = prepare_legacy_material(part, (), (), {'entries': [], 'cursor': 0}, (selected,))
        material = {'name': 'Copper', 'density_kg_m3': 8960.}
        assigned = saved.edit_body_material((index,), material)
        self.assertEqual(assigned.body_material(index), material)
        self.assertIsNone(assigned.body_material(1 - index))
        self.assertGreater(assigned.latest_solid.solids()[index].center().X, 20.)
        restored, undo, redo, timeline = restore_snapshot(assigned)
        self.assertEqual(sorted(s.center().X for s in restored.solids()), [2., 22.])
        self.assertEqual((undo, redo, timeline), ([], [], {'entries': [], 'cursor': 0}))

        duplicate = cad.Compound([left, cad.Solid.make_box(4, 2, 3)])
        with self.assertRaisesRegex(ValueError, 'cannot be matched uniquely'):
            prepare_legacy_material(duplicate, (), (), {'entries': [], 'cursor': 0}, (0,))

    def test_cut_split_does_not_transfer_material_to_either_fragment(self):
        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [12, 4, 4]})
        graph = FeatureGraph([base]).edit_body_material((0,), {'name': 'Steel', 'density_kg_m3': 7850})
        cut = Feature.create('Split stock', 'primitive', {
            'type': 'box', 'dimensions': [2, 6, 6], 'position': [0, 0, 0], 'operation': 'cut',
        }, base.id)
        changed = graph.inserting(len(graph.features), [cut])
        self.assertEqual(len(changed.latest_solid.solids()), 2)
        self.assertEqual(changed.body_names[cut.id], (None, None))
        self.assertEqual([changed.body_material(i) for i in range(2)], [None, None])
        self.assertEqual(graph.body_material(0)['name'], 'Steel')

    def test_material_base_color_version_gates_current_and_history(self):
        import json
        from zipfile import ZipFile

        from UI.model.component_graph import component_occurrence_projection, create_components_from_bodies, prepare_child_component

        feature = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 4, 3]})
        graph, (root,) = create_components_from_bodies(FeatureGraph([feature]), [(0, 'Root part')])
        occurrence = component_occurrence_projection(graph)[0][root].occurrence.identity
        graph, _child = prepare_child_component(graph, occurrence, 'Nested group')
        tinted = graph.edit_body_material([0], {'name': 'Copper', 'density_kg_m3': 8960., 'base_color': '#C8754A'})
        self.assertEqual(tinted.body_material_base_colors(), {0: '#c8754a'})
        self.assertIs(tinted.latest_solid, graph.latest_solid)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'nested-tint.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [tinted.to_data()]})
            with ZipFile(path) as old:
                files = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 218)
            load_snapshot(path, include_feature_graph=True)
            forged = Path(directory) / 'old-version.fcad'
            manifest['version'] = 217
            with ZipFile(forged, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'base color'):
                load_snapshot(forged)

    def test_duplicates_and_bad_density_cannot_attach_to_a_different_body(self):
        value = {'name': 'Stone', 'density_kg_m3': 2400}
        for names in ((), (None,), ('repeated', 'repeated')):
            with self.subTest(names=names):
                with self.assertRaises(ValueError):
                    edit_body_materials({}, names, [0], value)
        for density in (0, -30, float('nan'), float('inf'), True):
            with self.subTest(density=density):
                with self.assertRaises(ValueError):
                    edit_body_materials({}, ('body:a',), [0], {**value, 'density_kg_m3': density})
        self.assertIsNone(material_for_body({'repeated': value}, ('repeated', 'repeated'), 0))


class PhysicalMaterialWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def release_widget(widget):
        # The mocked modal calls do not spin Qt's event loop. Finish deferred
        # dialog deletion while the owning window and renderer are both alive.
        for dialog in widget.findChildren(QtWidgets.QDialog, options=QtCore.Qt.FindDirectChildrenOnly):
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)

    def test_legacy_material_cancel_apply_undo_and_redo(self):
        import build123d as cad

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.release_widget, owner.window)
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(plotter)
        manager.display_result(cad.Solid.make_box(8, 4, 2))
        original = manager.current_part

        def choose(dialog):
            self.assertIsNone(dialog.remove)
            dialog.name.setText('Copper')
            dialog.density.setText('8900')
            dialog.accept()
            return dialog.result()

        with patch.object(PhysicalMaterialDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
            self.assertFalse(owner.open_physical_material({('body', 0)}))
        self.assertIs(manager.current_part, original)
        self.assertIsNone(manager.parametric_graph)
        with patch.object(PhysicalMaterialDialog, 'exec', choose):
            self.assertTrue(owner.open_physical_material({('body', 0)}))
        self.assertEqual(manager.parametric_graph.body_material(0)['density_kg_m3'], 8900.)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.parametric_graph)
        self.assertAlmostEqual(manager.current_part.volume, original.volume)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_material(0)['density_kg_m3'], 8900.)

    def test_library_drop_on_legacy_browser_body_reviews_then_updates_only_that_body(self):
        import build123d as cad

        from UI.main.material_library_dialog import MaterialLibraryDialog
        from UI.main.panel_inputs import PanelInputs

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.release_widget, owner.window)
        owner.report_status = Mock()
        owner.panel_inputs = PanelInputs(owner)
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = ModelBrowser()
        self.addCleanup(self.release_widget, owner.model_browser)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        owner.settings = QtCore.QSettings(str(Path(folder.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        original = cad.Compound([cad.Solid.make_box(4, 2, 3),
                                 cad.Solid.make_box(4, 2, 3).moved(cad.Pos(20, 0, 0))])
        manager.display_result(original)
        owner.model_browser.refresh(manager)
        target = max(range(2), key=lambda i: original.solids()[i].center().X)
        key = ('body', target)
        self.assertIn(key, owner.model_browser.object_rows)
        preset = {'name': 'Copper', 'density_kg_m3': 8960.}
        confirm = False

        def execute(dialog):
            if isinstance(dialog, MaterialLibraryDialog):
                self.assertTrue(dialog.table.dragEnabled())
                dialog.material_drop = key, preset.copy()
                return QtWidgets.QDialog.Rejected  # Drop closes the library before review.
            self.assertIsInstance(dialog, PhysicalMaterialDialog)
            self.assertEqual(dialog.name.text(), 'Copper')
            self.assertIsNone(manager.parametric_graph)
            if confirm:
                dialog.accept()
                return dialog.result()
            return QtWidgets.QDialog.Rejected

        with patch.object(PanelInputs, 'exec_dialog', lambda _self, dialog: execute(dialog)):
            self.assertFalse(owner.manage_materials())
            self.assertIsNone(manager.parametric_graph)
            confirm = True
            self.assertTrue(owner.manage_materials())
        graph = manager.parametric_graph
        right = max(range(2), key=lambda i: graph.latest_solid.solids()[i].center().X)
        self.assertEqual(graph.body_material(right), preset)
        self.assertIsNone(graph.body_material(1 - right))
        file = Path(folder.name) / 'legacy-with-material.fcad'
        save_snapshot(file, manager.current_part, [], [], feature_graph=graph)
        loaded = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(loaded.body_material(right), preset)
        self.assertIsNone(loaded.body_material(1 - right))

    def test_optional_base_color_precedence_and_undo_preserve_actor_identity(self):
        import numpy as np

        from UI.main.body_coloring import COLOR_ARRAY

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.release_widget, owner.window)
        owner.action_manager, owner.report_status = manager, Mock()
        browser = owner.model_browser = ModelBrowser(owner.window)
        manager.timeline_callback = lambda: browser.refresh(manager)
        feature = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 4, 3]})
        graph = FeatureGraph([feature])
        manager.install_parametric_graph(graph)
        actor = plotter.actors['main_part']
        body_key = graph.body_names[graph.latest_solid_id][0]
        self.assertNotIn(COLOR_ARRAY, actor.mapper.dataset.cell_data)

        def confirm(dialog):
            dialog.name.setText('Custom copper')
            dialog.density.setText('8900.')
            dialog.base_color.setText('bad')
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            self.assertIn('#RRGGBB', dialog.error.text())
            dialog.base_color.setText('#C8754A')
            dialog.accept()
            return dialog.result()

        with patch.object(PhysicalMaterialDialog, 'exec', confirm):
            self.assertTrue(owner.open_physical_material({('body', 0)}))
        self.assertEqual(manager.parametric_graph.body_material(0)['base_color'], '#c8754a')
        self.assertIs(plotter.actors['main_part'], actor)
        array = actor.mapper.dataset.cell_data[COLOR_ARRAY]
        self.assertTrue(np.all(array[:, :3] == (200, 117, 74)))
        browser.set_body_appearances([{'body': body_key, 'color': '#13579b'}])
        self.assertTrue(np.all(actor.mapper.dataset.cell_data[COLOR_ARRAY][:, :3] == (19, 87, 155)))
        browser.set_body_appearances([])
        self.assertTrue(np.all(actor.mapper.dataset.cell_data[COLOR_ARRAY][:, :3] == (200, 117, 74)))
        self.assertFalse(browser.body_appearance_snapshot())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(COLOR_ARRAY, actor.mapper.dataset.cell_data)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(np.all(actor.mapper.dataset.cell_data[COLOR_ARRAY][:, :3] == (200, 117, 74)))
        self.assertEqual(len(manager.parametric_graph.features), 1)
        self.assertIs(plotter.actors['main_part'], actor)

    def test_browser_assignment_undo_redo_and_reopen_use_density_without_geometry_changes(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [10, 20, 30]})
        second = Feature.create('Other', 'primitive',
                                {'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0]}, first.id)
        graph = FeatureGraph([first, second])
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.release_widget, owner.window)
        owner.action_manager = manager
        owner.report_status = Mock()
        owner.model_browser = browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        source = manager.current_part
        actor = plotter.actors['main_part']
        body_name = graph.body_names[graph.latest_solid_id][0]
        self.assertIsNotNone(body_name)
        appearances = [{'body': body_name, 'color': '#13579b'}]
        browser.set_body_appearances(appearances)

        def material_exec(dialog):
            dialog.name.setText('<Material & name>')
            dialog.density.setText('NaN')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertTrue(dialog.error.text())
            dialog.density.setText('2700,5')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        def run_menu(text):
            menu = browser._object_menu(browser.object_rows[('body', 0)])
            action = next(item for item in menu.actions() if item.text() == text)
            self.assertTrue(action.isEnabled())
            action.trigger()
            menu.deleteLater()

        def property_text(dialog):
            texts.append(dialog.text())
            self.assertEqual(dialog.textFormat(), QtCore.Qt.PlainText)
            return QtWidgets.QDialog.Accepted

        texts = []
        with patch.object(PhysicalMaterialDialog, 'exec', material_exec):
            run_menu('Physical Material…')
        with patch.object(QtWidgets.QMessageBox, 'exec', property_text):
            run_menu('Body Properties')
            self.assertTrue(owner.show_body_properties(1))
        self.assertIn('Physical Material: <Material & name>', texts[0])
        self.assertIn('Mass: 0.016203 kg', texts[0])
        self.assertIn('Volume: 6000.0000 mm³', texts[0])
        self.assertIn('Mass is unavailable', texts[1])
        self.assertEqual(browser.body_appearance_snapshot(), appearances)
        self.assertIs(manager.current_part, source)
        self.assertIs(plotter.actors['main_part'], actor)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.parametric_graph.body_material(0))
        self.assertIs(manager.current_part, source)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_material(0)['density_kg_m3'], 2700.5)
        self.assertIs(plotter.actors['main_part'], actor)
        self.assertEqual(len(manager.parametric_graph.features), 2)

        # A regular modelling candidate need not have been constructed with a
        # cached previous graph. Installation carries metadata by lineage.
        moved = Feature.create('Move selected body', 'move',
                               {'translation': [70, 0, 0], 'body_targets': [body_name]}, second.id)
        manager.install_parametric_graph(FeatureGraph([first, second, moved]))
        def assert_assignment(graph):
            index = graph.body_names[graph.latest_solid_id].index(body_name)
            self.assertEqual(graph.body_material(index)['density_kg_m3'], 2700.5)
            self.assertIsNone(graph.body_material(1 - index))

        assert_assignment(manager.parametric_graph)
        self.assertTrue(manager.undo_solid())  # Undo Move first, not the material.
        assert_assignment(manager.parametric_graph)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.parametric_graph.body_material(0))
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        assert_assignment(manager.parametric_graph)
        with tempfile.TemporaryDirectory() as location:
            file = Path(location) / 'material.fcad'
            save_snapshot(file, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                          graph_history={'undo': manager.graph_undo, 'redo': manager.graph_redo})
            _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
        assert_assignment(loaded)
        self.assertIn('body_materials', history['undo'][-1])
        self.assertNotIn('body_materials', history['undo'][0])
        manager.install_parametric_graph(loaded, reset_history=True)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(loaded.body_material(0), manager.parametric_graph.body_material(0))

        # Explicit multi-body assignment, then remove only the clicked body.
        with patch.object(PhysicalMaterialDialog, 'exec', material_exec):
            self.assertTrue(owner.open_physical_material({('body', 0), ('body', 1)}))
        self.assertEqual(manager.parametric_graph.body_material(0), manager.parametric_graph.body_material(1))

        def remove_exec(dialog):
            dialog.remove.click()
            return dialog.result()

        with patch.object(PhysicalMaterialDialog, 'exec', remove_exec):
            self.assertTrue(owner.open_physical_material({('body', 1)}))
        self.assertIsNone(manager.parametric_graph.body_material(1))
        self.assertTrue(manager.undo_solid())
        self.assertIsNotNone(manager.parametric_graph.body_material(1))


if __name__ == '__main__':
    unittest.main()
