"""Linked convex polygon drafts retain independently proved through openings."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.reprojected_polygon_draft import OpposedPolygonDraft, PolygonDraft, drafted_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import build_extrusion
from test_sketch_redefine_polygon_draft import rectangle_volume


HOLES = ((-3., 0., 3., 2.), (3., 0., 2., 3.))


def rectangle_wire(plane, x, y, width, length):
    knots = tuple(plane.from_local_coords((x + a * width, y + b * length, 0.))
                  for a, b in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)))
    return cad.Wire.make_polygon(knots, close=True)


def polygon_profile(plane, holes=HOLES):
    return cad.Face(rectangle_wire(plane, 0., 0., 14., 10.),
                    [rectangle_wire(plane, *values) for values in holes])


def pierced_volume(w, l, depth, angle, holes=HOLES):
    return rectangle_volume(w, l, depth, angle) - sum(
        rectangle_volume(width, length, depth, -angle) for _, _, width, length in holes)


def linked_pierced(*, tilt=32., angle='7 deg', second=None, round_opening=False):
    base = Feature.create('Original stock support', 'datum_plane', {})
    radians = math.radians(tilt)
    target = Feature.create('New tilted profile plane', 'datum_plane', {
        'origin': [0., 0., 0.], 'x_dir': [1., 0., 0.],
        'normal': [0., math.sin(radians), math.cos(radians)],
    })
    outline = Feature.create('External stock outline', 'planar_sketch', {
        'points': {'p': [-7., -5.], 'q': [7., -5.], 'r': [7., 5.], 's': [-7., 5.]},
        'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']}],
    }, base.id)
    parent = FeatureGraph([base, target, outline],
                          {'draftAngle': angle, 'depth': '4 mm', 'shift': '0.8 mm', 'otherDraft': '-3 deg',
                           **({'bore': '1.2 mm'} if round_opening else {})})
    links = [make_sketch_link('project', 'sketch_curve', outline.id, parent.results[outline.id],
                             i, None, parent.results[base.id], link_id=f'outline{i}')[0] for i in range(4)]
    points, entities = {}, []
    for side, (x, y, width, length) in enumerate(HOLES):
        if round_opening and side == 0:
            points['boreCenter'] = [x, y]
            entities.append({'type': 'circle', 'center': 'boreCenter', 'radius': 'bore'})
            continue
        names = [f'h{side}_{i}' for i in range(4)]
        for name, (a, b) in zip(names, ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)), strict=True):
            points[name] = [x + a * width, y + b * length]
        entities.append({'type': 'line', 'points': [*names, names[0]]})
    sketch = Feature.create('Linked outer and native passage profiles', 'planar_sketch',
                            {'points': points, 'entities': entities, 'links': links}, base.id)
    graph = parent.inserting(len(parent.features), [sketch])
    result = graph.results[sketch.id]
    key, = [name for name, face in zip(result.profile_keys, result.profiles, strict=True)
            if len(face.inner_wires()) == 2]
    extrude = Feature.create('Pierced polygon draft', 'extrude', {
        'profile_key': key, 'distance': 'depth', 'offset': 'shift', 'taper': 'draftAngle', **(second or {}),
    }, sketch.id)
    return graph.inserting(len(graph.features), [extrude]), sketch, target, extrude


def axial_cap_count(part, plane, height):
    caps = [face for face in part.faces() if face.geom_type == cad.GeomType.PLANE and
            abs(face.normal_at().dot(plane.z_dir)) > 1. - 1.e-9 and
            all(abs(plane.to_local_coords(v.center()).Z - height) < 2.e-8 for v in face.vertices())]
    cap, = caps
    return len(cap.inner_wires())


class PiercedDraftGeometryTest(unittest.TestCase):
    def test_two_polygonal_holes_have_opposite_signed_draft_and_open_at_both_ends(self):
        frame = cad.Plane(origin=(7., -5., 12.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        profile = polygon_profile(frame)
        for depth, angle in ((4., 7.), (-4., -7.)):
            with self.subTest(depth=depth, angle=angle):
                recipe = PolygonDraft(.8, depth, angle)
                reference = drafted_reference(profile, frame, recipe)
                actual = build_extrusion(profile, tuple(frame.z_dir), depth, offset=.8, taper=angle).solids()[0]
                self.assertAlmostEqual(reference.volume, pierced_volume(14., 10., depth, angle), places=8)
                self.assertAlmostEqual(_overlap(reference, actual, 'volume'), reference.volume, places=8)
                self.assertEqual(len(reference.faces()), 14)
                for end in recipe.span:
                    self.assertEqual(axial_cap_count(reference, frame, end), 2)
                for z in (.8 + depth / 8., .8 + depth / 2., .8 + depth * .875):
                    self.assertTrue(reference.is_inside(frame.from_local_coords((0., 0., z))))
                    for x, y, _, _ in HOLES:
                        self.assertFalse(reference.is_inside(frame.from_local_coords((x, y, z))))

    def test_two_sided_pierced_tool_retains_different_angles_and_unbroken_voids(self):
        plane = cad.Plane.XY
        face = polygon_profile(plane)
        draft = OpposedPolygonDraft(PolygonDraft(0., 4., 8.), PolygonDraft(0., -3., -4.))
        exact = drafted_reference(face, plane, draft)
        real = build_extrusion(face, (0., 0., 1.), 4., taper=8., second_taper=-4.,
                               second_distance=3., second_extent='distance').solids()[0]
        self.assertAlmostEqual(exact.volume, pierced_volume(14., 10., 4., 8.) + pierced_volume(14., 10., 3., -4.))
        self.assertAlmostEqual(_overlap(exact, real, 'volume'), exact.volume, places=8)
        self.assertEqual(axial_cap_count(exact, plane, -3.), 2)
        self.assertEqual(axial_cap_count(exact, plane, 4.), 2)
        self.assertFalse(exact.is_inside(cad.Vector(-3., 0., 0.)))

    def test_expanding_holes_reject_wall_breakthrough_and_pair_collision(self):
        for holes in (((5.8, 0., 2., 2.),), ((-1.6, 0., 3., 2.), (1.6, 0., 3., 2.))):
            with self.subTest(holes=holes), self.assertRaisesRegex(ValueError, 'openings would touch'):
                drafted_reference(polygon_profile(cad.Plane.XY, holes), cad.Plane.XY, PolygonDraft(0., 4., 8.))

    def test_elliptical_and_taper_collapsed_openings_do_not_get_circle_proof(self):
        outer = rectangle_wire(cad.Plane.XY, 0., 0., 14., 10.)
        elliptical = cad.Face(outer, [cad.Wire.make_ellipse(2., 1.)])
        with self.assertRaisesRegex(ValueError, 'supported fixed-distance convex polygon draft'):
            drafted_reference(elliptical, cad.Plane.XY, PolygonDraft(0., 4., 8.))
        small = polygon_profile(cad.Plane.XY, ((0., 0., 1., 1.),))
        with self.assertRaisesRegex(ValueError, 'lose a complete cap'):
            drafted_reference(small, cad.Plane.XY, PolygonDraft(0., 4., -10.))


class PiercedDraftRedefinitionTest(unittest.TestCase):
    def test_reproject_outer_edges_keep_two_native_holes_and_archive_angle(self):
        graph, sketch, target, extrude = linked_pierced()
        before = graph.to_data()
        review = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(review.graph.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertEqual(review.graph.feature_step(extrude.id), extrude)
        self.assertEqual(review.graph.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        entry, = review.resized_extrusions
        projected_height = 10. * math.cos(math.radians(32.))
        self.assertAlmostEqual(entry.old_volume, pierced_volume(14., 10., 4., 7.))
        self.assertAlmostEqual(entry.new_volume, pierced_volume(14., projected_height, 4., 7.))
        plane = review.graph.results[target.id]
        self.assertEqual(axial_cap_count(review.graph.latest_solid, plane, .8), 2)
        self.assertEqual(axial_cap_count(review.graph.latest_solid, plane, 4.8), 2)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Pierced linked draft.fcad')
            save_snapshot(file, review.graph.latest_solid, [], [], feature_graph=review.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            reopened.set_parameters({**reopened.parameters, 'draftAngle': '5 deg'})
            self.assertAlmostEqual(reopened.latest_solid.volume, pierced_volume(14., projected_height, 4., 5.))
            self.assertEqual(reopened.body_names[extrude.id], graph.body_names[extrude.id])

    def test_two_sided_review_uses_both_hole_caps_and_fails_without_editing_when_walls_meet(self):
        side = {'second_extent': 'distance', 'second_distance': '3 mm', 'second_taper': 'otherDraft'}
        graph, sketch, target, _ = linked_pierced(second=side)
        before = graph.to_data()
        change = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(change.resized_extrusions[0].draft_angles, (7., -3.))
        plane = change.graph.results[target.id]
        for cap in (-2.2, 4.8):
            self.assertEqual(axial_cap_count(change.graph.latest_solid, plane, cap), 2)
        near_wall, sketch, target, _ = linked_pierced(tilt=68., angle='12 deg', second=side)
        before = near_wall.to_data()
        with self.assertRaises((ValueError, RuntimeError)):
            redefine_sketch_plane(near_wall, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(near_wall.to_data(), before)

    def test_real_dialog_previews_pierced_volume_without_changing_original(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _ = linked_pierced()
        before = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertFalse(panel.confirm.isEnabled())
        panel.allow_reproject.setChecked(True)
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIs(previews[-1], panel.plan)
        self.assertIn('Draft preserved: 7°.', panel.review_label.text())
        self.assertIn('Through openings preserved: 2.', panel.review_label.text())
        self.assertEqual(graph.to_data(), before)
