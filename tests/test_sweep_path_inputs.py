"""Transactional Sweep with finite exact distance and saved native model inputs."""
from dataclasses import replace
import math
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.plane_along_path import path_plane_references, solid_chain_references
from UI.model.sketch_sweep import RAIL_PREFIX, SOLID_PATH_CHAIN, sweep_model_path
from UI.model.snapshot import load_snapshot, save_snapshot


def sweep_stock():
    stock = Feature.create('Stock', 'frozen_body', {
        'brep': encode_body(cad.Box(12., 6., 4., align=(cad.Align.MIN, cad.Align.CENTER, cad.Align.CENTER)))})
    return FeatureGraph([stock], {'extent': '.5'}), stock


def sweep_inputs(graph, stock):
    body = graph.results[stock.id]
    names = graph.body_names[stock.id]
    face_index = next(i for i, face in enumerate(body.faces()) if abs(face.center().X) < 1.e-7)
    edge_index = next(i for i, edge in enumerate(body.edges()) if abs(edge.length - 12) < 1.e-7)
    return (make_reference(stock.id, body, 'face', face_index, names, body_frame=True),
            path_plane_references(body, stock.id, names, edge_index), face_index, edge_index)


class SweepNativeInputsTest(unittest.TestCase):
    def test_face_and_registered_solid_edge_rebuild_fraction_and_snapshot(self):
        graph, stock = sweep_stock()
        face, edge, _, _ = sweep_inputs(graph, stock)
        step = Feature.create('Sweep', 'sweep', {
            'face_profile': face, 'solid_path': edge, 'fraction': 'extent', 'base_id': stock.id,
        }, stock.id)
        built = graph.inserting(1, [step])
        self.assertEqual(feature_dependencies(step), {stock.id})
        self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 144., places=7)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sweep.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(loaded.feature_step(step.id), step)
        loaded.set_parameters({'extent': '.25'})
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume, 72., places=7)
        for fraction in (False, 0, 1.01):
            malformed = replace(step, parameters={**step.parameters, 'fraction': fraction})
            with self.assertRaises(ValueError):
                loaded.replacing(malformed)
        self.assertIn(step.id, built.with_suppression([stock.id], True).blocked)

    def test_linked_native_edge_chain_has_one_saved_start_and_exact_partial_length(self):
        graph, stock = sweep_stock()
        face, _edge, _, longitudinal_id = sweep_inputs(graph, stock)
        stock_body, names = graph.results[stock.id], graph.body_names[stock.id]
        edges = list(stock_body.edges())
        end = max((edges[longitudinal_id].start_point(), edges[longitudinal_id].end_point()), key=lambda p: p.X)
        bend_id = next(i for i, e in enumerate(edges)
                       if math.isclose(e.length, 6.) and any((p - end).length < 1.e-7 for p in (e.start_point(), e.end_point())))
        refs = solid_chain_references(stock_body, stock.id, names, [bend_id, longitudinal_id])
        native = sweep_model_path(refs, True, graph.results, graph.body_names)
        self.assertEqual(len(native), 2)
        self.assertAlmostEqual(sum(e.length for e in native), 18.)
        self.assertLess((native[0].end_point() - native[1].start_point()).length, 1.e-7)
        step = Feature.create('Edge chain sweep', 'sweep', {
            'face_profile': face, 'solid_path': refs, SOLID_PATH_CHAIN: True, 'fraction': 'extent', 'base_id': stock.id,
        }, stock.id)
        built = graph.inserting(1, [step])
        self.assertEqual(feature_dependencies(step), {stock.id})
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 216.)
        self.assertIn(step.id, built.with_suppression([stock.id], True).blocked)
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'edge-chain.fcad'
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 222)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(step.id), step)
        loaded.set_parameters({'extent': '.25'})
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume, 108.)
        with self.assertRaises(ValueError):
            loaded.replacing(replace(step, parameters=step.parameters | {'solid_path': [refs[0], refs[0], refs[-1]]}))

    def test_native_face_and_edge_clicks_without_a_sketch(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock = sweep_stock()
        _, _, face_index, _ = sweep_inputs(graph, stock)
        plotter = pv.Plotter(off_screen=True, window_size=(720, 560))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.camera.position = (-30, -30, 30)
        plotter.camera.focal_point = (4, 0, 0)
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8
        plotter.show(auto_close=False)
        dialog = SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(lambda: dialog.reject() if dialog.isVisible() else None)

        def click(point):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            dialog.scene_click()

        dialog.face_button.click()
        click(graph.latest_solid.faces()[face_index].center())
        self.assertIsNotNone(dialog.face_profile, dialog.message.text())
        dialog.edge_button.click()
        desired = next(edge for edge in dialog.stock_edges.values() if
                       math.isclose(edge.length, 12.) and edge.position_at(.5).Z > 0 and edge.position_at(.5).Y < 0)
        click(desired.position_at(.5))
        self.assertIsNotNone(dialog.solid_path, dialog.message.text())
        dialog.fraction.setValue(.5)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.solids()[-1].volume, 144., places=7)
        dialog.accept()
        self.assertIs(manager.parametric_graph, graph)
        committed = dialog.candidate.features[-1]
        self.assertEqual(committed.parameters['fraction'], .5)
        self.assertEqual(committed.parameters['face_profile']['feature_id'], stock.id)
        self.assertEqual(committed.parameters['solid_path'][0]['feature_id'], stock.id)
        manager.install_parametric_graph(dialog.candidate, record=False)
        edit = SweepDialog(manager, feature=committed)
        self.addCleanup(edit.deleteLater)
        self.assertEqual(edit.fraction.value(), .5)
        edit.fraction.setValue(.25)
        self.assertAlmostEqual(edit.result_shape.solids()[-1].volume, 72., places=7)
        edit.reject()
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, 144., places=7)
        app.processEvents()


