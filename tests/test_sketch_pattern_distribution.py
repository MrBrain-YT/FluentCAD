import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as fixtures

from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_pattern import has_rectangular_pattern_distribution_manifest
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot


def design(oblique=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Pattern Sketch', 'planar_sketch', {
        'points': {'o': [0, 0], 'p': [.8, .8], 'a': [-5, -4],
                   'b': [-2, 0] if oblique else [5, -4]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 'rad'},
                     {'type': 'line', 'points': ['a', 'b'], 'construction': True}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch], {'rad': .6, 'span': 12.})


def pattern(graph, sketch_id, **values):
    params = next(feature.parameters for feature in graph.features if feature.id == sketch_id)
    params['patterns'] = [
        {'id': 'test', 'kind': 'rectangular', 'curves': [sketch_curve_name(params['entities'][0], 0)],
         'points': ['p'], 'direction': sketch_curve_name(params['entities'][1], 0),
         'count_x': 3, 'count_y': 1, 'spacing_x': 4, 'spacing_y': 4, **values},
    ]
    return params


class SketchPatternDistributionTest(unittest.TestCase):
    def test_signed_symmetry_orthogonal_extent_original_identity_and_roundtrip(self):
        sketch, graph = design(oblique=True)
        params = pattern(graph, sketch.id, symmetric_x=True, symmetric_y=True, count_y=3,
                         distance_type_x='extent', spacing_x='span', spacing_y=-5.)
        graph.edit(sketch.id, parameters=params)
        source = graph.results[sketch.id]
        self.assertEqual(len(source.pattern_edges), 8)
        self.assertEqual(len(source.pattern_points), 8)
        self.assertEqual(len(source.profiles), 9)
        positions = {':'.join(name.split(':')[2:4]): tuple(edge.arc_center)[:2]
                     for name, edge in source.pattern_edges}
        np.testing.assert_allclose(positions['1:0'], (3.6, 4.8))
        np.testing.assert_allclose(positions['-1:0'], (-3.6, -4.8))
        np.testing.assert_allclose(positions['0:1'], (4, -3))
        np.testing.assert_allclose(positions['0:-1'], (-4, 3))
        np.testing.assert_allclose(source.constraint_status.points['o'], (0, 0))
        self.assertNotIn('0:0', positions)
        target = next(i for i, face in enumerate(source.profiles)
                      if np.allclose(tuple(face.center())[:2], positions['-1:0']))
        profile_key = source.profile_keys[target]
        solid = Feature.create('Extrude negative copy', 'extrude', {'distance': 2, 'profile_key': profile_key}, sketch.id)
        graph = FeatureGraph([*graph.features, solid], graph.parameters, previous=graph)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Pattern.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'rad': .8, 'span': 20})
        changed = reopened.results[sketch.id]
        self.assertEqual([name for name, _ in source.pattern_edges], [name for name, _ in changed.pattern_edges])
        self.assertIn(profile_key, changed.profile_keys)
        self.assertAlmostEqual(reopened.latest_solid.volume, 2 * math.pi * .8**2)
        np.testing.assert_allclose(tuple(reopened.latest_solid.center())[:2], (-6, -8))
        updated = reopened.features[1].parameters
        updated['patterns'][0]['count_x'] = 5
        reopened.edit(sketch.id, parameters=updated)
        self.assertIn(profile_key, reopened.results[sketch.id].profile_keys)
        np.testing.assert_allclose(tuple(reopened.latest_solid.center())[:2], (-3, -4))

    def test_default_axes_create_pattern_and_rebind_to_tilted_sketch_axes(self):
        from UI.model.sketch_pattern import SKETCH_X_DIRECTION
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        plane = Feature.create('Original', 'datum_plane', {'origin': [2., 3., 4.],
                                                           'normal': [1., 0., 1.]})
        circle = {'type': 'circle', 'center': 'o', 'radius': .5}
        sketch = Feature.create('Default axes', 'planar_sketch', {'points': {'o': [3., -2.]},
                                                                'entities': [circle]}, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, _ = SketchSceneConstraintsTest.viewport(self, sketch, graph)
        before = graph.to_data()
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_pattern('rectangular', lambda: (2, 2, 3., 7.))
        session = manager.sketch_modifier
        self.assertTrue(session.confirm())  # choose the implicit sketch axes
        self.assertEqual(session.reference, SKETCH_X_DIRECTION)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(session.confirm())
        candidate = manager.history_edit_graph
        circles = candidate.results[sketch.id]
        positions = [tuple(circles.plane.to_local_coords(edge.arc_center))[:2]
                     for _, edge in circles.pattern_edges]
        self.assertEqual(len(positions), 3)
        np.testing.assert_allclose(positions, [(3., 5.), (6., -2.), (6., 5.)], atol=1e-8)
        self.assertEqual(candidate.features[1].parameters['patterns'][0]['direction'], SKETCH_X_DIRECTION)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_legacy_positive_names_and_opt_in_extent_signed_one_product(self):
        sketch, graph = design()
        graph.edit(sketch.id, parameters=pattern(graph, sketch.id))
        old = {name: edge.arc_center.X for name, edge in graph.results[sketch.id].pattern_edges}
        self.assertEqual(old, {'pattern:test:1:0:edge:0': 4., 'pattern:test:2:0:edge:0': 8.})
        params = pattern(graph, sketch.id, distance_type_x='extent', spacing_x=-12)
        graph.edit(sketch.id, parameters=params)
        after = {name: edge.arc_center.X for name, edge in graph.results[sketch.id].pattern_edges}
        self.assertEqual(after, {'pattern:test:1:0:edge:0': -6., 'pattern:test:2:0:edge:0': -12.})
        before = graph.to_data()
        for invalid, error in (({'symmetric_x': True, 'count_x': 4}, 'odd count'),
                               ({'symmetric_x': 'true'}, 'distribution option'),
                               ({'distance_type_x': 'all'}, 'distribution option'),
                               ({'spacing_x': 0}, 'nonzero')):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, error):
                graph.edit(sketch.id, parameters=pattern(graph, sketch.id, **invalid))
            self.assertEqual(graph.to_data(), before)

    def test_native_option_preview_even_reject_apply_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = design()
        manager, hover = fixtures.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)])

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
        tools = SketchToolSettings(owner)
        tools.start('rectangular')
        panel = owner.panel
        self.addCleanup(panel.close)
        checkbox = next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text() == 'Symmetric X')
        panel.numbers[2].setValue(4.)
        mode = next(box for box in panel.findChildren(QtWidgets.QComboBox) if box.accessibleName() == 'Distance mode X')
        mode.setCurrentIndex(mode.findData('extent'))
        QtTest.QTest.mouseClick(checkbox, QtCore.Qt.LeftButton, pos=QtCore.QPoint(8, checkbox.height() // 2))
        select_direction = next(btn for btn in panel.findChildren(QtWidgets.QPushButton) if btn.text() == 'Select Direction')
        QtTest.QTest.mouseClick(select_direction, QtCore.Qt.LeftButton)
        hover(-2, -4)
        manager._on_click()
        self.assertIn('odd count', messages[-1])
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertFalse(manager.history_edit_graph.results[sketch.id].pattern_edges)
        panel.numbers[0].setValue(3)
        self.assertIn('Apply Pattern', messages[-1])
        self.assertEqual(len(manager.sketch_modifier.preview), 4)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(sorted(edge.arc_center.X for _, edge in manager.history_edit_graph.results[sketch.id].pattern_edges),
                         [-2., 2.])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[sketch.id].pattern_edges)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].pattern_edges), 2)

    def test_manifest_guard_finds_every_graph_slot_with_legacy_unchanged(self):
        sketch, plain = design()
        plain.edit(sketch.id, parameters=pattern(plain, sketch.id))
        changed = FeatureGraph.from_data(plain.to_data())
        for options in ({'symmetric_x': True}, {'distance_type_x': 'extent'}):
            changed.edit(sketch.id, parameters=pattern(changed, sketch.id, **options))
            with TemporaryDirectory() as folder:
                path = Path(folder) / 'Guard.fcad'
                for place in ('plain', 'live', 'undo', 'redo', 'draft'):
                    with self.subTest(options=options, place=place):
                        kwargs = {'feature_graph': changed if place == 'live' else plain}
                        if place in ('undo', 'redo'):
                            kwargs['graph_history'] = {key: [changed.to_data()] if key == place else []
                                                       for key in ('undo', 'redo')}
                        if place == 'draft':
                            kwargs['sketch_draft'] = {'graph': changed.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                        save_snapshot(path, None, [], [], **kwargs)
                        with zipfile.ZipFile(path) as archive:
                            manifest = json.loads(archive.read('manifest.json'))
                        self.assertEqual(has_rectangular_pattern_distribution_manifest(manifest), place != 'plain')
                        self.assertEqual(manifest['version'], 16 if place != 'plain' else 1)
                        if place != 'plain':
                            downgraded = Path(folder) / 'Downgraded.fcad'
                            with zipfile.ZipFile(path) as source, zipfile.ZipFile(downgraded, 'w') as destination:
                                for name in source.namelist():
                                    data = (json.dumps({**manifest, 'version': 1})
                                            if name == 'manifest.json' else source.read(name))
                                    destination.writestr(name, data)
                            with self.assertRaisesRegex(ValueError, 'Sketch Pattern distribution'):
                                load_snapshot(downgraded)
