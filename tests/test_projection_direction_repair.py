"""Repair just a missing shared direction after its source feature is removed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_lines
from UI.model.sketch_lost_projections import can_repair_projection_directions, lost_projections, repair_projection_directions
from UI.model.sketch_projection_direction import make_projection_direction, resolve_projection_direction
from UI.model.snapshot import load_snapshot, save_snapshot

from test_associative_projection_direction import with_guide
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


def lost_guides(*, keep_guide=False):
    graph, source, receiver, first, second = with_guide()
    old = next(step for step in graph.features if step.name == 'Direction guide')
    good = Feature.create('Replacement direction', 'datum_plane', {'normal': ['new_slope', 0., -1.]})
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph.set_parameters({**graph.parameters, 'new_slope': -.3})
    graph = graph.inserting(index, [good])
    key, _ = named_surface_projection_lines(graph.results[source.id])[0]
    reference = make_projection_direction(old.id, 'z')
    vector = resolve_projection_direction(reference, graph.results)
    links = []
    for identifier, target in (('upper-path', first), ('lower-path', second)):
        link, _ = make_surface_projection(source.id, graph.results[source.id], key, target.id,
                                          graph.results[target.id], 0, None, vector, link_id=identifier)
        link['direction_reference'] = reference
        links.append(link)
    graph.edit(receiver.id, parameters={'entities': [], 'links': links})
    return (graph if keep_guide else graph.without_features([old])), receiver, source, first, second, good


def positions(graph, sketch):
    return {edge.center().Z: edge.center().X for _, edge in graph.results[sketch.id].linked_edges}


class DirectionRepairModelTest(TestCase):
    def test_one_shared_repair_keeps_both_original_faces_and_native_curve_names(self):
        lost, sketch, source, first, second, replacement = lost_guides()
        before = lost.to_data()
        rows = lost_projections(lost, sketch.id)
        self.assertTrue(can_repair_projection_directions(rows))
        self.assertEqual([row.identifier for row in rows], ['upper-path', 'lower-path'])
        self.assertFalse(any(row.can_relink for row in rows))
        self.assertAlmostEqual(positions(lost, sketch)[0.], 1.25)
        repaired, previews = repair_projection_directions(lost, sketch.id, [row.identifier for row in rows],
                                                         make_projection_direction(replacement.id, 'z'))
        self.assertEqual(lost.to_data(), before)
        self.assertFalse(lost_projections(repaired, sketch.id))
        old_links = lost.feature_step(sketch.id).parameters['links']
        new_links = repaired.feature_step(sketch.id).parameters['links']
        self.assertEqual([key for key, _ in previews], ['upper-path', 'lower-path'])
        for old, new in zip(old_links, new_links, strict=True):
            for field in ('id', 'source_id', 'curve', 'target_face', 'direction_mode'):
                self.assertEqual(old[field], new[field])
            self.assertEqual(new['source_id'], source.id)
        self.assertEqual({item['target_face']['feature_id'] for item in new_links}, {first.id, second.id})
        self.assertAlmostEqual(positions(repaired, sketch)[0.], -1.5)
        self.assertAlmostEqual(positions(repaired, sketch)[-4.], -2.7)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Repaired direction.fcad')
            save_snapshot(filename, repaired.latest_solid, [], [], feature_graph=repaired)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        reopened.set_parameters({'new_slope': .1, 'tilt': 0.})
        self.assertAlmostEqual(positions(reopened, sketch)[0.], .5)
        self.assertAlmostEqual(positions(reopened, sketch)[-4.], .9)

    def test_invalid_direction_and_missing_target_cannot_partially_patch_either_link(self):
        lost, sketch, _, first, _, replacement = lost_guides()
        before = lost.to_data()
        keys = ('upper-path', 'lower-path')
        with self.assertRaises(ValueError):
            repair_projection_directions(lost, sketch.id, keys, make_projection_direction(replacement.id, 'x'))
        late = next(step for step in lost.features if step.name == 'After receiving sketch')
        with self.assertRaisesRegex(ValueError, 'before the receiving sketch'):
            repair_projection_directions(lost, sketch.id, keys, make_projection_direction(late.id, 'z'))
        self.assertEqual(lost.to_data(), before)
        lost_target = lost.without_features([first])
        target_before = lost_target.to_data()
        with self.assertRaises(ValueError):
            repair_projection_directions(lost_target, sketch.id, keys, make_projection_direction(replacement.id, 'z'))
        self.assertEqual(lost_target.to_data(), target_before)
        self.assertEqual(set(lost_target.link_issues[sketch.id]), set(keys))

    def test_fixed_direction_uses_the_last_successful_rebuild_not_the_authored_original(self):
        graph, sketch, source, first, second, _ = lost_guides(keep_guide=True)
        guide = next(step for step in graph.features if step.name == 'Direction guide')
        graph.set_parameters({**graph.parameters, 'tilt': -.42})
        previous = positions(graph, sketch)
        self.assertAlmostEqual(previous[0.], -2.1)
        self.assertAlmostEqual(previous[-4.], -3.78)
        lost = graph.without_features([guide])
        self.assertEqual(positions(lost, sketch), previous)
        repaired, _ = repair_projection_directions(lost, sketch.id, ('upper-path', 'lower-path'), None)
        self.assertFalse(repaired.link_issues)
        self.assertEqual(positions(repaired, sketch), previous)
        links = repaired.feature_step(sketch.id).parameters['links']
        self.assertTrue(all('direction_reference' not in link for link in links))
        self.assertEqual({item['source_id'] for item in links}, {source.id})
        self.assertEqual({item['target_face']['feature_id'] for item in links}, {first.id, second.id})
        self.assertEqual([row.identifier for row in lost_projections(lost, sketch.id)], ['upper-path', 'lower-path'])

    def test_a_live_direction_turning_parallel_keeps_last_exact_geometry_and_can_be_repaired(self):
        graph, sketch, _, _, _, replacement = lost_guides(keep_guide=True)
        guide = next(step for step in graph.features if step.name == 'Direction guide')
        previous = positions(graph, sketch)
        graph.edit(guide.id, parameters={'normal': [1., 0., 0.]})
        self.assertEqual(positions(graph, sketch), previous)
        self.assertTrue(can_repair_projection_directions(lost_projections(graph, sketch.id)))
        self.assertTrue(all('cannot reach' in reason for reason in graph.link_issues[sketch.id].values()))
        repaired, _ = repair_projection_directions(graph, sketch.id, ('upper-path', 'lower-path'),
                                                     make_projection_direction(replacement.id, 'z'))
        self.assertFalse(repaired.link_issues)
        self.assertAlmostEqual(positions(repaired, sketch)[0.], -1.5)

    def test_different_missing_references_cannot_be_changed_as_one_shared_group(self):
        lost, sketch, _, _, _, replacement = lost_guides()
        copy = lost.feature_step(sketch.id).parameters
        copy['links'][1]['direction_reference'] = make_projection_direction('other-lost-guide', 'z')
        lost.edit(sketch.id, parameters=copy)
        self.assertFalse(can_repair_projection_directions(lost_projections(lost, sketch.id)))
        with self.assertRaisesRegex(ValueError, 'same missing'):
            repair_projection_directions(lost, sketch.id, ('upper-path', 'lower-path'),
                                         make_projection_direction(replacement.id, 'z'))


class DirectionRepairDialogTest(TestCase):
    def test_native_management_russian_comparison_cancel_and_accept_as_one_change(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _, _, _, replacement = lost_guides()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = manager.status_callback = lambda *_: None
        before = manager.history_edit_graph.to_data()
        observations = []

        def run(dialog, accept):
            if hasattr(dialog, 'repair_direction'):
                def activate():
                    dialog.table.selectAll()
                    observations.append(('menu', dialog.repair_direction.isEnabled()))
                    self.assertTrue(dialog.repair_direction.isEnabled())
                    dialog.repair_direction.click()
            else:
                def activate():
                    observations.append(('unselected', dialog.apply_button.isEnabled(), len(dialog.initial)))
                    chooser = dialog.source.feature
                    choice = chooser.findData(replacement.id)
                    self.assertGreaterEqual(choice, 0)
                    chooser.setCurrentIndex(choice)
                    observations.append(('ready', dialog.apply_button.isEnabled(), len(dialog.actors),
                                         all(not actor.GetPickable() for actor in dialog.actors),
                                         dialog.note.text(), manager.history_edit_graph.to_data()))
                    if accept:
                        self.assertTrue(dialog.apply_button.isEnabled())
                        dialog.apply_button.click()
                    else:
                        dialog.reject()
            problems = []
            watchdog = QtCore.QTimer(dialog)
            watchdog.setSingleShot(True)

            def stalled():
                problems.append(AssertionError('Projection review did not close after activating its button.'))
                dialog.reject()

            def drive():
                try:
                    # Activation is the behavior under review; offscreen QPA has no physical mouse focus.
                    activate()
                except Exception as error:
                    problems.append(error)
                    dialog.reject()

            watchdog.timeout.connect(stalled)
            watchdog.start(8000)
            QtCore.QTimer.singleShot(0, drive)
            try:
                result = dialog.exec()
            finally:
                watchdog.stop()
            if problems:
                raise problems[0]
            return result

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertFalse(owner.manage_lost_projections())
        self.assertEqual(observations[0], ('menu', True))
        self.assertEqual(observations[1], ('unselected', False, 2))
        self.assertEqual(observations[2][:4], ('ready', True, 2, True))
        self.assertIn('Подготовлено проекций: 2', observations[2][4])
        self.assertEqual(observations[2][5], before)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        self.assertTrue(owner.manage_lost_projections())
        self.assertFalse(lost_projections(manager.history_edit_graph, sketch.id))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        app.processEvents()
