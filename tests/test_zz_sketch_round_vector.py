"""Finite exact cylinder projection: both trims and the entire forward interval."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    make_surface_projection, named_surface_projection_lines, rebuild_surface_projection,
)
from UI.model.sketch_round_vector import (
    VECTOR_CYLINDER_ENTER, VECTOR_CYLINDER_EXIT, project_line_along_vector_to_cylinder,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def point(actual, expected):
    np.testing.assert_allclose(tuple(actual), tuple(expected), atol=1e-7, rtol=0.)


def cylinder_face(*, angle=360., base=-10., height=20., plane=None):
    if plane is None:
        plane = cad.Plane((0, 0, base), x_dir=(0, -1, 0))
    solid = cad.Solid.make_cylinder(10., height, plane, angle=angle)
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER)


class SketchCylinderVectorTest(unittest.TestCase):
    def test_outside_rays_use_the_nearest_forward_circular_branch(self):
        shape = cylinder_face()
        line = cad.Edge.make_line((-14, -4, 2), (-14, 5, 2))
        edge, mode = project_line_along_vector_to_cylinder(line, shape, (1, 0, 0))
        self.assertEqual(mode, VECTOR_CYLINDER_ENTER)
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(edge.is_closed)
        self.assertAlmostEqual(edge.radius, 10., places=8)
        point(edge.position_at(0.), (-np.sqrt(84.), -4., 2.))
        point(edge.position_at(1.), (-np.sqrt(75.), 5., 2.))
        for t in (0., .14, .44, .68, 1.):
            x, y, z = edge.position_at(t)
            self.assertLess(x, 0.)
            self.assertAlmostEqual(x * x + y * y, 100., places=7)
            self.assertAlmostEqual(z, 2., places=8)
        reverse, _ = project_line_along_vector_to_cylinder(line.reversed(), shape, (1, 0, 0))
        point(edge.position_at(0.), reverse.position_at(1.))
        point(edge.position_at(1.), reverse.position_at(0.))

    def test_oblique_vector_gives_an_exact_ellipse_on_a_rotated_cylinder(self):
        orient = cad.Plane((15, -3, 10), x_dir=(1, 0, 0), z_dir=(0, 1, 0))
        shape = cylinder_face(plane=orient)
        a, b = (-14., -4., 6.), (-13., 5., 9.)
        line = cad.Edge.make_line(orient.from_local_coords(a), orient.from_local_coords(b))
        direction = orient.from_local_coords((1., 0., .3)) - orient.origin
        edge, mode = project_line_along_vector_to_cylinder(line, shape, direction)
        self.assertEqual(mode, VECTOR_CYLINDER_ENTER)
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        for t in (*np.linspace(0, 1, 17), .3441, .92317):
            x, y, z = orient.to_local_coords(edge.position_at(float(t)))
            f = (y - a[1]) / (b[1] - a[1])
            source_x, _, source_z = np.asarray(a) * (1. - f) + np.asarray(b) * f
            self.assertLess(x, 0.)
            self.assertAlmostEqual(x * x + y * y, 100., places=7)
            self.assertAlmostEqual(z, source_z + .3 * (x - source_x), places=7)
        p0, p1 = [orient.to_local_coords(edge.position_at(t)) for t in (0., 1.)]
        self.assertAlmostEqual(p0.Y, -4.)
        self.assertAlmostEqual(p1.Y, 5.)

    def test_inside_rays_use_exit_and_reversed_direction_selects_other_side(self):
        source = cad.Edge.make_line((0., -3., 1.), (1., 4., 1.))
        for dx in (-1., 1.):
            with self.subTest(direction=dx):
                edge, mode = project_line_along_vector_to_cylinder(source, cylinder_face(), (dx, 0, 0))
                self.assertEqual(mode, VECTOR_CYLINDER_EXIT)
                self.assertGreater(edge.position_at(.5).X * dx, 9.5)
                point(edge.position_at(0.), (dx * np.sqrt(91), -3, 1))
                point(edge.position_at(1.), (dx * np.sqrt(84), 4, 1))
        with self.assertRaisesRegex(ValueError, 'original forward'):
            project_line_along_vector_to_cylinder(source, cylinder_face(), (1, 0, 0),
                                                  expected_mode=VECTOR_CYLINDER_ENTER)

    def test_parallel_generatrix_uses_both_line_ends_without_changing_axial_travel(self):
        source = cad.Edge.make_line((-14, 3, -2), (-13, 3, 5))
        edge, mode = project_line_along_vector_to_cylinder(source, cylinder_face(), (1, 0, .2))
        self.assertEqual(edge.geom_type, cad.GeomType.LINE)
        self.assertEqual(mode, VECTOR_CYLINDER_ENTER)
        x = -np.sqrt(91)
        point(edge.position_at(0.), (x, 3, -2 + .2 * (x + 14)))
        point(edge.position_at(1.), (x, 3, 5 + .2 * (x + 13)))

    def test_regular_sector_excludes_near_root_even_for_source_outside(self):
        line = cad.Edge.make_line((-14, -3, 4), (-14, 4, 4))
        edge, mode = project_line_along_vector_to_cylinder(line, cylinder_face(angle=120.), (1, 0, 0))
        self.assertEqual(mode, VECTOR_CYLINDER_EXIT)
        point(edge.position_at(0.), (np.sqrt(91), -3, 4))
        point(edge.position_at(1.), (np.sqrt(84), 4, 4))

    def test_near_trim_cannot_jump_to_far_root_mid_interval(self):
        # The 270° sector covers all +X but only one half of the -X side.
        line = cad.Edge.make_line((-14, -4, 0), (-14, 4, 0))
        with self.assertRaisesRegex(ValueError, 'changes branch'):
            project_line_along_vector_to_cylinder(line, cylinder_face(angle=270.), (1, 0, 0))

    def test_forward_transition_and_hidden_axial_extremum_are_not_endpoint_tests(self):
        transition = cad.Edge.make_line((-14, -4, 0), (-4, 4, 0))
        with self.assertRaisesRegex(ValueError, 'changes branch'):
            project_line_along_vector_to_cylinder(transition, cylinder_face(), (1, 0, 0))
        rim = cad.Edge.make_line((-12, -6, -5), (-12, 6, -5))
        with self.assertRaisesRegex(ValueError, 'leaves'):
            project_line_along_vector_to_cylinder(rim, cylinder_face(base=-10, height=2), (1, 0, -1))
        accepted, _ = project_line_along_vector_to_cylinder(rim, cylinder_face(base=-10, height=4), (1, 0, -1))
        self.assertAlmostEqual(accepted.position_at(.5).Z, -7, places=7)

    def test_vector_parallel_grazing_backward_and_collapsed_projection_rejected(self):
        shape = cylinder_face()
        line = cad.Edge.make_line((-12, -6, 0), (-12, 6, 0))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            project_line_along_vector_to_cylinder(line, shape, (0, 0, 1))
        with self.assertRaisesRegex(ValueError, 'No forward'):
            project_line_along_vector_to_cylinder(line, shape, (-1, 0, 0))
        graze = cad.Edge.make_line((-12, -6, 0), (-12, 10, 0))
        with self.assertRaisesRegex(ValueError, 'grazes'):
            project_line_along_vector_to_cylinder(graze, shape, (1, 0, 0))
        collapse = cad.Edge.make_line((-14, 0, 0), (-12, 0, 0))
        with self.assertRaisesRegex(ValueError, 'point'):
            project_line_along_vector_to_cylinder(collapse, shape, (1, 0, 0))

    def test_axis_positions_and_ray_branch_survive_graph_rebuild_and_reopen(self):
        solid = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 16]})
        plane = Feature.create('XY', 'datum_plane', {})
        source = Feature.create('Source line', 'planar_sketch',
                                {'entities': [{'type': 'line', 'points': ['a', 'b']}],
                                 'points': {'a': [-14., -3.], 'b': [-14., 'y']}}, plane.id)
        sketch = Feature.create('Projected curve', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([solid, plane, source, sketch], {'r': 10., 'y': 5.})
        stock, source_data = graph.results[solid.id], graph.results[source.id]
        idx = next(i for i, face in enumerate(stock.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        key = named_surface_projection_lines(source_data)[0][0]
        link, geometry = make_surface_projection(source.id, source_data, key, solid.id, stock, idx,
                                                 graph.body_names[solid.id], (1., 0., 0.))
        self.assertEqual(link['direction_mode'], VECTOR_CYLINDER_ENTER)
        expected = geometry.edges[0][0]
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        _, initial = graph.results[sketch.id].linked_edges[0]
        point(initial.position_at(1.), (-np.sqrt(75), 5, 0))
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'Vector projection.fcad'
            save_snapshot(target, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(target, include_feature_graph=True)[-1]
        opened.set_parameters({'r': 9., 'y': 4.})
        identifier, rebuilt = opened.results[sketch.id].linked_edges[0]
        self.assertEqual(identifier, expected)
        point(rebuilt.position_at(1.), (-np.sqrt(65), 4, 0))
        with self.assertRaisesRegex(ValueError, 'original forward'):
            rebuild_surface_projection({**link, 'direction_mode': VECTOR_CYLINDER_EXIT}, source_data,
                                       stock, graph.body_names[solid.id])


def sphere_face(**kwargs):
    return next(face for face in cad.Solid.make_sphere(10., **kwargs).faces()
                if face.geom_type == cad.GeomType.SPHERE)


class SketchSphereVectorTest(unittest.TestCase):
    def test_offset_spatial_circle_is_exact_and_follows_the_forward_ray(self):
        from UI.model.sketch_round_vector import VECTOR_SPHERE_ENTER, project_line_along_vector_to_sphere

        ball = sphere_face(plane=cad.Plane((0, 0, 2)))
        line = cad.Edge.make_line((-14, -4, 5), (-12, 5, 5))
        edge, mode = project_line_along_vector_to_sphere(line, ball, (1, 0, 0))
        self.assertEqual(mode, VECTOR_SPHERE_ENTER)
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(edge.is_closed)
        self.assertAlmostEqual(edge.radius, np.sqrt(91), places=8)
        point(edge.position_at(0.), (-np.sqrt(75), -4, 5))
        point(edge.position_at(1.), (-np.sqrt(66), 5, 5))
        for t in np.linspace(0, 1, 33):
            x, y, z = edge.position_at(float(t))
            self.assertLess(x, 0.)
            self.assertAlmostEqual(z, 5.)
            self.assertAlmostEqual(x * x + y * y + (z - 2.) ** 2, 100., places=7)

    def test_sphere_exit_switch_miss_parallel_and_trimmed_cap(self):
        from UI.model.sketch_round_vector import VECTOR_SPHERE_EXIT, project_line_along_vector_to_sphere

        full = sphere_face()
        line = cad.Edge.make_line((0., -3, 0), (0., 4, 0))
        edge, mode = project_line_along_vector_to_sphere(line, full, (1, 0, 0))
        self.assertEqual(mode, VECTOR_SPHERE_EXIT)
        point(edge.position_at(1.), (np.sqrt(84), 4, 0))
        switch = cad.Edge.make_line((-14., -3., 0.), (0., 4., 0.))
        with self.assertRaisesRegex(ValueError, 'changes branch'):
            project_line_along_vector_to_sphere(switch, full, (1, 0, 0))
        cap = sphere_face(angle1=0., angle2=90.)
        with self.assertRaisesRegex(ValueError, 'complete spherical'):
            project_line_along_vector_to_sphere(line, cap, (1, 0, 0))
        tangent = cad.Edge.make_line((0, -10, 0), (1, 8, 0))
        with self.assertRaisesRegex(ValueError, 'grazes'):
            project_line_along_vector_to_sphere(tangent, full, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'collapses'):
            project_line_along_vector_to_sphere(line, full, (0, 1, 0))


class SketchObliqueCylinderClosestTest(unittest.TestCase):
    def test_exact_rational_spatial_bezier_agrees_with_orthogonal_foot(self):
        from UI.model.curve_spans import native_curve
        from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment

        source = cad.Edge.make_line((12, -5, -5), (12, 4, 5))
        face = cylinder_face()
        result = closest_projection_of_oblique_segment(source, face)
        native = native_curve(result)[0]
        self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
        self.assertEqual(native.Degree(), 4)
        self.assertTrue(native.IsRational())
        point(result.position_at(0.), (120 / 13, -50 / 13, -5))
        point(result.position_at(1.), (120 / np.sqrt(160), 40 / np.sqrt(160), 5))
        for t in np.linspace(0, 1, 41):
            x, y, z = result.position_at(float(t))
            self.assertAlmostEqual(x * x + y * y, 100, places=7)
            self.assertAlmostEqual(z, -5 + 10 * (12 * y / x + 5) / 9, places=7)
        reverse = closest_projection_of_oblique_segment(source.reversed(), face)
        point(reverse.position_at(0.), result.position_at(1.))
        point(reverse.position_at(1.), result.position_at(0.))

    def test_sector_and_finite_rims_are_not_extended(self):
        from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment

        source = cad.Edge.make_line((12, -5, -4), (12, 4, 4))
        result = closest_projection_of_oblique_segment(source, cylinder_face(angle=120.))
        self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
        with self.assertRaisesRegex(ValueError, 'angular sector'):
            closest_projection_of_oblique_segment(source, cylinder_face(angle=90.))
        with self.assertRaisesRegex(ValueError, 'axis'):
            diagonal = cad.Edge.make_line((-3, 0, -4), (3, 0, 4))
            closest_projection_of_oblique_segment(diagonal, cylinder_face())
        with self.assertRaisesRegex(ValueError, 'crosses an axial rim'):
            crossing = cad.Edge.make_line((12, -5, 8), (12, 4, 20))
            closest_projection_of_oblique_segment(crossing, cylinder_face())
        outside = cad.Edge.make_line((12, -5, 12), (12, 4, 20))
        rim = closest_projection_of_oblique_segment(outside, cylinder_face())
        self.assertEqual(rim.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(rim.position_at(0.).Z, 10.)
        self.assertAlmostEqual(rim.position_at(1.).Z, 10.)

    def test_new_mode_keeps_the_rational_curve_and_identity_during_replay(self):
        from UI.model.sketch_cylinder_closest import CLOSEST_SPATIAL_CYLINDER

        cyl = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 20]})
        datum = Feature.create('Oblique sketch plane', 'datum_plane',
                               {'origin': [12, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        source = Feature.create('Named oblique line', 'planar_sketch',
                                {'entities': [{'type': 'line', 'points': ['a', 'b']}],
                                 'points': {'a': [-5, -5], 'b': [4, 'z']}}, datum.id)
        sketch = Feature.create('Follower', 'planar_sketch', {'entities': []}, datum.id)
        graph = FeatureGraph([cyl, datum, source, sketch], {'r': 10, 'z': 5})
        shape, source_data = graph.results[cyl.id], graph.results[source.id]
        idx = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        key = named_surface_projection_lines(source_data)[0][0]
        link, geometry = make_surface_projection(source.id, source_data, key, cyl.id, shape, idx,
                                                 graph.body_names[cyl.id], closest=True)
        self.assertEqual(link['direction_mode'], CLOSEST_SPATIAL_CYLINDER)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'r': 9, 'z': 3})
        name, result = graph.results[sketch.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
        point(result.position_at(1), (108 / np.sqrt(160), 36 / np.sqrt(160), 3))
