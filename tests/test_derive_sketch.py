"""Native linked planar profiles, exact hole extrusion and reviewed local detachment."""

from dataclasses import replace
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile
import json

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_external_component_reference import box, save
from UI.main.content import LayoutManager
from UI.main.derive_sketch_commands import DerivedSketchChoice
from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.derive_sketch import (
    DERIVE_SKETCH_KIND, prepare_derive_sketch_break, prepare_derive_sketch_insert,
    prepare_derive_sketch_update, read_derive_sketch_source,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class SketchSourceFixture:
    def make_source(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source_path = self.folder / 'Planar source.fcad'
        self.revised_path = self.folder / 'revised' / self.source_path.name
        self.revised_path.parent.mkdir()
        plane = Feature.create('Rotated and translated support', 'datum_plane', {
            'origin': [10., 20., 30.], 'x_dir': [1., 0., 0.], 'normal': [0., -1., 0.],
        })
        outline = {'a': [-5., -4.], 'b': [5., -4.], 'c': [5., 4.], 'd': [-5., 4.], 'center': [0., 0.]}
        self.profile_step = Feature.create('Plate outline', 'planar_sketch', {
            'points': outline, 'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']},
                                            {'type': 'circle', 'center': 'center', 'radius': 2.}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]}],
        }, plane.id)
        other_plane = Feature.create('Unused plane', 'datum_plane', {'origin': [80., 0., 0.]})
        self.other_step = Feature.create('Other sketch', 'planar_sketch', {
            'points': {'other': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'other', 'radius': 3.}],
        }, other_plane.id)
        self.source_graph = FeatureGraph([plane, self.profile_step, other_plane, self.other_step])
        save_snapshot(self.source_path, None, [], [], feature_graph=self.source_graph)
        args = {**self.profile_step.parameters, 'entities': [
            self.profile_step.parameters['entities'][0], {'type': 'circle', 'center': 'center', 'radius': 2.5},
        ]}
        revised = self.source_graph.replacing(replace(self.profile_step, parameters=args))
        revised = revised.replacing(replace(self.other_step, parameters={
            'points': {'other': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'other', 'radius': 9.}],
        }))
        save_snapshot(self.revised_path, None, [], [], feature_graph=revised)
        self.destination = FeatureGraph([box('Local anchor', (2., 2., 2.), (-50., 0., 0.))])

    @staticmethod
    def annulus(sketch):
        return next(i for i, profile in enumerate(sketch.profiles) if len(profile.inner_wires()) == 1)