class SweepSectionLawTest(unittest.TestCase):
    def setUp(self):
        plane = Feature.create('Section plane', 'datum_plane', {})
        profile = Feature.create('Annulus', 'planar_sketch', {'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 3.},
                         {'type': 'circle', 'center': 'o', 'radius': 1.}]}, plane.id)
        plane_xz = Feature.create('Paths plane', 'datum_plane', {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]})
        paths = Feature.create('Spine and guide', 'planar_sketch', {'points': {
            'a': [0, 0], 'b': [0, 10], 'c': [8, 0], 'd': ['guide_x', 10]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}]},
            plane_xz.id)
        self.graph = FeatureGraph([plane, profile, plane_xz, paths], {'guide_x': '12', 'angle': '4'})
        self.profile = profile
        from UI.model.sketch_sweep import sweep_curves
        self.path, self.guide = ([list(ref)] for ref, _ in sweep_curves({paths.id: self.graph.results[paths.id]}))
        section = self.graph.results[profile.id]
        self.index = next(i for i, face in enumerate(section.profiles) if face.inner_wires())

    def _step(self, **args):
        return Feature.create('Sweep', 'sweep', {
            'profile_index': self.index, 'path': self.path, **args,
        }, self.profile.id)

    def test_native_taper_cone_wall_distances_and_collapse(self):
        step = self._step(sweep_taper='angle', fraction=.5)
        model = self.graph.inserting(4, [step])
        t = 5 * math.tan(math.radians(4))
        expected = 5 * math.pi / 3 * (
            9 + 3 * (3 - t) + (3 - t)**2 - 1 - (1 + t) - (1 + t)**2)
        self.assertAlmostEqual(model.latest_solid.volume, expected, places=7)
        with self.assertRaisesRegex(ValueError, 'taper collapses'):
            model.set_parameters({'guide_x': '12', 'angle': '50'})
        self.assertAlmostEqual(model.latest_solid.volume, expected, places=7)

    def test_scale_and_stretch_keep_the_hole_and_distinct_laws(self):
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps

        for mode, factor, y_radius in (('scale', (1 + 1.5 + 2.25) / 3, 4.5),
                                       ('stretch', 1.25, 3.)):
            with self.subTest(mode=mode):
                step = self._step(guide=self.guide, rail_scaling=mode)
                model = self.graph.inserting(4, [step])
                body = model.latest_solid
                cap = next(face for face in body.faces() if abs(face.center().Z - 10) < 1.e-6)
                bounds = cap.bounding_box()
                self.assertAlmostEqual(bounds.size.X, 9., places=4)
                self.assertAlmostEqual(bounds.size.Y, 2 * y_radius, places=4)
                self.assertFalse(body.is_inside((0, 0, 8)))
                measure = GProp_GProps()
                BRepGProp.VolumeProperties_s(body.wrapped, measure, 1.e-10)
                self.assertAlmostEqual(measure.Mass(), 8 * math.pi * 10 * factor, places=4)
                with self.assertRaisesRegex(ValueError, 'one side'):
                    model.set_parameters({'guide_x': '-12', 'angle': '4'})

    def test_partial_axial_station_trims_rail_at_same_ratio_as_main_path(self):
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps

        for mode, factor, y_radius in (('scale', (1. + 1.25 + 1.25**2) / 3., 3.75),
                                       ('stretch', 1.125, 3.)):
            with self.subTest(mode=mode):
                step = self._step(guide=self.guide, rail_scaling=mode, fraction=.5, **{RAIL_PREFIX: True})
                model = self.graph.inserting(4, [step])
                body = model.latest_solid
                cap = next(face for face in body.faces() if abs(face.center().Z - 5) < 1.e-6)
                bounds = cap.bounding_box()
                self.assertAlmostEqual(bounds.size.X, 7.5, places=4)
                self.assertAlmostEqual(bounds.size.Y, 2 * y_radius, places=4)
                self.assertFalse(body.is_inside((0, 0, 4.)))
                measure = GProp_GProps()
                BRepGProp.VolumeProperties_s(body.wrapped, measure, 1.e-10)
                self.assertAlmostEqual(measure.Mass(), 8 * math.pi * 5 * factor, places=4)
                with self.assertRaisesRegex(ValueError, 'full path'):
                    model.replacing(replace(step, parameters={k:v for k,v in step.parameters.items() if k != RAIL_PREFIX}))
                with self.assertRaisesRegex(ValueError, 'intersects the swept path'):
                    model.set_parameters({'guide_x': '-12', 'angle': '4'})
                with tempfile.TemporaryDirectory() as directory:
                    file = Path(directory) / 'rail.fcad'
                    save_snapshot(file, body, [], [], feature_graph=model)
                    with ZipFile(file) as archive:
                        self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 225)
                    reopened = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(reopened.feature_step(step.id), step)


