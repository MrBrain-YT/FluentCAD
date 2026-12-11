"""Unstitch exact sewn face occurrences into separately owned surface copies."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_open_shell_stitch import face, model, sew
from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.unstitch_surface_dialog import UnstitchSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (SewnSurfaceBody, UNSTITCH_SURFACE_KIND, planar_thicken,
                                   sew_open_shell, unstitch_surface_face)


def fixture():
    graph, (a, b, c) = model()
    shell = sew(a, b)
    return graph.inserting(len(graph.features), [shell]), shell, a, b, c


def extract(shell, face_step):
    return Feature.create('Unstitch', UNSTITCH_SURFACE_KIND, {'source_face_id': face_step.id}, shell.id)


class SurfaceUnstitchModelTest(unittest.TestCase):
    def test_two_copies_follow_exact_shell_occurrences_and_reopen(self):
        graph, shell, a, b, c = fixture()
        source = graph.results[shell.id]
        self.assertIsInstance(source, SewnSurfaceBody)
        self.assertEqual(source.source_ids, (a.id, b.id))
        original = _brep(source.shell)
        aliases = tuple(_brep(graph.results[item.id].face) for item in (a, b))
        steps = [extract(shell, side) for side in (a, b)]
        result = graph.inserting(len(graph.features), steps)
        self.assertIs(result.results[shell.id], source)
        self.assertEqual(_brep(source.shell), original)
        self.assertEqual(tuple(_brep(graph.results[item.id].face) for item in (a, b)), aliases)
        output = tuple(result.results[step.id].face for step in steps)
        for i, extracted in enumerate(output):
            self.assertFalse(extracted.is_same(source.source_faces[i]))
            self.assertAlmostEqual(extracted.area, source.source_faces[i].area)
            self.assertAlmostEqual(extracted.normal_at().dot(source.source_faces[i].normal_at()), 1.)
            self.assertEqual(feature_dependencies(steps[i]), {shell.id, (a, b)[i].id})
        # The original pair shares one topological edge; the extracted
        # pair are two independent B-reps and share none.
        self.assertTrue(any(u.is_same(v) for u in source.source_faces[0].edges() for v in source.source_faces[1].edges()))
        self.assertFalse(any(u.is_same(v) for u in output[0].edges() for v in output[1].edges()))
        self.assertIsNone(result.latest_solid)
        self.assertAlmostEqual(planar_thicken(result.results[steps[1].id], 2.).volume, 24.)

        result.set_parameters({'sweep': '5', 'rise': '4'})
        self.assertAlmostEqual(result.results[steps[0].id].face.area, 15.)
        self.assertAlmostEqual(result.results[steps[1].id].face.area, 20.)
        with self.assertRaisesRegex(ValueError, 'no longer|anymore'):
            result.replacing(replace(shell, parameters={'second_surface_id': c.id}))
        only_first = graph.inserting(len(graph.features), steps[:1])
        switched = only_first.replacing(replace(shell, parameters={'second_surface_id': c.id}))
        self.assertAlmostEqual(switched.results[steps[0].id].face.area, 12.)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'unstitch.fcad'
            save_snapshot(path, None, [], [], feature_graph=result,
                          graph_history={'undo': [graph.to_data()], 'redo': [result.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.results[shell.id].source_ids, (a.id, b.id))
        self.assertAlmostEqual(reopened.results[steps[1].id].face.area, 20.)
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertEqual(history['redo'], [result.to_data()])

    def test_discards_guessed_indices_and_preserves_actual_reversed_holes(self):
        a = face([(0., 0., 0.), (3., 0., 0.), (3., 4., 0.), (0., 4., 0.)],
                 [cad.Wire.make_circle(.5, cad.Plane(origin=(1., 2., 0.)))])
        a = type(a)(-a.face)
        b = face([(3., 0., 0.), (3., 4., 0.), (3., 4., 3.), (3., 0., 3.)])
        shell = sew_open_shell(a, b, source_ids=('A', 'B'))
        before = _brep(shell.shell)
        result = unstitch_surface_face(shell, {'source_face_id': 'A'})
        self.assertAlmostEqual(result.face.area, 12. - .25 * math.pi)
        self.assertEqual(len(result.face.inner_wires()), 1)
        self.assertAlmostEqual(result.face.normal_at().Z, -1.)
        self.assertAlmostEqual(result.face.inner_wires()[0].edges()[0].radius, .5)
        self.assertEqual(_brep(shell.shell), before)
        for wrong in ({'source_face_id': 'absent'}, {'face_index': 0}, {'source_face_id': 0}):
            with self.assertRaisesRegex(ValueError, 'does not belong'):
                unstitch_surface_face(shell, wrong)
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            unstitch_surface_face(a, {'source_face_id': 'A'})


class SurfaceUnstitchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_face_choices_real_highlight_preview_and_one_undo_for_both(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, shell, a, b, _c = fixture()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        originals = dict(scene.actors)
        context = browser._object_menu(browser.groups['Surface Bodies'].child(3))
        self.addCleanup(context.deleteLater)
        action = next(item for item in context.actions() if item.text() == 'Unstitch Faces as Copies…')
        previews = ('unstitch-first-face-preview', 'unstitch-second-face-preview')

        def choose(dialog, indices, *, reject=False):
            self.assertTrue(all(not checkbox.isChecked() for checkbox in dialog.faces))
            self.assertNotEqual(dialog.faces[0].text(), dialog.faces[1].text())
            button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            button.click()
            self.assertIsNone(dialog.candidate)
            self.assertEqual(dialog.message.text(), 'Select at least one sewn face.')
            for i in indices:
                dialog.faces[i].setChecked(True)
                hot = plotter.actors[previews[i]]
                self.assertFalse(hot.GetPickable())
                bounds = hot.GetMapper().GetInput().GetBounds()
                # First face lies at z=0, second lies at x=3.
                self.assertAlmostEqual(bounds[4 if i == 0 else 0], 0. if i == 0 else 3.)
                self.assertAlmostEqual(bounds[5 if i == 0 else 1], 0. if i == 0 else 3.)
            if reject:
                return QtWidgets.QDialog.Rejected
            button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(UnstitchSurfaceDialog, 'exec', lambda dialog: choose(dialog, [1], reject=True)):
            action.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in previews))

        with patch.object(UnstitchSurfaceDialog, 'exec', lambda dialog: choose(dialog, [1])):
            action.trigger()
        one = manager.parametric_graph.features[-1]
        self.assertEqual(one.kind, UNSTITCH_SURFACE_KIND)
        self.assertEqual(one.parameters['source_face_id'], b.id)
        self.assertIn(one.id, scene.actors)
        self.assertFalse(owner.can_edit_feature(one))

        with patch.object(UnstitchSurfaceDialog, 'exec', lambda dialog: choose(dialog, [0, 1])):
            action.trigger()
        both = manager.parametric_graph.features[-2:]
        self.assertEqual([item.parameters['source_face_id'] for item in both], [a.id, b.id])
        self.assertTrue(all(item.id in scene.actors for item in both))
        self.assertFalse(any(name in plotter.actors for name in previews))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(all(item.id not in scene.actors for item in both))
        self.assertIn(one.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(all(item.id in scene.actors for item in both))
        for identity, actor in originals.items():
            self.assertIs(scene.actors[identity], actor)