class ModelDerivedSketchTest(SketchSourceFixture, TestCase):
    def setUp(self):
        self.make_source()

    def test_exact_selected_profile_native_extrusion_update_and_offline_snapshot(self):
        source = read_derive_sketch_source(self.source_path)
        self.assertEqual([item.name for item in source.sketches], ['Plate outline', 'Other sketch'])
        graph, key = prepare_derive_sketch_insert(self.destination, source, self.profile_step.id)
        self.assertEqual(len(graph.features), 2)
        self.assertEqual(graph.feature_step(key).kind, DERIVE_SKETCH_KIND)
        self.assertNotIn(str(self.source_path), json.dumps(graph.to_data()))
        sketch = graph.results[key]
        self.assertEqual(tuple(sketch.plane.origin), (10., 20., 30.))
        self.assertEqual(tuple(sketch.plane.z_dir), (0., -1., 0.))
        region = self.annulus(sketch)
        self.assertAlmostEqual(sketch.profiles[region].area, 80. - 4. * pi, places=7)
        extrusion = Feature.create('Plate with true through bore', 'extrude', {
            'distance': 3., 'operation': 'new_body', 'along_sketch_normal': True,
            'base_id': graph.latest_solid_id, **ActionManager.profile_selection_parameters(sketch, region),
        }, key)
        receiver = graph.inserting(len(graph.features), [extrusion])
        updated = prepare_derive_sketch_update(receiver, key, read_derive_sketch_source(self.revised_path))
        self.assertEqual(updated.body_names[extrusion.id], receiver.body_names[extrusion.id])
        self.assertEqual(updated.results[key].profile_keys, sketch.profile_keys)
        self.assertTrue(updated.latest_solid.solids()[0].is_same(self.destination.latest_solid.solids()[0]))
        self.assertAlmostEqual(updated.latest_solid.solids()[1].volume, 3. * (80. - 6.25 * pi), places=6)
        self.assertAlmostEqual(updated.latest_solid.solids()[1].center().Y, 18.5, places=6)
        target = self.folder / 'Receiver.fcad'
        save(target, updated, {'undo': [receiver.to_data()], 'redo': []})
        self.source_path.unlink()
        self.revised_path.unlink()
        with patch('UI.model.derive_sketch.read_source_bytes', side_effect=AssertionError('unexpected source access')):
            _, _, _, loaded, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(loaded.results[key].profile_keys, sketch.profile_keys)
        self.assertEqual(history['undo'][0], receiver.to_data())
        with ZipFile(target) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 68)

    def test_unrelated_revision_change_keeps_native_selected_profile_objects(self):
        source = read_derive_sketch_source(self.source_path)
        graph, key = prepare_derive_sketch_insert(self.destination, source, self.profile_step.id)
        changed_other = self.source_graph.replacing(replace(self.other_step, parameters={
            'points': {'other': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'other', 'radius': 4.}],
        }))
        save_snapshot(self.revised_path, None, [], [], feature_graph=changed_other)
        updated = prepare_derive_sketch_update(graph, key, read_derive_sketch_source(self.revised_path))
        self.assertIs(updated.results[key], graph.results[key])
        self.assertNotEqual(updated.feature_step(key).parameters['revision'], source.revision)
        self.assertIs(updated.latest_solid, graph.latest_solid)

    def test_closed_arc_support_retains_exact_semicircle_area(self):
        plane = Feature.create('World', 'datum_plane', {})
        sketch = Feature.create('Semicircle', 'planar_sketch', {
            'points': {'left': [-3., 0.], 'right': [3., 0.], 'top': [0., 3.]},
            'entities': [{'type': 'arc', 'points': ['left', 'top', 'right']},
                         {'type': 'line', 'points': ['right', 'left']}],
        }, plane.id)
        save_snapshot(self.revised_path, None, [], [], feature_graph=FeatureGraph([plane, sketch]))
        source = read_derive_sketch_source(self.revised_path)
        result, key = prepare_derive_sketch_insert(FeatureGraph(), source, sketch.id)
        native = result.results[key].profiles[0]
        self.assertAlmostEqual(native.area, 4.5 * pi, places=7)
        self.assertEqual(sorted(edge.geom_type.name for edge in native.edges()), ['CIRCLE', 'LINE'])

    def test_break_turns_derived_sketch_into_editable_local_profile_same_id(self):
        graph, key = prepare_derive_sketch_insert(FeatureGraph(), read_derive_sketch_source(self.source_path),
                                                  self.profile_step.id)
        sketch = graph.results[key]
        extrusion = Feature.create('Plate', 'extrude', {
            'distance': 2., 'operation': 'new_body', 'along_sketch_normal': True,
            **ActionManager.profile_selection_parameters(sketch, self.annulus(sketch)),
        }, key)
        graph = graph.inserting(len(graph.features), [extrusion])
        detached = prepare_derive_sketch_break(graph, key)
        local = detached.feature_step(key)
        self.assertEqual(local.kind, 'planar_sketch')
        self.assertNotIn('source_sketch', local.parameters)
        self.assertEqual(detached.feature_step(extrusion.id).input_id, key)
        self.assertAlmostEqual(detached.latest_solid.volume, graph.latest_solid.volume)
        self.assertEqual(detached.results[key].profile_keys, sketch.profile_keys)
        args = local.parameters
        args['entities'][1]['radius'] = 3.
        edited = detached.replacing(replace(local, parameters=args))
        self.assertAlmostEqual(edited.latest_solid.volume, 2. * (80. - 9. * pi), places=6)
        self.assertEqual(edited.body_names[extrusion.id], detached.body_names[extrusion.id])

    def test_rejects_profile_topology_changes_impostor_formula_and_nested_sources(self):
        graph, key = prepare_derive_sketch_insert(FeatureGraph(), read_derive_sketch_source(self.source_path),
                                                  self.profile_step.id)
        simpler = self.source_graph.replacing(replace(self.profile_step, parameters={
            'entities': self.profile_step.parameters['entities'][:1],
            'points': self.profile_step.parameters['points'],
        }))
        save_snapshot(self.revised_path, None, [], [], feature_graph=simpler)
        with self.assertRaisesRegex(ValueError, 'profile topology changed'):
            prepare_derive_sketch_update(graph, key, read_derive_sketch_source(self.revised_path))
        named = Feature.create('Plate outline', 'planar_sketch', self.profile_step.parameters, self.profile_step.input_id)
        impostor = FeatureGraph([self.source_graph.features[0], named])
        save_snapshot(self.revised_path, None, [], [], feature_graph=impostor)
        with self.assertRaisesRegex(ValueError, 'same eligible sketch identity'):
            prepare_derive_sketch_update(graph, key, read_derive_sketch_source(self.revised_path))
        formula = replace(self.other_step, parameters={'entities': [{'type': 'circle', 'center': [0., 0.], 'radius': '3 mm'}]})
        formula_graph = FeatureGraph([self.source_graph.features[2], formula])
        save_snapshot(self.revised_path, None, [], [], feature_graph=formula_graph)
        with self.assertRaisesRegex(ValueError, 'No eligible closed sketches'):
            read_derive_sketch_source(self.revised_path)
        save_snapshot(self.revised_path, None, [], [], feature_graph=graph)
        with self.assertRaisesRegex(ValueError, 'without components or other derived'):
            read_derive_sketch_source(self.revised_path)

    def test_malformed_plane_rejected_even_when_suppressed_and_lower_format_fails(self):
        graph, key = prepare_derive_sketch_insert(FeatureGraph(), read_derive_sketch_source(self.source_path),
                                                  self.profile_step.id)
        step = graph.feature_step(key)
        step.parameters['frame']['x_dir'] = step.parameters['frame']['normal']
        with self.assertRaisesRegex(ValueError, 'orthonormal frame'):
            graph.replacing(replace(step, suppressed=True))
        target = self.folder / 'Invalid version.fcad'
        save_snapshot(target, None, [], [], feature_graph=graph)
        with ZipFile(target) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(contents['manifest.json'])
        manifest['version'] = 67
        contents['manifest.json'] = json.dumps(manifest)
        with ZipFile(target, 'w') as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
        with self.assertRaisesRegex(ValueError, 'Invalid derived sketch version'):
            load_snapshot(target, include_feature_graph=True)


