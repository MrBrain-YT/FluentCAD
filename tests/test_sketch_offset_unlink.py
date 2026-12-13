"""Unlinked native offsets retain exact curves, identities and dependents."""
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_offset import detach_sketch_offset, offset_source_name
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


class SketchOffsetUnlinkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, kind='line', *, paired=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        if kind == 'line':
            entity, points = {'type': 'line', 'points': ['a', 'b']}, {'a': [0, 0], 'b': ['width', 0]}
        elif kind == 'arc':
            entity = {'type': 'arc', 'points': ['a', 'b', 'm']}
            points = {'a': [3, 0], 'b': [0, 3], 'm': [3 / math.sqrt(2)] * 2}
        elif kind == 'ellipse':
            entity = {'type': 'ellipse', 'center': 'a', 'radius_x': 6, 'radius_y': 4}
            points = {'a': [0, 0]}
        else:
            entity, points = {'type': 'circle', 'center': 'a', 'radius': 'radius'}, {'a': [0, 0]}
        entry = {'id': 'test-off', 'sources': [[offset_source_name(entity, 0), False]],
                 'distance': 'gap', 'closed': kind in ('circle', 'ellipse')}
        if paired:
            entry['both_sides'] = True
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points, 'entities': [entity], 'offsets': [entry],
        }, plane.id)
        return FeatureGraph([plane, sketch], {'gap': 1., 'width': 8., 'radius': 3.}), sketch, plane

    def test_line_arc_and_closed_pair_stay_exact_when_distance_parameter_changes(self):
        for kind, paired in (('line', False), ('arc', False), ('circle', True)):
            with self.subTest(kind=kind):
                graph, sketch, _ = self.fixture(kind, paired=paired)
                original = graph.to_data()
                source = graph.results[sketch.id]
                detached = detach_sketch_offset(graph, sketch.id, 'test-off')
                self.assertEqual(graph.to_data(), original)
                self.assertEqual(detached.features[-1].parameters['offsets'], [])
                self.assertEqual(len(detached.features[-1].parameters['detached_links']), 1)
                detached.set_parameters({'gap': .5, 'width': 12., 'radius': 3.25})
                updated = detached.results[sketch.id]
                self.assertEqual(len(updated.offset_edges), 0)
                self.assertEqual(len(updated.detached_edges), 2 if paired else 1)
                for (name, before), (new_name, after) in zip(source.offset_edges, updated.detached_edges):
                    self.assertEqual(name, new_name)
                    self.assertEqual(before.geom_type, after.geom_type)
                    self.assertAlmostEqual(before.length, after.length)
                    for t in (0., .33, .5, .92, 1.):
                        self.assertLess((before.position_at(t) - after.position_at(t)).length, 1e-6)
                if kind == 'line':
                    self.assertAlmostEqual(updated.tools[0].points[-1][0], 12.)

    def test_dependent_profile_and_projected_curve_keep_identifiers_after_reload(self):
        graph, sketch, plane = self.fixture('circle', paired=True)
        source = graph.results[sketch.id]
        index = min(range(len(source.profiles)), key=lambda i: source.profiles[i].area)
        key = source.profile_keys[index]
        solid = Feature.create('Extrude to keep', 'extrude', {'distance': 3., 'profile_key': key}, sketch.id)
        curves = projectable_sketch_curves(source)
        selected = min((i for i, (name, _) in enumerate(curves) if name.startswith('derived:offset:')),
                       key=lambda i: curves[i][1].radius)
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, selected, None, cad.Plane.XY)
        linked = Feature.create('Dependent projection', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        graph = FeatureGraph([*graph.features, solid, linked], graph.parameters)
        broken = detach_sketch_offset(graph, sketch.id, 'test-off')
        self.assertEqual(broken.results[sketch.id].profile_keys, source.profile_keys)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'unlink.fcad'
            save_snapshot(path, broken.latest_solid, [], [], feature_graph=broken)
            other = load_snapshot(path, include_feature_graph=True)[-1]
        other.set_parameters({'gap': .5, 'width': 8., 'radius': 3.25})
        self.assertFalse(other.link_issues)
        self.assertAlmostEqual(other.results[linked.id].linked_edges[0][1].radius, 2.)
        self.assertAlmostEqual(other.results[solid.id].volume, 12 * math.pi, places=5)

    def test_native_curve_context_and_delete_unlink_as_one_undo(self):
        graph, sketch, _ = self.fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        widget.show()
        widget.activateWindow()
        widget.setFocus()
        self.app.processEvents()
        _, line = graph.results[sketch.id].offset_edges[0]

        def cursor():
            renderer = plotter.renderer
            renderer.SetWorldPoint(*line.position_at(.5), 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))

        cursor()
        self.assertEqual(manager.select_context_sketch_geometry(), ('offset', 'test-off'))
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        action = next(item for item in menu.actions() if item.text() == 'Break offset link')
        self.assertEqual(action.text(), 'Break offset link')
        action.trigger()
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].detached_edges), 1)
        cursor()
        self.assertIsNone(manager.select_context_sketch_geometry())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

        shortcut = QtGui.QShortcut(QtGui.QKeySequence('Delete'), widget)
        shortcut.activated.connect(manager.delete_history_constraints)
        cursor()
        manager._on_click()
        self.assertEqual(manager.history_selection, ('offset', 'test-off'))
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Delete)
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].detached_edges), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

    def test_preserves_current_native_spline_without_claiming_an_analytic_ellipse(self):
        graph, sketch, _ = self.fixture('ellipse')
        before = graph.results[sketch.id]
        (identity, original), = before.offset_edges
        self.assertEqual(original.geom_type, cad.GeomType.BSPLINE)
        detached = detach_sketch_offset(graph, sketch.id, 'test-off')
        current = detached.results[sketch.id]
        self.assertEqual(current.offset_edges, ())
        (preserved, frozen), = current.detached_edges
        self.assertEqual(identity, preserved)
        self.assertEqual(frozen.geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(original.geom_adaptor().BSpline().NbPoles(), frozen.geom_adaptor().BSpline().NbPoles())
        self.assertTrue(all((original.position_at(t) - frozen.position_at(t)).length < 1e-7
                            for t in np.linspace(0., 1., 51)))
        params = detached.features[-1].parameters
        params['entities'][0]['radius_x'] = 1.75
        detached.edit(sketch.id, parameters=params)
        self.assertTrue(all((original.position_at(t) - detached.results[sketch.id].detached_edges[0][1].position_at(t)).length < 1e-7
                            for t in np.linspace(0., 1., 51)))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'spline-offset.fcad'
            save_snapshot(filename, None, [], [], feature_graph=detached)
            restored = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), detached.to_data())


if __name__ == '__main__':
    unittest.main()
