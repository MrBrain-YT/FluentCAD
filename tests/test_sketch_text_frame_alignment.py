import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import zipfile

from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as native_fixture
import test_sketch_text_frame as frame_fixture

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_text_frame import has_sketch_text_frame_alignment_manifest
from UI.model.snapshot import load_snapshot, save_snapshot


def bounds(graph, sketch):
    result = graph.results[sketch.id]
    return result.plane.to_local_coords(result.tools[0].shape).bounding_box()


def set_alignment(graph, sketch, horizontal, vertical):
    params = graph.features[-1].parameters
    params['entities'][0]['frame_alignment'] = {'horizontal': horizontal, 'vertical': vertical}
    graph.edit(sketch.id, parameters=params)


class SketchTextFrameAlignmentTest(unittest.TestCase):
    def test_all_axis_positions_use_exact_rotated_glyph_bounds_without_area_change(self):
        sketch, graph = frame_fixture.model()
        original = bounds(graph, sketch)
        original_profiles = graph.results[sketch.id]
        original_areas = sorted(face.area for face in original_profiles.profiles)
        for horizontal in ('left', 'center', 'right'):
            for vertical in ('bottom', 'center', 'top'):
                with self.subTest(horizontal=horizontal, vertical=vertical):
                    set_alignment(graph, sketch, horizontal, vertical)
                    b = bounds(graph, sketch)
                    for actual, expected in zip(
                        ((b.min.X, b.center().X, b.max.X)[('left', 'center', 'right').index(horizontal)],
                         (b.min.Y, b.center().Y, b.max.Y)[('bottom', 'center', 'top').index(vertical)]),
                        ((2., 9., 16.)[('left', 'center', 'right').index(horizontal)],
                         (-3., 2., 7.)[('bottom', 'center', 'top').index(vertical)]),
                    ):
                        self.assertAlmostEqual(actual, expected)
                    self.assertAlmostEqual(b.max.X - b.min.X, original.max.X - original.min.X)
                    self.assertAlmostEqual(b.max.Y - b.min.Y, original.max.Y - original.min.Y)
                    result = graph.results[sketch.id]
                    for current, previous in zip(sorted(face.area for face in result.profiles), original_areas):
                        self.assertAlmostEqual(current, previous)
                    self.assertEqual(set(result.profile_keys), set(original_profiles.profile_keys))

    def test_keyed_extrusion_reopens_and_moves_only_when_right_top_frame_resizes(self):
        sketch, graph = frame_fixture.model()
        set_alignment(graph, sketch, 'right', 'top')
        source = graph.results[sketch.id]
        index = next(i for i, face in enumerate(source.profiles) if len(face.inner_wires()) == 2)
        key = source.profile_keys[index]
        push = Feature.create('Extruded right aligned glyph', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph([*graph.features, push], graph.parameters, previous=graph)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Aligned.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertAlmostEqual(bounds(reopened, sketch).max.X, 16.)
        self.assertAlmostEqual(bounds(reopened, sketch).max.Y, 7.)
        reopened.set_parameters({'frame_width': 18., 'letter_height': 4.})
        self.assertAlmostEqual(bounds(reopened, sketch).max.X, 20.)
        self.assertAlmostEqual(reopened.latest_solid.center().X - graph.latest_solid.center().X, 4.)
        self.assertAlmostEqual(reopened.latest_solid.volume, graph.latest_solid.volume)
        self.assertIn(key, reopened.results[sketch.id].profile_keys)

    def test_invalid_or_out_of_frame_alignment_remains_transactional(self):
        sketch, graph = frame_fixture.model()
        before = graph.to_data()
        for params, message in (
                ({'frame_alignment': {'horizontal': 'justify'}}, 'Choose Left'),
                ({'frame_alignment': {'horizontal': 'left', 'font': 'Arial'}}, 'Invalid Text Frame'),
                ({'frame_alignment': {'vertical': 'top'}, 'frame': [1., 10.]}, 'does not fit')):
            with self.subTest(params=params), self.assertRaisesRegex(ValueError, message):
                args = graph.features[-1].parameters
                args['entities'][0].update(params)
                graph.edit(sketch.id, parameters=args)
            self.assertEqual(graph.to_data(), before)
        args = graph.features[-1].parameters
        args['entities'][0].pop('frame')
        args['entities'][0]['frame_alignment'] = {'horizontal': 'right'}
        with self.assertRaisesRegex(ValueError, 'requires a Text Frame'):
            graph.edit(sketch.id, parameters=args)

    def test_native_alignment_controls_preview_cancel_apply_undo_and_reedit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = frame_fixture.model()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        owner.action_manager = manager
        owner.disable_active_tool = manager.stop_sketch_modifier
        before = graph.to_data()
        observations = []

        def run(dialog, accept, current):
            def choose():
                controls = dialog.frame_alignment
                observations.append((tuple(field.currentData() for field in controls.values()),
                                     tuple(field.isEnabled() for field in controls.values())))
                self._set_combo(controls['horizontal'], current[0])
                self._set_combo(controls['vertical'], current[1])
                dialog.update_preview()
                if dialog.candidate is not None:
                    b = bounds(dialog.candidate, sketch)
                    observations.append((b.max.X, b.min.Y, len(dialog.frame_actors),
                                         manager.history_edit_graph.to_data() == before))
                button = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(dialog.buttons.button(button), QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False, ('right', 'bottom')))
        owner.edit_sketch_text(index=0)
        self.assertEqual(observations[0], (('center', 'center'), (True, True)))
        self.assertEqual(observations[1][2:], (4, True))
        self.assertAlmostEqual(observations[1][0], 16.)
        self.assertAlmostEqual(observations[1][1], -3.)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True, ('right', 'bottom')))
        owner.edit_sketch_text(index=0)
        saved = manager.history_edit_graph
        self.assertEqual(saved.features[-1].parameters['entities'][0]['frame_alignment'],
                         {'horizontal': 'right', 'vertical': 'bottom'})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), saved.to_data())

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True, ('center', 'center')))
        owner.edit_sketch_text(index=0)
        self.assertEqual(observations[-2][0], ('right', 'bottom'))
        self.assertIsNone(manager.history_edit_graph.features[-1].parameters['entities'][0].get('frame_alignment'))

    @staticmethod
    def _set_combo(combo, value):
        combo.setCurrentIndex(combo.findData(value))

    def test_archive_detector_gates_only_noncentered_alignment_in_all_graph_slots(self):
        sketch, plain = frame_fixture.model()
        aligned = FeatureGraph.from_data(plain.to_data())
        set_alignment(aligned, sketch, 'center', 'top')
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Align.fcad'
            for location in ('plain', 'live', 'undo', 'redo', 'draft'):
                args = {'feature_graph': aligned if location == 'live' else plain}
                if location in ('undo', 'redo'):
                    args['graph_history'] = {key: [aligned.to_data()] if key == location else [] for key in ('undo', 'redo')}
                if location == 'draft':
                    args['sketch_draft'] = {'graph': aligned.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(file, None, [], [], **args)
                with zipfile.ZipFile(file) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(has_sketch_text_frame_alignment_manifest(manifest), location != 'plain')
                self.assertEqual(manifest['version'], 26 if location == 'plain' else 27)
                load_snapshot(file, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
        centered = FeatureGraph.from_data(plain.to_data())
        set_alignment(centered, sketch, 'center', 'center')
        self.assertFalse(has_sketch_text_frame_alignment_manifest({'feature_graph': centered.to_data()}))
