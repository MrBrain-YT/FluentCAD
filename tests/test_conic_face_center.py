"""Certified annulus and complete ellipse centers without a mesh centroid."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.conic_center_point import review_center_support
from UI.model.conic_face_center import (
    CONIC_FACE_CENTER_ARCHIVE, POINT_CONIC_FACE_CENTER, build_conic_face_center, native_conic_face_center,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot


def oval(major=8., minor=5., *, cuts=(0., 360.), frame=cad.Plane.XY):
    if major == minor:
        return cad.Wire([cad.Edge.make_circle(major, plane=frame, start_angle=lo, end_angle=hi)
                         for lo, hi in zip(cuts, cuts[1:])])
    return cad.Wire([cad.Edge.make_ellipse(major, minor, plane=frame, start_angle=lo, end_angle=hi)
                     for lo, hi in zip(cuts, cuts[1:])])


def stock():
    outer = oval(cuts=(28., 133., 248., 388.))
    inner = oval(2.5, 2.5, cuts=(15., 174., 306., 375.))
    face = cad.Face(outer, [inner])
    solid = cad.Solid.extrude(face, (0., 0., -3.))
    raw = Feature.create('Elliptic plate with central bore', 'frozen_body', {'brep': encode_body(cad.Part([solid]))})
    pose = Feature.create('Moved plate', 'move', {'translation': ['dx', 'dy', 'rise']}, raw.id)
    graph = FeatureGraph([raw, pose], {'dx': 1., 'dy': -3., 'rise': 2.})
    index = next(i for i, face in enumerate(graph.latest_solid.faces())
                 if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - 2.) < 1.e-8)
    return graph, pose, index


class ConicFaceGeometryTest(unittest.TestCase):
    def test_complete_native_ellipse_with_concentric_opening_not_in_the_solid_region(self):
        outer = oval(cuts=(28., 133., 248., 388.))
        for inner, name in ((oval(2.5, 2.5, cuts=(15., 174., 306., 375.)), 'circle'),
                            (oval(3., 1.5, cuts=(39., 201., 399.),
                                  frame=cad.Plane(origin=(0., 0., 0.), x_dir=(1., 1., 0.))), 'ellipse')):
            with self.subTest(opening=name):
                exact = cad.Face(outer, [inner])
                self.assertGreater(exact.distance_to(cad.Vertex(0., 0., 0.)), 1.4)
                pose = cad.Pos(712., -72., 31.) * cad.Rot(23., -71., 17.)
                for face in (exact, -exact):
                    placed = face.moved(pose)
                    review = native_conic_face_center(placed)
                    self.assertEqual((review.outer, review.opening), ('ellipse', name))
                    self.assertLess((review.point - cad.Vector(712., -72., 31.)).length, 2.e-8)
                    self.assertEqual(len(placed.inner_wires()), 1)
                    self.assertAlmostEqual(placed.area, exact.area, places=7)

    def test_independent_arc_xy_axes_can_represent_one_complete_circle(self):
        first = cad.Edge.make_circle(5., start_angle=0., end_angle=180.)
        flipped_frame = cad.Plane(origin=(0., 0., 0.), x_dir=(-1., 0., 0.), z_dir=(0., 0., 1.))
        second = cad.Edge.make_circle(5., plane=flipped_frame, start_angle=0., end_angle=180.)
        disk = cad.Face(cad.Wire([first, second]))
        review = native_conic_face_center(disk)
        self.assertEqual((review.outer, review.opening, tuple(review.point)), ('circle', None, (0., 0., 0.)))
        self.assertAlmostEqual(disk.area, np.pi * 25.)

    def test_rejects_eccentric_hole_sectors_nonconic_rim_and_ambiguous_second_hole(self):
        outer = oval()
        offset = cad.Plane(origin=(2., 0., 0.))
        eccentric = cad.Face(outer, [oval(2., 2., frame=offset)])
        lower = cad.Edge.make_ellipse(8., 5., start_angle=15., end_angle=111.)
        rim = cad.Wire([lower, cad.Edge.make_line(lower.position_at(1.), lower.position_at(0.))])
        second = cad.Face(outer, [oval(1., 1., frame=cad.Plane(origin=(-3., 0., 0.))),
                                  oval(1., 1., frame=cad.Plane(origin=(3., 0., 0.)))])
        for shape in (eccentric, cad.Face(rim), second, cad.Face.make_rect(4., 7.)):
            with self.subTest(area=shape.area), self.assertRaisesRegex(ValueError, 'one concentric opening'):
                native_conic_face_center(shape)
        sphere = cad.Solid.make_sphere(4.).faces()[0]
        with self.assertRaisesRegex(ValueError, 'one concentric opening'):
            native_conic_face_center(sphere)

    def test_smaller_area_does_not_prove_a_rotated_opening_is_inside(self):
        from UI.model.conic_face_center import _certified_loop, _strictly_nested

        outer = oval(8., 4.)
        support = _certified_loop(outer)
        rotated = cad.Plane(origin=(0., 0., 0.), x_dir=(0., 1., 0.))
        for radius, accepted in ((6., False), (4., False), (3.9, True)):
            with self.subTest(radius=radius):
                inner = oval(radius, 1., frame=rotated)
                opening = _certified_loop(inner)
                self.assertGreater(support.area - opening.area, 0.)
                self.assertIs(_strictly_nested(support, opening), accepted)
                # Test crossed or tangent native supports directly. Some kernels
                # cannot build a face at all from such a pair, which is correct.
                if accepted:
                    witness = native_conic_face_center(cad.Face(outer, [inner]))
                    self.assertEqual((witness.outer, witness.opening), ('ellipse', 'ellipse'))
                    self.assertEqual(tuple(witness.point), tuple(support.center))
                else:
                    self.assertEqual(tuple(opening.center), tuple(support.center))
                    self.assertGreaterEqual(radius / support.minor, 1.)

    def test_accepts_unsplit_complete_ellipse_and_segmented_ring_with_kernels_native_rims(self):
        full = cad.Face(oval())
        value = native_conic_face_center(full)
        self.assertEqual((value.outer, value.opening), ('ellipse', None))
        self.assertAlmostEqual(full.area, 40. * np.pi)
        ring = cad.Face(oval(8., 8., cuts=(90., 180., 270., 360., 450.)),
                        [oval(3., 3., cuts=(14., 201., 374.))])
        witness = native_conic_face_center(ring)
        self.assertEqual((witness.outer, witness.opening, tuple(witness.point)), ('circle', 'circle', (0., 0., 0.)))
        self.assertAlmostEqual(ring.area, 55. * np.pi)


class ConicFaceCenterRecipeTest(unittest.TestCase):
    def test_rebuild_uses_pinned_face_exact_point_and_requires_its_archive(self):
        graph, source, index = stock()
        baseline = graph.to_data()
        review = review_center_support(graph, 'face', index)
        self.assertEqual(review.parameters['method'], POINT_CONIC_FACE_CENTER)
        self.assertEqual((review.parameters['outer'], review.parameters['opening']), ('ellipse', 'circle'))
        self.assertEqual(tuple(review.point), (1., -3., 2.))
        point = Feature.create('Center of annular ellipse', 'datum_point', review.parameters)
        current = graph.inserting(len(graph.features), [point])
        self.assertSetEqual(feature_dependencies(point), {source.id})
        self.assertIs(current.latest_solid, graph.latest_solid)
        self.assertEqual(graph.to_data(), baseline)
        self.assertEqual(tuple(current.results[point.id]), (1., -3., 2.))
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Concentric face.fcad')
            save_snapshot(path, current.latest_solid, [], [], feature_graph=current)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), current.to_data())
            reopened.set_parameters({'dx': 4., 'dy': 7., 'rise': -3.})
            self.assertEqual(tuple(reopened.results[point.id]), (4., 7., -3.))
            with ZipFile(path) as old:
                entries = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], CONIC_FACE_CENTER_ARCHIVE)
            manifest['version'] -= 1
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native conic face center archive'):
                load_snapshot(path)

    def test_refuses_wrong_kind_opening_or_stale_body_and_rebuild_has_no_mutation(self):
        graph, source, index = stock()
        review = review_center_support(graph, 'face', index)
        original = deepcopy(review.parameters)
        baseline = graph.to_data()
        for field, value, message in (
            ('outer', 'circle', 'boundary or opening changed'),
            ('opening', None, 'boundary or opening changed'),
            ('body_id', 'other', 'missing or ambiguous'),
            ('track_survivors', True, 'pinned native face'),
            ('kind', 'edge', 'pinned native face'),
        ):
            with self.subTest(field=field):
                forged = deepcopy(original)
                target = forged if field in ('outer', 'opening') else forged['references'][0]
                target[field] = value
                with self.assertRaisesRegex(ValueError, message):
                    build_conic_face_center('datum_point', forged, graph.results, graph.body_names)
                self.assertEqual(graph.to_data(), baseline)
        point = Feature.create('Ring center', 'datum_point', review.parameters)
        placed = graph.inserting(len(graph.features), [point])
        check = placed.to_data()
        eccentric_face = cad.Face(oval(), [oval(1.7, 1.7, frame=cad.Plane(origin=(2., 0., 0.)))])
        replacement = cad.Part([cad.Solid.extrude(eccentric_face, (0., 0., -3.))])
        with self.assertRaisesRegex(ValueError, 'topology changed|missing or ambiguous|concentric opening|could not'):
            placed.edit(graph.features[0].id, parameters={'brep': encode_body(replacement)})
        self.assertEqual(placed.to_data(), check)


if __name__ == '__main__':
    unittest.main()
