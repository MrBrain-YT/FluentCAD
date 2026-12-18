"""Offset a native complete cylindrical wall, not a translated face."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.replace_cylindrical_face import offset_exact_cylindrical_faces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import CYLINDRICAL_FACE_OFFSET


def cylinder_index(shape, radius):
    return next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER
                and abs(face.radius - radius) < 1.e-7)


class ExactCylindricalFaceOffsetTest(unittest.TestCase):
    def test_positive_offset_grows_outer_radius_and_shrinks_a_through_bore(self):
        plane = cad.Plane(origin=(2., 5., 3.), z_dir=(0., 1., 1.))
        body = cad.Solid.make_cylinder(8., 12., plane).cut(cad.Solid.make_cylinder(3., 12., plane))
        remote = cad.Pos(35., 0., 0.) * cad.Box(2., 2., 2.)
        original = cad.Part([body, remote])
        for radius, expected, volume_radius in ((8., 9., 9. ** 2 - 3. ** 2),
                                                 (3., 2., 8. ** 2 - 2. ** 2)):
            with self.subTest(radius=radius):
                index = cylinder_index(original, radius)
                result = offset_exact_cylindrical_faces(original, (index,), 1.)
                self.assertTrue(result.solids()[1].is_same(remote))
                self.assertAlmostEqual(result.solids()[0].volume, math.pi * volume_radius * 12.)
                moved = result.faces()[cylinder_index(result, expected)]
                support = BRepAdaptor_Surface(moved.wrapped, True)
                axis = cad.Vector(support.Cylinder().Axis().Direction().Coord())
                self.assertAlmostEqual(abs(axis.dot(plane.z_dir)), 1.)
                self.assertAlmostEqual(support.LastVParameter() - support.FirstVParameter(), 12.)

    def test_does_not_overshoot_bore_or_silently_complete_a_cylinder_sector(self):
        body = cad.Solid.make_cylinder(8., 12.).cut(cad.Solid.make_cylinder(3., 12.))
        with self.assertRaisesRegex(ValueError, 'collapse'):
            offset_exact_cylindrical_faces(body, (cylinder_index(body, 3.),), 3.)
        sector = cad.Solid.make_cylinder(4., 7., angle=180.)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical wall'):
            offset_exact_cylindrical_faces(sector, (cylinder_index(sector, 4.),), .5)

    def test_two_bores_in_one_body_are_offset_together_without_reshaping_other_walls(self):
        blank = cad.Box(30., 20., 6.)
        one = cad.Solid.make_cylinder(2., 6., cad.Plane(origin=(-7., 0., -3.)))
        two = cad.Solid.make_cylinder(3., 6., cad.Plane(origin=(7., 0., -3.)))
        original = blank.cut(one, two)
        indices = (cylinder_index(original, 2.), cylinder_index(original, 3.))
        result = offset_exact_cylindrical_faces(original, indices, -.8)
        self.assertEqual(len(result.solids()), 1)
        self.assertAlmostEqual(original.volume - result.volume, 6. * math.pi * (2.8 ** 2 + 3.8 ** 2 - 13.))
        for radius, center in ((2.8, -7.), (3.8, 7.)):
            face = result.faces()[cylinder_index(result, radius)]
            support = BRepAdaptor_Surface(face.wrapped, True)
            self.assertAlmostEqual(support.Cylinder().Location().X(), center)
        with self.assertRaises(ValueError):
            offset_exact_cylindrical_faces(original, indices, -5.)

    def test_graph_edit_rebuilds_distance_and_reopens_versioned_support(self):
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [4., 10.]})
        graph = FeatureGraph([cylinder], {'d': '.5'})
        source = graph.latest_solid
        face = cylinder_index(source, 4.)
        ref = make_reference(cylinder.id, source, 'face', face, graph.body_names[cylinder.id])
        edit = Feature.create('Analytic radial offset', 'press_pull',
                              {'distance': 'd', 'faces': [{'kind': 'face', 'reference': ref}],
                               CYLINDRICAL_FACE_OFFSET: True}, cylinder.id)
        graph = graph.inserting(len(graph.features), (edit,))
        self.assertGreater(graph.latest_solid.volume, source.volume)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'radial-offset.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 136)
            edited = load_snapshot(path, include_feature_graph=True)[-1]
        edited.set_parameters({'d': '-.5'})
        self.assertAlmostEqual(edited.latest_solid.volume, math.pi * 3.5 ** 2 * 10.)
