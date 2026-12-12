import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import zipfile

import matplotlib
import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import test_sketch_scene_constraints as native_fixture

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_text_frame import has_sketch_text_frame_manifest
from UI.model.snapshot import load_snapshot, save_snapshot


FONT = 'Arial' if sys.platform == 'win32' else 'DejaVu Sans'


def model(*, framed=True, text='B'):
    plane = Feature.create('Support', 'datum_plane', {'origin': [1, 2, 3]})
    entity = {'type': 'text', 'text': text, 'center': 'anchor', 'rotation': 21., 'font': FONT, 'size': 'letter_height'}
    if framed:
        entity['frame'] = ['frame_width', 10.]
    sketch = Feature.create('Text sketch', 'planar_sketch',
                            {'points': {'anchor': [2, -3]}, 'entities': [entity]}, plane.id)
    return sketch, FeatureGraph([plane, sketch], {'letter_height': 4., 'frame_width': 14.})


class SketchTextFrameTest(unittest.TestCase):
    def test_exact_rotated_outline_centered_without_scaling_and_real_extrusion_reopens(self):
        sketch, graph = model()
        bare, plain = model(framed=False)
        result = graph.results[sketch.id]
        original = plain.results[bare.id]
        glyph = result.plane.to_local_coords(result.tools[0].shape)
        bbox = glyph.bounding_box()
        self.assertAlmostEqual((bbox.min.X + bbox.max.X) / 2, 2. + 7.)
        self.assertAlmostEqual((bbox.min.Y + bbox.max.Y) / 2, -3. + 5.)
        self.assertGreaterEqual(bbox.min.X, 2.)
        self.assertLessEqual(bbox.max.X, 16.)
        self.assertGreaterEqual(bbox.min.Y, -3.)
        self.assertLessEqual(bbox.max.Y, 7.)
        # The CAD sketch also exposes the two enclosed voids as selectable
        # profiles. Select the actual ink face, not one of those holes.
        self.assertEqual(len(result.profiles), len(original.profiles))
        self.assertEqual(set(result.profile_keys), set(original.profile_keys))
        index = next(i for i, face in enumerate(result.profiles) if len(face.inner_wires()) == 2)
        ink = result.profiles[index]
        old_ink = next(face for face in original.profiles if len(face.inner_wires()) == 2)
        self.assertAlmostEqual(ink.area, old_ink.area)
        old_box = original.tools[0].shape.bounding_box()
        self.assertAlmostEqual(old_box.max.X - old_box.min.X, bbox.max.X - bbox.min.X)
        self.assertAlmostEqual(old_box.max.Y - old_box.min.Y, bbox.max.Y - bbox.min.Y)
        solid = Feature.create('Extruded letter', 'extrude',
                               {'distance': 2., 'profile_key': result.profile_keys[index]}, sketch.id)
        model_with_solid = FeatureGraph([*graph.features, solid], graph.parameters, previous=graph)
        self.assertAlmostEqual(model_with_solid.latest_solid.volume, 2 * ink.area)
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Text.fcad'
            save_snapshot(file, model_with_solid.latest_solid, [], [], feature_graph=model_with_solid)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        previous = reopened.latest_solid.center().X
        reopened.set_parameters({'letter_height': 4., 'frame_width': 18.})
        self.assertEqual(set(reopened.results[sketch.id].profile_keys), set(result.profile_keys))
        self.assertAlmostEqual(reopened.latest_solid.center().X - previous, 2.)
        self.assertAlmostEqual(reopened.latest_solid.volume, model_with_solid.latest_solid.volume)

    def test_rejects_overflow_multiline_and_path_without_mutating_original(self):
        sketch, graph = model()
        before = graph.to_data()
        for extra, error in (({'frame': [1., 10.]}, 'does not fit'),
                             ({'text': 'A\nB'}, 'one line'), ({'frame': [0., 2.]}, 'positive')):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, error):
                params = graph.features[-1].parameters
                params['entities'][0].update(extra)
                graph.edit(sketch.id, parameters=params)
            self.assertEqual(graph.to_data(), before)
        params = graph.features[-1].parameters
        params['points'].update({'a': [-5, 0], 'b': [5, 0]})
        params['entities'].insert(0, {'type': 'line', 'points': ['a', 'b']})
        params['entities'][1]['curve'] = 0
        with self.assertRaisesRegex(ValueError, 'without a text path'):
            graph.edit(sketch.id, parameters=params)
        self.assertEqual(graph.to_data(), before)

    def test_real_text_frame_panel_preview_overflow_cancel_apply_undo_and_edit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        # Qt's offscreen Windows plugin uses FreeType rather than the Windows
        # system font catalogue. Make real selectable families available in
        # this process without installing or relying on OS fonts.
        font_dir = Path(matplotlib.get_data_path()) / 'fonts' / 'ttf'
        fixture_families = []
        for filename in ('DejaVuSans.ttf', 'DejaVuSerif.ttf'):
            font_id = QtGui.QFontDatabase.addApplicationFont(str(font_dir / filename))
            self.assertGreaterEqual(font_id, 0, f'Could not register test font {filename}')
            self.addCleanup(QtGui.QFontDatabase.removeApplicationFont, font_id)
            families = QtGui.QFontDatabase.applicationFontFamilies(font_id)
            self.assertEqual(len(families), 1)
            fixture_families.append(families[0])
        self.assertNotEqual(*fixture_families)
        plane = Feature.create('Support', 'datum_plane', {})
        sketch = Feature.create('Empty', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([plane, sketch], {'frame_width': 16.})
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        owner.action_manager = manager
        owner.disable_active_tool = manager.stop_sketch_modifier
        before = graph.to_data()
        checks = []
        selected_fonts = []

        def run(dialog, accept, edit=False):
            def choose():
                if not edit:
                    combo = dialog.font
                    initial = combo.currentText()
                    # Select a real alternate family through the popup, not
                    # a mocked signal or QFont's platform fallback.
                    family = next(name for name in fixture_families if name != initial)
                    row = combo.findText(family, QtCore.Qt.MatchFixedString)
                    if row < 0:
                        selected_fonts.append((initial, None, combo.currentText()))
                        dialog.reject()
                        return
                    combo.showPopup()
                    view = combo.view()
                    view.setCurrentIndex(combo.model().index(row, combo.modelColumn()))
                    QtTest.QTest.keyClick(view, QtCore.Qt.Key_Return)
                    selected_fonts.append((initial, family, combo.currentText()))
                    combo.hidePopup()
                    dialog.text.setText('B')
                    dialog.size.setValue(4.)
                    dialog.x.setValue(2.)
                    dialog.y.setValue(-3.)
                    dialog.frame_width.setValue(1.)
                    dialog.update_preview()
                    checks.append((dialog.candidate is None, dialog.error.text(), len(dialog.frame_actors)))
                    dialog.frame_width.apply_input('frame_width')
                    dialog.frame_height.setValue(9.)
                else:
                    checks.append((dialog.frame_width.stored_expression(), dialog.size.value()))
                    dialog.frame_height.setValue(11.)
                dialog.update_preview()
                actors = dialog.frame_actors
                points = np.vstack([actor.GetMapper().GetInput().points for actor in actors])
                checks.append((dialog.candidate is not None, len(actors), tuple(points.min(axis=0)),
                               tuple(points.max(axis=0)), manager.history_edit_graph.to_data()))
                button = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(dialog.buttons.button(button), QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        owner.edit_sketch_text(frame=True)
        self.assertIsNotNone(selected_fonts[0][1], 'Requires an installed alternate font family in the real combo.')
        self.assertNotEqual(selected_fonts[0][0], selected_fonts[0][1])
        self.assertEqual(selected_fonts[0][1], selected_fonts[0][2])
        self.assertTrue(checks[0][0])
        self.assertIn('does not fit', checks[0][1])
        self.assertEqual(checks[0][2], 4)
        self.assertEqual(checks[1][:4], (True, 4, (2., -3., 0.), (18., 6., 0.)))
        self.assertEqual(checks[1][4], before)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        owner.edit_sketch_text(frame=True)
        saved = manager.history_edit_graph
        entity = saved.features[-1].parameters['entities'][0]
        self.assertEqual(entity['frame'], ['frame_width', 9.])
        self.assertEqual(entity['size'], 4.)
        initial, chosen, displayed = selected_fonts[-1]
        self.assertNotEqual(chosen, initial)
        self.assertEqual(displayed, chosen)
        self.assertEqual(entity['font'], chosen)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), saved.to_data())

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True, edit=True))
        owner.edit_sketch_text(index=0)
        edited = manager.history_edit_graph.features[-1].parameters['entities'][0]
        self.assertEqual(edited, {**entity, 'frame': ['frame_width', 11.]})
        self.assertEqual(checks[-2], ('frame_width', 4.))

    def test_manifest_detects_all_graph_locations_and_preserves_ordinary_text(self):
        sketch, framed = model()
        plain = FeatureGraph.from_data(framed.to_data())
        params = plain.features[-1].parameters
        params['entities'][0].pop('frame')
        plain.edit(sketch.id, parameters=params)
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Frame.fcad'
            for location in ('plain', 'live', 'undo', 'redo', 'draft'):
                args = {'feature_graph': framed if location == 'live' else plain}
                if location in ('undo', 'redo'):
                    args['graph_history'] = {key: [framed.to_data()] if key == location else [] for key in ('undo', 'redo')}
                if location == 'draft':
                    args['sketch_draft'] = {'graph': framed.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(file, None, [], [], **args)
                with zipfile.ZipFile(file) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(has_sketch_text_frame_manifest(manifest), location != 'plain')
                self.assertEqual(manifest['version'], 26 if location != 'plain' else 1)
