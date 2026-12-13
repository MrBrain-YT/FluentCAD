"""Crossing and extended straight supports retain the two explicitly clicked rays."""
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
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_corner_intersection import build_intersection_corner, support_cut_ends
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sketch_scene_constraints as viewport_fixture


def scene(*, extend=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    x, y = {'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}
    points = {'a': [2., 0.], 'b': [7., 0.], 'c': [0., 2.], 'd': [0., 6.]} if extend else {
        'a': [-5., 0.], 'b': [7., 0.], 'c': [0., 6.], 'd': [0., -4.],
    }
    sketch = Feature.create('Sketch', 'planar_sketch', {'points': points, 'entities': [x, y]}, plane.id)
    return FeatureGraph([plane, sketch]), sketch, [sketch_curve_name(line, 0) for line in (x, y)]


def native(sketch):
    return [indexed_sketch_edges(tool, tuple(sketch.plane.z_dir))[0][1] for tool in sketch.tools]


class IntersectionCornerTest(unittest.TestCase):
    def test_exact_fillet_on_virtual_extension_and_preserved_retained_endpoints(self):
        graph, sketch, refs = scene(extend=True)
        state = graph.results[sketch.id]
        edges = native(state)
        ends = support_cut_ends(state.plane, edges, [(3., 0., 0.), (0., 4., 0.)], 1e-6)
        self.assertEqual(ends, (0, 0))
        fillet, cuts = build_intersection_corner(state.plane, edges, ends, 'fillet', 1., 'equal', None, 1e-6)
        self.assertAlmostEqual(fillet.radius, 1.)
        np.testing.assert_allclose(tuple(fillet.position_at(0)), [1., 0., 0.], atol=1e-7)
        np.testing.assert_allclose(tuple(fillet.position_at(1)), [0., 1., 0.], atol=1e-7)
        self.assertTrue(all(cut[0] < 0 and cut[1] == 1 for cut in cuts))
        params = sketch.parameters
        params['corners'] = [dict(id='new', kind='fillet', size=1., sources=refs, ends=list(ends),
                                  support_intersection=True)]
        graph.edit(sketch.id, parameters=params)
        rendered = native(graph.results[sketch.id])
        np.testing.assert_allclose([tuple(edge.position_at(1)) for edge in rendered], [[7., 0., 0.], [0., 6., 0.]])
        np.testing.assert_allclose([tuple(edge.position_at(0)) for edge in rendered], [[1., 0., 0.], [0., 1., 0.]], atol=1e-7)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'support.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)

    def test_parallel_ambiguous_picks_and_consumed_retained_ray_fail_closed(self):
        plane = cad.Plane.XY
        a = cad.Edge.make_line((-5., 0.), (7., 0.))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            support_cut_ends(plane, [a, cad.Edge.make_line((1., 2.), (8., 2.))], [(2., 0.), (4., 2.)], 1e-6)
        b = cad.Edge.make_line((0., 6.), (0., -4.))
        with self.assertRaisesRegex(ValueError, 'away from the intersection'):
            support_cut_ends(plane, [a, b], [(0., 0., 0.), (0., -2., 0.)], 1e-6)
        with self.assertRaisesRegex(ValueError, 'setback exceeds'):
            build_intersection_corner(plane, [a, b], (0, 0), 'chamfer', 2., 'two_distances', 4., 1e-6)

    def test_native_panel_chooses_crossing_rays_and_undoes_in_one_transaction(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, refs = scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.stop_sketch_modifier = manager.stop_sketch_modifier
        panel, start = SketchToolSettings(owner)._build('chamfer')
        self.addCleanup(panel.close)
        panel.show()
        start()
        panel.session = manager.sketch_modifier
        checkbox = next(widget for widget in panel.findChildren(QtWidgets.QCheckBox)
                        if widget.text() == 'Use line intersection')
        checkbox.setChecked(True)
        mode = panel.findChild(QtWidgets.QComboBox)
        mode.setCurrentIndex(mode.findData('distance_angle'))
        panel.numbers[0].setValue(2.)
        panel.numbers[-1].setValue(30.)
        hover(3., 0.)
        manager._on_click()
        hover(0., -2.5)
        self.assertEqual(len(panel.session.preview), 5)
        manager._on_click()
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.apply_button.click()
        result = manager.history_edit_graph
        corner, = result.features[-1].parameters['corners']
        self.assertEqual((corner['sources'], corner['ends'], corner['support_intersection']), (refs, [0, 0], True))
        _, connector = result.results[sketch.id].corner_edges[0]
        np.testing.assert_allclose(tuple(connector.position_at(0)), [2., 0., 0.], atol=1e-7)
        np.testing.assert_allclose(tuple(connector.position_at(1)), [0., -2. * math.tan(math.pi / 6), 0.], atol=1e-7)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), result.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
