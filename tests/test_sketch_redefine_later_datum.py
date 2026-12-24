"""One reviewed, dependency-safe Timeline advance when redefining a sketch."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_origin_support import layout


def model(*, with_component=False):
    independent = Feature.create('Independent later datum', 'datum_plane', {'origin': [7., 2., 'length/2']})
    tilted = Feature.create('Later tilted support', 'datum_plane', {'origin': [0., 0., 0.], 'normal': [0., 1., 0.]})
    muted = Feature.create('Ineligible suppressed support', 'datum_plane', {'origin': [0., 0., 9.]})
    # Use another real geometry step between sketch and the later candidates.
    separating = Feature.create('Intervening solid', 'primitive', {'type': 'box', 'dimensions': [2., 4., 7.]})
    between = [separating]
    if with_component:
        between.append(Feature.create('Unrelated component', 'component_create', new_component_parameters('Part')))
    graph, sketch, consumer = layout(after=(*between, independent, tilted, muted))
    graph = graph.with_suppression((muted.id,), True)
    return graph, sketch, consumer, independent, tilted, muted, separating


class AdvanceDatumModelTest(unittest.TestCase):
    def test_moves_only_selected_datums_existing_id_keeps_future_users_and_persists(self):
        graph, sketch, consumer, selected, _, _, other = model()
        future = Feature.create('Existing user of later datum', 'rectangle_sketch', {'width': 3., 'height': 2.}, selected.id)
        graph = FeatureGraph([*graph.features, future], graph.parameters, previous=graph)
        before = graph.to_data()
        choices = compatible_redefine_later_datums(graph, sketch.id)
        self.assertEqual([item.identifier for item in choices], [selected.id])
        plan = redefine_sketch_plane_from_later_datum(graph, sketch.id, selected.id)
        advanced = plan.advanced_datum
        self.assertEqual((advanced.datum_id, advanced.old_position, advanced.new_position), (selected.id, 4, 2))
        self.assertEqual(advanced.affected_ids, (sketch.id, other.id, selected.id))
        rebuilt = plan.graph
        self.assertEqual(rebuilt.feature_step(selected.id), selected)
        self.assertEqual(rebuilt.feature_step(sketch.id).input_id, selected.id)
        self.assertEqual(rebuilt.feature_step(future.id).input_id, selected.id)
        self.assertEqual([step.id for step in rebuilt.features if step.id != selected.id],
                         [step.id for step in graph.features if step.id != selected.id])
        self.assertEqual(tuple(rebuilt.results[sketch.id].plane.origin), (7., 2., 3.))
        self.assertEqual(rebuilt.body_names[consumer.id], graph.body_names[consumer.id])
        self.assertAlmostEqual(rebuilt.results[other.id].volume, graph.results[other.id].volume)
        self.assertAlmostEqual(rebuilt.results[future.id].area, graph.results[future.id].area)
        self.assertEqual(graph.to_data(), before)
        with TemporaryDirectory() as work:
            path = Path(work, 'Later datum moved earlier.fcad')
            save_snapshot(path, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), rebuilt.to_data())
        reopened.set_parameters({'length': 10., 'height': 3., 'coincident': 0.})
        self.assertEqual(tuple(reopened.results[sketch.id].plane.origin), (7., 2., 5.))
        self.assertAlmostEqual(reopened.results[consumer.id].volume, 60.)

    def test_refuses_suppressed_linked_grouped_or_component_crossing_before_mutating(self):
        graph, sketch, _, selected, _, muted, between = model()
        original = graph.to_data()
        for identity in (sketch.id, selected.id, between.id):
            with self.subTest(identity=identity):
                self.assertEqual(compatible_redefine_later_datums(graph, sketch.id, protected_ids=(identity,)), ())
                with self.assertRaisesRegex(ValueError, 'through a Timeline group'):
                    redefine_sketch_plane_from_later_datum(graph, sketch.id, selected.id, protected_ids=(identity,))
        with self.assertRaisesRegex(ValueError, 'Only an independent later datum'):
            redefine_sketch_plane_from_later_datum(graph, sketch.id, muted.id)
        linked = Feature.create('Face-supported plane', 'datum_plane', {'origin': [0, 0, 8.]}, between.id)
        graph_with_link = FeatureGraph([*graph.features, linked], graph.parameters, previous=graph)
        with self.assertRaisesRegex(ValueError, 'Only an independent later datum'):
            redefine_sketch_plane_from_later_datum(graph_with_link, sketch.id, linked.id)
        self.assertEqual(graph.to_data(), original)
        scoped, sketch, _, selected, _, _, _ = model(with_component=True)
        self.assertEqual(compatible_redefine_later_datums(scoped, sketch.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'through assembly or component history'):
            redefine_sketch_plane_from_later_datum(scoped, sketch.id, selected.id)

    def test_later_datum_using_the_sketch_measurement_cannot_move_ahead_of_it(self):
        graph, sketch, _, _, _, _, _ = model()
        params = dict(graph.feature_step(sketch.id).parameters)
        params['constraints'] = [*params['constraints'], {
            'kind': 'distance', 'entities': ['s', 'e'], 'value': 6.,
            'driven': True, 'parameter_name': 'profileLength',
        }]
        graph.edit(sketch.id, parameters=params)
        self.assertAlmostEqual(graph.measurements[sketch.id]['profileLength'], 6.)
        dependent = Feature.create('Measured height', 'datum_plane', {'origin': [0., 0., 'profileLength']})
        graph = FeatureGraph([*graph.features, dependent], graph.parameters, previous=graph)
        before = graph.to_data()
        self.assertEqual(graph.results[dependent.id].origin.Z, 6.)
        self.assertNotIn(dependent.id, {choice.identifier for choice in compatible_redefine_later_datums(graph, sketch.id)})
        with self.assertRaisesRegex(ValueError, 'not local measurements'):
            redefine_sketch_plane_from_later_datum(graph, sketch.id, dependent.id)
        self.assertEqual(graph.to_data(), before)

    def test_opt_in_rotates_a_later_datum_without_changing_original_recipe(self):
        graph, sketch, _, _, tilted, _, _ = model()
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'change of frame is not allowed'):
            redefine_sketch_plane_from_later_datum(graph, sketch.id, tilted.id)
        plan = redefine_sketch_plane_from_later_datum(graph, sketch.id, tilted.id, allow_reorient=True)
        self.assertAlmostEqual(plan.tilt, 90.)
        self.assertEqual(tuple(plan.graph.results[sketch.id].plane.z_dir), (0., 1., 0.))
        self.assertEqual(plan.graph.feature_step(tilted.id), tilted)
        self.assertEqual(graph.to_data(), before)


class AdvanceDatumDialogTest(unittest.TestCase):
    def test_checkbox_reviews_original_and_proposed_indices_and_excludes_group(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _, selected, tilted, _, between = model()
        before = graph.to_data()
        dialog = SketchRedefinePlaneDialog(graph, sketch.id)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.use_later.isChecked())
        dialog.use_later.setChecked(True)
        self.assertFalse(dialog.use_origin.isChecked())
        self.assertEqual(dialog.plane.findData(tilted.id), -1)
        dialog.plane.setCurrentIndex(dialog.plane.findData(selected.id))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('from step 4 to step 2', dialog.review_label.text())
        dialog.allow_reorient.setChecked(True)
        self.assertGreater(dialog.plane.findData(tilted.id), 0)
        blocked = SketchRedefinePlaneDialog(graph, sketch.id, protected_ids=(between.id,))
        self.addCleanup(blocked.deleteLater)
        self.assertTrue(blocked.use_later.isHidden())
        self.assertFalse(blocked.later_choices)
        self.assertEqual(graph.to_data(), before)
        dialog.reject()
        app.processEvents()

    def test_browser_action_cancel_stale_group_and_one_undo_redo_restore_timeline(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _, selected, _, _, between = model()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        owner.timeline_groups = []
        manager.timeline_callback = lambda: browser.refresh(manager)
        messages, previews = [], []
        owner.report_status = messages.append
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(graph)
        before = manager.parametric_graph.to_data()
        menu = browser._object_menu(browser.object_rows[('sketch', sketch.id)])
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Redefine Sketch Plane…')

        def run(dialog, apply, *, grouped_after=False):
            def choose():
                dialog.use_later.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(selected.id))
                previews.append((dialog.confirm.isEnabled(), manager.parametric_graph.to_data()))
                if grouped_after:
                    owner.timeline_groups = [{'name': 'New group', 'features': [between.id], 'collapsed': False}]
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                button = buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel)
                QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        for apply, added_group in ((False, False), (True, True)):
            owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, apply, grouped_after=added_group))
            action.trigger()
            self.assertEqual(previews[-1], (True, before))
            self.assertEqual(manager.parametric_graph.to_data(), before)
            self.assertFalse(manager.graph_undo)
        self.assertEqual(messages[-1], 'The Timeline changed while reviewing the later datum.')
        owner.timeline_groups.clear()
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        action.trigger()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.parametric_graph.features[1].id, selected.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[1].id, selected.id)
