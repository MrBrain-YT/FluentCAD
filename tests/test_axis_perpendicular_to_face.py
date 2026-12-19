"""An exact infinite axis normal to a planar support at a chosen finite point."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import (
    AXIS_NORMAL_CONE_TORUS, AXIS_NORMAL_CURVED, axis_normal_on_curved_face, axis_perpendicular_to_plane,
    build_construction,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


class AxisPerpendicularTest(unittest.TestCase):
    def test_oblique_plane_keeps_initial_point_off_plane(self):
        plane = cad.Plane((4., -8., 13.), z_dir=(2., 3., -5.))
        point = cad.Vector(-5., 6., -7.)
        axis = axis_perpendicular_to_plane(plane, point)
        self.assertEqual(tuple(axis.position), tuple(point))
        self.assertAlmostEqual(axis.direction.dot(plane.z_dir), 1.)
        signed_distance = (point - plane.origin).dot(plane.z_dir)
        self.assertGreater(abs(signed_distance), 1.)
        projected = axis.position - axis.direction * signed_distance
        self.assertAlmostEqual((projected - plane.origin).dot(plane.z_dir), 0., delta=1e-9)

    def test_sphere_pole_has_an_exact_normal_and_off_surface_is_rejected(self):
        face, = cad.Sphere(3.).faces()
        point = cad.Vector(0, 0, 3.)
        axis = axis_normal_on_curved_face(face, point)
        self.assertEqual(tuple(axis.position), (0., 0., 3.))
        self.assertEqual(tuple(axis.direction), (0., 0., 1.))
        with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
            axis_normal_on_curved_face(face, cad.Vector(0, 0, 3.1))

    def test_cylinder_face_and_rim_vertex_remain_associative_across_archive(self):
        step = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3., 8.]})
        base = FeatureGraph([step])
        body = base.latest_solid
        index = next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        side = body.faces()[index]
        point_index, point = next((i, vertex.center()) for i, vertex in enumerate(body.vertices())
                                  if side.distance_to(vertex) < 1.e-7)
        names = base.body_names[step.id]
        refs = [{'kind': 'face', 'reference': make_reference(step.id, body, 'face', index, names, body_frame=True)},
                make_reference(step.id, body, 'vertex', point_index, names, body_frame=True)]
        axis = Feature.create('Radial', 'datum_axis', {'method': AXIS_NORMAL_CURVED, 'references': refs})
        graph = base.inserting(1, [axis])
        expected = graph.results[axis.id]
        self.assertAlmostEqual(expected.direction.Z, 0.)
        self.assertLess((expected.position - point).length, 1.e-7)
        with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
            axis_normal_on_curved_face(side, point + cad.Vector(0, 0, 20))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'curved-axis.fcad'
            save_snapshot(path, body, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 173)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        normal = reopened.results[axis.id]
        self.assertLess((normal.position - point).length, 1.e-7)
        self.assertAlmostEqual(normal.direction.dot(expected.direction), 1.)

    def test_frustum_normal_is_oblique_and_does_not_extend_untrimmed_cone(self):
        cone = cad.Cone(5., 2., 8.)
        face = next(face for face in cone.faces() if face.geom_type == cad.GeomType.CONE)
        wide = next(edge for edge in face.edges()
                    if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.radius - 5.) < 1e-8)
        narrow = next(edge for edge in face.edges()
                      if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.radius - 2.) < 1e-8)
        point = wide.arc_center + cad.Vector(5., 0., 0.)
        into_trim = narrow.arc_center - wide.arc_center - cad.Vector(3., 0., 0.)
        axis = axis_normal_on_curved_face(face, point)
        self.assertLess((axis.position - point).length, 1e-8)
        self.assertAlmostEqual(axis.direction.dot(into_trim), 0., delta=1e-8)
        self.assertGreater(abs(axis.direction.Z), .3)
        with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
            axis_normal_on_curved_face(face, point - into_trim * .2)

    def test_true_cone_apex_does_not_offer_an_arbitrary_normal(self):
        face = next(face for face in cad.Cone(5., 0., 8.).faces() if face.geom_type == cad.GeomType.CONE)
        apex = next(vertex.center() for vertex in face.vertices()
                    if math.hypot(vertex.center().X, vertex.center().Y) < 1e-8)
        with self.assertRaisesRegex(ValueError, 'apex'):
            axis_normal_on_curved_face(face, apex)

    def test_torus_normal_uses_tube_center_in_moved_native_frame(self):
        frame = cad.Pos(13., -7., 8.) * cad.Rot(20., -33., 40.)
        to_world = lambda coordinate: cad.Vertex(*coordinate).moved(frame).center()
        face = cad.Torus(8., 2.).moved(frame).faces()[0]
        center = to_world((8., 0., 0.))
        for source in ((8. + math.sqrt(2.), 0., math.sqrt(2.)), (6., 0., 0.)):
            point = to_world(source)
            axis = axis_normal_on_curved_face(face, point)
            self.assertLess((axis.position - point).length, 1e-8)
            self.assertAlmostEqual(axis.direction.dot((point - center).normalized()), 1., places=9)
        with self.assertRaisesRegex(ValueError, 'trimmed curved face'):
            axis_normal_on_curved_face(face, center)

    def test_ring_torus_normal_axis_archive_179_preserves_associative_support(self):
        torus = Feature.create('Torus', 'primitive', {'type': 'torus', 'dimensions': [8., 2.]})
        point = Feature.create('Outer rim point', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [10., 0., 0.]}],
        })
        base = FeatureGraph([torus, point])
        shape = base.latest_solid
        face = make_reference(torus.id, shape, 'face', 0, base.body_names[torus.id], body_frame=True)
        axis = Feature.create('Torus normal', 'datum_axis', {'method': AXIS_NORMAL_CONE_TORUS, 'references': [
            {'kind': 'face', 'reference': face}, {'kind': 'datum_point', 'feature_id': point.id},
        ]})
        graph = base.inserting(2, [axis])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'ring-torus-normal.fcad'
            save_snapshot(path, shape, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 179)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        normal = reopened.results[axis.id]
        self.assertLess((normal.position - cad.Vector(10., 0., 0.)).length, 1e-8)
        self.assertAlmostEqual(normal.direction.dot(cad.Vector(1., 0., 0.)), 1., places=9)

    def test_rejects_nonplanar_or_unassociated_inputs(self):
        with self.assertRaisesRegex(ValueError, 'planar'):
            axis_perpendicular_to_plane(cad.Sphere(3.).faces()[0], cad.Vector(0, 0, 2))
        with self.assertRaisesRegex(ValueError, 'vertex'):
            axis_perpendicular_to_plane(cad.Plane.XY, None)
        with self.assertRaisesRegex(ValueError, 'planar face or reference'):
            build_construction('datum_axis', {'method': 'axis_normal_through_point', 'references': [
                {'kind': 'plane', 'origin': [0, 0, 0], 'normal': [0, 0, 1]},
                {'kind': 'coordinates', 'point': [1, 2, 3]},
            ]}, {}, {}, float)
