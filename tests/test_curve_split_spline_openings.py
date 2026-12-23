"""Model and archive evidence for directed spline/line cuts around known holes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_iso_vector import CONIC_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_ARCHIVE, CURVES_SPLINE_OPENINGS_SPLIT
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, review_split_face_groups
from test_conic_spline_split_face import conic_row, exact_integrated_volume
from test_conic_spline_vector_projection import ellipse_features
from test_sheet_base_flange import archive_version
from test_spline_iso_vector import patch
from test_spline_projection_openings import with_openings
from test_weighted_spline_projection import weighted_patch
from test_zz_split_face_projected_edges import start_line


def opened_curve_split_fixture(weighted=True):
    target = with_openings(weighted_patch(knots=True) if weighted else patch(False))
    graph, root, plane, _, index = ellipse_features(target)
    line = start_line(plane, [(1.8, 3.68), (4.2, 3.71)])
    spline = Feature.create('Quadratic weighted cut', 'planar_sketch', {
        'entities': [{'type': 'nurbs', 'degree': 2, 'knots': [0.]*3 + [1.]*3,
                      'points': ['a', 'b', 'c'], 'weights': [1., 1.65, .9]}],
        'points': {'a': [1.8, 2.45], 'b': [2.83, 2.59], 'c': [4.2, 2.45]}}, plane.id)
    graph = graph.inserting(len(graph.features), [line, spline])
    recipe = conic_row(graph, root, line, index, 'weighted' if weighted else 'affine')
    recipe[CURVES_SPLINE_OPENINGS_SPLIT] = recipe.pop(CONIC_SPLINE_SPLIT)
    recipe['tools'] += [{'kind': 'sketch', 'feature_id': spline.id}]
    return graph, root, line, spline, index, Feature.create('Lines and splines around openings', 'split_face', recipe, root.id)


class ExactCurveSplitSplineOpeningsTest(unittest.TestCase):
    def test_native_rational_and_line_cut_on_one_face_keep_original_two_apertures(self):
        for weighted in (False, True):
            with self.subTest(weighted=weighted):
                graph, root, _, _, face, split = opened_curve_split_fixture(weighted)
                prior = graph.latest_solid
                body, seams = review_split_face_groups(prior, root.id, graph.body_names[root.id],
                                                        [split.parameters], graph.results, draft=True)
                self.assertEqual(len(seams), 2)
                self.assertTrue(all(not seam.is_closed and seam.is_valid for seam in seams))
                self.assertTrue(body.is_valid)
                self.assertEqual(len(body.faces()), len(prior.faces()) + 2)
                self.assertEqual(sum(len(face.inner_wires()) for face in body.faces()), 4)
                self.assertAlmostEqual(exact_integrated_volume(body), exact_integrated_volume(prior), places=6)
                with TemporaryDirectory() as loc:
                    built = graph.inserting(len(graph.features), [split])
                    path = Path(loc, 'opened-curve-cut.fcad')
                    save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
                    self.assertEqual(archive_version(path), CURVES_SPLINE_OPENINGS_ARCHIVE)
                    loaded = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(loaded.feature_step(split.id), split)
                    self.assertEqual(len(loaded.latest_solid.faces()), len(body.faces()))
                    self.assertEqual(len(prior.faces()[face].inner_wires()), 2)

    def test_edit_that_moves_a_curve_into_an_opening_does_not_replace_previous_geometry(self):
        graph, _, _, spline, _, split = opened_curve_split_fixture()
        built = graph.inserting(len(graph.features), [split])
        settings = built.to_data()
        unsafe = {**spline.parameters, 'points': {**spline.parameters['points'], 'b': [2.96, 3.3]}}
        with self.assertRaisesRegex(ValueError, 'clear of a spline face opening'):
            built.edit(spline.id, parameters=unsafe)
        self.assertEqual(built.to_data(), settings)
        self.assertTrue(built.latest_solid.is_valid)

    def test_invalid_chart_and_duplicate_target_groups_do_not_publish_partial_results(self):
        graph, root, _, _, _, split = opened_curve_split_fixture()
        before = graph.latest_solid
        invalid = (
            ({**split.parameters, CURVES_SPLINE_OPENINGS_SPLIT: None}, 'Invalid reviewed'),
            ({**split.parameters, CURVES_SPLINE_OPENINGS_SPLIT: 'affine'}, 'constant spline weights'),
            ({**split.parameters, CONIC_SPLINE_SPLIT: 'weighted_openings'}, 'without other projection options'),
        )
        for params, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_split_face_groups(before, root.id, graph.body_names[root.id], [params], graph.results, draft=True)
        duplicate = Feature.create('Duplicate group', 'split_face', {
            SPLIT_FACE_GROUPS: [split.parameters, split.parameters]}, root.id)
        with self.assertRaisesRegex(ValueError, 'only one split group'):
            graph.inserting(len(graph.features), [duplicate])
        self.assertIs(graph.latest_solid, before)
