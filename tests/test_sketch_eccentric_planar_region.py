"""Finite circular stock with several eccentric apertures rejects false annular links."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
from UI.model.sketch_conic_pierced_region import nearest_conic_on_pierced_polygon
from UI.model.sketch_eccentric_planar_region import (
    ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_PLANAR_ARCHIVE, ECCENTRIC_SEGMENT_CLOSEST,
    ECCENTRIC_SPLINE_CLOSEST, EccentricDisk, has_eccentric_planar_openings,
)
from UI.model.sketch_segment_pierced_region import nearest_segment_on_pierced_polygon
from UI.model.sketch_spline_pierced_region import nearest_spline_on_pierced_polygon
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_spline_region_closest import make_link, source_cv


def rim(radius, x=0., y=0.):
    return cad.Wire.make_circle(radius, plane=cad.Plane(origin=(x, y, 0.)))


def disk(*, single=False):
    return cad.Face(rim(8.), [rim(2., -3.)] if single else [rim(2., -3.), rim(1.4, 3., .1)])


def disk_model(kind, *, single=False):
    base = Feature.create('Stock datum', 'datum_plane', {})
    profile_points = {'o': [0., 0.], 'p': [-3., 0.]}
    profile_entities = [{'type': 'circle', 'center': 'o', 'radius': 8.},
                        {'type': 'circle', 'center': 'p', 'radius': 'boreRadius'}]
    if not single:
        profile_points['q'] = [3., .1]
        profile_entities.append({'type': 'circle', 'center': 'q', 'radius': 'secondBore'})
    profile = Feature.create('Disk with multiple named holes', 'planar_sketch',
                             {'points': profile_points, 'entities': profile_entities}, base.id)
    parent = FeatureGraph([base, profile], {'boreRadius': '2 mm', 'secondBore': '1.4 mm'})
    raw = parent.results[profile.id]
    key, = [name for name, face in zip(raw.profile_keys, raw.profiles, strict=True) if face.inner_wires()]
    patch = Feature.create('Independent eccentric disk', PATCH_KIND, {'profile_key': key}, profile.id)
    upper = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 4.]})
    if kind == 'circle':
        points = {'o': [3., -.25]}
        entity = {'type': 'circle', 'center': 'o', 'radius': 1.4}
    elif kind == 'spline':
        points = {'a': [-7., .95], 'b': [0., 1.1], 'c': [7., .95]}
        entity = {'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2,
                  'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., 1.15, 1.]}
    else:
        points = {'a': [-7., 1.], 'b': [7., 1.]}
        entity = {'type': 'line', 'points': ['a', 'b']}
    source = Feature.create('Source curve', 'planar_sketch', {'points': points, 'entities': [entity]}, upper.id)
    return parent.inserting(2, [patch, upper, source]), base, patch, upper, source


class EccentricPlanarGeometryTest(unittest.TestCase):
    def test_outer_rim_and_two_inner_rims_are_independent_exact_circle_pieces(self):
        support = disk()
        source = cad.Edge.make_line((-11., 1., 3.), (11., 1., 6.))
        group = nearest_segment_on_pierced_polygon(source, support, eccentric=True)
        self.assertEqual(group.topology, ((False, ('CIRCLE', 'LINE', 'CIRCLE', 'LINE', 'CIRCLE', 'LINE', 'CIRCLE')),))
        normals = []
        for (_, edge), expected in zip(group.edges[::2], (8., 2., 1.4, 8.), strict=True):
            native = BRepAdaptor_Curve(edge.wrapped).Circle()
            self.assertAlmostEqual(native.Radius(), expected)
            normals.append(native.Location().Coord()[:2])
        np.testing.assert_allclose(normals, ((0., 0.), (-3., 0.), (3., .1), (0., 0.)), atol=1.e-9)
        positions = [((-11., 1.), (0., 0.), 8.), ((-3., 1.), (-3., 0.), 2.),
                     ((3., 1.), (3., .1), 1.4), ((11., 1.), (0., 0.), 8.)]
        for (src, center, radius), (_, edge) in zip(positions, group.edges[::2], strict=True):
            vector = np.array(src) - center
            result = np.array(center) + radius * vector / np.linalg.norm(vector)
            self.assertLess(edge.distance_to(cad.Vertex(*result, 0.)), 3.e-8)

    def test_rational_spline_and_native_circle_follow_only_their_own_openings(self):
        support = disk()
        spline = source_cv(((-7., .95), (0., 1.1), (7., .95)), (1., 1.15, 1.))
        curved = nearest_spline_on_pierced_polygon(spline, support, eccentric=True)
        self.assertEqual(curved.topology, ((False, ('BEZIER', 'CIRCLE', 'BEZIER', 'CIRCLE', 'BEZIER')),))
        circle = cad.Edge.make_circle(1.4, plane=cad.Plane(origin=(3., -.25, 4.)))
        conic = nearest_conic_on_pierced_polygon(circle, support, eccentric=True)
        self.assertTrue(conic.topology[0][0])
        self.assertEqual(conic.topology[0][1].count('CIRCLE'), 3)
        self.assertTrue(all(support.distance_to(cad.Vertex(edge.position_at(.43))) < 1.e-7 for _, edge in conic.edges))

    def test_center_ambiguity_and_touch_remain_distinct_from_annular_projection(self):
        single = disk(single=True)
        self.assertTrue(has_eccentric_planar_openings(single))
        concentric = cad.Face(rim(8.), [rim(2.)])
        self.assertFalse(has_eccentric_planar_openings(concentric))
        with self.assertRaisesRegex(ValueError, 'center is not unique'):
            nearest_segment_on_pierced_polygon(cad.Edge.make_line((-7., 0., 4.), (0., 0., 4.)),
                                              single, eccentric=True)
        with self.assertRaisesRegex(ValueError, 'separated'):
            EccentricDisk.from_face(cad.Face(rim(8.), [rim(2., -6.)]))


class EccentricPlanarHistoryTest(unittest.TestCase):
    def test_named_links_select_distinct_eccentric_backend_for_all_native_source_families(self):
        for kind, expected in (('line', ECCENTRIC_SEGMENT_CLOSEST), ('circle', ECCENTRIC_CONIC_CLOSEST),
                               ('spline', ECCENTRIC_SPLINE_CLOSEST)):
            graph, _, patch, _, source = disk_model(kind)
            with self.subTest(kind=kind):
                link, geometry = make_link(graph, source, patch)
                self.assertEqual(link['direction_mode'], expected)
                self.assertGreaterEqual(len(geometry.edges), 3)
                again, _ = make_link(graph, source, patch, preserve_eccentric_planar=expected, link_id=link['id'])
                self.assertEqual(again, link)

    def test_single_offset_opening_does_not_fall_back_to_concentric_annulus(self):
        graph, _, patch, _, source = disk_model('line', single=True)
        link, geometry = make_link(graph, source, patch)
        self.assertEqual(link['direction_mode'], ECCENTRIC_SEGMENT_CLOSEST)
        self.assertEqual(len(geometry.edges), 3)

    def test_same_native_types_on_a_different_hole_do_not_rebind_the_original_link(self):
        graph, _, patch, _, source = disk_model('line')
        graph.edit(source.id, parameters={'points': {'a': [-6., 1.], 'b': [-.5, 1.]},
                                          'entities': [{'type': 'line', 'points': ['a', 'b']}]})
        old, _ = make_link(graph, source, patch)
        self.assertEqual(old['section_topology'], [{'closed': False, 'types': ['LINE', 'CIRCLE', 'LINE']}])
        self.assertEqual(old['section_roles'], ['projected', 'opening:-375000:0', 'projected'])
        graph.set_parameters({'boreRadius': '1.8 mm', 'secondBore': '1.4 mm'})
        live = rebuild_surface_projection(old, graph.results[source.id], graph.results[patch.id], None)
        self.assertAlmostEqual(BRepAdaptor_Curve(live.edges[1][1].wrapped).Circle().Radius(), 1.8)
        graph.edit(source.id, parameters={'points': {'a': [.2, 1.], 'b': [6., 1.]},
                                          'entities': [{'type': 'line', 'points': ['a', 'b']}]})
        current, _ = make_link(graph, source, patch)
        self.assertEqual(current['section_topology'], old['section_topology'])
        self.assertNotEqual(current['section_roles'], old['section_roles'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'different circular boundary'):
            rebuild_surface_projection(old, graph.results[source.id], graph.results[patch.id], None)

    def test_rejects_malformed_native_boundary_roles(self):
        from UI.model.project_to_surface import validate_surface_projection
        graph, _, patch, _, source = disk_model('line', single=True)
        link, _ = make_link(graph, source, patch)
        self.assertEqual(link['section_roles'], ['projected', 'opening:-375000:0', 'projected'])
        for bad in ([], ['projected'], ['outer', 'opening:-375000:0', 'projected'],
                    ['projected', 'opening:009:+0', 'projected'],
                    ['projected', 'opening:2000000:0', 'projected']):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'boundary roles'):
                validate_surface_projection({**link, 'section_roles': bad})

    def test_archive_version_tracks_two_holes_and_their_loss(self):
        graph, base, patch, upper, source = disk_model('line')
        link, _ = make_link(graph, source, patch)
        receiver = Feature.create('Stored eccentric link', 'planar_sketch',
                                  {'points': {}, 'entities': [], 'links': [link]}, upper.id)
        built = graph.inserting(len(graph.features), [receiver])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Exact eccentric native links.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], ECCENTRIC_PLANAR_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.edit(base.id, parameters={'origin': [0., 0., -3.]})
            names = tuple(name for name, _ in built.results[receiver.id].linked_edges)
            self.assertEqual(tuple(name for name, _ in loaded.results[receiver.id].linked_edges), names)
            self.assertTrue(all(abs(edge.center().Z + 3.) < 1.e-7 for _, edge in loaded.results[receiver.id].linked_edges))
            loaded.set_parameters({'boreRadius': '.4 mm', 'secondBore': '.4 mm'})
            with self.assertRaises(SurfaceProjectionReferenceLost):
                rebuild_surface_projection(link, loaded.results[source.id], loaded.results[patch.id], None)
            self.assertEqual(set(loaded.results[receiver.id].unresolved_section_curves), set(names))
