"""Exact tangent planes on independent cylindrical and conical surface patches."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.native_tangent_plane import SurfaceFrame, TANGENT_CAD_FACE
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import SURFACE_TANGENT_ARCHIVE, SURFACE_TANGENT_PLANE
import test_curved_surface_construction_axis as curved_fixture
import test_revolve_surface as revolve_fixture
import test_sketch_on_planar_surface as canvas_fixture


def open_surface(end=(3., 4.), sweep=90.):
    base, _, hinge, sketch = revolve_fixture.model(end)
    base.set_parameters({**base.parameters, 'sweep_angle': sweep, 'phase': 12., 'normal_gap': 1.25})
    surface = revolve_fixture.revolve(base, hinge, sketch)
    return base.inserting(len(base.features), [surface]), surface


def tangent_angle(graph, surface):
    return Feature.create('Linked tangent guide', 'datum_plane', {
        'method': SURFACE_TANGENT_PLANE, 'extent': 'angle',
        'references': [curved_fixture.reference(graph, surface)],
        'angle': 'phase', 'offset': 'normal_gap',
    })


class IndependentTangentModelTest(unittest.TestCase):
    def test_bounded_cone_normal_and_sketch_rebuild_with_changed_sweep(self):
        base, surface = open_surface((5., 4.))
        datum = tangent_angle(base, surface)
        profile = Feature.create('Layout on tangent guide', 'rectangle_sketch', {'width': 4., 'height': 2.}, datum.id)
        graph = base.inserting(len(base.features), [datum, profile])
        self.assertEqual(feature_dependencies(datum), {surface.id})
        self.assertIsNone(graph.latest_solid_id)
        before = graph.results[datum.id]
        graph.set_parameters({**base.parameters, 'sweep_angle': 124., 'phase': -14.})
        face = graph.results[surface.id].face
        tangent = graph.results[datum.id]
        foot = tangent.origin - tangent.z_dir * 1.25
        frame = SurfaceFrame.from_face(face)
        u0, u1, v0, v1 = frame.bounds
        self.assertGreater((tangent.z_dir - before.z_dir).length, .02)
        self.assertLess(face.distance_to(foot), 1e-7)
        for v in (v0, v1):
            generator_end = face.position_at(.5 - 14. * np.pi / (180. * (u1 - u0)), (v - v0) / (v1 - v0))
            self.assertAlmostEqual((generator_end - foot).dot(tangent.z_dir), 0., places=7)
        np.testing.assert_allclose(tuple(graph.results[profile.id].center()), tuple(tangent.origin), atol=1e-8)
        without = graph.with_suppression([surface.id], True)
        self.assertTrue({datum.id, profile.id}.issubset(without.blocked))
        with self.assertRaisesRegex(ValueError, 'outside'):
            graph.replacing(replace(datum, parameters={**datum.parameters, 'angle': 160.}))
        with self.assertRaisesRegex(ValueError, 'support face'):
            graph.replacing(replace(datum, parameters={**datum.parameters, 'method': TANGENT_CAD_FACE}))

    def test_bounded_cylinder_point_has_two_distinct_branches_and_roundtrips(self):
        base, surface = open_surface(sweep=210.)
        face = base.results[surface.id].face
        frame = SurfaceFrame.from_face(face)
        u0, u1, _, _ = frame.bounds
        middle = (u0 + u1) / 2.
        radial = math.cos(middle) * frame.x_axis + math.sin(middle) * frame.y_axis
        point = frame.center + radial * 10. + frame.z_axis * 2.
        target = Feature.create('Named external point', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(point)}],
        })
        slots = [Feature.create(f'{branch} tangency', 'datum_plane', {
            'method': SURFACE_TANGENT_PLANE, 'extent': 'point',
            'references': [curved_fixture.reference(base, surface), {'kind': 'datum_point', 'feature_id': target.id}],
            'branch': branch,
        }) for branch in ('positive', 'negative')]
        graph = base.inserting(len(base.features), [target, *slots])
        for datum in slots:
            self.assertEqual(feature_dependencies(datum), {surface.id, target.id})
            plane = graph.results[datum.id]
            self.assertAlmostEqual((point - plane.origin).dot(plane.z_dir), 0.)
            self.assertLess(face.distance_to(plane.origin), 1e-7)
        self.assertGreater(abs(graph.results[slots[0].id].z_dir.cross(graph.results[slots[1].id].z_dir).length), .3)
        parked = graph.with_suppression([target.id], True)
        self.assertTrue({slot.id for slot in slots}.issubset(parked.blocked))
        interior_point = {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(frame.center + frame.z_axis * 2.)}]}
        with self.assertRaisesRegex(ValueError, 'does not define a tangent'):
            graph.replacing(replace(target, parameters=interior_point))
        with TemporaryDirectory() as root:
            legacy, new = (Path(root, name) for name in ('base.fcad', 'tangent.fcad'))
            save_snapshot(legacy, None, [], [], feature_graph=base)
            save_snapshot(new, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(new, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(legacy) as saved:
                older = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(new) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SURFACE_TANGENT_ARCHIVE)
            with ZipFile(new, 'w') as saved:
                for name, value in entries.items():
                    saved.writestr(name, json.dumps({**meta, 'version': older}) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(new, include_feature_graph=True)


class IndependentTangentNativeTest(unittest.TestCase):
    def test_viewport_pick_cancel_on_hidden_surface_browser_preselect_and_timeline_adjustment(self):
        canvas = canvas_fixture.NativeSketchOnSurfaceTest()
        self.addCleanup(canvas.doCleanups)
        canvas.setUp()
        graph, surface = open_surface((5., 4.))
        manager, view, scene = canvas.manager, canvas.view, canvas.scene
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        for key in tuple(manager.visible_datum_planes):
            manager.set_datum_plane_visible(key, False)
        face = graph.results[surface.id].face
        point, normal = face.position_at(.49, .51), face.normal_at(.49, .51)
        scene.camera_position = [tuple(point + normal * 28.), tuple(point), (0., 0., 1.)]
        scene.camera.parallel_projection = True
        scene.camera.parallel_scale = 12.
        scene.reset_camera_clipping_range()
        scene.render()
        source_actor = view.surface_body_scene.actors[surface.id]
        self.assertIsNone(manager.current_part)

        def drive(action, behavior):
            errors = []

            def started():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(manager.interaction_locked)
                    behavior(dialog)
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, started)
            accepted = action()
            if errors:
                raise errors[0]
            self.assertIsNone(manager.operation_scene_click)
            return accepted

        def pick_and_cancel(dialog):
            dialog.pick_face.click()
            canvas.aim(point)
            self.assertTrue(manager.operation_scene_click(), dialog.message.text())
            self.assertFalse(source_actor.GetPickable())
            self.assertEqual(dialog.face_ref, curved_fixture.reference(graph, surface))
            self.assertIsNotNone(dialog.preview)
            self.assertTrue(view.set_surface_body_visibility(surface.id, False))
            dialog.update_preview()
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertTrue(view.set_surface_body_visibility(surface.id, True))
            dialog.reject()

        self.assertFalse(drive(lambda: view.create_tangent_plane(graph), pick_and_cancel))
        self.assertFalse(manager.graph_undo)
        self.assertTrue(manager.project_selection.select((('surface_body', surface.id),)))

        def insert(dialog):
            self.assertEqual(dialog.face_ref, curved_fixture.reference(graph, surface))
            self.assertTrue(dialog.angle.apply_input('phase'))
            self.assertTrue(dialog.offset.apply_input('normal_gap'))
            dialog.update_preview()
            self.assertIsNotNone(dialog.preview)
            dialog.confirm.click()

        self.assertTrue(drive(lambda: view.create_tangent_plane(graph), insert))
        published = manager.parametric_graph
        datum = published.features[-1]
        self.assertEqual(datum.parameters['method'], SURFACE_TANGENT_PLANE)
        self.assertEqual(len(manager.graph_undo), 1)

        def edit(dialog):
            self.assertEqual(dialog.angle.stored_expression(), 'phase')
            self.assertTrue(dialog.angle.apply_input('phase + 5'))
            dialog.confirm.click()

        self.assertTrue(drive(view.timeline_feature_editor(datum, published), edit))
        self.assertEqual(manager.parametric_graph.features[-1].id, datum.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['angle'], 'phase + 5')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), published.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
