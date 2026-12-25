"""A support change reviews world placements of sketch-owned generated bodies."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.sketch_reprojected_moves import _same_native_placement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_inline_pipe import design as pipe_design
from test_sketch_redefine_inline_spatial import design as spatial_design
from test_sketch_redefine_local_revolve import design as revolve_design


def sweep_design():
    graph, sketch, target, _, _ = spatial_design(solid=False)
    graph.edit(sketch.id, parameters={
        'points': {'c': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 2.}],
        'inline_spatial_curves': [{
            'id': 'sweep-guide', 'kind': 'line', SPATIAL_COORDINATE_LINKS: True,
            'points': [[0., 0., 0.], [0., 0., 'reach']],
        }],
    })
    profile = graph.results[sketch.id]
    sweep = Feature.create('Native sweep', 'sweep', {
        'profile_index': 0, 'profile_count': 1, 'profile_key': profile.profile_keys[0],
        'profile_witness': sketch_profile_witness(profile, 0), 'fraction': .75,
        'path': [[sketch.id, 'inline3d:sweep-guide:0']], 'operation': 'new_body',
    }, sketch.id)
    return graph.inserting(len(graph.features), [sweep]), sketch, target, sweep


def placed(graph, root):
    name, = graph.body_names[root.id]
    move = Feature.create('Move to fixture', 'move', {
        'translation': [50., -3., 5.], 'body_targets': [name],
    }, root.id)
    scale = Feature.create('Scale on fixture', 'scale', {
        'factor': 1.25, 'center': [3., 2., 1.],
    }, move.id)
    mirror = Feature.create('Reflect at fixture', 'mirror', {
        'plane': 'XY', 'offset': 2., 'copy': False,
    }, scale.id)
    steps = (move, scale, mirror)
    return graph.inserting(len(graph.features), steps), steps


class RedefineRigidPlacementTest(TestCase):
    def test_pipe_revolve_and_sweep_keep_ordered_placements_body_slots_and_exact_result(self):
        for factory in (pipe_design, lambda: revolve_design('named'), sweep_design):
            graph, sketch, target, root = factory()
            with self.subTest(operation=root.kind):
                graph, steps = placed(graph, root)
                if root.kind == 'revolve':
                    # The partial torus has coincident-face Boolean ambiguity on
                    # copied BReps; the native rigid Move can be proved by identity.
                    graph = graph.before(steps[1].id)
                    steps = steps[:1]
                before = graph.to_data()
                self.assertTrue(can_review_redefine_placements(graph, sketch.id))
                with self.assertRaisesRegex(ValueError, 'explicit downstream placement review'):
                    redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
                result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True,
                                               allow_placements=True)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(result.rigid_consumer_ids, (root.id,))
                self.assertEqual(tuple(move.identifier for move in result.retained_moves),
                                 tuple(step.id for step in steps))
                for step in (root, *steps):
                    self.assertEqual(result.graph.feature_step(step.id), step)
                    self.assertEqual(result.graph.body_names[step.id], graph.body_names[step.id])
                old_frame, new_frame = (item.results[sketch.id].plane for item in (graph, result.graph))
                root_center = new_frame.from_local_coords(old_frame.to_local_coords(graph.results[root.id].center()))
                pivot = np.array([3., 2., 1.])
                expected = np.array(tuple(root_center)) + [50., -3., 5.]
                scale = 1.25 if len(steps) > 1 else 1.
                if len(steps) > 1:
                    expected = pivot + (expected - pivot) * scale
                    expected[2] = 4. - expected[2]
                final = result.graph.results[steps[-1].id]
                np.testing.assert_allclose(tuple(final.center()), expected, rtol=0., atol=2.e-7)
                self.assertAlmostEqual(final.volume, graph.results[root.id].volume * scale ** 3, places=6)
                terminal = _terminal_placement_geometry(result)
                self.assertGreater(terminal.bounds[0], 40.)  # root body is not drawn a second time
                self.assertLess(terminal.bounds[0], expected[0])
                self.assertGreater(terminal.bounds[1], expected[0])

    def test_native_placement_requires_the_same_topology_orientation_and_transform(self):
        actual = cad.Solid.make_box(2, 3, 4)
        along_axis = actual.moved(cad.Pos(4, 0, 0)).moved(cad.Pos(0, 3, 0))
        direct = actual.moved(cad.Pos(4, 3, 0))
        self.assertTrue(_same_native_placement(direct, along_axis))
        self.assertFalse(_same_native_placement(direct, actual.moved(cad.Pos(3, 4, 0))))
        self.assertFalse(_same_native_placement(direct, cad.Solid(direct.wrapped.Reversed())))
        self.assertFalse(_same_native_placement(direct, cad.Solid.make_box(2, 3, 4).moved(cad.Pos(4, 3, 0))))

    def test_archived_pipe_placement_replays_the_same_world_chain_after_a_parameter_edit(self):
        graph, sketch, target, pipe = pipe_design()
        graph, steps = placed(graph, pipe)
        result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True,
                                       allow_placements=True)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Tubular stock on fixture.fcad')
            save_snapshot(filename, result.graph.latest_solid, [], [], feature_graph=result.graph)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        loaded.set_parameters({'length': '3 cm', 'coverage': 50.})
        tube = loaded.results[pipe.id]
        self.assertAlmostEqual(tube.volume, 26.25 * pi, places=7)
        self.assertAlmostEqual(loaded.latest_solid.volume, tube.volume * 1.25 ** 3, places=7)
        self.assertEqual(loaded.feature_step(sketch.id).input_id, target.id)
        self.assertEqual(loaded.body_names[steps[-1].id], result.graph.body_names[steps[-1].id])

    def test_extra_consumer_or_copy_is_not_a_supported_chain(self):
        graph, sketch, target, pipe = pipe_design()
        linear, _ = placed(graph, pipe)
        for initial, copy, message in ((linear, False, 'only reviews one chain'),
                                       (graph, True, 'shares or references')):
            with self.subTest(copy=copy):
                branch = Feature.create('Independent consumer', 'move', {
                    'translation': [0., 20., 0.], 'copy': copy,
                }, pipe.id)
                candidate = initial.inserting(len(initial.features), [branch])
                original = candidate.to_data()
                self.assertFalse(can_review_redefine_placements(candidate, sketch.id))
                with self.assertRaisesRegex(ValueError, message):
                    redefine_sketch_plane(candidate, sketch.id, target.id, allow_reorient=True,
                                          allow_placements=True)
                self.assertEqual(candidate.to_data(), original)

    def test_dialog_requires_explicit_review_and_clears_the_preview_on_cancel(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, pipe = pipe_design()
        graph, _ = placed(graph, pipe)
        before = graph.to_data()
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.allow_placements.isHidden())
        self.assertFalse(dialog.allow_placements.isChecked())
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIsNone(previews[-1])
        dialog.allow_placements.setChecked(True)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Move to fixture: world translation', dialog.review_label.text())
        self.assertIn('Reflect at fixture: reflected across XY', dialog.review_label.text())
        self.assertEqual(previews[-1].rigid_consumer_ids, (pipe.id,))
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)

    def test_timeline_accept_is_one_undo_and_rejects_late_source_edits(self):
        from types import SimpleNamespace
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        for edit_after_preview in (False, True):
            with self.subTest(edit_after_preview=edit_after_preview):
                graph, sketch, target, pipe = pipe_design()
                graph, steps = placed(graph, pipe)
                baseline = graph.to_data()
                owner = LayoutManager.__new__(LayoutManager)
                owner.window = QtWidgets.QWidget()
                self.addCleanup(owner.window.deleteLater)
                plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
                self.addCleanup(plotter.close)
                manager = owner.action_manager = ActionManager(plotter)
                manager.install_parametric_graph(graph, reset_history=True)
                owner.documents = SimpleNamespace(current=object())
                reports = []
                owner.report_status = reports.append

                def choose(dialog):
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                    dialog.allow_placements.setChecked(True)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertEqual(len(manager.graph_undo), 0)
                    if edit_after_preview:
                        graph.set_parameters({'length': '3 cm', 'coverage': 50.})
                    dialog.confirm.click()
                    return dialog.result()

                owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
                self.assertEqual(owner.redefine_project_sketch_plane(sketch.id), not edit_after_preview)
                if edit_after_preview:
                    self.assertIn('model changed', reports[-1])
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertEqual(graph.feature_step(sketch.id).input_id, sketch.input_id)
                    self.assertEqual(graph.parameters['length'], '3 cm')
                    self.assertFalse(manager.graph_undo)
                else:
                    placed_graph = manager.parametric_graph
                    self.assertEqual(placed_graph.feature_step(sketch.id).input_id, target.id)
                    self.assertEqual(placed_graph.latest_solid_id, steps[-1].id)
                    self.assertTrue(manager.undo_solid())
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    self.assertFalse(manager.undo_solid())
