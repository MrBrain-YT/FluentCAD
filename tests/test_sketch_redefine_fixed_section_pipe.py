"""Profile-plane edits do not move a tube on an independent exact section."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from test_sketch_redefine_live_two_sketch_reference import (
    EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_CLOSED_CONIC_SKETCH_SECTION,
    conic_curves, conic_rails, receiving_plane,
)
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_ARCHIVE, FIXED_SECTION_PIPE_AXIS, section_pipe_paths
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(create=conic_rails, mode=EXACT_CLOSED_CONIC_RAIL_SECTION, **params):
    graph, first, second, receiver, support, _ = receiving_plane(create, mode)
    result = graph.results[receiver.id]
    available = {(receiver.id, 'derived:' + name) for name, _ in result.linked_edges}
    path = section_pipe_paths(receiver.id, result, available)[0]
    pipe = Feature.create('Section tube', 'pipe', {'path': [list(ref) for ref in path],
                                                  'size': .4, **params}, receiver.id)
    return graph.inserting(len(graph.features), [pipe]), first, second, receiver, support, pipe


class RedefineFixedSectionPipeTest(TestCase):
    def assert_same_world_tube(self, graph, updated, pipe):
        self.assertEqual(graph.body_names[pipe.id], updated.body_names[pipe.id])
        self.assertEqual(updated.feature_step(pipe.id), pipe)
        old, = graph.results[pipe.id].solids()
        new, = updated.results[pipe.id].solids()
        self.assertTrue(new.is_valid)
        self.assertAlmostEqual(new.volume, old.volume, places=7)
        self.assertLess((new.center() - old.center()).length, 1.e-7)
        for corner in ('min', 'max'):
            self.assertLess((getattr(old.bounding_box(), corner) -
                             getattr(new.bounding_box(), corner)).length, 1.e-7)
        return new

    def test_partial_hollow_reverse_pipe_stays_world_fixed_but_local_profile_moves(self):
        graph, _, _, receiver, support, pipe = design(reverse=True, percent=60., thickness=.05)
        before = graph.to_data()
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertFalse(plan.pipes)
        self.assertFalse(plan.rigid_consumer_ids)
        self.assertEqual(graph.to_data(), before)
        new = self.assert_same_world_tube(graph, plan.graph, pipe)
        self.assertAlmostEqual(new.volume, math.pi * (.2**2 - .15**2) * 3., places=8)
        prior, current = (item.results[receiver.id] for item in (graph, plan.graph))
        self.assertFalse(current.off_plane_edge_names)
        self.assertEqual(current.profile_keys, prior.profile_keys)
        self.assertGreater((current.profiles[0].center() - prior.profiles[0].center()).length, 5.)

    def test_live_conic_pipes_preserve_the_old_world_axis_and_the_same_solid(self):
        for closed in (False, True):
            for reversed_hollow in (False, True):
                with self.subTest(closed=closed, reversed_hollow=reversed_hollow):
                    create = (lambda: conic_curves(lo=-4., hi=4.)) if closed else conic_curves
                    options = {'reverse': True, 'percent': 75., 'thickness': .06} if reversed_hollow else {}
                    graph, _, _, receiver, support, pipe = design(create, EXACT_CLOSED_CONIC_SKETCH_SECTION, **options)
                    baseline = graph.to_data()
                    old_sketch = graph.results[receiver.id]
                    path = dict(old_sketch.linked_edges)[pipe.parameters['path'][0][1].removeprefix('derived:')]
                    self.assertEqual(path.is_closed, closed)
                    self.assertEqual(path.geom_type, cad.GeomType.ELLIPSE)
                    plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                    self.assertEqual(graph.to_data(), baseline)
                    self.assertEqual(plan.fixed_pipes, (pipe.name,))
                    self.assertFalse(plan.rigid_consumer_ids)
                    retained = plan.graph.feature_step(pipe.id)
                    axis = list(old_sketch.plane.z_dir)
                    self.assertEqual(retained, replace(pipe, parameters={**pipe.parameters, FIXED_SECTION_PIPE_AXIS: axis}))
                    self.assertGreater((plan.graph.results[receiver.id].plane.z_dir - cad.Vector(*axis)).length, .2)
                    tube = self.assert_same_world_tube(graph, plan.graph, retained)
                    area = math.pi * (.2**2 - .14**2 if reversed_hollow else .2**2)
                    # OCCT approximates this sweep, but moving only the datum
                    # must not change its already-built exact BREP geometry.
                    expected = area * path.length * (.75 if reversed_hollow else 1.)
                    self.assertLess(abs(tube.volume - expected), 5.e-5)

    def test_conic_world_axis_reopens_and_keeps_driving_radius_and_archive_contract(self):
        graph, _, _, receiver, support, pipe = design(
            lambda: conic_curves(lo=-5., hi=5.), EXACT_CLOSED_CONIC_SKETCH_SECTION)
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        reviewed = plan.graph.feature_step(pipe.id)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Conic tube on the old axis.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            with ZipFile(filename) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], FIXED_SECTION_PIPE_ARCHIVE)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            unsupported = Path(folder, 'Old archive pretending not to contain a fixed Pipe axis.fcad')
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(unsupported, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(unsupported, include_feature_graph=True)
        old = self.assert_same_world_tube(plan.graph, loaded, reviewed)
        loaded.set_parameters({'radius_control': '4 mm'})
        live = loaded.results[pipe.id]
        self.assertGreater(live.volume, old.volume * 1.3)
        self.assertEqual(loaded.feature_step(pipe.id), reviewed)
        self.assertEqual(loaded.feature_step(receiver.id).input_id, support.id)

    def test_invalid_frozen_axis_and_ineligible_path_cannot_be_rebuilt(self):
        graph, _, _, receiver, support, pipe = design(conic_curves, EXACT_CLOSED_CONIC_SKETCH_SECTION)
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        reviewed = plan.graph.feature_step(pipe.id)
        for override in ({FIXED_SECTION_PIPE_AXIS: [0., 0., 0.]},
                         {FIXED_SECTION_PIPE_AXIS: [False, 0., 1.]},
                         {FIXED_SECTION_PIPE_AXIS: [0., 0., 1., 0.]},
                         {'section': 'square'}):
            with self.subTest(override=override):
                data = plan.graph.to_data()
                entry = next(item for item in data['features'] if item['id'] == pipe.id)
                entry['parameters'].update(override)
                with self.assertRaisesRegex(ValueError, 'fixed Pipe section axis'):
                    FeatureGraph.from_data(data)
        straight, _, _, _, _, line_pipe = design()
        with self.assertRaisesRegex(ValueError, 'fixed Pipe section axis'):
            straight.replacing(replace(line_pipe, parameters={**line_pipe.parameters,
                                                              FIXED_SECTION_PIPE_AXIS: [0., 0., 1.]}))

    def test_existing_pipe_dialog_keeps_axis_only_for_the_original_circular_path(self):
        import test_sketch_scene_constraints as viewport_fixture
        from UI.main.pipe_dialog import PipeDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, support, pipe = design(conic_curves, EXACT_CLOSED_CONIC_SKETCH_SECTION)
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        reviewed = plan.graph.feature_step(pipe.id)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, plan.graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        panel = PipeDialog(manager, editing=reviewed)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
        self.addCleanup(panel.reject)
        baseline = plan.graph.to_data()
        self.assertIn(FIXED_SECTION_PIPE_AXIS, panel._params())
        panel.size.load_parameter(.5, panel.size.variables)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertEqual(panel.feature.parameters[FIXED_SECTION_PIPE_AXIS], reviewed.parameters[FIXED_SECTION_PIPE_AXIS])
        self.assertGreater(panel.result_shape.volume, plan.graph.results[pipe.id].volume)
        other = next(path for path in panel.section_paths[receiver.id] if list(path) != panel.path)
        panel.path = list(other)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertNotIn(FIXED_SECTION_PIPE_AXIS, panel.feature.parameters)
        self.assertEqual(panel.feature.parameters['path'], [list(ref) for ref in other])
        self.assertIs(manager.parametric_graph, plan.graph)
        self.assertEqual(plan.graph.to_data(), baseline)

    def test_independent_local_extrusion_moves_while_tube_stays(self):
        graph, _, _, receiver, support, pipe = design()
        key, = graph.results[receiver.id].profile_keys
        output = Feature.create('Local boss', 'extrude', {'distance': 2., 'profile_key': key}, receiver.id)
        graph = graph.inserting(len(graph.features), [output])
        old = graph.results[output.id]
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        self.assertEqual(plan.extrusions, (output.name,))
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assert_same_world_tube(graph, plan.graph, pipe)
        new = plan.graph.results[output.id]
        self.assertAlmostEqual(new.volume, old.volume, places=8)
        self.assertGreater((new.center() - old.center()).length, 5.)
        self.assertEqual(plan.graph.body_names[output.id], graph.body_names[output.id])

    def test_reopened_stationary_pipe_reacts_to_source_edit_and_not_cached_fallback(self):
        graph, _, second, receiver, support, pipe = design()
        result = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True).graph
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Independent tube after sketch rebase.fcad')
            save_snapshot(filename, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        previous = self.assert_same_world_tube(result, loaded, pipe)
        loaded.set_parameters({'radius_control': '4 mm'})
        live = loaded.results[pipe.id]
        self.assertAlmostEqual(live.volume, previous.volume, places=8)
        self.assertAlmostEqual(abs(live.center().Y), math.sqrt(15.), places=7)
        self.assertGreater((live.center() - previous.center()).length, 1.)
        self.assertEqual(loaded.feature_step(receiver.id).input_id, support.id)
        self.assertEqual(loaded.feature_step(pipe.id), pipe)
        original = loaded.feature_step(second.id)
        loaded.edit(second.id, parameters={**original.parameters, 'points': {'a': [1., 4.], 'b': [2., 9.]}})
        self.assertIn(pipe.id, loaded.blocked)
        self.assertNotIn(pipe.id, loaded.results)
        loaded.edit(second.id, parameters=original.parameters)
        self.assertNotIn(pipe.id, loaded.blocked)
        self.assertLess((loaded.results[pipe.id].center() - live.center()).length, 1.e-7)

    def test_square_and_downstream_body_dependency_are_still_refused(self):
        graph, _, _, receiver, support, pipe = design()
        square = graph.replacing(replace(pipe, parameters={**pipe.parameters, 'section': 'square'}))
        name, = graph.body_names[pipe.id]
        move = Feature.create('Consumer of section tube', 'move',
                              {'body_targets': [name], 'translation': [4., 0., 0.]}, pipe.id)
        moved = graph.inserting(len(graph.features), [move])
        for case, feature in ((square, pipe), (moved, move)):
            with self.subTest(feature=feature.name):
                self.assertIn(feature.id, case.results)
                baseline = case.to_data()
                with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                    redefine_sketch_plane(case, receiver.id, support.id, allow_reorient=True,
                                          allow_placements=True)
                self.assertEqual(case.to_data(), baseline)

    def test_russian_review_distinguishes_fixed_tube_and_moving_profile_and_cancel_is_clean(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, support, pipe = design()
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=language.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        baseline = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertIn('Трубы останутся на прежнем месте: Section tube', dialog.review_label.text())
        self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
        self.assertFalse(dialog.plan.rigid_consumer_ids)
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)
        dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(graph.to_data(), baseline)
        self.assert_same_world_tube(graph, dialog.plan.graph, pipe)
