"""Independent native round surface bodies support saved construction axes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_projection_support import surface_support_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from UI.model.surface_construction_axis import (
    CURVED_SURFACE_AXIS_ARCHIVE, SURFACE_CENTER_AXIS, SURFACE_CURVED_FACE, SURFACE_CURVED_NORMAL_AXIS,
)
import test_revolve_surface as revolve_fixture


def independent_cone():
    graph, _, _, _ = revolve_fixture.model((5., 4.))
    _, axis, sketch = graph.features
    surface = revolve_fixture.revolve(graph, axis, sketch)
    graph = graph.inserting(len(graph.features), [surface])
    face = graph.results[surface.id].face
    point = face.position_at(.42, .55)
    through = Feature.create('Point on independent cone', 'datum_point', {
        'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(point)}],
    })
    return graph.inserting(len(graph.features), [through]), surface, through, axis


def reference(graph, surface):
    return {'kind': SURFACE_CURVED_FACE,
            'reference': surface_support_reference(surface.id, graph.results[surface.id], 0)}


def center_feature(graph, surface):
    return Feature.create('Independent center axis', 'datum_axis', {'method': SURFACE_CENTER_AXIS,
                                                                    'references': [reference(graph, surface)]})


class CurvedSurfaceConstructionTest(unittest.TestCase):
    def test_curved_center_uses_exact_rotating_support_and_later_suppression_blocks(self):
        for kind, body in (
            (cad.GeomType.CYLINDER, cad.Solid.make_cylinder(3., 6.)),
            (cad.GeomType.CONE, cad.Solid.make_cone(2., 4., 7.)),
            (cad.GeomType.TORUS, cad.Solid.make_torus(7., 2.)),
        ):
            with self.subTest(kind=kind):
                stock = Feature.create('Source analytic wall', 'frozen_body', {'brep': encode_body(body)})
                motion = Feature.create('Position the support', 'move', {
                    'translation': [4., -3., 1.], 'rotation': [15., '-tilt', 0.],
                }, stock.id)
                graph = FeatureGraph([stock, motion], {'tilt': 35.})
                shape = graph.results[motion.id]
                face_index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == kind)
                surface = Feature.create('Extracted native side', EXTRACT_SOLID_FACE_KIND,
                                         {'face': solid_face_extraction_reference(graph, face_index)}, motion.id)
                graph = graph.inserting(len(graph.features), [surface])
                axis = center_feature(graph, surface)
                built = graph.inserting(len(graph.features), [axis])
                self.assertEqual(feature_dependencies(axis), {surface.id})
                before = built.results[axis.id]
                self.assertGreater(abs(before.direction.X), .3)
                for angle in (50., 15.):
                    built.set_parameters({'tilt': angle})
                    actual = built.results[axis.id]
                    location = cad.Location((4., -3., 1.), (15., -angle, 0.))
                    sample = cad.Vertex(0., 0., 0.).moved(location).center()
                    unit = cad.Vertex(0., 0., 1.).moved(location).center()-sample
                    self.assertLess((actual.position-sample).cross(unit).length, 2.e-7)
                    self.assertAlmostEqual(abs(actual.direction.dot(unit)), 1., places=7)
                    self.assertEqual(built.feature_step(axis.id), axis)
                built.edit(surface.id, suppressed=True)
                self.assertIn(axis.id, built.blocked)

    def test_normal_uses_exact_native_cone_and_refuses_same_support_outside_its_angular_trim(self):
        graph, surface, point, _ = independent_cone()
        normal = Feature.create('Normal through independent cone', 'datum_axis', {
            'method': SURFACE_CURVED_NORMAL_AXIS,
            'references': [reference(graph, surface), {'kind': 'datum_point', 'feature_id': point.id}],
        })
        built = graph.inserting(len(graph.features), [normal])
        self.assertEqual(feature_dependencies(normal), {point.id, surface.id})
        exact = built.results[normal.id]
        point_shape = graph.results[point.id]
        self.assertTrue(exact.position == point_shape)
        self.assertAlmostEqual(abs(exact.direction.dot(graph.results[surface.id].face.normal_at(point_shape))), 1.)
        wrong = [-point_shape.X, point_shape.Y, -point_shape.Z]  # same cone, opposite angular side
        frozen = built.to_data()
        with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
            built.edit(point.id, parameters={'method': 'point', 'references': [{'kind': 'coordinates', 'point': wrong}]})
        self.assertEqual(built.to_data(), frozen)

    def test_native_sphere_and_partial_torus_have_normals_but_sphere_has_no_center_axis(self):
        for kind, body in ((cad.GeomType.SPHERE, cad.Solid.make_sphere(5.)),
                           (cad.GeomType.TORUS, cad.Solid.make_torus(7., 2., major_angle=100.))):
            with self.subTest(kind=kind):
                stock = Feature.create('Original curved stock', 'frozen_body', {'brep': encode_body(body)})
                base = FeatureGraph([stock])
                i = next(i for i, face in enumerate(base.latest_solid.faces()) if face.geom_type == kind)
                patch = Feature.create('Independent round face', EXTRACT_SOLID_FACE_KIND,
                                       {'face': solid_face_extraction_reference(base, i)}, stock.id)
                graph = base.inserting(1, [patch])
                face = graph.results[patch.id].face
                point = face.position_at(.3, .4)
                through = Feature.create('On the exact original face', 'datum_point', {
                    'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(point)}],
                })
                graph = graph.inserting(len(graph.features), [through])
                axis = Feature.create('Round normal', 'datum_axis', {'method': SURFACE_CURVED_NORMAL_AXIS,
                    'references': [reference(graph, patch), {'kind': 'datum_point', 'feature_id': through.id}]})
                built = graph.inserting(len(graph.features), [axis])
                self.assertAlmostEqual(abs(built.results[axis.id].direction.dot(face.normal_at(point))), 1., places=7)
                if kind == cad.GeomType.SPHERE:
                    with self.assertRaisesRegex(ValueError, 'changed its native support'):
                        built.inserting(len(built.features), [center_feature(built, patch)])
                else:
                    point_off_sector = [-point.X, -point.Y, point.Z]
                    with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
                        built.edit(through.id, parameters={'method': 'point',
                            'references': [{'kind': 'coordinates', 'point': point_off_sector}]})

    def test_both_recipes_roundtrip_without_stock_and_reject_an_older_archive(self):
        graph, surface, point, _ = independent_cone()
        center = center_feature(graph, surface)
        normal = Feature.create('Normal through point', 'datum_axis', {
            'method': SURFACE_CURVED_NORMAL_AXIS,
            'references': [reference(graph, surface), {'kind': 'datum_point', 'feature_id': point.id}],
        })
        built = graph.inserting(len(graph.features), [center, normal])
        self.assertIsNone(built.latest_solid_id)
        with TemporaryDirectory() as root:
            old_path = Path(root, 'Only the cone surface.fcad')
            save_snapshot(old_path, None, [], [], feature_graph=graph)
            with ZipFile(old_path) as saved:
                old_version = json.loads(saved.read('manifest.json'))['version']
            path = Path(root, 'Center and normal axes.fcad')
            save_snapshot(path, None, [], [], feature_graph=built)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), built.to_data())
            for step in (center, normal):
                self.assertTrue(reopened.results[step.id].position == built.results[step.id].position)
            with ZipFile(path) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], CURVED_SURFACE_AXIS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': old_version})
            with ZipFile(path, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(path, include_feature_graph=True)

    def test_native_ribbon_uses_surface_only_model_and_two_independent_undo_entries(self):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        native = NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        graph, surface, through, generator = independent_cone()
        manager, view = native.manager, native.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.set_datum_plane_visible(through.id, True)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.project_selection.select((('surface_body', surface.id),)))
        view.command_actions['axis_geometry'].trigger()
        center = manager.parametric_graph.features[-1]
        self.assertEqual(center.parameters['method'], SURFACE_CENTER_AXIS)
        exact = manager.parametric_graph.results[center.id]
        self.assertAlmostEqual(abs(exact.direction.dot(graph.results[generator.id].direction)), 1.)
        self.assertEqual(feature_dependencies(center), {surface.id})
        self.assertTrue(manager.project_selection.select((('surface_body', surface.id), ('datum', through.id))))
        view.command_actions['axis_normal_through_point'].trigger()
        normal = manager.parametric_graph.features[-1]
        self.assertEqual(normal.parameters['method'], SURFACE_CURVED_NORMAL_AXIS)
        self.assertEqual(feature_dependencies(normal), {surface.id, through.id})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1], center)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
