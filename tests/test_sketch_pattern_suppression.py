import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_pattern_distribution as pattern_fixture
import test_sketch_scene_constraints as native_fixture

from UI.main.sketch_pattern_instances import RectangularPatternInstances
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_pattern import has_sketch_pattern_suppression_manifest
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def designs():
    sketch, plain = pattern_fixture.design()
    plain.edit(sketch.id, parameters=pattern_fixture.pattern(plain, sketch.id))
    return sketch, plain


class SketchPatternSuppressionTest(unittest.TestCase):
    def test_geometry_profile_and_stable_ids_rebuild_and_save_reopen(self):
        sketch, plain = designs()
        params = pattern_fixture.pattern(plain, sketch.id, symmetric_x=True, count_y=2)
        plain.edit(sketch.id, parameters=params)
        source = plain.results[sketch.id]
        start_ids = {name for name, _ in source.pattern_edges}
        params['patterns'][0]['suppressed_instances'] = ['-1:0', '0:1']
        plain.edit(sketch.id, parameters=params)
        after = plain.results[sketch.id]
        self.assertEqual({name for name, _ in after.pattern_edges},
                         start_ids - {'pattern:test:-1:0:edge:0', 'pattern:test:0:1:edge:0'})
        self.assertEqual(len(after.pattern_points), len(source.pattern_points) - 2)
        self.assertEqual(len(after.profiles), len(source.profiles) - 2)
        self.assertEqual({tuple(center) for center in after.constraint_status.points.values()},
                         {tuple(center) for center in source.constraint_status.points.values()})
        self.assertFalse(any(edge.arc_center.X == -4 and edge.arc_center.Y == 0 for _, edge in after.pattern_edges))
        center = [face for face in after.profiles if abs(face.center().X) + abs(face.center().Y) < 1e-6]
        self.assertEqual(len(center), 1)
        keep = next(index for index, face in enumerate(after.profiles) if abs(face.center().X - 4) < 1e-6
                    and abs(face.center().Y) < 1e-6)
        extrude = Feature.create('Extrude surviving copy', 'extrude',
                                 {'distance': 2, 'profile_key': after.profile_keys[keep]}, sketch.id)
        graph = FeatureGraph([*plain.features, extrude], plain.parameters, previous=plain)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Pattern.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        resized = loaded.features[1].parameters
        resized['patterns'][0]['count_x'] = 5
        loaded.edit(sketch.id, parameters=resized)
        self.assertIn(after.profile_keys[keep], loaded.results[sketch.id].profile_keys)
        self.assertAlmostEqual(loaded.latest_solid.center().X, 4.)
        self.assertNotIn('pattern:test:-1:0:edge:0', {name for name, _ in loaded.results[sketch.id].pattern_edges})

    def test_invalid_masks_refuse_atomically(self):
        sketch, graph = designs()
        before = graph.to_data()
        for mask, message in ((['0:0'], 'original'), (['-1:0'], 'current pattern'),
                              (['01:0'], 'current pattern'), (['1:0', '1:0'], 'unique'),
                              (['1:0', '2:0'], 'at least one'), ('1:0', 'Invalid suppressed')):
            with self.subTest(mask=mask), self.assertRaisesRegex(ValueError, message):
                graph.edit(sketch.id, parameters=pattern_fixture.pattern(graph, sketch.id, suppressed_instances=mask))
            self.assertEqual(graph.to_data(), before)

    def test_downstream_witness_and_projected_fallback_do_not_switch_to_other_geometry(self):
        sketch, graph = designs()
        source = graph.results[sketch.id]
        profile = next(i for i, face in enumerate(source.profiles) if abs(face.center().X - 8) < 1e-6)
        selection = {'profile_index': profile, 'profile_count': len(source.profiles),
                     'profile_key': source.profile_keys[profile],
                     'profile_witness': sketch_profile_witness(source, profile), 'distance': 2}
        self.assertIsNotNone(selection['profile_witness'])
        extrusion = Feature.create('Extrude one patterned circle', 'extrude', selection, sketch.id)
        extruded = FeatureGraph([*graph.features, extrusion], graph.parameters, previous=graph)
        before = extruded.to_data()
        with self.assertRaisesRegex(ValueError, 'profile depends on a suppressed'):
            extruded.edit(sketch.id, parameters=pattern_fixture.pattern(extruded, sketch.id, suppressed_instances=['2:0']))
        self.assertEqual(extruded.to_data(), before)
        self.assertAlmostEqual(extruded.latest_solid.center().X, 8.)

        curves = projectable_sketch_curves(source)
        index = next(i for i, (name, _) in enumerate(curves) if name == 'derived:pattern:test:2:0:edge:0')
        links, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, index, None, cad.Plane.XY)
        projected = Feature.create('Projection', 'planar_sketch', {'links': [links], 'entities': []},
                                   graph.features[0].id)
        built = FeatureGraph([*graph.features, projected], graph.parameters, previous=graph)
        self.assertIn('fallback', built.features[-1].parameters['links'][0])
        before = built.to_data()
        with self.assertRaisesRegex(ValueError, 'projection depends on a suppressed'):
            built.edit(sketch.id, parameters=pattern_fixture.pattern(built, sketch.id, suppressed_instances=['2:0']))
        self.assertEqual(built.to_data(), before)

    def test_native_include_checkboxes_preview_cancel_apply_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = pattern_fixture.design()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0), ('point', 'p')])

        class Owner:
            action_manager = manager
            window = QtWidgets.QWidget()

            def disable_active_tool(self):
                manager.stop_sketch_modifier()

            def show_sketch_modifier_panel(self, panel):
                panel.session = manager.sketch_modifier
                panel.show()
                self.panel = panel

            def stop_sketch_modifier(self):
                manager.stop_sketch_modifier()
                self.panel.close()

        owner = Owner()
        messages = []
        manager.status_callback = messages.append
        tool = SketchToolSettings(owner)
        tool.start('rectangular')
        panel = owner.panel
        self.addCleanup(panel.close)
        panel.numbers[0].setValue(3)
        panel.numbers[2].setValue(4.)
        options = panel.findChild(RectangularPatternInstances)
        symmetric = next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text() == 'Symmetric X')

        def click(box):
            QtTest.QTest.mouseClick(box, QtCore.Qt.LeftButton, pos=QtCore.QPoint(8, box.height() // 2))

        click(symmetric)
        self.assertEqual(set(options.controls), {'-1:0', '1:0'})
        self.assertNotIn('0:0', options.controls)
        select_axis = next(btn for btn in panel.findChildren(QtWidgets.QPushButton) if btn.text() == 'Select Direction')
        QtTest.QTest.mouseClick(select_axis, QtCore.Qt.LeftButton)
        hover(-2, -4)
        manager._on_click()
        original_actors = len(manager.sketch_modifier.preview)
        click(options.controls['-1:0'])
        self.assertLess(len(manager.sketch_modifier.preview), original_actors)
        click(options.controls['1:0'])
        self.assertIn('Keep at least one', messages[-1])
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertFalse(manager.history_edit_graph.results[sketch.id].pattern_edges)
        click(options.controls['1:0'])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(manager.history_edit_graph.results[sketch.id].pattern_edges)

        tool.start('rectangular')
        QtTest.QTest.mouseClick(select_axis, QtCore.Qt.LeftButton)
        hover(-2, -4)
        manager._on_click()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[sketch.id]
        self.assertEqual([edge.arc_center.X for _, edge in result.pattern_edges], [4.])
        self.assertEqual(len(result.pattern_points), 1)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[sketch.id].pattern_edges)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].pattern_edges), 1)

    def test_snapshot_detector_covers_live_history_and_recovery(self):
        sketch, plain = designs()
        changed = FeatureGraph.from_data(plain.to_data())
        changed.edit(sketch.id, parameters=pattern_fixture.pattern(changed, sketch.id, suppressed_instances=['1:0']))
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Suppressed.fcad'
            for place in ('plain', 'live', 'undo', 'redo', 'draft'):
                args = {'feature_graph': changed if place == 'live' else plain}
                if place in ('undo', 'redo'):
                    args['graph_history'] = {key: [changed.to_data()] if key == place else [] for key in ('undo', 'redo')}
                if place == 'draft':
                    args['sketch_draft'] = {'graph': changed.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(file, None, [], [], **args)
                with zipfile.ZipFile(file) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(has_sketch_pattern_suppression_manifest(manifest), place != 'plain')
                self.assertEqual(manifest['version'], 17 if place != 'plain' else 1)
                load_snapshot(file, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                if place != 'plain':
                    downgraded = Path(folder) / 'Downgraded.fcad'
                    with zipfile.ZipFile(file) as source, zipfile.ZipFile(downgraded, 'w') as destination:
                        for name in source.namelist():
                            data = (json.dumps({**manifest, 'version': 1})
                                    if name == 'manifest.json' else source.read(name))
                            destination.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, 'Sketch Pattern suppression'):
                        load_snapshot(downgraded)