def scoped_sweep_graph():
    # A thin round cutter traverses two independent blocks with positive
    # volume, and misses a third that is visible but remote.
    seeds = [cad.Box(6, 6, 2).translate(offset) for offset in ((0, 0, 3), (0, 0, 7), (20, 0, 7))]
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(seeds))})
    plane = Feature.create('Section plane', 'datum_plane', {})
    profile = Feature.create('Cutter', 'planar_sketch', {'points': {'o': [0, 0]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.}]}, plane.id)
    plane_xz = Feature.create('Path plane', 'datum_plane', {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]})
    sketch = Feature.create('Path', 'planar_sketch', {'points': {'a': [0, 0], 'b': [0, 10]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}]}, plane_xz.id)
    graph = FeatureGraph([stock, plane, profile, plane_xz, sketch])
    from UI.model.sketch_sweep import sweep_curves
    path = [list(ref) for ref, _ in sweep_curves({sketch.id: graph.results[sketch.id]})]
    return graph, stock, profile, path


class SweepTargetReviewTest(unittest.TestCase):
    def test_scoped_cut_and_intersect_replay_only_saved_body_and_legacy_cut_is_unchanged(self):
        graph, stock, profile, path = scoped_sweep_graph()
        names = graph.body_names[stock.id]
        old = graph.latest_solid.solids()
        for op, volume in (('cut', 72. - 2 * math.pi), ('intersect', 2 * math.pi)):
            args = {'path': path, 'base_id': stock.id, 'operation': op,
                    'sweep_body_scope': {'mode': 'keep', 'bodies': [names[0]]}}
            selected = Feature.create('Sweep', 'sweep', args, profile.id)
            built = graph.inserting(5, [selected])
            new = built.latest_solid.solids()
            self.assertEqual(built.sweep_touched[selected.id], (names[0],))
            self.assertEqual(built.body_names[selected.id], names)
            self.assertAlmostEqual(new[0].volume, volume, places=7)
            self.assertTrue(new[1].is_same(old[1]))
            self.assertTrue(new[2].is_same(old[2]))
            with self.assertRaisesRegex(ValueError, 'is missing or ambiguous'):
                built.replacing(replace(selected, parameters={**args, 'sweep_body_scope': {
                    'mode': 'keep', 'bodies': ['unavailable-body']}}))
        legacy = graph.inserting(5, [Feature.create('Legacy sweep', 'sweep', {
            'path': path, 'base_id': stock.id, 'operation': 'cut'}, profile.id)])
        self.assertAlmostEqual(legacy.latest_solid.volume, 216. - 4 * math.pi, places=7)
        self.assertEqual(legacy.sweep_touched, {})

    def test_visible_auto_freezes_touched_ids_and_keep_ignores_later_visibility(self):
        from unittest.mock import patch

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, profile, path = scoped_sweep_graph()
        names = graph.body_names[stock.id]
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(profile.id, 0)], list(map(tuple, path)))):
            dialog = SweepDialog(manager, hidden_body_ids=(names[1],))
        self.addCleanup(dialog.deleteLater)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        requested = dialog.edited_feature
        self.assertEqual(requested.parameters['sweep_body_scope'], {'mode': 'auto', 'bodies': [names[0]]})
        self.assertFalse(plotter.actors['main_part'].GetVisibility())
        dialog.update_body_visibility((names[0],))
        self.assertEqual(dialog.edited_feature.parameters['sweep_body_scope']['bodies'], [names[1]])
        dialog.update_body_visibility((names[0], names[1]))
        self.assertFalse(dialog.ok.isEnabled())
        self.assertTrue(plotter.actors['main_part'].GetVisibility())
        dialog.reject()
        built = graph.inserting(5, [requested])
        manager.install_parametric_graph(built, record=False)
        edit = SweepDialog(manager, feature=requested, hidden_body_ids=(names[0],))
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertEqual(edit.edited_feature.parameters['sweep_body_scope'], {'mode': 'keep', 'bodies': [names[0]]})
        edit.scope_mode.setCurrentIndex(edit.scope_mode.findData('auto'))
        self.assertEqual(edit.edited_feature.parameters['sweep_body_scope']['bodies'], [names[1]])
        edit.reject()
        self.assertIs(manager.parametric_graph, built)
        app.processEvents()


