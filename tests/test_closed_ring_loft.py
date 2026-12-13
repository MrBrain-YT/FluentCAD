"""Periodic native Loft ring checks and parametric archive coverage."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile

import build123d as cad

from UI.model.closed_ring_loft import closed_ring_loft
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def stations(major):
    frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
    for angle in (0., 1.8, 3.8, 5.):
        radial = frame.x_dir * math.cos(angle) + frame.y_dir * math.sin(angle)
        normal = frame.z_dir.cross(radial).normalized()
        yield cad.Plane(frame.origin + radial * major, x_dir=frame.z_dir, z_dir=normal)


def ring_faces(major=10., outside=3., inside=1.):
    return [cad.Face(cad.Wire(cad.Edge.make_circle(outside, plane)),
                     [cad.Wire(cad.Edge.make_circle(inside, plane))] if inside else [])
            for plane in stations(major)]


class ClosedLoftTest(unittest.TestCase):
    def test_exact_tilted_hollow_toroidal_loft_is_periodic_without_plug_or_end_caps(self):
        sections = ring_faces()
        for ordered in (sections, list(reversed(sections))):
            body = closed_ring_loft(ordered)
            self.assertTrue(body.is_valid)
            self.assertEqual(len(body.solids()), 1)
            self.assertEqual([face.geom_type for face in body.faces()], [cad.GeomType.TORUS] * 2)
            self.assertAlmostEqual(body.volume, math.tau * 10 * math.pi * 8, places=7)
            for section in sections:
                center = section.outer_wire().edges()[0].arc_center
                radial = (center - cad.Vector(3., -2., 4.)).normalized()
                self.assertFalse(body.is_inside(center))
                self.assertTrue(body.is_inside(center + 2 * radial))

    def test_clear_validation_of_order_neighborhood_and_incompatible_sections(self):
        sections = ring_faces()
        with self.assertRaisesRegex(ValueError, 'at least three'):
            closed_ring_loft(sections[:2])
        with self.assertRaisesRegex(ValueError, 'one continuous lap'):
            closed_ring_loft([sections[i] for i in [0, 2, 1, 3]])
        with self.assertRaisesRegex(ValueError, 'same ring station'):
            closed_ring_loft([sections[0], sections[0], *sections[1:]])
        with self.assertRaisesRegex(ValueError, 'too large'):
            closed_ring_loft([*sections[:3], ring_faces(outside=11.)[3]])
        with self.assertRaisesRegex(ValueError, 'bore must be consistent'):
            closed_ring_loft([*sections[:3], ring_faces(inside=0)[3]])
        with self.assertRaisesRegex(ValueError, 'too large'):
            closed_ring_loft(ring_faces(10., outside=11.))
        with self.assertRaisesRegex(ValueError, 'one circular centerline'):
            closed_ring_loft([*sections[:3], sections[3].translate((0, 0, .4))])

    def test_rebuild_parameter_and_v46_archive_preserve_loop_without_flattening(self):
        features, profiles = [], []
        for i, frame in enumerate(stations(10.)):
            surface = Feature.create(f'Plane {i}', 'datum_plane', {
                'origin': list(frame.origin), 'normal': list(frame.z_dir), 'x_dir': list(frame.x_dir)})
            sketch = Feature.create(f'Rim {i}', 'planar_sketch', {'points': {'o': [0., 0.]},
                'entities': [{'type': 'circle', 'center': 'o', 'radius': 'outer'},
                             {'type': 'circle', 'center': 'o', 'radius': 1.}]}, surface.id)
            features.extend((surface, sketch))
            profiles.append(sketch)
        original = FeatureGraph(features, {'outer': '3'})
        sections = [{'sketch_id': rim.id, 'profile_index': next(
            i for i, face in enumerate(original.results[rim.id].profiles) if face.inner_wires())} for rim in profiles]
        feature = Feature.create('Closed Loft', 'loft', {'sections': sections, 'closed': True})
        built = original.inserting(len(features), [feature])
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'ring.fcad'
            save_snapshot(filename, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 46)
            _, _, _, loaded = load_snapshot(filename, include_feature_graph=True)
        self.assertEqual(loaded.feature_step(feature.id), feature)
        loaded.set_parameters({'outer': '4'})
        self.assertAlmostEqual(loaded.latest_solid.volume, math.tau * 10 * math.pi * 15, places=7)
        with self.assertRaisesRegex(ValueError, 'valid Closed Loft setting'):
            loaded.replacing(replace(feature, parameters={**feature.parameters, 'closed': 'yes'}))


class LoftTangentEdgesTest(unittest.TestCase):
    def test_merge_removes_only_real_same_domain_seam_without_geometry_change(self):
        from UI.model.sketch_loft import build_sketch_loft

        sections = [cad.Face(cad.Wire.make_polygon(
            [(0, 0, z), (5, 0, z), (10, 0, z), (10, 8, z), (0, 8, z)])) for z in (0, 10, 20)]
        kept = build_sketch_loft(sections, tangent_edges='keep')
        merged = build_sketch_loft(sections, tangent_edges='merge')
        legacy = build_sketch_loft(sections)
        self.assertEqual((len(kept.faces()), len(kept.edges())), (7, 15))
        self.assertEqual((len(merged.faces()), len(merged.edges())), (6, 12))
        self.assertEqual((len(legacy.faces()), len(legacy.edges())), (6, 12))
        for output in (kept, merged, legacy):
            self.assertAlmostEqual(output.volume, 1600., places=7)
            self.assertLess((output.bounding_box().size - cad.Vector(10., 8., 20.)).length, 1.e-6)
            self.assertTrue(output.is_valid)


class VariableClosedLoftTest(unittest.TestCase):
    def test_exact_varying_circular_skin_matches_every_rim_and_seam_derivatives(self):
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.gp import gp_Pnt, gp_Vec

        sections = [cad.Face(cad.Wire(cad.Edge.make_circle(radius, plane))) for radius, plane in
                    zip((2., 2.4, 3.2, 2.7), stations(10.), strict=True)]
        solid = closed_ring_loft(sections)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 16)
        self.assertTrue(all(face.geom_type == cad.GeomType.BEZIER for face in solid.faces()))
        for face in sections:
            circle, = face.outer_wire().edges()
            for fraction in (0., .12, .41, .83):
                vertex = cad.Vertex(*circle.position_at(fraction))
                self.assertLess(min(edge.distance_to(vertex) for edge in solid.edges()), 1.e-6)
        meridians = []
        for face in solid.faces():
            surface = BRepAdaptor_Surface(face.wrapped)
            u = .37
            for v in (0., 1.):
                p, du, dv, duu, dvv, duv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
                surface.D2(u, v, p, du, dv, duu, dvv, duv)
                derivative, second = cad.Vector(dv.Coord()), cad.Vector(dvv.Coord())
                tangent = derivative.normalized()
                curvature = (second - tangent * second.dot(tangent)) / derivative.length**2
                meridians.append((cad.Vector(p.Coord()), tangent, curvature))
        for i, (point, tangent, curvature) in enumerate(meridians):
            match = [(direction, bending) for j, (other, direction, bending) in enumerate(meridians)
                     if i != j and (point - other).length < 1.e-7]
            self.assertEqual(len(match), 1)
            direction, bending = match[0]
            self.assertAlmostEqual(abs(direction.dot(tangent)), 1., places=9)
            self.assertLess((curvature - bending).length, 1.e-7)

    def test_closed_elliptical_hollow_skin_has_exact_volume_no_planar_caps(self):
        sections = [cad.Face(cad.Wire(cad.Edge.make_ellipse(3., 2., plane)),
                             [cad.Wire(cad.Edge.make_ellipse(1.5, 1., plane))])
                    for plane in stations(10.)]
        hollow = closed_ring_loft(sections)
        self.assertTrue(hollow.is_valid)
        self.assertEqual(len(hollow.solids()), 1)
        self.assertEqual(len(hollow.faces()), 32)
        self.assertAlmostEqual(hollow.volume, math.pi * (6. - 1.5) * math.tau * 10., places=6)
        for plane in stations(10.):
            self.assertFalse(hollow.is_inside(plane.origin))
            self.assertTrue(hollow.is_inside(plane.origin + plane.x_dir * 2.25))

    def test_mixed_circle_ellipses_work_in_either_order_and_axis_misalignment_is_refused(self):
        planes = list(stations(10.))
        sections = [cad.Face(cad.Wire(cad.Edge.make_ellipse(2. + i * .2, 2., plane)))
                    for i, plane in enumerate(planes)]
        forward, backward = closed_ring_loft(sections), closed_ring_loft(list(reversed(sections)))
        self.assertEqual(len(forward.faces()), len(backward.faces()))
        self.assertAlmostEqual(forward.volume, backward.volume, places=5)
        tilted = cad.Plane(planes[-1].origin,
                           x_dir=planes[-1].x_dir + planes[-1].y_dir, z_dir=planes[-1].z_dir)
        with self.assertRaisesRegex(ValueError, 'Align the ellipse axes'):
            closed_ring_loft([*sections[:-1], cad.Face(cad.Wire(cad.Edge.make_ellipse(3., 2., tilted)))])
