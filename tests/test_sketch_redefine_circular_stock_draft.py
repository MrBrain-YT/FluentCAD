"""Circular outer walls with native and projected drilled profiles."""
import math
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.reprojected_polygon_draft import OpposedPolygonDraft, PolygonDraft, drafted_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.solid_operations import build_extrusion
from test_sketch_redefine_pierced_draft import rectangle_wire
from test_sketch_redefine_polygon_draft import rectangle_volume
from test_sketch_redefine_round_draft import circle_cut_volume, round_wire


def circular_volume(radius, height, depth, angle):
    return circle_cut_volume(depth, -angle, radius) - rectangle_volume(2., height, depth, -angle)


def stock_graph():
    base = Feature.create('Original stock support', 'datum_plane', {})
    target = Feature.create('Tilted stock support', 'datum_plane', {
        'origin': [0., 0., 0.], 'x_dir': [1., 0., 0.], 'normal': [0., .6, .8],
    })
    aperture = Feature.create('External window', 'planar_sketch', {
        'points': {'p': [1., -1.5], 'q': [3., -1.5], 'r': [3., 1.5], 's': [1., 1.5]},
        'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']}],
    }, base.id)
    parent = FeatureGraph([base, target, aperture], {'stockRadius': '5 mm', 'draft': '7 deg'})
    links = [make_sketch_link('project', 'sketch_curve', aperture.id, parent.results[aperture.id],
                              n, None, parent.results[base.id], link_id=f'window{n}')[0] for n in range(4)]
    sketch = Feature.create('Round stock with linked window', 'planar_sketch', {
        'points': {'center': [0., 0.]}, 'links': links,
        'entities': [{'type': 'circle', 'center': 'center', 'radius': 'stockRadius'}],
    }, base.id)
    graph = parent.inserting(3, [sketch])
    stock = graph.results[sketch.id]
    key, = [name for name, face in zip(stock.profile_keys, stock.profiles, strict=True) if face.inner_wires()]
    tool = Feature.create('Draft circular stock', 'extrude', {
        'profile_key': key, 'distance': '3 mm', 'taper': 'draft',
    }, sketch.id)
    return graph.inserting(4, [tool]), sketch, target, tool


class CircularStockDraftTest(unittest.TestCase):
    def test_exact_conical_outer_wall_with_offset_annular_void_on_both_sides(self):
        plane = cad.Plane(origin=(5., 8., -3.), x_dir=(1., 0., 0.), z_dir=(0., 1., 2.))
        profile = cad.Face(round_wire(plane, -.5, .25, 6.), [round_wire(plane, 1.5, 1., 1.6)])
        sides = (PolygonDraft(.9, 3.5, 9.), PolygonDraft(.9, -2.5, -6.))
        reference = drafted_reference(profile, plane, OpposedPolygonDraft(*sides))
        actual = build_extrusion(profile, tuple(plane.z_dir), 3.5, offset=.9, taper=9.,
                                 second_distance=2.5, second_taper=-6., second_extent='distance').solids()[0]
        self.assertAlmostEqual(reference.volume, sum(circle_cut_volume(s.depth, -s.angle, 6.) -
                                                    circle_cut_volume(s.depth, s.angle, 1.6) for s in sides))
        self.assertAlmostEqual(_overlap(reference, actual, 'volume'), reference.volume, places=7)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CONE for f in reference.faces()), 4)
        for side in sides:
            endpoint = side.start + side.depth
            cap, = [f for f in reference.faces() if f.geom_type == cad.GeomType.PLANE and
                    all(abs(plane.to_local_coords(v.center()).Z - endpoint) < 1.e-7 for v in f.vertices())]
            outer_edge, = cap.outer_wire().edges()
            inner_wire, = cap.inner_wires()
            inner_edge, = inner_wire.edges()
            draft = abs(side.depth) * math.tan(math.radians(side.angle))
            for edge, radius in ((outer_edge, 6. - draft), (inner_edge, 1.6 + draft)):
                self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                self.assertAlmostEqual(BRepAdaptor_Curve(edge.wrapped).Circle().Radius(), radius)

    def test_diagonal_polygon_corner_and_eccentric_round_hole_must_clear_far_cap(self):
        plane = cad.Plane.XY
        outer = round_wire(plane, 0., 0., 5.)
        for hole in (rectangle_wire(plane, 3., 2., 1., 1.), round_wire(plane, 3.8, 0., .5)):
            profile = cad.Face(outer, [hole])
            with self.subTest(hole=hole.geom_type):
                result = drafted_reference(profile, plane, PolygonDraft(0., 3., 2.))
                self.assertEqual(len(result.shells()), 1)
                with self.assertRaisesRegex(ValueError, 'openings would touch'):
                    drafted_reference(profile, plane, PolygonDraft(0., 3., 10.))
        small_outer = cad.Face(round_wire(plane, 0., 0., .4))
        with self.assertRaisesRegex(ValueError, 'lose a complete cap'):
            drafted_reference(small_outer, plane, PolygonDraft(0., 3., 10.))

    def test_redefine_plane_reviews_a_projected_window_inside_native_round_stock(self):
        graph, sketch, target, tool = stock_graph()
        before = graph.to_data()
        review = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(review.graph.body_names[tool.id], graph.body_names[tool.id])
        self.assertEqual(review.graph.feature_step(tool.id), tool)
        entry, = review.resized_extrusions
        self.assertAlmostEqual(entry.old_volume, circular_volume(5., 3., 3., 7.))
        self.assertAlmostEqual(entry.new_volume, circular_volume(5., 2.4, 3., 7.))
        review.graph.set_parameters({**review.graph.parameters, 'stockRadius': '5.4 mm'})
        self.assertAlmostEqual(review.graph.latest_solid.volume, circular_volume(5.4, 2.4, 3., 7.))
