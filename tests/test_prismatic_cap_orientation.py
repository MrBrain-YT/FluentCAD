"""One-sided bottom motion preserves native through-openings, never blind floors."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.move_axial_caps import CAP_NORMAL_DISTANCE, MOVE_AXIAL_CAPS
from UI.model.prismatic_face_offset import offset_prismatic_cap, replace_prismatic_cap
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen


BORES = ((6., 6., 2.), (13., 8., 1.2))


def stock(bore_count=2, *, blind=False):
    body = cad.Solid.make_box(17., 12., 10.)
    for x, y, radius in BORES[:bore_count]:
        tool = cad.Solid.make_cylinder(radius, 6. if blind else 10., cad.Plane((x, y, 0.)))
        body = body.cut(tool)
    return body


def cap(body, axis):
    return next(face for face in body.faces()
                if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(axis) > .99999)


def reference(body, graph, face):
    index = next(i for i, item in enumerate(body.faces()) if item.is_same(face))
    source = graph.latest_solid_id
    ref = make_reference(source, body, 'face', index, graph.body_names[source], body_frame=True)
    ref['track_survivors'] = False
    return ref


class PrismaticCapOrientationTest(unittest.TestCase):
    def assert_bores(self, face, expected):
        self.assertEqual(len(face.inner_wires()), len(expected))
        actual = []
        for loop in face.inner_wires():
            edge, = loop.edges()
            self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
            self.assertTrue(edge.is_closed)
            actual.append((edge.radius, tuple(edge.arc_center)))
        for (size, center), (radius, target) in zip(sorted(actual), sorted(expected), strict=True):
            self.assertAlmostEqual(size, radius, places=7)
            np.testing.assert_allclose(center, target, atol=1e-7, rtol=0.)

    def test_inward_and_outward_bottom_motion_preserves_two_off_center_through_holes(self):
        body = stock()
        lower, upper = cad.Vector(0, 0, -1), cad.Vector(0, 0, 1)
        bottom = cap(body, lower)
        original_volume = body.volume
        for distance in (2., -2.):
            with self.subTest(distance=distance):
                result = offset_prismatic_cap(body, bottom, distance)
                self.assertEqual(len(result.faces()), len(body.faces()))
                self.assertAlmostEqual(result.volume, (17.*12. - pi * sum(r*r for _, _, r in BORES))
                                       * (10. + distance), places=5)
                self.assert_bores(cap(result, lower), [(r, (x, y, -distance)) for x, y, r in BORES])
                self.assert_bores(cap(result, upper), [(r, (x, y, 10.)) for x, y, r in BORES])
        self.assertAlmostEqual(body.bounding_box().min.Z, 0.)
        self.assertAlmostEqual(body.volume, original_volume)
        self.assert_bores(bottom, [(r, (x, y, 0.)) for x, y, r in BORES])

    def test_copied_cap_uses_the_occurrence_not_the_copy_map_orientation(self):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

        body = stock(1)
        vertical = cad.Vector(0, 0, 1)
        bottom = cap(body, -vertical)
        tool = BRepBuilderAPI_Copy(body.wrapped, True, False)
        mapped = cad.Face(tool.ModifiedShape(bottom.wrapped))
        occurrence, = [f for f in cad.Solid(tool.Shape()).faces() if f.is_same(mapped)]
        # The map is a topology witness. Don't require a particular
        # orientation on the mapped entity from every kernel build.
        self.assertLess(occurrence.normal_at().dot(vertical), -.999)
        moved = offset_prismatic_cap(body, bottom, 1.)
        self.assertAlmostEqual(moved.bounding_box().min.Z, -1.)
        self.assertAlmostEqual(moved.bounding_box().max.Z, 10.)
        unchanged_upper = offset_prismatic_cap(body, cap(body, vertical), -2.)
        self.assertAlmostEqual(unchanged_upper.bounding_box().min.Z, 0.)
        self.assertAlmostEqual(unchanged_upper.bounding_box().max.Z, 8.)

    def test_blind_floor_and_collapsed_stock_are_still_rejected(self):
        normal = cad.Vector(0, 0, -1)
        blind = stock(1, blind=True)
        for travel in (-8., -11.):
            with self.subTest(travel=travel), self.assertRaises(ValueError):
                offset_prismatic_cap(blind, cap(blind, normal), travel)
        through = stock()
        with self.assertRaises(ValueError):
            offset_prismatic_cap(through, cap(through, normal), -11.)
        self.assert_bores(cap(blind, normal), [(2., (6., 6., 0.))])

    def test_limited_replacement_still_rejects_a_face_that_does_not_cover_the_cap(self):
        body = stock()
        lower = cad.Vector(0, 0, -1)
        bottom = cap(body, lower)
        blocker = cad.Face.make_rect(2., 2., cad.Plane((8., 6., -1.), z_dir=lower))
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_prismatic_cap(body, bottom, blocker)
        full = replace_prismatic_cap(body, bottom, cad.Plane((0., 0., -1.), z_dir=lower))
        self.assert_bores(cap(full, lower), [(r, (x, y, -1.)) for x, y, r in BORES])

    def test_oblique_world_orientation_archive_and_named_travel_rebuild(self):
        rotation = cad.Axis((0., 0., 0.), (1., 0., 0.))
        def world(point):
            return cad.Vector(point).rotate(rotation, 31.) + cad.Vector(7., -4., 3.)
        lower = cad.Vector(0., 0., -1.).rotate(rotation, 31.)
        body = stock().rotate(rotation, 31.).moved(cad.Location((7., -4., 3.)))
        frozen = _frozen(body)
        base = FeatureGraph([frozen], {'travel': 1.75})
        original = base.latest_solid
        lower_face = cap(original, lower)
        step = Feature.create('Shift pierced bottom', 'move_planar_faces', {
            'target_faces': [reference(original, base, lower_face)],
            MOVE_AXIAL_CAPS: True, CAP_NORMAL_DISTANCE: 'travel',
        }, frozen.id)
        moved = base.inserting(1, [step])
        self.assertEqual(moved.body_names[step.id], base.body_names[frozen.id])
        self.assert_bores(cap(moved.latest_solid, lower), [(r, tuple(world((x, y, -1.75)))) for x, y, r in BORES])
        self.assert_bores(cap(moved.latest_solid, -lower), [(r, tuple(world((x, y, 10.)))) for x, y, r in BORES])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Opposed pierced cap.fcad')
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            read = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(read.to_data(), moved.to_data())
        read.set_parameters({'travel': -1.5})
        self.assert_bores(cap(read.latest_solid, lower), [(r, tuple(world((x, y, 1.5)))) for x, y, r in BORES])


if __name__ == '__main__':
    unittest.main()
