"""Closed conic cuts on distinct certified spline charts, reviewed atomically."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_iso_vector import CONIC_SPLINE_SPLIT, CONIC_SPLINE_SPLIT_ARCHIVE, WEIGHTED_SPLINE_SPLIT
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, review_split_face_groups
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from test_conic_spline_vector_projection import ellipse_features
from test_round_face_modifications import _frozen, _brep
from test_spline_iso_vector import patch, target_ref
from test_weighted_spline_projection import weighted_patch
from test_zz_split_face_projected_edges import centered_circle, start_line


def conic_row(graph, root, source, index, mode):
    return {'faces': [target_ref(graph, root, index)], 'tools': [{'kind': 'sketch', 'feature_id': source.id}],
            'split_projection': 'vector', 'split_reverse_vector': True, 'split_axis': {'kind': 'world', 'axis': 'Z'},
            EXACT_SPLIT_PROJECTION: True, CONIC_SPLINE_SPLIT: mode}


def conic_split_fixture():
    graph, root, plane, source, index = ellipse_features(weighted_patch(knots=True))
    recipe = conic_row(graph, root, source, index, 'weighted')
    return graph, root, source, index, Feature.create('Split on closed ellipse', 'split_face', recipe, root.id)


def paired_fixture():
    weighted = cad.Solid.extrude(weighted_patch(knots=True), (0., 0., -3.))
    constant = cad.Solid.extrude(patch(False), (0., 0., -3.)).moved(cad.Location((8., 0., 0.)))
    root = _frozen(weighted, constant)
    plane = Feature.create('Tool plane', 'datum_plane', {'origin': [0., 0., 5.]})
    circle = centered_circle(plane, [3., 3.], .47)
    ellipse = Feature.create('Second elliptical region', 'planar_sketch',
        {'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': .6, 'radius_y': .36, 'rotation': 30.}],
         'points': {'o': [11., 3.]}}, plane.id)
    line = start_line(plane, [(2., 2.), (4., 4.)])
    graph = FeatureGraph([root, plane, circle, ellipse, line])
    shape = graph.latest_solid
    caps = [max((i for i, face in enumerate(shape.faces()) if face.geom_type == kind),
                key=lambda i: shape.faces()[i].center().Z)
            for kind in (cad.GeomType.BSPLINE, cad.GeomType.BEZIER)]
    rows = (conic_row(graph, root, circle, caps[0], 'weighted'), conic_row(graph, root, ellipse, caps[1], 'affine'))
    return graph, root, circle, line, rows


def exact_integrated_volume(shape):
    info = GProp_GProps()
    estimated_error = BRepGProp.VolumePropertiesGK_s(shape.wrapped, info, 1.e-10, True, True)
    if estimated_error < 0.:
        raise AssertionError('Could not independently integrate the trimmed solid.')
    return info.Mass()


class ConicSplineSplitTest(unittest.TestCase):
    def test_grouped_weighted_circle_affine_ellipse_preserve_native_holes_and_solids(self):
        graph, root, _, _, rows = paired_fixture()
        before = graph.latest_solid
        result, seams = review_split_face_groups(before, root.id, graph.body_names[root.id], rows, graph.results)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 2)
        self.assertEqual(len(seams), 2)
        self.assertTrue(all(edge.is_closed for edge in seams))
        self.assertEqual(len(result.faces()), len(before.faces()) + 2)
        self.assertEqual(sum(len(face.inner_wires()) for face in result.faces()), 2)
        self.assertAlmostEqual(exact_integrated_volume(result), 2. * (4.2 - 1.8)**2 * 3., places=6)
        for seam in seams:
            dominant_x = seam.position_at(.2).X
            shared = [face for face in result.faces() if any(
                all(candidate.distance_to(cad.Vertex(*seam.position_at(f))) < 2.e-7 for f in (0., .18, .4, .74))
                for candidate in face.edges())]
            self.assertEqual(len(shared), 2)
            kind = cad.GeomType.BSPLINE if dominant_x < 8. else cad.GeomType.BEZIER
            self.assertTrue(all(face.geom_type == kind for face in shared))

    def test_bad_second_group_is_atomic_and_wrong_chart_cannot_fallback(self):
        graph, root, _, line, (a, b) = paired_fixture()
        before = graph.latest_solid
        before_brep = _brep(before)
        candidates = (
            ({**b, CONIC_SPLINE_SPLIT: True}, 'Invalid reviewed'),
            ({**b, CONIC_SPLINE_SPLIT: 'weighted'}, 'weighted'),
            ({**b, WEIGHTED_SPLINE_SPLIT: True}, 'without other projection options'),
            ({k: v for k, v in b.items() if k != 'split_reverse_vector'}, 'first-forward'),
            ({**b, 'tools': [{'kind': 'sketch', 'feature_id': line.id}]}, 'native circular or elliptical'),
        )
        for botched, message in candidates:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_split_face_groups(before, root.id, graph.body_names[root.id], (a, botched), graph.results)
        self.assertIs(graph.latest_solid, before)
        self.assertEqual(_brep(graph.latest_solid), before_brep)

    def test_grouped_conic_split_reloads_reopens_and_rejects_archive_downgrade(self):
        graph, root, _, _, rows = paired_fixture()
        split = Feature.create('Reviewed conic cuts', 'split_face', {SPLIT_FACE_GROUPS: list(rows)}, root.id)
        built = graph.inserting(len(graph.features), [split])
        with TemporaryDirectory() as loc:
            file, downgrade = Path(loc, 'conic-split.fcad'), Path(loc, 'older-header.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as original, ZipFile(downgrade, 'w') as archive:
                manifest = json.loads(original.read('manifest.json'))
                self.assertEqual(manifest['version'], CONIC_SPLINE_SPLIT_ARCHIVE)
                manifest['version'] -= 1
                for member in original.namelist():
                    archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
            with self.assertRaisesRegex(ValueError, 'conic spline Split Face archive'):
                load_snapshot(downgrade)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(split.id), split)
            self.assertEqual(len(loaded.latest_solid.faces()), len(built.latest_solid.faces()))
            self.assertAlmostEqual(exact_integrated_volume(loaded.latest_solid),
                                   exact_integrated_volume(built.latest_solid), places=6)


def opened_conic_split_fixture():
    from test_spline_projection_openings import with_openings

    graph, root, _, source, index = ellipse_features(with_openings(weighted_patch(knots=True)))
    recipe = conic_row(graph, root, source, index, 'weighted_openings')
    return graph, root, source, index, Feature.create('Split around an original opening', 'split_face', recipe, root.id)


class OpenedConicSplitTest(unittest.TestCase):
    def test_exact_conic_surrounds_one_hole_leaves_other_outside_and_preserves_volume(self):
        graph, root, _, index, split = opened_conic_split_fixture()
        before = graph.latest_solid
        body, (seam,) = review_split_face_groups(before, root.id, graph.body_names[root.id],
                                                [split.parameters], graph.results, draft=True)
        self.assertTrue(body.is_valid)
        self.assertTrue(seam.is_closed)
        self.assertEqual(len(body.faces()), len(before.faces()) + 1)
        original = before.faces()[index]
        self.assertEqual(len(original.inner_wires()), 2)
        new_faces = [face for face in body.faces() if face.geom_type == original.geom_type
                     and all(face.distance_to(cad.Vertex(*seam.position_at(f))) < 2.e-7 for f in (0., .3, .7))]
        self.assertEqual(sorted(len(face.inner_wires()) for face in new_faces), [1, 2])
        self.assertAlmostEqual(exact_integrated_volume(body), exact_integrated_volume(before), places=6)

    def test_conic_cannot_change_existing_openings_on_edit_or_legacy_replay(self):
        graph, root, source, _, split = opened_conic_split_fixture()
        before = graph.latest_solid
        built = graph.inserting(len(graph.features), [split])
        result_before = built.to_data()
        rejected = {**source.parameters, 'points': {'o': [3.38, 3.]}}
        with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
            built.edit(source.id, parameters=rejected)
        self.assertEqual(built.to_data(), result_before)
        obsolete = {**split.parameters, CONIC_SPLINE_SPLIT: 'weighted'}
        with self.assertRaisesRegex(ValueError, 'rectangular trim'):
            review_split_face_groups(before, root.id, graph.body_names[root.id], [obsolete], graph.results, draft=True)

    def test_opening_aware_conic_split_archives_with_both_chart_and_topology_pinned(self):
        from UI.model.spline_iso_vector import CONIC_SPLINE_OPENINGS_ARCHIVE

        graph, root, _, _, split = opened_conic_split_fixture()
        built = graph.inserting(len(graph.features), [split])
        with TemporaryDirectory() as loc:
            file, downgrade = Path(loc, 'opening-aware-split.fcad'), Path(loc, 'older-header.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as original, ZipFile(downgrade, 'w') as archive:
                manifest = json.loads(original.read('manifest.json'))
                self.assertEqual(manifest['version'], CONIC_SPLINE_OPENINGS_ARCHIVE)
                manifest['version'] = CONIC_SPLINE_SPLIT_ARCHIVE
                for member in original.namelist():
                    archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
            with self.assertRaisesRegex(ValueError, 'opening-aware conic Split Face archive'):
                load_snapshot(downgrade)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(restored.feature_step(split.id), split)
            self.assertAlmostEqual(exact_integrated_volume(restored.latest_solid),
                                   exact_integrated_volume(graph.latest_solid), places=6)