class SweepPreviewInspectionTest(unittest.TestCase):
    def test_preview_off_removes_analysis_and_revalidates_current_cut(self):
        from unittest.mock import patch

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, profile, path = scoped_sweep_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(profile.id, 0)], list(map(tuple, path)))):
            dialog = SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        stock = plotter.actors['main_part']
        before = dialog.edited_feature.parameters
        volume = dialog.result_shape.volume
        self.assertFalse(stock.GetVisibility())
        preview = dialog.preview
        dialog.analysis_mode.setCurrentIndex(dialog.analysis_mode.findData('zebra'))
        self.assertGreater(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        dialog.show_preview.click()
        self.assertTrue(stock.GetVisibility())
        self.assertNotIn(preview, plotter.actors.values())
        self.assertIsNone(dialog.inspection.source)
        self.assertTrue(dialog.analysis_group.isHidden())
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.edited_feature.parameters, before)
        self.assertAlmostEqual(dialog.result_shape.volume, volume)
        self.assertFalse(manager.graph_undo)
        self.assertIs(manager.parametric_graph, graph)
        dialog.show_preview.click()
        self.assertFalse(stock.GetVisibility())
        self.assertGreater(dialog.preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        app.processEvents()

    def test_analysis_switches_native_preview_without_rebuilding_or_leaking_actors(self):
        from unittest.mock import patch
        import numpy as np
        from UI.model.curvature_mesh import CURVATURE

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, profile, path = scoped_sweep_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(profile.id, 0)], list(map(tuple, path)))):
            dialog = SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        candidate = dialog.candidate
        preview = dialog.preview
        self.assertIsNotNone(preview, dialog.message.text())
        dialog.analysis_mode.setCurrentIndex(dialog.analysis_mode.findData('zebra'))
        self.assertIs(dialog.preview, preview)
        self.assertGreater(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        self.assertFalse(preview.GetPickable())
        dialog.analysis_mode.setCurrentIndex(dialog.analysis_mode.findData('curvature'))
        differential = np.asarray(dialog.inspection.mesh.point_data[CURVATURE])
        self.assertTrue(np.allclose(differential[differential[:, 3] > .5, 2], 0., atol=1e-6))
        self.assertGreater(np.count_nonzero(np.abs(differential[:, :2]) > .99), 0)
        self.assertIn('native surfaces', dialog.analysis_message.text())
        dialog.analysis_mode.setCurrentIndex(dialog.analysis_mode.findData('isocurves'))
        self.assertTrue(preview.GetPickable())
        dialog.inspection.face_index = next(i for i, face in enumerate(dialog.inspection.source.faces())
                                            if face.geom_type == cad.GeomType.CYLINDER)
        dialog._refresh_inspection()
        self.assertEqual(len(dialog.inspection.iso_actors), 2)
        for actor in dialog.inspection.iso_actors:
            self.assertFalse(actor.GetPickable())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(), 4)
        overlays = tuple(dialog.inspection.iso_actors)
        dialog.analysis_mode.setCurrentIndex(dialog.analysis_mode.findData('none'))
        self.assertEqual(preview.GetShaderProperty().GetNumberOfShaderReplacements(), 0)
        self.assertFalse(preview.GetPickable())
        self.assertTrue(all(actor not in plotter.actors.values() for actor in overlays))
        self.assertIs(dialog.candidate, candidate)
        self.assertIs(manager.parametric_graph, graph)
        dialog.reject()
        self.assertNotIn(preview, plotter.actors.values())
        app.processEvents()
