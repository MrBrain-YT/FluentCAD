"""Retreading transverse spline images on bounded native cylindrical sectors."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_spline_cylinder_closest import (
    SPLINE_CYLINDER_COVERAGE, SPLINE_SECTOR_COVERAGE, SPLINE_SECTOR_COVERAGE_ARCHIVE,
    closest_spline_coverage_on_cylinder,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_spline_coverage import folding
from test_sheet_base_flange import archive_version
from test_sketch_project_ellipse_cylinder import side


class CylindricalSectorSplineCoverageTest(unittest.TestCase):
    def test_single_side_and_axial_clamp_with_sector_across_azimuth_seam(self):
        cut = math.radians(-10.)
        reference = cad.Plane((0., 0., 0.), x_dir=(math.cos(cut), math.sin(cut), 0.))
        support = side(angle=80., plane=reference)
        source = folding(12.)
        nearest = closest_spline_coverage_on_cylinder(source, support, sector=True)
        upper = math.atan2(10. / 13., 8.)
        self.assertEqual(nearest.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(nearest.length, 5. * (upper - cut), places=8)
        for fraction, angle in ((0., cut), (1., upper)):
            np.testing.assert_allclose(tuple(nearest.position_at(fraction)), [
                5. * math.cos(angle), 5. * math.sin(angle), 8.,
            ], atol=1e-8)
        reverse = closest_spline_coverage_on_cylinder(source.reversed(), support, sector=True)
        pose = cad.Pos(12., -24., 37.) * cad.Rot(-12., 27., 38.)
        moved = closest_spline_coverage_on_cylinder(source.moved(pose), support.moved(pose), sector=True)
        for t in np.linspace(0., 1., 27):
            self.assertAlmostEqual(support.distance_to(source.position_at(t)),
                                   nearest.distance_to(source.position_at(t)), places=7)
            self.assertLess((nearest.position_at(t) - reverse.position_at(t)).length, 1.e-8)
            self.assertLess((nearest.moved(pose).position_at(t) - moved.position_at(t)).length, 1.e-8)

    def test_two_boundary_ambiguity_collapse_and_complete_span_never_invent_arc(self):
        sector = side(angle=100.)
        crossing = cad.Edge.make_bezier((-8., -11., 3.), (-8., -2., 3.), (-8., -8., 3.))
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_spline_coverage_on_cylinder(crossing, sector, sector=True)
        low_only = cad.Edge.make_bezier((8., -5., 4.), (8., -1., 4.), (8., -6., 4.))
        with self.assertRaisesRegex(ValueError, 'collapses'):
            closest_spline_coverage_on_cylinder(low_only, sector, sector=True)
        points = [(8. * math.cos(t), 5. * math.sin(t), 3.) for t in np.linspace(0., math.tau, 9)[:-1]]
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            closest_spline_coverage_on_cylinder(cad.Edge.make_spline(points, periodic=True), sector, sector=True)
        with self.assertRaisesRegex(ValueError, 'saved finite'):
            closest_spline_coverage_on_cylinder(folding(), side(), sector=True)

    def test_versioned_sector_link_round_trip_and_keeps_mode_on_relink(self):
        solid = Feature.create('Native cylinder sector', 'frozen_body',
                               {'brep': encode_body(cad.Solid.make_cylinder(5., 8., angle=85.))})
        full = Feature.create('Complete cylindrical control', 'primitive', {'type': 'cylinder', 'dimensions': [5., 8.]})
        datum = Feature.create('Transverse plane', 'datum_plane', {'origin': [0., 0., 3.]})
        sketch = Feature.create('Spline with certified reversal', 'planar_sketch', {
            'points': {'a': [8., -2.], 'b': [8., 4.], 'c': [8., -3.]},
            'entities': [{'type': 'nurbs', 'degree': 2, 'points': ['a', 'b', 'c'],
                          'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., 1., 1.]}],
        }, datum.id)
        graph = FeatureGraph([full, solid, datum, sketch])
        key, = dict(named_surface_projection_curves(graph.results[sketch.id]))

        def project(target, **kwargs):
            shape = graph.results[target.id]
            face = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
            return make_surface_projection(sketch.id, graph.results[sketch.id], key, target.id, shape, face,
                                           graph.body_names[target.id], closest=True, **kwargs)

        link, geometry = project(solid)
        self.assertEqual(link['direction_mode'], SPLINE_SECTOR_COVERAGE)
        solid_arc = geometry.edges[0][1]
        self.assertAlmostEqual(solid_arc.length, 5. * math.atan2(10. / 13., 8.), places=8)
        self.assertEqual(project(full)[0]['direction_mode'], SPLINE_CYLINDER_COVERAGE)
        relink, _ = project(solid, link_id=link['id'], preserve_transverse_spline=SPLINE_SECTOR_COVERAGE)
        self.assertEqual(relink, link)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            project(full, link_id=link['id'], preserve_transverse_spline=SPLINE_SECTOR_COVERAGE)
        receiver = Feature.create('Sector coverage', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = graph.inserting(len(graph.features), [receiver])
        before = graph.to_data()
        with TemporaryDirectory() as folder:
            path = Path(folder, 'sector coverage.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), SPLINE_SECTOR_COVERAGE_ARCHIVE)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), before)
        restored.edit(datum.id, parameters={'origin': [0., 0., 5.]})
        self.assertFalse(restored.link_issues)
        arc_name, = dict(restored.results[receiver.id].linked_edges)
        self.assertEqual(arc_name, geometry.edges[0][0])
        arc = dict(restored.results[receiver.id].linked_edges)[arc_name]
        self.assertAlmostEqual(arc.position_at(.5).Z, 5.)
        ambiguous = {**sketch.parameters, 'points': {'a': [-8., -11.], 'b': [-5., -2.], 'c': [-8., -8.]}}
        restored.edit(sketch.id, parameters=ambiguous)
        self.assertIn(link['id'], restored.link_issues[receiver.id])
        cached = dict(restored.results[receiver.id].linked_edges)[arc_name]
        for t in (.1, .5, .9):
            self.assertLess((cached.position_at(t) - arc.position_at(t)).length, 1.e-8)
        restored.edit(sketch.id, parameters=sketch.parameters)
        self.assertFalse(restored.link_issues)
        self.assertEqual(dict(restored.results[receiver.id].linked_edges)[arc_name].geom_type, cad.GeomType.CIRCLE)
