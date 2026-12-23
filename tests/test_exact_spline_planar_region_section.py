"""Finite concave/holed planar cutters keep only certified spline branches."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_spline_plane_section import (
    EXACT_AFFINE_REGION_FACE_PAIR, EXACT_WEIGHTED_REGION_FACE_PAIR, EXACT_SPLINE_FACE_PAIR_ARCHIVE,
    EXACT_SPLINE_REGION_PAIR_ARCHIVE, exact_plane_spline_face_pair,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
from test_spline_iso_vector import patch
from test_spline_projection_openings import with_openings
from test_weighted_spline_projection import weighted_patch
from test_exact_opened_spline_section import _WINDOWS
from test_exact_spline_plane_section import finite_plane


def holed_concave_cutter(*, hole=True, level=1.76):
    outer = cad.Wire.make_polygon([
        (0., 3., -1.), (2.65, 3., -1.), (2.65, 3., 2.05), (3.35, 3., 2.05),
        (3.35, 3., -1.), (6., 3., -1.), (6., 3., 4.), (0., 3., 4.),
    ], close=True)
    windows = []
    if hole:
        windows.append(cad.Wire.make_polygon([
            (3.8, 3., level), (4.05, 3., level), (4.05, 3., 2.25), (3.8, 3., 2.25),
        ], close=True))
    return cad.Face(outer, windows)


def exact_region_fixture(*, weighted=True, convex=False):
    target = with_openings(weighted_patch(knots=True) if weighted else patch(False), _WINDOWS)
    first = _frozen(cad.Solid.extrude(target, (0., 0., -3.)))
    cutter = finite_plane() if convex else holed_concave_cutter(level=1.76 if weighted else .50)
    second = _frozen(cad.Solid.extrude(cutter, (0., .6, 0.)))
    datum = Feature.create('Section sketch frame', 'datum_plane', {'origin': [0., 0., 7.]})
    dest = Feature.create('Native region pair results', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([first, second, datum, dest])
    faces = graph.results[first.id].faces()
    cap = max((i for i, face in enumerate(faces) if face.geom_type == target.geom_type), key=lambda i: faces[i].center().Z)
    blade = next(i for i, face in enumerate(graph.results[second.id].faces())
                 if face.geom_type == cad.GeomType.PLANE and abs(face.center().Y - 3.) < 1.e-9)
    return graph, first, second, dest, cap, blade


class PlanarRegionSectionTest(unittest.TestCase):
    def assert_ranges(self, parts, expected):
        self.assertEqual(len(parts), len(expected))
        intervals = sorted(tuple(sorted((edge.position_at(0.).X, edge.position_at(1.).X))) for edge in parts)
        for actual, wanted in zip(intervals, expected, strict=True):
            for x, y in zip(actual, wanted, strict=True):
                self.assertAlmostEqual(x, y, places=7)

    def test_spline_and_planar_openings_each_remove_their_own_exact_intervals(self):
        for weighted, native in ((False, patch(True)), (True, weighted_patch(knots=True))):
            with self.subTest(weighted=weighted):
                top = with_openings(native, _WINDOWS)
                cutter = holed_concave_cutter(level=1.76 if weighted else .5)
                parts = exact_plane_spline_face_pair(top, cutter, weighted=weighted, planar_region=True)
                self.assert_ranges(parts, ((1.8, 2.4), (2.64, 2.65), (3.35, 3.36),
                                           (3.72, 3.8), (4.05, 4.2)))
                for edge in parts:
                    self.assertTrue(edge.is_valid)
                    for i in range(13):
                        point = cad.Vertex(*edge.position_at(i / 12.))
                        self.assertLess(point.distance_to(top), 2.e-7)
                        self.assertLess(point.distance_to(cutter), 2.e-7)

    def test_nonconvex_region_does_not_consume_curve_on_its_finite_notch_extensions(self):
        cutter = holed_concave_cutter(hole=False)
        surface = weighted_patch()
        parts = exact_plane_spline_face_pair(surface, cutter, weighted=True, planar_region=True)
        self.assert_ranges(parts, ((1.8, 2.65), (3.35, 4.2)))
        with self.assertRaisesRegex(ValueError, 'convex planar cutter'):
            exact_plane_spline_face_pair(surface, cutter, weighted=True)
        curved = cad.Face(cad.Wire.make_circle(
            4., cad.Plane(origin=(3., 3., 1.5), x_dir=(1., 0., 0.), z_dir=(0., -1., 0.))))
        with self.assertRaisesRegex(ValueError, 'straight native edges'):
            exact_plane_spline_face_pair(surface, curved, weighted=True, planar_region=True)

    def test_region_recipe_is_pinned_and_archive_cannot_replay_as_convex_only(self):
        for weighted, mode in ((False, EXACT_AFFINE_REGION_FACE_PAIR), (True, EXACT_WEIGHTED_REGION_FACE_PAIR)):
            with self.subTest(mode=mode), TemporaryDirectory() as loc:
                graph, first, second, dest, cap, blade = exact_region_fixture(weighted=weighted)
                args = (first.id, graph.results[first.id], graph.body_names[first.id], cap,
                        second.id, graph.results[second.id], graph.body_names[second.id], blade)
                link, preview = make_face_pair_intersection(*args, exact_spline=True)
                self.assertEqual(link['direction_mode'], mode)
                self.assertEqual(len(preview.edges), 5)
                graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
                file, downgrade = Path(loc, 'exact-planar-region.fcad'), Path(loc, 'convex-header.fcad')
                save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
                with ZipFile(file) as original, ZipFile(downgrade, 'w') as archive:
                    manifest = json.loads(original.read('manifest.json'))
                    self.assertEqual(manifest['version'], EXACT_SPLINE_REGION_PAIR_ARCHIVE)
                    manifest['version'] = EXACT_SPLINE_FACE_PAIR_ARCHIVE
                    for member in original.namelist():
                        archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
                with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                    load_snapshot(downgrade)
                loaded = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(dest.id).parameters['links'][0]['direction_mode'], mode)
                self.assertEqual(tuple(name for name, _ in loaded.results[dest.id].linked_edges),
                                 tuple(name for name, _ in preview.edges))
        graph, first, second, _, cap, blade = exact_region_fixture()
        from UI.model.exact_spline_plane_section import EXACT_WEIGHTED_FACE_PAIR
        with self.assertRaisesRegex(ValueError, 'convex planar cutter'):
            make_face_pair_intersection(first.id, graph.results[first.id], graph.body_names[first.id], cap,
                                        second.id, graph.results[second.id], graph.body_names[second.id], blade,
                                        exact_spline=True, preserve_exact_pair=EXACT_WEIGHTED_FACE_PAIR)


class ExactPairPickerRoleTest(unittest.TestCase):
    def test_picker_does_not_substitute_constant_weights_for_pinned_weighted_support(self):
        from UI.model.exact_spline_plane_section import roles_can_pair, section_support_role, section_support_roles

        flat, affine, weighted = finite_plane(), patch(False), weighted_patch(knots=True)
        cylinder = next(face for face in cad.Solid.make_cylinder(2., 4.).faces()
                        if face.geom_type == cad.GeomType.CYLINDER)
        self.assertEqual(section_support_roles((flat, affine, cylinder), EXACT_WEIGHTED_REGION_FACE_PAIR), {'plane'})
        self.assertEqual(section_support_roles((weighted, affine, cylinder), EXACT_WEIGHTED_REGION_FACE_PAIR), {'spline'})
        self.assertIsNone(section_support_role(weighted, EXACT_AFFINE_REGION_FACE_PAIR))
        self.assertEqual(section_support_role(affine, EXACT_AFFINE_REGION_FACE_PAIR), 'spline')
        self.assertTrue(roles_can_pair({'plane'}, {'spline'}))
        self.assertFalse(roles_can_pair({'spline'}, {'spline'}))
        self.assertFalse(roles_can_pair({'plane'}, {'plane'}))
