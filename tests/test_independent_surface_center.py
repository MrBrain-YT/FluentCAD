"""A named surface center stays analytic and travels with its independent face."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore

from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, PATCH_KIND
from UI.model.surface_center_point import SURFACE_CENTER_POINT, SURFACE_CENTER_POINT_ARCHIVE, surface_center_selection
import test_planar_patch_surface as patch_fixture
import test_conic_face_center as elliptic_fixture
import test_inline_spatial_surface_orientation as rectangles
import test_sketch_on_planar_surface as native_fixture


def annulus_graph():
    graph, plane, sketch, index = patch_fixture._model()
    patch = Feature.create('Native annular surface', PATCH_KIND,
                           {'profile_key': graph.results[sketch.id].profile_keys[index]}, sketch.id)
    return graph.inserting(len(graph.features), [patch]), patch, plane


def center_step(graph, patch):
    return Feature.create('Linked surface center', 'datum_point', surface_center_selection(
        SimpleNamespace(identity=patch.id, native=graph.results[patch.id])))


class IndependentCenterTest(unittest.TestCase):
    def test_concentric_planar_opening_and_exact_archive(self):
        before, patch, plane = annulus_graph()
        point = center_step(before, patch)
        self.assertEqual(point.parameters['witness'], {'geometry': 'circle', 'opening': 'circle'})
        graph = before.inserting(len(before.features), [point])
        self.assertEqual(feature_dependencies(point), {patch.id})
        self.assertIsNone(graph.latest_solid_id)
        graph.set_parameters({**graph.parameters, 'level': '7', 'inner': '2'})
        graph.edit(plane.id, parameters={'origin': [4., 5., 'level'], 'normal': [0., .6, .8]})
        np.testing.assert_allclose(tuple(graph.results[point.id]), [4., 5., 7.], atol=1e-8)
        self.assertGreater(graph.results[patch.id].face.distance_to(graph.results[point.id]), 1.9)
        with TemporaryDirectory() as temp:
            old, new = (Path(temp, name) for name in ('sources.fcad', 'center.fcad'))
            save_snapshot(old, None, [], [], feature_graph=before)
            save_snapshot(new, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(new, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(old) as saved:
                older = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(new) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_CENTER_POINT_ARCHIVE)
            with ZipFile(new, 'w') as saved:
                for key, value in entries.items():
                    saved.writestr(key, json.dumps({**meta, 'version': older}) if key == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(new, include_feature_graph=True)
        self.assertIn(point.id, graph.with_suppression([patch.id], True).blocked)

    def test_sphere_and_ring_torus_track_moved_native_centers_not_surface_centroids(self):
        for kind, body in ((cad.GeomType.SPHERE, cad.Solid.make_sphere(4.)),
                           (cad.GeomType.TORUS, cad.Solid.make_torus(7., 2.))):
            with self.subTest(kind=kind):
                stock = Feature.create('Native source', 'frozen_body', {'brep': encode_body(body)})
                moved = Feature.create('Placed native source', 'move', {
                    'translation': ['dx', -5., 8.], 'rotation': [25., -20., 55.],
                }, stock.id)
                whole = FeatureGraph([stock, moved], {'dx': 3.})
                index = next(i for i, face in enumerate(whole.latest_solid.faces()) if face.geom_type == kind)
                patch = Feature.create('Independent round face', EXTRACT_SOLID_FACE_KIND,
                                       {'face': solid_face_extraction_reference(whole, index)}, moved.id)
                whole = whole.inserting(len(whole.features), [patch])
                center = center_step(whole, patch)
                whole = whole.inserting(len(whole.features), [center])
                np.testing.assert_allclose(tuple(whole.results[center.id]), [3., -5., 8.], atol=1e-8)
                whole.set_parameters({'dx': 6.})
                np.testing.assert_allclose(tuple(whole.results[center.id]), [6., -5., 8.], atol=1e-8)
                self.assertEqual(feature_dependencies(center), {patch.id})

    def test_elliptic_patch_preserves_the_certified_opening_and_refuses_nonconic_rims(self):
        graph, source, index = elliptic_fixture.stock()
        patch = Feature.create('Independent elliptical annulus', EXTRACT_SOLID_FACE_KIND,
                               {'face': solid_face_extraction_reference(graph, index)}, source.id)
        graph = graph.inserting(len(graph.features), [patch])
        point = center_step(graph, patch)
        self.assertEqual(point.parameters['witness'], {'geometry': 'ellipse', 'opening': 'circle'})
        graph = graph.inserting(len(graph.features), [point])
        graph.set_parameters({'dx': 712., 'dy': -72., 'rise': 31.})
        np.testing.assert_allclose(tuple(graph.results[point.id]), [712., -72., 31.], atol=1e-8)
        rect, receiving, patch, *_ = rectangles.project()
        with self.assertRaisesRegex(ValueError, 'circular or elliptical'):
            center_step(rect.before(receiving.id), patch)

    def test_native_surface_only_picks_annulus_and_publishes_one_undoable_center(self):
        setup = native_fixture.NativeSketchOnSurfaceTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        manager, view, plotter = setup.manager, setup.view, setup.scene
        graph, patch, _ = annulus_graph()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        plotter.camera_position = [(1., 2., 29.), (1., 2., 3.), (0., 1., 0.)]
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 12.
        plotter.reset_camera_clipping_range()
        plotter.render()
        actor = view.surface_body_scene.actors[patch.id]

        def run(open_panel, operation):
            errors = []

            def ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(manager.interaction_locked)
                    operation(dialog)
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, ready)
            result = open_panel()
            if errors:
                raise errors[0]
            self.assertIsNone(manager.operation_scene_click)
            return result

        def preview_only(dialog):
            self.assertFalse(dialog.confirm.isEnabled())
            setup.aim((4., 2., 3.))
            self.assertTrue(manager.operation_scene_click())
            self.assertFalse(actor.GetPickable())
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            np.testing.assert_allclose(tuple(dialog.result_point), [1., 2., 3.], atol=1e-8)
            self.assertEqual(len(dialog.actors), 2)
            view.set_surface_body_visibility(patch.id, False)
            dialog.update_preview()
            self.assertFalse(dialog.confirm.isEnabled())
            view.set_surface_body_visibility(patch.id, True)
            dialog.reject()

        self.assertFalse(run(lambda: view.create_point_at_center(graph), preview_only))
        self.assertFalse(manager.graph_undo)
        self.assertTrue(manager.project_selection.select((('surface_body', patch.id),)))

        def choose_preselected(dialog):
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            self.assertEqual(dialog.source.text(), patch.name)
            dialog.confirm.click()

        self.assertTrue(run(lambda: view.create_point_at_center(graph), choose_preselected))
        saved = manager.parametric_graph
        point = saved.features[-1]
        self.assertEqual(point.parameters['method'], SURFACE_CENTER_POINT)
        self.assertEqual(len(manager.graph_undo), 1)

        def inspect_edit(dialog):
            self.assertTrue(dialog.confirm.isEnabled())
            np.testing.assert_allclose(tuple(dialog.result_point), [1., 2., 3.], atol=1e-8)
            dialog.reject()

        self.assertFalse(run(view.timeline_feature_editor(point, saved), inspect_edit))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
