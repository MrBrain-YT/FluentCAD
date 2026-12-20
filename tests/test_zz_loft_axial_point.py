"""Smooth native axial Loft tips through multiple circles and aligned ellipses."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.axial_point_loft import AXIAL_POINT_TIPS, axial_point_tangent_loft
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def stations(sizes, *, frame=None, tilt=0.):
    frame = frame or cad.Plane.XY
    for z, major, minor in sizes:
        plane = frame.offset(z)
        if tilt:
            plane = cad.Plane(plane.origin, x_dir=(plane.x_dir * math.cos(tilt) + plane.y_dir * math.sin(tilt)),
                              z_dir=plane.z_dir)
        edge = cad.Edge.make_circle(major, plane) if minor == major else cad.Edge.make_ellipse(major, minor, plane)
        yield cad.Face(cad.Wire(edge))


def tips(frame=None, *, first=-5., last=18., first_mode='point_tangent', last_weight=1.):
    frame = frame or cad.Plane.XY
    return {'start': (first_mode, frame.from_local_coords((0., 0., first)), 1. if first_mode == 'point_tangent' else None),
            'end': ('point_tangent', frame.from_local_coords((0., 0., last)), last_weight)}


class AxialPointTangentTest(unittest.TestCase):
    def assert_native_section_rims(self, solid, profiles):
        for face in profiles:
            edge, = face.edges()
            for fraction in (0., .11, .33, .71):
                vertex = cad.Vertex(*edge.position_at(fraction))
                self.assertLess(min(res.distance_to(vertex) for res in solid.faces()), 2.e-6)

    def test_exact_two_smooth_poles_with_three_circular_sections_on_tilted_axis(self):
        frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        profiles = list(stations([(0, 3, 3), (6, 4, 4), (12, 2, 2)], frame=frame))
        terminal = tips(frame)
        solid = axial_point_tangent_loft(profiles, terminal)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 4)
        self.assertTrue(all(face.geom_type == cad.GeomType.REVOLUTION for face in solid.faces()))
        self.assert_native_section_rims(solid, profiles)
        for side in ('start', 'end'):
            tip = terminal[side][1]
            self.assertLess(min(vertex.distance_to(cad.Vertex(*tip)) for vertex in solid.vertices()), 1.e-7)
            surface, _, probe = min(
                ((face, v, face.position_at(.32, v)) for face in solid.faces() for v in (.0001, .9999)),
                key=lambda row: (row[2] - tip).length)
            self.assertGreater(abs(surface.normal_at(probe).dot(frame.z_dir)), .999)
        solid2 = axial_point_tangent_loft(profiles, tips(frame, last_weight=2.))
        self.assertGreater(solid2.volume, solid.volume)

    def test_elliptical_poles_preserve_aspect_ratio_through_every_section(self):
        dims = [(0., 3., 1.5), (6., 4., 2.), (12., 2., 1.)]
        tilted = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        ellipses = list(stations(dims, frame=tilted))
        circles = list(stations([(z, a, a) for z, a, b in dims]))
        circle_solid = axial_point_tangent_loft(circles, tips(first_mode='sharp'))
        solid = axial_point_tangent_loft(ellipses, tips(tilted, first_mode='sharp'))
        self.assertTrue(solid.is_valid)
        def adaptive_volume(body):
            prop = GProp_GProps()
            BRepGProp.VolumeProperties_s(body.wrapped, prop, 1.e-9)
            return prop.Mass()

        self.assertAlmostEqual(adaptive_volume(solid), adaptive_volume(circle_solid) * .5, delta=2.5e-4)
        self.assert_native_section_rims(solid, ellipses)

    def test_single_ellipse_and_one_axial_endpoint(self):
        ellipse, = stations([(0., 4., 2.)])
        domed = axial_point_tangent_loft([ellipse], {'end': ('point_tangent', cad.Vector(0, 0, 7), 1.)})
        self.assertTrue(domed.is_valid)
        self.assertEqual(len(domed.faces()), 2)
        self.assert_native_section_rims(domed, [ellipse])

    def test_refuses_axis_offset_misaligned_ellipses_reversed_or_internal_tips(self):
        dims = [(0., 3., 1.5), (6., 4., 2.), (12., 2., 1.)]
        profiles = list(stations(dims))
        with self.assertRaisesRegex(ValueError, 'same aspect ratio'):
            axial_point_tangent_loft([*profiles[:2], *stations([(12., 2., 1.2)])], tips())
        with self.assertRaisesRegex(ValueError, 'major axes'):
            axial_point_tangent_loft([*profiles[:2], *stations([dims[-1]], tilt=.2)], tips())
        with self.assertRaisesRegex(ValueError, 'perpendicular axis'):
            axial_point_tangent_loft([profiles[0], profiles[1].translate((1., 0., 0.)), profiles[2]], tips())
        with self.assertRaisesRegex(ValueError, 'beyond'):
            axial_point_tangent_loft(profiles, tips(first=3.))
        with self.assertRaisesRegex(ValueError, 'common section axis'):
            axial_point_tangent_loft(profiles, {'end': ('point_tangent', cad.Vector(1, 0, 18), 1.)})
        with self.assertRaisesRegex(ValueError, 'axial order'):
            axial_point_tangent_loft([profiles[0], profiles[-1], profiles[1]], tips())
        with self.assertRaisesRegex(ValueError, 'rounded'):
            axial_point_tangent_loft(profiles, {'end': ('sharp', cad.Vector(0, 0, 18), None)})

    def test_archive_reinsert_and_weight_parameter_change_remain_editable(self):
        features, sections = [], []
        for z, r in ((0., 'radius'), (5., 'radius*1.25'), (10., 'radius/2')):
            datum = Feature.create('Station', 'datum_plane', {'origin': [0., 0., z]})
            sketch = Feature.create('Round section', 'planar_sketch',
                                    {'points': {'o': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': r}]},
                                    datum.id)
            features.extend((datum, sketch))
            sections.append({'sketch_id': sketch.id, 'profile_index': 0})
        datum = Feature.create('End plane', 'datum_plane', {'origin': [0., 0., 16.]})
        apex = Feature.create('Named point', 'planar_sketch', {'points': {'tip': [0., 0.]}, 'entities': []}, datum.id)
        point = {'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip', 'mode': 'point_tangent', 'weight': 'w'}
        loft = Feature.create('Axial tip', 'loft', {'sections': sections, AXIAL_POINT_TIPS: True,
                                                   'loft_point_tips': {'end': point}})
        graph = FeatureGraph([*features, datum, apex, loft], {'radius': '4', 'w': '1'})
        initial = graph.latest_solid.volume
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'roundtip.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 234)
            _, _, _, loaded = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(loaded.features[-1], loft)
        loaded.set_parameters({'radius': '4', 'w': '2'})
        self.assertGreater(loaded.latest_solid.volume, initial)
        self.assertIn(loft.id, loaded.with_suppression([apex.id], True).blocked)
        with self.assertRaisesRegex(ValueError, 'one circular section'):
            loaded.replacing(replace(loft, parameters={**loft.parameters, AXIAL_POINT_TIPS: False}))
