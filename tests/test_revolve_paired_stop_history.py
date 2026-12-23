"""Both finite stops are explicit historical dependencies and versioned together."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from unittest.mock import patch as mock
from zipfile import ZipFile

import build123d as cad
from scipy.integrate import quad

from UI.model.feature_graph import feature_dependencies
from UI.model.revolve_surface_limit import REVOLVE_PAIRED_LIMIT_ARCHIVE, revolve_between_finite_surfaces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_revolve_finite_surface_limit import profile
from test_revolve_shell_limit import expected, graph_fixture, native_panel


def paired_fixture():
    graph, shell, sketch, single = graph_fixture()
    plane, profile_feature, patch = native_panel('Opposite stop', (0., -5., 0.), (1., 0., 0.))
    graph = graph.inserting(len(graph.features), [plane, profile_feature])
    patch = replace(patch, parameters={'profile_key': graph.results[profile_feature.id].profile_keys[0]})
    graph = graph.inserting(len(graph.features), [patch])
    pair = replace(single, parameters={**single.parameters, 'opposite_target': {'kind': 'surface', 'feature_id': patch.id}})
    return graph, shell, patch, sketch, pair


def plane_stop(angle, extent=8.):
    plane = cad.Plane(origin=(5., 0., 0.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))
    return SurfaceBody(cad.Face.make_rect(extent, extent, plane).rotate(cad.Axis.Z, angle))


class PairedRevolveHistoryTest(unittest.TestCase):
    def test_exact_native_span_and_crossing_or_insufficient_stop_rejection(self):
        start = profile()
        end = plane_stop(69.)
        result = revolve_between_finite_surfaces(start, cad.Axis.Z, end, plane_stop(-43.))
        self.assertAlmostEqual(result.volume, 20.*math.radians(112.), places=7)
        self.assertEqual(len(result.solids()), 1)
        self.assertTrue(result.is_inside((5., 0., 0.)))
        self.assertFalse(result.is_inside((-5., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'meet or cross|overlap'):
            revolve_between_finite_surfaces(start, cad.Axis.Z, end, plane_stop(31.))
        with self.assertRaisesRegex(ValueError, 'fully separate|fully stop'):
            revolve_between_finite_surfaces(start, cad.Axis.Z, end, plane_stop(-48., .8))

    def test_both_dependencies_suppress_restore_and_archive_exact_mixed_result(self):
        graph, shell, opposite, sketch, pair = paired_fixture()
        self.assertSetEqual(feature_dependencies(pair), {shell.id, opposite.id, sketch.id})
        built = graph.inserting(len(graph.features), [pair])
        desired = expected()+10.*math.pi
        self.assertAlmostEqual(built.latest_solid.volume, desired, places=6)
        for stop in (shell, opposite):
            candidate = built.with_suppression([stop.id], True)
            self.assertIn(pair.id, candidate.blocked)
            self.assertNotIn(pair.id, candidate.results)
            reopened = candidate.with_suppression([stop.id], False)
            self.assertAlmostEqual(reopened.results[pair.id].volume, desired, places=6)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'revolve-two-native-stops.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(pair.id), pair)
            self.assertAlmostEqual(loaded.results[pair.id].volume, desired, places=6)
            with ZipFile(path) as source:
                files = {name: source.read(name) for name in source.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], REVOLVE_PAIRED_LIMIT_ARCHIVE)
            meta['version'] -= 1
            files['manifest.json'] = json.dumps(meta)
            with ZipFile(path, 'w') as destination:
                for name, data in files.items():
                    destination.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'two finite Revolve stops archive version'):
                load_snapshot(path)

    def test_reference_must_be_named_earlier_and_distinct(self):
        graph, shell, opposite, _, pair = paired_fixture()
        def rebuild(delta):
            changed = replace(pair, parameters={**pair.parameters, **delta})
            return graph.inserting(len(graph.features), [changed])
        with self.assertRaisesRegex(ValueError, 'different finite stopping surfaces'):
            rebuild({'opposite_target': {'kind': 'surface_shell', 'feature_id': shell.id}})
        with self.assertRaisesRegex(ValueError, 'single earlier named'):
            rebuild({'opposite_target': {'kind': 'plane', 'feature_id': opposite.id}})
        with self.assertRaises(ValueError):
            rebuild({'opposite_target': {'kind': 'surface', 'feature_id': pair.id}})
        with self.assertRaisesRegex(ValueError, 'without numeric angles'):
            rebuild({'second_angle': 30.})


class PairedRevolveDialogTest(unittest.TestCase):
    def test_history_edit_routes_scene_pick_to_opposite_without_moving_first_stop(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.profile_operation_history import ProfileOperationHistory
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        graph, shell, _, _, pair = paired_fixture()
        plane, sketch, alternative = native_panel('Offset opposite', (1.5, -5., 0.), (1., 0., 0.))
        graph = graph.inserting(len(graph.features), [plane, sketch])
        alternative = replace(alternative, parameters={
            'profile_key': graph.results[sketch.id].profile_keys[0],
        })
        graph = graph.inserting(len(graph.features), [alternative, pair])
        manager.install_parametric_graph(graph, reset_history=True)
        history = ProfileOperationHistory(manager, pair)
        self.addCleanup(history.close)
        parent = QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        dialog = history.dialog(parent)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        app.processEvents()
        self.assertEqual(dialog.direction.currentData(), 'to_two_surfaces')
        self.assertTrue(dialog.form.isRowVisible(dialog.opposite_surface))
        self.assertFalse(dialog.form.isRowVisible(dialog.angle))
        self.assertEqual(dialog.limit_surface.currentData(), pair.parameters['target'])
        self.assertEqual(dialog.opposite_surface.currentData(), pair.parameters['opposite_target'])
        dialog.opposite_surface.setCurrentIndex(0)
        dialog.update_preview()
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertIn('each Revolve side', dialog.message.text())
        self.assertNotIn('extrude_preview', plotter.actors)
        dialog.pick_opposite_surface.click()
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertFalse(dialog.picking_opposite_limit)
        dialog.pick_limit.click()
        dialog.pick_opposite_surface.click()
        self.assertTrue(dialog.picking_opposite_limit)
        record = {'kind': 'surface', 'feature_id': alternative.id}
        index = dialog.opposite_surface.findData(record)
        with mock.object(history, 'pick_revolution_surface', return_value=index) as pick:
            dialog.scene_click()
        self.assertNotIn(pair.parameters['target'], tuple(pick.call_args.args[0].values()))
        self.assertFalse(dialog.picking_geometry)
        self.assertEqual(dialog.limit_surface.currentData()['feature_id'], shell.id)
        self.assertEqual(dialog.opposite_surface.currentData(), record)
        dialog.flush_preview()
        desired = expected()+2.*quad(lambda r: r*math.acos(1.5/r), 4., 6., epsabs=1.e-10)[0]
        self.assertAlmostEqual(dialog.result_shape.volume, desired, places=6)
        rebuilt = history.rebuild_with(dialog)
        self.assertAlmostEqual(rebuilt.latest_solid.volume, desired, places=6)
        self.assertSetEqual(feature_dependencies(rebuilt.feature_step(pair.id)),
                            {pair.input_id, shell.id, alternative.id})
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
