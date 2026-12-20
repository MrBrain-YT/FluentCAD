"""Frame-oriented scaling with reviewed selection, stable replay, and archives."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_referenced_move import add, setup_graph, support_index
from UI.main.referenced_scale_dialog import ReferencedScaleDialog
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.referenced_move_points import serialize_move_point
from UI.model.referenced_scale import REFERENCED_SCALE
from UI.model.snapshot import load_snapshot, save_snapshot


def step_for(graph, *, targets=(0,), factors=(2.,), frame=None, center=None, copying=False):
    source = graph.latest_solid_id
    base = graph.latest_solid.solids()
    selected = [solid_body_reference(base, graph.body_names[source], index) for index in targets]
    recipe = {'frame': frame, 'center': center or {'kind': 'origin'}, 'factors': list(factors)}
    return Feature.create('Scale with Reference', 'scale', {REFERENCED_SCALE: recipe, 'body_targets': selected,
                          'copy': copying}, source)


class ReferencedScaleModelTest(unittest.TestCase):
    def test_oblique_xyz_factors_map_exact_vertices_around_a_local_numeric_center(self):
        graph, source, frame, _ = setup_graph()
        graph = graph.replacing(replace(frame, parameters={**frame.parameters, 'angles': [21., 48., 34.]}))
        axes = graph.results[frame.id]
        local_center = [3., 8., 10.]
        factors = [2., .5, 3.]
        step = step_for(graph, factors=factors, frame=frame.id,
                        center={'kind': 'coordinates', 'values': local_center})
        scaled = add(graph, step)
        self.assertEqual(feature_dependencies(step), {source.id, frame.id})
        az = np.asarray([tuple(direction) for direction in (axes.x_dir, axes.y_dir, axes.z_dir)]).T
        pivot = np.asarray(tuple(axes.from_local_coords(tuple(local_center))))
        initial, sibling = graph.latest_solid.solids()
        result, sentinel = scaled.latest_solid.solids()
        self.assertTrue(sibling.is_same(sentinel))
        self.assertEqual(scaled.body_names[step.id], graph.body_names[source.id])
        self.assertAlmostEqual(result.volume, 3. * initial.volume, places=7)
        after = np.asarray([tuple(v.center()) for v in result.vertices()])
        for vertex in initial.vertices():
            expected = az @ np.diag(factors) @ az.T @ (np.asarray(tuple(vertex.center())) - pivot) + pivot
            self.assertLess(float(np.min(np.linalg.norm(after - expected, axis=1))), 1e-8)

    def test_two_copies_use_stable_source_keys_and_do_not_mutate_originals(self):
        graph, source, frame, _ = setup_graph()
        original = graph.latest_solid.solids()
        step = step_for(graph, targets=(1, 0), factors=(1.5,), frame=frame.id, copying=True)
        changed = add(graph, step)
        names = graph.body_names[source.id]
        self.assertEqual(changed.body_names[step.id], (*names, *(f'{name}/copy:{step.id}' for name in names)))
        self.assertEqual(len(changed.latest_solid.solids()), 4)
        after = changed.latest_solid.solids()
        for body, untouched, scaled in zip(original, after[:2], after[2:], strict=True):
            self.assertTrue(body.is_same(untouched))
            self.assertAlmostEqual(scaled.volume / body.volume, 1.5 ** 3, places=8)

    def test_scale_about_native_round_center_preserves_center_and_transforms_the_box(self):
        graph, source, _, _ = setup_graph()
        rim_index = support_index(graph.latest_solid, 'circle')
        names = graph.body_names[source.id]
        center = serialize_move_point(graph.latest_solid, source.id, names, 'rim_center', rim_index)
        recipe = step_for(graph, center=center, targets=(0, 1), factors=(2.,))
        result = add(graph, recipe)
        z = graph.latest_solid.edges()[rim_index].center().Z
        vector = np.asarray([20., 12., z])
        for before, after in zip(graph.latest_solid.solids(), result.latest_solid.solids(), strict=True):
            np.testing.assert_allclose(tuple(after.center()), 2. * np.asarray(tuple(before.center())) - vector)
            self.assertAlmostEqual(after.volume / before.volume, 8.)
        self.assertTrue(any(f.geom_type.name == 'CYLINDER' for f in result.latest_solid.solids()[1].faces()))

    def test_anisotropic_circle_does_not_fall_back_to_unchanged_round_geometry(self):
        graph, _, _, _ = setup_graph()
        result = add(graph, step_for(graph, targets=(1,), factors=(1.5, 2., .75)))
        after = result.latest_solid.solids()[1]
        before = graph.latest_solid.solids()[1]
        props = GProp_GProps()
        error = BRepGProp.VolumePropertiesGK_s(after.wrapped, props, 1.e-8, True, True)
        self.assertGreaterEqual(error, 0.)
        self.assertAlmostEqual(props.Mass() / before.volume, 2.25, delta=3.e-5)
        np.testing.assert_allclose(tuple(after.bounding_box().size), (9., 12., 9.), atol=.005)
        self.assertNotEqual({f.geom_type for f in after.faces()}, {f.geom_type for f in before.faces()})

    def test_named_frame_updates_with_units_and_suppresses_as_a_dependency(self):
        graph, _, frame, _ = setup_graph()
        step = step_for(graph, frame=frame.id, factors=(1., 2., 'stretch'),
                        center={'kind': 'coordinates', 'values': ['travel', '2 mm', '3 mm']})
        graph.set_parameters({'heading': '90 deg', 'swing': '45 deg', 'travel': '4 mm', 'stretch': '3 / 2'})
        first = add(graph, step)
        np.testing.assert_allclose(tuple(first.latest_solid.solids()[0].bounding_box().size), (4., 4., 10.5), atol=1e-6)
        first.set_parameters({'heading': '0 deg', 'swing': '45 deg', 'travel': '4 mm', 'stretch': '2'})
        np.testing.assert_allclose(tuple(first.latest_solid.solids()[0].bounding_box().size), (2., 8., 14.), atol=1e-6)
        suppressed = first.with_suppression([frame.id], True)
        self.assertIn(step.id, suppressed.blocked)
        self.assertNotIn(step.id, suppressed.results)

    def test_bad_factors_duplicate_selection_and_nonlength_center_fail_closed(self):
        graph, _, frame, _ = setup_graph()
        for args, message in (({'factors': (0.,)}, '0.0001'),
                              ({'factors': (1., 2.)}, 'three independent'),
                              ({'factors': (1.,)}, 'Change a Scale factor'),
                              ({'factors': ('3 mm',)}, 'scalar'),
                              ({'targets': (0, 0)}, 'same body'),
                              ({'center': {'kind': 'coordinates', 'values': [0, '3 deg', 0]}}, 'length'),
                              ({'frame': 'later'}, 'later step')):
            with self.subTest(args=args):
                with self.assertRaisesRegex(ValueError, message):
                    add(graph, step_for(graph, **args))
        valid = step_for(graph, frame=frame.id)
        with self.assertRaisesRegex(ValueError, 'Invalid referenced Scale'):
            add(graph, replace(valid, parameters={**valid.parameters, 'factor': 2.}))

    def test_v256_is_required_even_when_only_redo_contains_referenced_scale(self):
        graph, _, _, _ = setup_graph()
        scaled = add(graph, step_for(graph))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'scale.fcad'
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [scaled.to_data()]})
            with ZipFile(filename) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 256)
            _, _, _, loaded, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(history['redo'], [scaled.to_data()])
            manifest['version'] = 255
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'referenced Scale archive version'):
                load_snapshot(filename, include_feature_graph=True)


class ReferencedScaleViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is None:
            return
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_ribbon_scale_selects_two_bodies_picks_exact_center_and_edits_in_timeline(self):
        graph, _, frame, _ = setup_graph()
        owner = self.owner
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        owner.command_actions['scale_referenced'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        self.assertIsInstance(dialog, ReferencedScaleDialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.all_bodies.click()
        self.assertEqual(dialog.indices(), (0, 1))
        dialog.frame.setCurrentIndex(dialog.frame.findData(frame.id))
        dialog.center.setCurrentIndex(dialog.center.findData('rim_center'))
        dialog.pick.click()
        shape = graph.latest_solid
        index = support_index(shape, 'circle')
        edge = shape.edges()[index]
        face = next(i for i, face in enumerate(shape.faces()) if any(edge.is_same(item) for item in face.edges()))
        with (patch.object(manager, '_get_face_under_mouse', return_value=(face, None)),
              patch.object(manager, '_nearest_edge', return_value=index)):
            manager._on_click()
        self.assertFalse(dialog.picking)
        self.assertEqual(dialog.saved_center['kind'], 'rim_center')
        dialog.factor.setValue(1.5)
        dialog.copy.setChecked(True)
        dialog.review()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertFalse(dialog.preview.GetPickable())
        self.assertFalse(dialog.marker.GetPickable())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        moved = manager.parametric_graph
        step = moved.features[-1]
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(len(moved.latest_solid.solids()), 4)
        edit = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, edit)
        self.assertIsInstance(edit, ReferencedScaleDialog)
        self.assertFalse(edit.ok.isEnabled())
        edit.factor.setValue(2.)
        edit.review()
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.ok.click()
        self.assertEqual(manager.parametric_graph.feature_step(step.id).parameters[REFERENCED_SCALE]['factors'], [2.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), moved.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_hidden_selection_and_stale_graph_do_not_change_live_document(self):
        graph, source, _, _ = setup_graph()
        owner = self.owner
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        hidden = graph.body_names[source.id][0]
        with patch.object(owner, 'hidden_extrude_body_ids', return_value={hidden}):
            dialog = owner.open_referenced_scale()
        self.addCleanup(self.close_owned, dialog)
        self.assertFalse(dialog.targets.item(0).flags() & QtCore.Qt.ItemIsEnabled)
        dialog.all_bodies.click()
        self.assertEqual(dialog.indices(), (1,))
        dialog.factor.setValue(2.)
        dialog.review()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        replacement = graph.replacing(replace(graph.features[0], parameters={
            **graph.features[0].parameters, 'dimensions': [3., 4., 7.],
        }))
        manager.install_parametric_graph(replacement, reset_history=True)
        dialog.accept()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIs(manager.parametric_graph, replacement)
        self.assertFalse(manager.graph_undo)
