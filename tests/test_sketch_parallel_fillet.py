"""Finite two-line parallel fillet retains exact tangency and a linked station."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import math
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_corners import update_corner_graph
from UI.model.sketch_parallel_fillet import build_parallel_fillet, parallel_fillet_picks
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot

from test_sketch_offset_edit import host_offset_editor
import test_sketch_scene_constraints as viewport_fixture


def scene(*, saved=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    lines = [{'type': 'line', 'points': list(names)} for names in ('ab', 'cd')]
    refs = [sketch_curve_name(line, 0) for line in lines]
    points = {'a': [-4., 0.], 'b': [8., 0.], 'c': [7., 'gap'], 'd': [-3., 'gap']}
    params = {'points': points, 'entities': lines}
    if saved:
        params['corners'] = [dict(id='parallel-a', kind='fillet', sources=refs, ends=[0, 1], parallel_station=.5)]
    sketch = Feature.create('Sketch', 'planar_sketch', params, plane.id)
    return FeatureGraph([plane, sketch], {'gap': 4.}), sketch, refs


class ParallelFilletTest(unittest.TestCase):
    def test_exact_arc_on_tilted_plane_and_both_retained_directions(self):
        plane = cad.Plane(origin=(9., 7., -4.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        def world(x, y):
            return plane.from_local_coords((x, y, 0.))
        edges = [cad.Edge.make_line(world(-4., 0.), world(8., 0.)),
                 cad.Edge.make_line(world(7., 4.), world(-3., 4.))]
        for direction in (1, -1):
            with self.subTest(direction=direction):
                ends, station = parallel_fillet_picks(plane, edges, [world(2., 0.), world(2.+direction*3., 4.)], 1e-6)
                self.assertEqual(ends, (0, 1) if direction > 0 else (1, 0))
                self.assertAlmostEqual(station, .5)
                arc, cuts = build_parallel_fillet(plane, edges, ends, station, 1e-6)
                self.assertAlmostEqual(arc.radius, 2.)
                self.assertAlmostEqual(arc.length, 2. * math.pi)
                np.testing.assert_allclose(tuple(plane.to_local_coords(arc.position_at(.5))),
                                           [2. - direction*2., 2., 0.], atol=1e-8)
                self.assertEqual(len(cuts), 2)
                for end, tangency, edge, part in zip(ends, (0, 1), edges, cuts):
                    self.assertLess((edge.position_at(part[end]) - arc.position_at(tangency)).length, 1e-7)

    def test_contact_needs_finite_common_overlap_and_same_direction(self):
        plane = cad.Plane.XY
        a = cad.Edge.make_line((-4., 0.), (8., 0.))
        b = cad.Edge.make_line((7., 4.), (-3., 4.))
        with self.assertRaisesRegex(ValueError, 'inside both'):
            build_parallel_fillet(plane, [a, b], (0, 1), .01, 1e-6)
        with self.assertRaisesRegex(ValueError, 'same direction'):
            build_parallel_fillet(plane, [a, b], (0, 0), .5, 1e-6)
        with self.assertRaisesRegex(ValueError, 'Click away'):
            parallel_fillet_picks(plane, [a, b], [(2., 0., 0.), (2., 4., 0.)], 1e-6)
        with self.assertRaisesRegex(ValueError, 'Coincident'):
            build_parallel_fillet(plane, [a, a], (0, 0), .5, 1e-6)

    def test_source_gap_updates_radius_station_flip_and_archive(self):
        graph, sketch, _ = scene(saved=True)
        changed = update_corner_graph(graph, sketch.id, 'corner:parallel-a', station=.625, swap=True)
        key, arc = changed.results[sketch.id].corner_edges[0]
        self.assertEqual(key, 'corner:parallel-a')
        self.assertAlmostEqual(arc.position_at(0).X, 3.5)
        self.assertAlmostEqual(arc.position_at(.5).X, 5.5)
        changed.set_parameters({'gap': 6.})
        current = changed.results[sketch.id].corner_edges[0][1]
        self.assertAlmostEqual(current.radius, 3.)
        self.assertAlmostEqual(current.position_at(0).X, 3.5)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'parallel.fcad'
            save_snapshot(filename, None, [], [], feature_graph=changed)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), changed.to_data())
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)

    def test_native_fillet_panel_picks_station_then_direction_and_context_edits(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, refs = scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        panels = host_offset_editor(self, owner, manager)
        panel, start = owner.sketch_tools._build('fillet')
        self.addCleanup(panel.close)
        panel.show()
        start()
        panel.session = manager.sketch_modifier
        parallel = next(widget for widget in panel.findChildren(QtWidgets.QCheckBox)
                        if widget.text() == 'Between parallel lines')
        parallel.setChecked(True)
        self.assertFalse(panel.numbers[0].isEnabled())
        hover(2., 0.)
        manager._on_click()
        hover(5., 4.)
        self.assertEqual(len(panel.session.preview), 5)
        manager._on_click()
        panel.apply_button.click()
        result = manager.history_edit_graph
        entry, = result.features[-1].parameters['corners']
        self.assertEqual(entry['sources'], refs)
        self.assertEqual(entry['ends'], [0, 1])
        self.assertAlmostEqual(entry['parallel_station'], .5, delta=.015)
        self.assertNotIn('size', entry)
        self.assertTrue(manager.stop_sketch_modifier())

        key, arc = result.results[sketch.id].corner_edges[0]
        hover(*tuple(arc.position_at(.5))[:2])
        self.assertEqual(manager.select_context_sketch_geometry(), ('corner', key))
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        menu.actions()[0].trigger()
        edit = panels[-1]
        edit.numbers[0].setValue(.625)
        edit.refresh()
        self.assertTrue(edit.apply_button.isEnabled())
        edit.apply_button.click()
        newer = manager.history_edit_graph
        self.assertAlmostEqual(newer.results[sketch.id].corner_edges[0][1].position_at(0).X, 3.5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), result.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