class NativeDerivedSketchTest(SketchSourceFixture, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.make_source()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.documents = Mock(current=Mock(path=None))
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)

    def invoke(self, command, kind, *, approve=True, path=None):
        seen = []

        def respond():
            dialog = self.app.activeModalWidget()
            seen.append(type(dialog))
            if not isinstance(dialog, kind):
                if dialog is not None:
                    dialog.reject()
                return
            if kind == DerivedSketchChoice:
                dialog.table.selectRow(0)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok if approve
                                      else QtWidgets.QDialogButtonBox.Cancel).click()
            else:
                dialog.button(QtWidgets.QMessageBox.Ok if approve else QtWidgets.QMessageBox.Cancel).click()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(respond)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(path or self.source_path), '')):
                result = self.owner.run_browser_command(command)
        finally:
            timer.stop()
        self.assertEqual(seen, [kind], self.owner.report_status.call_args_list)
        return result

    def test_native_insert_browser_shows_profiles_then_extrude_update_break_undo(self):
        self.assertFalse(self.invoke('insert_derived_sketch', DerivedSketchChoice, approve=False))
        self.assertIsNone(self.manager.parametric_graph)
        self.assertTrue(self.invoke('insert_derived_sketch', DerivedSketchChoice))
        graph = self.manager.parametric_graph
        key = graph.features[0].id
        row = self.browser.object_rows['sketch', key]
        self.assertIn('Planar source.fcad', row.toolTip(0))
        menu = self.browser._object_menu(row)
        self.addCleanup(menu.deleteLater)
        self.assertIn('Update Derived Sketch from File…', {action.text() for action in menu.actions()})
        self.assertIn('Break Derived Sketch Link…', {action.text() for action in menu.actions()})
        self.assertFalse(any(action.text() == 'Edit Sketch' and action.isEnabled() for action in menu.actions()))
        # The viewport-owned profile is selectable in an ordinary native
        # Extrude, not an approximate imported outline or UI-only marker.
        region = self.annulus(graph.results[key])
        pick = next(i for i, profile in enumerate(self.manager.profiles) if profile['profile_index'] == region)
        dialog = ExtrudeDialog(self.manager, pick, self.owner.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        self.assertEqual(dialog.extrusion_arguments()[0], (pick,))
        dialog.distance.setValue(3.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 3. * (80. - 4. * pi), places=6)
        arguments = dialog.extrusion_arguments()
        dialog.accept()
        extrusion = self.manager.commit_parametric_extrusion(*arguments)
        self.assertAlmostEqual(self.manager.current_part.volume, 3. * (80. - 4. * pi), places=6)
        self.assertFalse(self.invoke(f'derive_sketch:update:{key}', QtWidgets.QMessageBox, approve=False,
                                     path=self.revised_path))
        self.assertTrue(self.invoke(f'derive_sketch:update:{key}', QtWidgets.QMessageBox, path=self.revised_path))
        self.assertAlmostEqual(self.manager.current_part.volume, 3. * (80. - 6.25 * pi), places=6)
        self.assertTrue(self.invoke(f'derive_sketch:detach:{key}', QtWidgets.QMessageBox))
        self.assertEqual(self.manager.parametric_graph.feature_step(key).kind, 'planar_sketch')
        self.assertEqual(self.manager.parametric_graph.feature_step(extrusion).input_id, key)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.feature_step(key).kind, DERIVE_SKETCH_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, 3. * (80. - 4. * pi), places=6)
