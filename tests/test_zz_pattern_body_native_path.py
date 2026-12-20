"""Body patterns on actual model edges and closed native/planar paths."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from test_zz_component_spatial_pattern import primitive
from UI.model.body_pattern import BODY_PATTERN_OPTIONS, CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH
from UI.model.body_visibility import solid_body_reference
from UI.model.component_spatial_pattern import spatial_path_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.path_pattern import eligible_sketch_paths
from UI.model.snapshot import load_snapshot, save_snapshot


def separate_bodies():
    seed = primitive('Seed box', 'box', [2.,4.,6.], [0.,0.,0.])
    guide = primitive('Guide box', 'box', [10.,6.,2.], [20.,0.,0.], seed.id)
    return FeatureGraph([seed, guide])


def params(graph, source, *, count=3, suppressed=()):
    return {**source, 'count': count, 'body_targets': [solid_body_reference(
        graph.latest_solid.solids(), graph.body_names[graph.latest_solid_id], 0)], 'reverse': False,
        'path_distribution': 'full_path', 'distance': 0.,
        BODY_PATTERN_OPTIONS: {'suppressed_slots': list(suppressed)}}


def latest_path(graph):
    stock = graph.latest_solid
    cap = stock.solids()[1].faces().sort_by(cad.Axis.Z)[-1]
    perimeter = cap.outer_wire().order_edges()
    indices = [next(i for i, current in enumerate(stock.edges()) if current.is_same(edge))
               for edge in perimeter[:2]]
    return spatial_path_reference(stock, graph.latest_solid_id, graph.body_names[graph.latest_solid_id], indices)


class NativeBodyPathTest(unittest.TestCase):
    def test_exact_native_path_keeps_stock_identity_and_stable_disabled_slot_names(self):
        graph = separate_bodies()
        choice = latest_path(graph)
        args = params(graph, {MODEL_BODY_PATH: choice}, count=4, suppressed=('2',))
        step = Feature.create('Edge Path', 'path_direction_pattern', args, graph.latest_solid_id)
        graph2 = graph.inserting(len(graph.features), [step])
        before, after = graph.latest_solid.solids(), graph2.latest_solid.solids()
        self.assertEqual(len(after), 4)
        self.assertTrue(all(original.is_same(body) for original, body in zip(before, after[:2], strict=True)))
        self.assertTrue(all(body.wrapped.IsPartner(before[0].wrapped) for body in after[2:]))
        self.assertEqual(feature_dependencies(step), {graph.latest_solid_id})
        names = graph2.body_names[step.id]
        self.assertTrue(names[-2].endswith(':1'))
        self.assertTrue(names[-1].endswith(':3'))
        edited = graph2.replacing(replace(step, parameters={**args, BODY_PATTERN_OPTIONS: {}}))
        self.assertEqual(edited.body_names[step.id][-1], names[-1])
        self.assertTrue(edited.body_names[step.id][-2].endswith(':2'))
        restored = edited.latest_solid.solids()[-1]
        self.assertTrue(restored.wrapped.IsPartner(after[-1].wrapped))
        self.assertLess((restored.center() - after[-1].center()).length, 1.e-7)

    def test_native_circle_and_sketch_circle_full_distribute_without_duplicate_seed(self):
        seed = primitive('Seed', 'box', [2.,4.,6.], [40.,0.,0.])
        cylinder = primitive('Path cylinder', 'cylinder', [8.,5.], [0.,0.,0.], seed.id)
        plane = Feature.create('Path plane', 'datum_plane', {})
        circle = Feature.create('Sketch circle', 'planar_sketch',
                                {'points': {'o': [0.,0.]}, 'entities': [{'type':'circle','center':'o','radius':8.}]},
                                plane.id)
        graph = FeatureGraph([seed,cylinder,plane,circle])
        stock = graph.latest_solid
        index = next(i for i, edge in enumerate(stock.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        refs = spatial_path_reference(stock, cylinder.id, graph.body_names[cylinder.id], [index])
        _, sketch, _ = next(eligible_sketch_paths(graph.features, graph.results, include_closed_circles=True))
        for geometry in ({MODEL_BODY_PATH:refs}, {'path':sketch,CLOSED_BODY_PATH:True}):
            args = params(graph, geometry, count=4)
            step = Feature.create('Orbit Pattern', 'path_direction_pattern', args, cylinder.id)
            made = graph.inserting(len(graph.features), [step])
            self.assertEqual(len(made.latest_solid.solids()), 5)
            before = made.latest_solid.solids()[0].center()
            center = made.latest_solid.solids()[3].center()
            self.assertAlmostEqual(center.X, -before.X, places=6)
            self.assertAlmostEqual(center.Y, -before.Y, places=6)
            with self.assertRaisesRegex(ValueError, 'nonsymmetric'):
                made.replacing(replace(step, parameters={**args, BODY_PATTERN_OPTIONS: {'symmetric_path': True}}))

    def test_planar_sketch_chain_follow_rejects_corner_and_uses_curved_station_frame(self):
        graph = separate_bodies()
        plane = Feature.create('Path plane', 'datum_plane', {})
        sketch = Feature.create('Polyline route', 'planar_sketch',
                                {'points': {'o': [0.,0.], 'p':[8.,0.], 'q':[8.,6.]},
                                 'entities': [{'type':'line','points':['o','p','q']}]}, plane.id)
        graph = graph.inserting(len(graph.features), [plane, sketch])
        _, choice, _ = next(eligible_sketch_paths(graph.features, graph.results))
        args = params(graph, {'path': choice, PLANAR_BODY_PATH:True}, count=2)
        step = Feature.create('Planar Path', 'path_direction_pattern', args, graph.latest_solid_id)
        made = graph.inserting(len(graph.features), [step])
        seed, _, instance = made.latest_solid.solids()
        first = seed.bounding_box().size
        last = instance.bounding_box().size
        self.assertAlmostEqual(first.X, last.Y, places=5)
        self.assertAlmostEqual(first.Y, last.X, places=5)
        args2 = {**args, 'distance': 8., 'path_distribution':'spacing'}
        with self.assertRaisesRegex(ValueError, 'sharp path corner'):
            made.replacing(replace(step, parameters=args2))

    def test_archive_roundtrip_preserves_native_body_lineage(self):
        graph = separate_bodies()
        step = Feature.create('Archived path', 'path_pattern', params(graph, {MODEL_BODY_PATH:latest_path(graph)}, count=5),
                              graph.latest_solid_id)
        made = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as root:
            path = Path(root) / 'edge-pattern.fcad'
            save_snapshot(path, made.latest_solid, [], [], feature_graph=made)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 235)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(loaded.to_data(), made.to_data())
        self.assertEqual(loaded.body_names[step.id], made.body_names[step.id])


class NativeBodyPathDialogTest(unittest.TestCase):
    def test_preselected_native_chain_preview_and_edit_roundtrip_without_commit(self):
        import pyvista as pv
        from PySide6 import QtCore, QtWidgets
        from UI.main.body_pattern_dialog import BodyPatternDialog
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 500))
        manager = ActionManager(plotter)
        dialogs = []
        try:
            graph = separate_bodies()
            manager.install_parametric_graph(graph, record=False)
            plotter.show(auto_close=False)
            refs = latest_path(graph)['model']
            from UI.model.geometry_references import resolve_reference
            for ref in refs[:-1]:
                manager.selected_edge_indices.add(resolve_reference(ref, graph.latest_solid, graph.latest_solid_id,
                                                                    body_names=graph.body_names[graph.latest_solid_id]))
            dialog = BodyPatternDialog(manager, 'path')
            dialogs.append(dialog)
            dialog.body_picker.item(0).setCheckState(QtCore.Qt.Checked)
            dialog.body_picker.item(1).setCheckState(QtCore.Qt.Unchecked)
            dialog.update_preview()
            self.assertEqual(dialog.path_picker.currentData(), 'model')
            self.assertIsNotNone(dialog.path_wire, dialog.message.text())
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertIn(MODEL_BODY_PATH, dialog.active_feature.parameters)
            self.assertIs(manager.parametric_graph, graph)
            step = dialog.active_feature
            accepted = graph.inserting(len(graph.features), [step])
            dialog.reject()
            manager.install_parametric_graph(accepted, record=False)
            edit = BodyPatternDialog(manager, 'path', editing=accepted.feature_step(step.id))
            dialogs.append(edit)
            edit.update_preview()
            self.assertTrue(edit.ok.isEnabled(), edit.message.text())
            self.assertEqual(edit.active_feature.parameters[MODEL_BODY_PATH], step.parameters[MODEL_BODY_PATH])
            edit.clear_model_path()
            edit.update_preview()
            self.assertFalse(edit.ok.isEnabled())
            self.assertIs(manager.parametric_graph, accepted)
            edit.reject()
        finally:
            for dialog in reversed(dialogs):
                dialog.close()
                dialog.deleteLater()
                QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
            plotter.close()
            app.processEvents()
