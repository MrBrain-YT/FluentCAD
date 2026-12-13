"""Exact unequal setbacks and a first-side chamfer angle in the sketch workbench."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_corners import build_corner, common_corner
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sketch_scene_constraints as viewport_fixture


def outline_graph():
    plane = Feature.create('Plane', 'datum_plane', {})
    outline = {'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [8., 0.], 'c': [8., 6.], 'd': [0., 6.]},
        'entities': [outline],
    }, plane.id)
    parent = FeatureGraph([plane, sketch], {'setback': 2., 'second': 3., 'draft': 30.})
    key, = parent.results[sketch.id].profile_keys
    solid = Feature.create('Existing solid', 'extrude', {'distance': 3., 'profile_key': key}, sketch.id)
    return FeatureGraph([*parent.features, solid], parent.parameters), sketch, outline


class SketchChamferModesTest(unittest.TestCase):
    def test_exact_obtuse_angle_and_unequal_distances_on_tilted_plane(self):
        plane = cad.Plane(origin=(8., -3., 12.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        origin = plane.origin
        ray = lambda degrees: cad.Vector(math.cos(math.radians(degrees)), math.sin(math.radians(degrees)), 0.)
        local = lambda point: np.asarray(tuple(plane.from_local_coords(point)))
        a_world, b_world = (tuple(local(ray(t) * 10)) for t in (0., 112.))
        a = cad.Edge.make_line(origin, a_world)
        b = cad.Edge.make_line(b_world, origin)
        edges = [a, b]
        ends = common_corner(*edges)
        for mode, second in (('two_distances', 3.2), ('distance_angle', 37.)):
            with self.subTest(mode=mode):
                result, cuts = build_corner(plane, edges, ends, 'chamfer', 2.4, mode=mode, secondary=second)
                ends_world = [result.position_at(t) for t in (0, 1)]
                self.assertAlmostEqual((ends_world[0] - origin).length, 2.4)
                if mode == 'distance_angle':
                    angle = (origin - ends_world[0]).get_angle(ends_world[1] - ends_world[0])
                    self.assertAlmostEqual(angle, second, places=8)
                else:
                    self.assertAlmostEqual((ends_world[1] - origin).length, second)
                self.assertAlmostEqual(plane.to_local_coords(ends_world[1]).Z, 0.)
                self.assertEqual(len(cuts), 2)
        with self.assertRaisesRegex(ValueError, 'cannot reach'):
            build_corner(plane, edges, ends, 'chamfer', 2.4, mode='distance_angle', secondary=68.)
        with self.assertRaisesRegex(ValueError, 'available segment length'):
            build_corner(plane, edges, ends, 'chamfer', 2.4, mode='two_distances', secondary=10.)

    def test_fails_closed_for_nonlinear_new_modes_and_invalid_persisted_metadata(self):
        plane = cad.Plane.XY
        line = cad.Edge.make_line((0., 0.), (6., 0.))
        arc = cad.Edge.make_three_point_arc((0., 0.), (1., 1.), (1., 3.))
        with self.assertRaisesRegex(ValueError, 'two straight segments'):
            build_corner(plane, [line, arc], common_corner(line, arc), 'chamfer',
                         .7, mode='two_distances', secondary=.3)
        base, sketch, outline = outline_graph()
        before = base.to_data()
        params = sketch.parameters
        seed = dict(id='angular', kind='chamfer', size=2., sources=[sketch_curve_name(outline, i) for i in (0, 1)],
                    ends=[1, 0], mode='distance_angle')
        for change in (None, {'secondary': 120.}, {'mode': ['distance_angle'], 'secondary': 30.},
                       {'kind': 'fillet', 'secondary': 30.}):
            params['corners'] = [{**seed, **(change or {})}]
            with self.assertRaises(ValueError):
                base.edit(sketch.id, parameters=params)
            self.assertEqual(base.to_data(), before)

    def test_named_distance_angle_rebuilds_old_solid_and_requires_v40(self):
        base, sketch, outline = outline_graph()
        params = sketch.parameters
        params['corners'] = [dict(id='angular', kind='chamfer', size='setback', secondary='draft',
                                  mode='distance_angle', sources=[sketch_curve_name(outline, i) for i in (0, 1)],
                                  ends=[1, 0])]
        changed = FeatureGraph([base.features[0], replace(sketch, parameters=params), base.features[-1]],
                               base.parameters, previous=base)
        self.assertAlmostEqual(changed.latest_solid.volume, 3 * (48. - 2. * math.tan(math.pi / 6)))
        changed.set_parameters({'setback': 2., 'second': 3., 'draft': 45.})
        self.assertAlmostEqual(changed.latest_solid.volume, 138.)
        self.assertEqual(changed.results[sketch.id].profile_keys, base.results[sketch.id].profile_keys)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'chamfer.fcad'
            save_snapshot(filename, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(changed.to_data(), reopened.to_data())
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 40)
            manifest['version'] = 39
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'advanced sketch chamfer'):
                load_snapshot(filename, include_feature_graph=True)

    def test_actual_corner_picker_preview_swap_confirm_and_draft_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = outline_graph()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.stop_sketch_modifier = manager.stop_sketch_modifier
        panel, start = SketchToolSettings(owner)._build('chamfer')
        self.addCleanup(panel.close)
        panel.show()
        start()
        panel.session = manager.sketch_modifier
        selector = panel.findChild(QtWidgets.QComboBox)
        size, second, angle = panel.numbers
        self.assertFalse(panel.form.isRowVisible(second))
        self.assertFalse(panel.form.isRowVisible(angle))
        selector.setCurrentIndex(selector.findData('two_distances'))
        self.assertTrue(panel.form.isRowVisible(second))
        self.assertFalse(panel.form.isRowVisible(angle))
        self.assertTrue(size.apply_input('setback'))
        self.assertTrue(second.apply_input('second'))
        hover(8., 0.)
        manager._on_click()
        session = manager.sketch_modifier
        self.assertEqual(len(session.selected), 2)
        self.assertEqual(len(session.preview), 5)
        first = session.selected.copy()
        swap = next(button for button in panel.findChildren(QtWidgets.QPushButton) if button.text() == 'Swap chamfer sides')
        QtTest.QTest.mouseClick(swap, QtCore.Qt.LeftButton)
        self.assertEqual(session.selected, first[::-1])
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph
        corner, = result.features[1].parameters['corners']
        self.assertEqual((corner['mode'], corner['size'], corner['secondary']), ('two_distances', 'setback', 'second'))
        self.assertEqual(corner['sources'], first[::-1])
        self.assertAlmostEqual(result.latest_solid.volume, 135.)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), result.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
