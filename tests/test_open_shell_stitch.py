"""Native OCC sewing and open-boundary inspection for two exact planar faces."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.stitch_surface_dialog import OpenShellStitchDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (OPEN_SHELL_STITCH_KIND, PATCH_KIND, SewnSurfaceBody, SurfaceBody,
                                   planar_thicken, sew_open_shell)


def model():
    horizontal = Feature.create('Datum XY', 'datum_plane', {})
    vertical = Feature.create('Datum YZ at seam', 'datum_plane', {
        'origin': [3., 0., 0.], 'x_dir': [0., 1., 0.], 'normal': [1., 0., 0.],
    })
    sketches = [Feature.create('Panel sketch', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [width, 0.], 'c': [width, height], 'd': [0., height]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id) for plane, width, height in ((horizontal, 3., 'sweep'), (vertical, 'sweep', 'rise'),
                                             (vertical, 'sweep', 6.))]
    graph = FeatureGraph([horizontal, vertical, *sketches], {'sweep': '4', 'rise': '3'})
    panels = [Feature.create('Panel', PATCH_KIND,
                             {'profile_key': graph.results[sketch.id].profile_keys[0]}, sketch.id)
              for sketch in sketches]
    return graph.inserting(len(graph.features), panels), panels


def sew(first, second):
    return Feature.create('Open Shell Sew', OPEN_SHELL_STITCH_KIND, {'second_surface_id': second.id}, first.id)


def face(points, holes=()):
    return SurfaceBody(cad.Face(cad.Wire.make_polygon(points), holes))


class OpenShellStitchModelTest(unittest.TestCase):
    def test_exact_shell_association_face_occurrences_and_roundtrip(self):
        graph, (first, second, third) = model()
        originals = tuple(graph.results[item.id].face for item in (first, second))
        before = tuple(_brep(item) for item in originals)
        feature = sew(first, second)
        built = graph.inserting(len(graph.features), [feature])
        result = built.results[feature.id]
        self.assertIsInstance(result, SewnSurfaceBody)
        self.assertIsNone(built.latest_solid)
        self.assertEqual(feature_dependencies(feature), {first.id, second.id})
        self.assertFalse(result.shell.wrapped.Closed())
        self.assertTrue(result.shell.is_valid)
        self.assertEqual(len(result.shell.faces()), 2)
        self.assertEqual(len(result.shell.edges()), 7)
        self.assertEqual(len(result.free_edges), 6)
        self.assertAlmostEqual(result.shell.area, 24.)
        left, right = result.shell.faces()
        common = next(edge for edge in left.edges() if any(edge.is_same(other) for other in right.edges()))
        self.assertAlmostEqual(common.length, 4.)
        self.assertFalse(any(common.is_same(edge) for edge in result.free_edges))
        self.assertEqual(tuple(_brep(item) for item in originals), before)
        self.assertIs(built.results[first.id].face, originals[0])
        self.assertIs(built.results[second.id].face, originals[1])
        with self.assertRaisesRegex(ValueError, 'planar surface body'):
            planar_thicken(result, 1.)

        built.set_parameters({'sweep': '5', 'rise': '4'})
        self.assertAlmostEqual(built.results[feature.id].shell.area, 35.)
        switched = built.replacing(replace(feature, parameters={'second_surface_id': third.id}))
        self.assertAlmostEqual(switched.results[feature.id].shell.area, 45.)
        suppressed = switched.replacing(replace(third, suppressed=True))
        self.assertIn('suppressed', suppressed.blocked[feature.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'shell.fcad'
            save_snapshot(path, None, [], [], feature_graph=switched,
                          graph_history={'undo': [built.to_data()], 'redo': [suppressed.to_data()]},
                          view={'hidden_surface_bodies': [feature.id]})
            _, _, _, reopened, history, view = load_snapshot(path, include_feature_graph=True,
                include_graph_history=True, include_view=True)
        self.assertAlmostEqual(reopened.results[feature.id].shell.area, 45.)
        self.assertEqual(len(reopened.results[feature.id].free_edges), 6)
        self.assertEqual(history['redo'], [suppressed.to_data()])
        self.assertEqual(view['hidden_surface_bodies'], [feature.id])

    def test_reversed_first_face_holes_and_real_free_edges(self):
        a = face([(0., 0., 0.), (3., 0., 0.), (3., 4., 0.), (0., 4., 0.)],
                 [cad.Wire.make_circle(.5, cad.Plane(origin=(1., 2., 0.)))])
        a = SurfaceBody(-a.face)
        b = face([(3., 0., 0.), (3., 4., 0.), (3., 4., 3.), (3., 0., 3.)],
                 [cad.Wire.make_circle(.5, cad.Plane(origin=(3., 2., 1.), z_dir=(1., 0., 0.)))])
        result = sew_open_shell(a, b)
        self.assertAlmostEqual(result.shell.area, 24. - .5 * math.pi)
        self.assertEqual(sum(len(item.inner_wires()) for item in result.shell.faces()), 2)
        self.assertEqual(len(result.free_edges), 8)
        self.assertEqual(sum(item.geom_type == cad.GeomType.CIRCLE for item in result.free_edges), 2)
        first_face = next(item for item in result.shell.faces() if abs(item.normal_at().Z) > .9)
        self.assertAlmostEqual(first_face.normal_at().dot(a.face.normal_at()), 1.)

    def test_does_not_fill_gaps_accept_partial_seams_or_other_intersections(self):
        a = face([(0., 0., 0.), (3., 0., 0.), (3., 4., 0.), (0., 4., 0.)])
        coplanar = face([(3., 0., 0.), (6., 0., 0.), (6., 4., 0.), (3., 4., 0.)])
        with self.assertRaisesRegex(ValueError, 'Use Planar Stitch'):
            sew_open_shell(a, coplanar)
        gap = face([(3., 0., 1.e-6), (3., 4., 1.e-6), (3., 4., 3.), (3., 0., 3.)])
        partial = face([(3., 1., 0.), (3., 3., 0.), (3., 3., 3.), (3., 1., 3.)])
        for other in (gap, partial):
            with self.assertRaisesRegex(ValueError, 'complete straight outer edge'):
                sew_open_shell(a, other)
        concave = face([(0., 0., 0.), (3., 0., 0.), (3., 2., 0.), (2., 2., 0.),
                        (2., 4., 0.), (3., 4., 0.), (3., 6., 0.), (0., 6., 0.)])
        additional = face([(3., y, z) for y, z in [(0., 0.), (2., 0.), (2., 1.), (4.5, 1.),
                                                   (4.5, 0.), (5.5, 0.), (5.5, 3.), (0., 3.)]])
        with self.assertRaisesRegex(ValueError, 'only the complete selected seam'):
            sew_open_shell(concave, additional)


class OpenShellStitchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_browser_dialog_two_faces_open_edges_and_edit_history(self):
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
        graph, (first, second, third) = model()
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        originals = dict(scene.actors)
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        create = next(item for item in context.actions() if item.text() == 'Stitch Two Faces into an Open Shell…')
        with patch.object(OpenShellStitchDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
            create.trigger()
        self.assertIs(manager.parametric_graph, graph)

        def accept(identity, *, initial=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                if initial:
                    button.click()
                    self.assertIsNone(dialog.candidate)
                self.assertGreater(dialog.second.findData(identity), 0)
                dialog.second.setCurrentIndex(dialog.second.findData(identity))
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(OpenShellStitchDialog, 'exec', accept(second.id, initial=True)):
            create.trigger()
        feature = manager.parametric_graph.features[-1]
        shell = manager.parametric_graph.results[feature.id]
        self.assertEqual(feature.kind, OPEN_SHELL_STITCH_KIND)
        self.assertIsNone(manager.current_part)
        self.assertEqual(feature.input_id, first.id)
        self.assertEqual(feature.parameters['second_surface_id'], second.id)
        self.assertIs(owner.timeline_feature_shape(feature, manager.parametric_graph), shell.shell)
        self.assertFalse(scene.actors[feature.id].GetPickable())
        self.assertGreater(scene.actors[feature.id].GetMapper().GetInput().GetNumberOfCells(), 0)
        for identity, actor in originals.items():
            self.assertIs(scene.actors[identity], actor)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output = browser._object_menu(browser.groups['Surface Bodies'].child(3))
        self.addCleanup(output.deleteLater)
        inspect, edit = ('Inspect Open Shell…', 'Edit Open Shell Stitch…')
        self.assertEqual({item.text() for item in output.actions()}, {
            inspect, edit, 'Unstitch Faces as Copies…', 'Surface Body Pattern…',
            'Select Shell Region…', 'Extend Hinged Surface…',
        })
        actions = {item.text(): item for item in output.actions()}
        preview = 'sewn-shell-open-edge-inspection'

        def report(_window, title, text):
            self.assertEqual(title, 'Inspect Open Shell')
            self.assertIn('6 open boundary edges', text)
            self.assertFalse(plotter.actors[preview].GetPickable())
            mesh = pv.wrap(plotter.actors[preview].GetMapper().GetInput())
            self.assertGreaterEqual(mesh.n_cells, 6)
            # The common edge at (x=3, z=0, 0<y<4) is not free.
            self.assertFalse(any(abs(x - 3.) < 1.e-6 and abs(z) < 1.e-6 and .01 < y < 3.99
                                 for x, y, z in mesh.points))

        with patch.object(QtWidgets.QMessageBox, 'information', report):
            actions[inspect].trigger()
        self.assertNotIn(preview, plotter.actors)

        with patch.object(OpenShellStitchDialog, 'exec', accept(third.id)):
            actions[edit].trigger()
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].shell.area, 36.)
        with patch.object(OpenShellStitchDialog, 'exec', accept(second.id)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].shell.area, 24.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].shell.area, 36.)
