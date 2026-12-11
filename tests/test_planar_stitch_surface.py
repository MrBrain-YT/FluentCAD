"""Exact coplanar Stitch of two named open bodies without consuming either."""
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
from UI.main.stitch_surface_dialog import StitchSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (PATCH_KIND, PLANAR_STITCH_KIND, SurfaceBody, planar_thicken,
                                   stitch_planar_surfaces)


def model(*, third=True):
    plane = Feature.create('Datum', 'datum_plane', {})
    sketches = []
    for x0, x1, hole in [(0., 'seam', True), ('seam', 'width', False), ('seam', 8., False)][:3 if third else 2]:
        points = {'a': [x0, 0.], 'b': [x1, 0.], 'c': [x1, 4.], 'd': [x0, 4.]}
        entities = [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]
        if hole:
            points['center'] = [1., 2.]
            entities.append({'type': 'circle', 'center': 'center', 'radius': .5})
        sketches.append(Feature.create('Section', 'planar_sketch', {'points': points, 'entities': entities}, plane.id))
    graph = FeatureGraph([plane, *sketches], {'seam': '3', 'width': '6'})
    surfaces = []
    for index, sketch in enumerate(sketches):
        region = graph.results[sketch.id]
        key = next(key for face, key in zip(region.profiles, region.profile_keys)
                   if len(face.inner_wires()) == (1 if index == 0 else 0))
        # Repeated names ensure the user-facing menu distinguishes them.
        surfaces.append(Feature.create('Panel', PATCH_KIND, {'profile_key': key}, sketch.id))
    return graph.inserting(len(graph.features), surfaces), surfaces


def stitch(first, second):
    return Feature.create('Planar Stitch', PLANAR_STITCH_KIND, {'second_surface_id': second.id}, first.id)


def rect(x0, x1, y0=0., y1=4., z=0., holes=()):
    return SurfaceBody(cad.Face(cad.Wire.make_polygon([(x0, y0, z), (x1, y0, z),
                       (x1, y1, z), (x0, y1, z)]), holes))


class PlanarStitchModelTest(unittest.TestCase):
    def test_exact_seam_elimination_preserves_hole_association_and_reopen(self):
        graph, (first, second, third) = model()
        originals = (graph.results[first.id].face, graph.results[second.id].face)
        before = tuple(_brep(face) for face in originals)
        feature = stitch(first, second)
        built = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {first.id, second.id})
        result = built.results[feature.id]
        self.assertIsNone(built.latest_solid)
        self.assertEqual(result.face.geom_type, cad.GeomType.PLANE)
        self.assertEqual(len(result.face.outer_wire().edges()), 4)
        self.assertEqual(len(result.face.inner_wires()), 1)
        self.assertAlmostEqual(result.face.inner_wires()[0].edges()[0].radius, .5)
        self.assertAlmostEqual(result.face.area, 24. - .25 * math.pi)
        self.assertAlmostEqual(result.face.normal_at().dot(originals[0].normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(result, 2.).volume, 2. * result.face.area)
        self.assertEqual(tuple(_brep(face) for face in originals), before)
        self.assertIs(built.results[first.id].face, originals[0])
        self.assertIs(built.results[second.id].face, originals[1])

        built.set_parameters({'seam': '4', 'width': '7'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 28. - .25 * math.pi)
        changed = built.replacing(replace(feature, parameters={'second_surface_id': third.id}))
        self.assertAlmostEqual(changed.results[feature.id].face.area, 32. - .25 * math.pi)
        suppressed = changed.replacing(replace(third, suppressed=True))
        self.assertIn('suppressed', suppressed.blocked[feature.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'stitch.fcad'
            save_snapshot(path, None, [], [], feature_graph=changed,
                          graph_history={'undo': [built.to_data()], 'redo': [suppressed.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 32. - .25 * math.pi)
        self.assertEqual(history['redo'], [suppressed.to_data()])

    def test_both_holes_and_first_orientation_preserved(self):
        hole = lambda center: cad.Wire.make_circle(.5, cad.Plane(origin=center))
        a, b = rect(0., 3., holes=(hole((1., 2., 0.)),)), rect(3., 6., holes=(hole((4., 2., 0.)),))
        a = SurfaceBody(-a.face)  # Reverse first input orientation deliberately.
        result = stitch_planar_surfaces(a, b).face
        self.assertEqual(len(result.inner_wires()), 2)
        self.assertAlmostEqual(result.area, 24. - .5 * math.pi)
        self.assertAlmostEqual(result.normal_at().dot(a.face.normal_at()), 1.)

    def test_rejects_point_partial_gap_noncoplanar_and_overlap(self):
        main = rect(0., 3.)
        cases = (
            (rect(3., 6., 4., 7.), 'complete straight outer edge'),
            (rect(3., 6., 1., 3.), 'complete straight outer edge'),
            (rect(3.000001, 6.), 'complete straight outer edge'),
            (rect(3., 6., z=.25), 'same plane'),
            (rect(0., 2.), 'overlapping interiors'),
            (main, 'complete straight outer edge'),
        )
        for other, message in cases:
            with self.subTest(other=other, message=message), self.assertRaisesRegex(ValueError, message):
                stitch_planar_surfaces(main, other)
        graph, (first, second) = model(third=False)
        with self.assertRaisesRegex(ValueError, 'distinct second surface'):
            graph.inserting(len(graph.features), [stitch(first, first)])
        with self.assertRaisesRegex(ValueError, 'later step'):
            graph.inserting(len(graph.features) - 1, [stitch(first, second)])
        feature = stitch(first, second)
        built = graph.inserting(len(graph.features), [feature])
        with self.assertRaisesRegex(ValueError, 'earlier'):
            built.replacing(replace(feature, parameters={'second_surface_id': 'bad-id'}))


class PlanarStitchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_explicit_second_selection_cancel_edit_and_undo(self):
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
        row = browser.groups['Surface Bodies'].child(0)
        context = browser._object_menu(row)
        self.addCleanup(context.deleteLater)
        action = next(item for item in context.actions() if item.text() == 'Stitch Planar Surfaces as Copy…')
        with patch.object(StitchSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
            action.trigger()
        self.assertIs(manager.parametric_graph, graph)

        def accept(selected, *, initial=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertEqual(dialog.second.count(), 3)
                self.assertNotEqual(dialog.second.itemText(1), dialog.second.itemText(2))
                if initial:
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertEqual(dialog.message.text(), 'Select the second planar surface.')
                self.assertGreater(dialog.second.findData(selected), 0)
                dialog.second.setCurrentIndex(dialog.second.findData(selected))
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(StitchSurfaceDialog, 'exec', accept(third.id, initial=True)):
            action.trigger()
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, PLANAR_STITCH_KIND)
        self.assertEqual(feature.input_id, first.id)
        self.assertEqual(feature.parameters['second_surface_id'], third.id)
        self.assertIn(feature.id, scene.actors)
        self.assertAlmostEqual(built.results[feature.id].face.area, 32. - .25 * math.pi)
        for identity, actor in originals.items():
            self.assertIs(scene.actors[identity], actor)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output = browser._object_menu(browser.groups['Surface Bodies'].child(3))
        self.addCleanup(output.deleteLater)
        edit = next(item for item in output.actions() if item.text() == 'Edit Planar Stitch…')
        with patch.object(StitchSurfaceDialog, 'exec', accept(second.id)):
            edit.trigger()
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 24. - .25 * math.pi)
        with patch.object(StitchSurfaceDialog, 'exec', accept(third.id)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 32. - .25 * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 24. - .25 * math.pi)
