import json
from zipfile import ZipFile
"""Six real rectangular surfaces sewn into a verified positive watertight solid."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.closed_stitch_dialog import ClosedStitchDialog
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND, stitch_closed_rectangular_solid
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SurfaceBody


def model(*, stock=False):
    planes, sketches = [], []
    for number, (origin, x_dir, normal, width, height) in enumerate((
        ([0., 0., 0.], [1., 0., 0.], [0., 0., 1.], 'width', 'depth'),
        ([0., 0., 'rise'], [1., 0., 0.], [0., 0., 1.], 'width', 'depth'),
        ([0., 0., 0.], [1., 0., 0.], [0., -1., 0.], 'width', 'rise'),
        ([0., 'depth', 0.], [1., 0., 0.], [0., -1., 0.], 'width', 'rise'),
        ([0., 0., 0.], [0., 1., 0.], [1., 0., 0.], 'depth', 'rise'),
        (['width', 0., 0.], [0., 1., 0.], [1., 0., 0.], 'depth', 'rise'),
        ([0., 0., 'rise'], [1., 0., 0.], [0., 0., 1.], 'width', 'depth'),
    ), 1):
        plane = Feature.create(f'Datum {number}', 'datum_plane', {'origin': origin, 'x_dir': x_dir, 'normal': normal})
        planes.append(plane)
        sketches.append(Feature.create('Rectangle', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [width, 0.], 'c': [width, height], 'd': [0., height]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
        }, plane.id))
    preceding = [Feature.create('Existing stock', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.]})] if stock else []
    graph = FeatureGraph([*preceding, *planes, *sketches], {'width': '3', 'depth': '4', 'rise': '5'})
    surfaces = [Feature.create('Panel', PATCH_KIND, {'profile_key': graph.results[sketch.id].profile_keys[0]}, sketch.id)
                for sketch in sketches]
    return graph.inserting(len(graph.features), surfaces), surfaces


def stitch(graph, selected):
    return Feature.create('Closed Stitch', CLOSED_STITCH_KIND, {
        'base_id': graph.latest_solid_id, 'surface_ids': [item.id for item in selected[1:]],
    }, selected[0].id)


class ClosedStitchModelTest(unittest.TestCase):
    def test_rotated_and_reversed_originals_are_sewn_and_oriented_outward(self):
        stock = cad.Box(3., 4., 5.).moved(cad.Location((2., 3., 4.), (20., 35., 45.)))
        inputs = [SurfaceBody(item if i % 2 else -item) for i, item in enumerate(stock.faces())]
        originals = [_brep(item.face) for item in inputs]
        output = stitch_closed_rectangular_solid(inputs)
        self.assertTrue(output.shells()[0].wrapped.Closed())
        self.assertEqual(len(output.faces()), 6)
        self.assertEqual(len(output.edges()), 12)
        self.assertEqual(len(output.vertices()), 8)
        self.assertAlmostEqual(output.volume, 60.)
        self.assertTrue(output.is_inside(stock.center()))
        self.assertEqual([_brep(item.face) for item in inputs], originals)
        for result in output.faces():
            self.assertGreater(result.normal_at().dot(result.center() - output.center()), 0.)
            self.assertEqual(sum((item.face.center() - result.center()).length < 1.e-7 for item in inputs), 1)

    def test_gaps_duplicates_and_a_nonrectangular_box_are_rejected(self):
        box = cad.Box(3., 4., 5.)
        surfaces = [SurfaceBody(item) for item in box.faces()]
        gap = SurfaceBody(surfaces[0].face.moved(cad.Pos(*tuple(surfaces[0].face.normal_at() * 1.e-6))))
        for invalid in ([gap, *surfaces[1:]], [surfaces[1], *surfaces[1:]]):
            with self.assertRaisesRegex(ValueError, 'complete coincident edge'):
                stitch_closed_rectangular_solid(invalid)
        skew = []
        for face in box.faces():
            wire = face.outer_wire()
            vertices = [edge.position_at(0) for edge in wire.order_edges()]
            skew.append(SurfaceBody(cad.Face(cad.Wire.make_polygon([(v.X + .3 * v.Z, v.Y, v.Z) for v in vertices]))))
        with self.assertRaisesRegex(ValueError, 'planar rectangle'):
            stitch_closed_rectangular_solid(skew)

    def test_parametric_rebuild_archive_and_distinct_lineage_with_existing_solid(self):
        graph, panels = model(stock=True)
        stock_id = graph.latest_solid_id
        existing, = graph.latest_solid.solids()
        evidence = {panel.id: _brep(graph.results[panel.id].face) for panel in panels}
        feature = stitch(graph, panels[:6])
        built = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {stock_id, *(panel.id for panel in panels[:6])})
        self.assertEqual(built.body_names[feature.id], (*graph.body_names[stock_id], f'body:{feature.id}'))
        retained, new = built.latest_solid.solids()
        self.assertTrue(retained.is_same(existing))
        self.assertFalse(new.is_same(existing))
        self.assertAlmostEqual(new.volume, 60.)
        self.assertEqual({panel.id: _brep(built.results[panel.id].face) for panel in panels}, evidence)
        built.set_parameters({'width': '5', 'depth': '4', 'rise': '6'})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 120.)
        swapped = built.replacing(replace(feature, parameters={**feature.parameters, 'surface_ids':
                                     [panels[-1].id, *(item.id for item in panels[2:6])]}))
        self.assertEqual(swapped.body_names[feature.id], built.body_names[feature.id])
        self.assertAlmostEqual(swapped.latest_solid.solids()[-1].volume, 120.)
        with self.assertRaisesRegex(ValueError, 'active solid'):
            built.replacing(replace(feature, parameters={**feature.parameters, 'base_id': None}))
        blocked = built.replacing(replace(panels[1], suppressed=True))
        self.assertIn('suppressed', blocked.blocked[feature.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'stitched.fcad'
            save_snapshot(path, swapped.latest_solid, [], [], feature_graph=swapped,
                          graph_history={'undo': [graph.to_data()], 'redo': [built.to_data()]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 17)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.body_names[feature.id], swapped.body_names[feature.id])
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 120.)
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertEqual(history['redo'], [built.to_data()])


class ClosedStitchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_surface_selection_rectangular_solid_history_and_cancel(self):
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
        graph, panels = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        create = next(item for item in context.actions() if item.text() == 'Stitch Six Rectangles into a Solid…')
        originals = dict(scene.actors)

        def choose(indices, *, initial=False, cancel=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertEqual(len(dialog.faces), 6)
                self.assertEqual(len({checkbox.text() for _id, checkbox in dialog.faces}), 6)
                if initial:
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('exactly five', dialog.message.text())
                    for identity, checkbox in dialog.faces:
                        checkbox.setChecked(identity in {panels[i].id for i in (1, 2, 3, 4, 6)})
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('complete coincident edge', dialog.message.text())
                for identity, checkbox in dialog.faces:
                    checkbox.setChecked(identity in {panels[i].id for i in indices})
                if cancel:
                    return QtWidgets.QDialog.Rejected
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(ClosedStitchDialog, 'exec', choose(range(1, 6), initial=True, cancel=True)):
            create.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNone(manager.current_part)
        with patch.object(ClosedStitchDialog, 'exec', choose(range(1, 6))):
            create.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, CLOSED_STITCH_KIND)
        self.assertEqual(feature.input_id, panels[0].id)
        self.assertAlmostEqual(manager.current_part.volume, 60.)
        self.assertIn('main_part', plotter.actors)
        self.assertEqual(manager.parametric_graph.body_names[feature.id], (f'body:{feature.id}',))
        self.assertEqual(dict(scene.actors), originals)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.volume, 60.)
        with patch.object(ClosedStitchDialog, 'exec', choose((2, 3, 4, 5, 6))):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertIn(panels[6].id, manager.parametric_graph.features[-1].parameters['surface_ids'])
        self.assertEqual(manager.parametric_graph.body_names[feature.id], (f'body:{feature.id}',))
        self.assertTrue(manager.undo_solid())
        self.assertIn(panels[1].id, manager.parametric_graph.features[-1].parameters['surface_ids'])
