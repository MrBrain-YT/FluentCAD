"""Dependent model, exchange and deletion workflows for associative blends."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import json

import build123d as cad
import ezdxf
import numpy as np

from test_sketch_curve_blend import scene
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_blend import add_line_blend
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_curve_blend import add_curve_blend, inspect_blend_continuity, set_blend_continuity
from UI.model.sketch_delete_curve import plan_curve_deletion
from UI.model.sketch_dxf import export_sketch_dxf, import_sketch_dxf
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def edge_for(state, index):
    return indexed_sketch_edges(state.tools[index], tuple(state.plane.z_dir))[0][1]


def open_blend():
    sketch, original, refs = scene()
    return sketch, add_curve_blend(original, sketch.id, refs, 'G2')


def profile_with_blend():
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Transition profile', 'planar_sketch', {
        'points': {'a': [-6., -2.], 'b': [-2., -2.], 'c': [2., 2.], 'd': [6., 2.],
                   'x': [6., 7.], 'y': [-6., 7.]},
        'entities': [{'type': 'line', 'points': refs}
                     for refs in (['a', 'b'], ['c', 'd'], ['d', 'x', 'y', 'a'])],
    }, plane.id)
    snapshot = add_line_blend(FeatureGraph([plane, sketch]), sketch.id, [['b', 'a'], ['c', 'd']])
    return sketch, snapshot


class SketchBlendWorkflowTest(unittest.TestCase):
    def assertEdgesTranslate(self, source, target, delta=(0., 0., 0.)):
        for t in np.linspace(0., 1., 33):
            np.testing.assert_allclose(np.asarray(tuple(source.position_at(t))) + delta,
                                       tuple(target.position_at(t)), atol=5e-8)

    def test_blend_conversion_preserves_extrude_profile_and_projected_identity(self):
        sketch, original = profile_with_blend()
        state = original.results[sketch.id]
        profile_key, = state.profile_keys
        self.assertIsNotNone(profile_key)
        self.assertGreater(state.profiles[0].area, 10.)
        extrude = Feature.create('Extrude', 'extrude', {'distance': 3., 'profile_key': profile_key}, sketch.id)
        plane = original.features[0]
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, state,
                                   len(state.projectable_curves) - 1, None, cad.Plane.XY)
        projection = Feature.create('Projected', 'planar_sketch', {
            'points': {}, 'entities': [], 'links': [link],
        }, plane.id)
        model = FeatureGraph([*original.features, extrude, projection])
        before = model.to_data()
        candidate = set_blend_continuity(model, sketch.id, 3, 'G2')
        state = candidate.results[sketch.id]
        self.assertEqual(model.to_data(), before)
        self.assertEqual(state.profile_keys, (profile_key,))
        self.assertFalse(candidate.link_issues)
        self.assertFalse(candidate.blocked)
        self.assertAlmostEqual(candidate.results[extrude.id].volume, state.profiles[0].area * 3., places=6)
        projected, = candidate.results[projection.id].linked_edges
        self.assertEdgesTranslate(edge_for(state, 3), projected[1])
        with self.assertRaisesRegex(ValueError, 'dependency|profile|link'):
            plan_curve_deletion(candidate, sketch.id, 3)

    def test_dxf_exports_exact_quintic_and_reopens_as_native_nurbs(self):
        sketch, source = open_blend()
        state = source.results[sketch.id]
        connector = edge_for(state, 2)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'blend.dxf'
            export_sketch_dxf(state, target)
            spline, = [item for item in ezdxf.readfile(target).modelspace().query('SPLINE') if item.dxf.degree == 5]
            self.assertEqual(len(spline.control_points), 6)
            values = import_sketch_dxf(target)
        imported = Feature.create('Imported', 'planar_sketch', values, source.features[0].id)
        case = FeatureGraph([source.features[0], imported]).results[imported.id]
        index, = [i for i, item in enumerate(case.entities) if item.get('degree') == 5]
        self.assertEdgesTranslate(connector, edge_for(case, index))

    def test_clipboard_preserves_a_complete_selection_or_explicitly_independent_exact_curve(self):
        sketch, source = open_blend()
        state = source.results[sketch.id]
        with self.assertRaisesRegex(ValueError, 'both source curves'):
            capture_sketch_selection(source, sketch.id, [('entity', 2)])
        with self.assertRaisesRegex(ValueError, 'whole'):
            capture_sketch_selection(source, sketch.id, [('entity', 2), ('entity', 0), ('entity', 1)], [(1, 0)])
        related = capture_sketch_selection(source, sketch.id, [('entity', 2), ('entity', 1), ('entity', 0)])
        flat = capture_sketch_selection(source, sketch.id, [('entity', 2)], independent_blend=True)
        self.assertEqual(flat.entities[0]['type'], 'nurbs')
        self.assertEqual(flat.entities[0]['degree'], 5)
        self.assertEqual(related.entities[-1]['type'], 'curve_blend')
        plane = Feature.create('Plane', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]})
        dest = Feature.create('Empty', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        for payload in (flat, related):
            pasted, _ = payload.paste(FeatureGraph([plane, dest]), dest.id, [15., 11.])
            result = pasted.results[dest.id]
            source_edge = edge_for(state, 2)
            result_edge = result.plane.to_local_coords(edge_for(result, len(result.entities) - 1))
            delta = np.asarray(tuple(result_edge.position_at(0.))) - tuple(source_edge.position_at(0.))
            self.assertEdgesTranslate(source_edge, result_edge, delta)
            if payload is related:
                ends = inspect_blend_continuity(result, 2)[1]
                self.assertTrue(all(end.curvature_error_per_mm < 1e-8 for end in ends))
                params = pasted.features[-1].parameters
                ref = params['entities'][-1]['supports'][1]['points'][1]
                params['points'][ref][1] += .2
                pasted.edit(dest.id, parameters=params)
                changed = pasted.results[dest.id]
                self.assertNotAlmostEqual(edge_for(result, 2).length, edge_for(changed, 2).length, places=6)

    def test_delete_handles_independent_case_and_refuses_projected_or_source_dependency(self):
        sketch, original = open_blend()
        state = original.results[sketch.id]
        before = original.to_data()
        candidate = plan_curve_deletion(original, sketch.id, 2)
        self.assertEqual(candidate.kind, 'Blend')
        self.assertFalse(candidate.removed)
        self.assertEqual(candidate.graph.results[sketch.id].entities, state.entities[:2])
        self.assertEqual(original.to_data(), before)
        with self.assertRaisesRegex(ValueError, 'dependency'):
            plan_curve_deletion(original, sketch.id, 0)
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, state,
                                   len(state.projectable_curves) - 1, None, cad.Plane.XY)
        dependent = Feature.create('Projection', 'planar_sketch', {'entities': [], 'links': [link]}, original.features[0].id)
        connected = FeatureGraph([*original.features, dependent])
        with self.assertRaisesRegex(ValueError, 'projected link'):
            plan_curve_deletion(connected, sketch.id, 2)

    def test_independent_copy_through_context_and_delete_confirm_undo(self):
        import pyvista as pv
        from PySide6 import QtCore, QtGui, QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        sketch, original = open_blend()
        manager.start_history_sketch(sketch.id, draft_graph=original)
        clipboard = QtGui.QGuiApplication.clipboard()
        prior = clipboard.mimeData()
        formats = {} if prior is None else {name: bytes(prior.data(name)) for name in prior.formats()}
        def restore_clipboard():
            if formats:
                data = QtCore.QMimeData()
                for name, value in formats.items():
                    data.setData(name, value)
                clipboard.setMimeData(data)
            else:
                # The offscreen Qt clipboard must not retain a newly
                # allocated, empty QMimeData object at application shutdown.
                clipboard.clear()
        self.addCleanup(restore_clipboard)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, QtWidgets.QWidget()
        def close_window():
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)
        self.addCleanup(close_window)
        owner.start_sketch_move_command = lambda: None
        owner.report_status = manager.status_callback
        manager.set_history_selection([('entity', 2)])
        menu = QtWidgets.QMenu(owner.window)
        owner.add_sketch_context_items(menu)
        action = next(a for a in menu.actions() if a.text() == 'Copy Blend as Independent Curve')
        action.trigger()
        self.assertEqual(owner.sketch_clipboard_payload().entities[0]['degree'], 5)
        before = original.to_data()
        for response, changed in ((QtWidgets.QMessageBox.Cancel, False), (QtWidgets.QMessageBox.Yes, True)):
            with patch.object(QtWidgets.QMessageBox, 'question', return_value=response) as question:
                self.assertEqual(owner.delete_selected_sketch_item(), changed)
                self.assertIn('Blend', question.call_args.args[2])
            self.assertEqual(manager.history_edit_graph.to_data() != before, changed)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        app.processEvents()

    def test_mixed_v38_and_v39_document_round_trip(self):
        sketch, graph = open_blend()
        plane = graph.features[0]
        periodic = Feature.create('Periodic', 'planar_sketch', {
            'points': {'A': [0., 0.], 'B': [4., 0.], 'C': [4., 4.], 'D': [0., 4.]},
            'entities': [{'type': 'fit_spline', 'points': ['A', 'B', 'C', 'D'], 'fit_closed': True}],
        }, plane.id)
        mixed = FeatureGraph([*graph.features, periodic])
        for item, expected in ((FeatureGraph([plane, periodic]), 38), (mixed, 39)):
            with TemporaryDirectory() as folder:
                path = Path(folder) / 'mixed.fcad'
                save_snapshot(path, None, [], [], feature_graph=item)
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], expected)
                result = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(result.to_data(), item.to_data())


if __name__ == '__main__':
    unittest.main()
