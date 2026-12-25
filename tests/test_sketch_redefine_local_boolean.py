"""A named stock and tool authored in one sketch can move as one transaction."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.extrude_cut_scope import CUT_TARGETS
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_local_boolean import _same_moved_solid, precise_mass
from UI.model.sketch_pipe import EMBEDDED_PIPE_PATH
from UI.model.sketch_plane_preview import _terminal_placement_geometry, _wire_preview
from UI.model.sketch_redefine_plane import SketchFrameChange, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(operation='cut', *, external=False):
    origin = Feature.create('Original support', 'datum_plane', {})
    target = Feature.create('New tilted support', 'datum_plane', {
        'origin': [7., -4., 10.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    sketch = Feature.create('Housing with bore center', 'planar_sketch', {
        'points': {'center': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': .8}],
        'inline_spatial_curves': [{
            'id': 'stock-axis', 'kind': 'line', 'points': [[-10., 0., 3.], [10., 0., 3.]],
        }],
    }, origin.id)
    if external:
        stock = Feature.create('Fixed external stock', 'primitive', {
            'type': 'box', 'dimensions': [16., 4., 4.], 'position': [0., 0., 3.],
        })
    else:
        stock = Feature.create('Sketch-owned housing', 'pipe', {
            'path': [[sketch.id, 'inline3d:stock-axis:0']], EMBEDDED_PIPE_PATH: True, 'size': 4.,
        }, sketch.id)
    graph = FeatureGraph([origin, target, sketch, stock], {'depth': '8 mm'})
    model = graph.results[sketch.id]
    args = {'operation': operation, 'distance': 'depth', 'base_id': stock.id,
            'profile_index': 0, 'profile_count': 1, 'profile_key': model.profile_keys[0],
            'profile_witness': sketch_profile_witness(model, 0), 'along_sketch_normal': True}
    if operation == 'cut':
        args[CUT_TARGETS] = {'mode': 'keep', 'bodies': list(graph.body_names[stock.id])}
    step = Feature.create('Through bore' if operation == 'cut' else 'Joined stem', 'extrude', args, sketch.id)
    return graph.inserting(len(graph.features), [step]), sketch, target, stock, step


class RedefineLocalBooleanTest(TestCase):
    def test_exact_cut_and_join_follow_the_named_stock_with_tilt_and_reopen(self):
        for operation in ('cut', 'join'):
            with self.subTest(operation=operation):
                graph, sketch, target, stock, step = design(operation)
                before = graph.to_data()
                plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(plan.graph.feature_step(step.id), step)
                self.assertEqual(plan.graph.body_names[step.id], graph.body_names[stock.id])
                review, = plan.local_booleans
                self.assertEqual((review.input_id, review.identifier, review.operation), (stock.id, step.id, operation))
                direction = -1 if operation == 'cut' else 1
                self.assertGreater(direction * (review.result_volume - review.stock_volume), 1.)
                final = plan.graph.results[step.id]
                baseline_volume, baseline_center = precise_mass(graph.results[step.id].solids()[0])
                final_volume, final_center = precise_mass(final.solids()[0])
                expected_center = graph.results[target.id].from_local_coords(baseline_center)
                np.testing.assert_allclose(tuple(final_center), tuple(expected_center), atol=2.e-7)
                self.assertAlmostEqual(final_volume, baseline_volume, places=6)
                terminal = _terminal_placement_geometry(plan)
                self.assertEqual(terminal.n_cells, _wire_preview(tuple(final.edges())).n_cells)
                with TemporaryDirectory() as root:
                    path = Path(root, 'Moved stock and tool.fcad')
                    save_snapshot(path, final, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())
                self.assertAlmostEqual(reopened.latest_solid.volume, final.volume, places=6)
                reopened.set_parameters({'depth': '9 mm'})
                self.assertEqual(reopened.feature_step(step.id).parameters['distance'], 'depth')
                if operation == 'join':
                    self.assertGreater(reopened.latest_solid.volume, final.volume)

    def test_independent_stock_or_shared_and_downstream_consumers_are_not_moved(self):
        graph, sketch, target, _, _ = design(external=True)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'authored by this sketch'):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        graph, sketch, target, stock, step = design()
        for source in (stock, step):
            branch = Feature.create('Another body consumer', 'move', {'translation': [40., 0., 0.]}, source.id)
            changed = graph.inserting(len(graph.features), [branch])
            before = changed.to_data()
            error = ('cannot share stock' if source == stock else 'Enable downstream placement review')
            with self.assertRaisesRegex(ValueError, error):
                redefine_sketch_plane(changed, sketch.id, target.id, allow_reorient=True)
            self.assertEqual(changed.to_data(), before)

    def test_review_shows_the_boolean_not_the_original_stock_and_cancel_is_read_only(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, stock, step = design()
        before = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIn(step.name, panel.review_label.text())
        self.assertIn('stock and tool stay linked to this sketch', panel.review_label.text())
        self.assertEqual(previews[-1].local_booleans[0].input_id, stock.id)
        panel.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)

    def test_equal_volume_and_center_do_not_accept_wrong_opening_locations(self):
        stock = cad.Solid.make_box(12., 12., 4.).translate((-6., -6., 0.))
        def bored(offsets):
            cuts = [cad.Solid.make_cylinder(.85, 6.).translate((x, y, -1.)) for x, y in offsets]
            return stock.cut(*cuts).solids()[0]
        along_x = bored(((-3., 0.), (3., 0.)))
        along_y = bored(((0., -3.), (0., 3.)))
        vx, cx = precise_mass(along_x)
        vy, cy = precise_mass(along_y)
        self.assertAlmostEqual(vx, vy, places=7)
        self.assertLess((cx - cy).length, 2.e-7)
        self.assertFalse(_same_moved_solid(along_x, along_y, SketchFrameChange(cad.Plane.XY, cad.Plane.XY)))

    def test_unreviewed_end_condition_is_rejected_without_touching_source(self):
        graph, sketch, target, _, step = design()
        foreign_limit = graph.replacing(replace(step, parameters={**step.parameters, 'extent': 'all'}))
        frozen = foreign_limit.to_data()
        with self.assertRaisesRegex(ValueError, 'fixed-distance Extrude'):
            redefine_sketch_plane(foreign_limit, sketch.id, target.id, allow_reorient=True)
        self.assertEqual(foreign_limit.to_data(), frozen)

    def test_native_extrude_recipe_and_timeline_accept_restore_in_one_undo(self):
        from types import SimpleNamespace
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, stock, step = design()
        root_graph = graph.before(step.id)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(root_graph, reset_history=True)
        manager.show_browser_sketch(sketch.id)
        profile = next(index for index, record in enumerate(manager.profiles) if record.get('sketch_id') == sketch.id)
        generated = manager.extrusion_feature(profile, 8., 'cut', **{
            CUT_TARGETS: {'mode': 'keep', 'bodies': list(root_graph.body_names[stock.id])},
        })
        self.assertEqual(generated.parameters['base_id'], stock.id)
        ready = root_graph.inserting(len(root_graph.features), [generated])
        manager.install_parametric_graph(ready, reset_history=True)
        baseline = ready.to_data()

        def run(dialog):
            dialog.allow_reorient.setChecked(True)
            dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
            self.assertIn('заготовка и инструмент остаются связанными', dialog.review_label.text())
            self.assertIs(manager.parametric_graph, ready)
            dialog.confirm.click()
            return dialog.result()

        statuses = []
        owner.report_status = statuses.append
        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), statuses)
        self.assertEqual(manager.parametric_graph.latest_solid_id, generated.id)
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id, target.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
