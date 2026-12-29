"""The aligned weighted recipe pins simultaneous original knot advancement."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.exact_paired_reversing_sketch_section import (
    AlignedReversingKnotRequired, EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE,
    EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
)
from UI.model.exact_piecewise_projective_sketch_section import (
    GUIDE_STATION_LAWS, exact_piecewise_projective_sketch_intersection, valid_piecewise_projective_witness,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_multi_reversing_sketch_section import two_spans
from test_exact_piecewise_projective_sketch_links import weighted_parameters, weighted_piecewise_scene
from test_exact_piecewise_projective_sketch_section import mixed_guide


def aligned_weighted_scene():
    graph, driver, guide, receiver = weighted_piecewise_scene()
    graph.edit(guide.id, parameters=weighted_parameters(knot=0.))
    return graph, driver, guide, receiver


def exact(driver, guide, *, aligned=True):
    return exact_piecewise_projective_sketch_intersection(
        driver, (0., 0., 1.), guide, (0., -1., 0.), aligned_knots=aligned)


class AlignedProjectiveSketchSectionTest(TestCase):
    def test_exact_common_knot_advances_both_owners_in_one_event(self):
        driver, guide = two_spans(), mixed_guide(knot=0.)
        result = exact(driver, guide)
        roles, topology, laws = result.witness()
        self.assertTrue(valid_piecewise_projective_witness(roles, topology, laws, aligned_knots=True))
        self.assertFalse(valid_piecewise_projective_witness(roles, topology, laws))
        self.assertEqual(laws, ['affine', 'projective'])
        branch, = [branch for branch in result.branches if ((1, 1), (2, 2)) == branch.spans]
        knot = branch.pieces[0].position_at(1.)
        self.assertAlmostEqual(knot.X, 0., places=8)
        self.assertAlmostEqual(knot.Y, 4., places=8)
        self.assertAlmostEqual(knot.Z, 4., places=8)
        self.assertLess((knot - branch.pieces[1].position_at(0.)).length, 1.e-8)
        reversed_result = exact(driver, guide.reversed())
        self.assertEqual(reversed_result.guide_laws, ('projective', 'affine'))
        self.assertTrue(any(((1, 2), (2, 1)) == branch.spans for branch in reversed_result.branches))
        with self.assertRaises(AlignedReversingKnotRequired):
            exact(driver, guide, aligned=False)

    def test_nearby_and_tangent_knots_never_count_as_aligned(self):
        for separation in (1.e-7, .03):
            with self.subTest(separation=separation), self.assertRaises(ValueError):
                exact(two_spans(), mixed_guide(knot=separation))
        with self.assertRaisesRegex(ValueError, 'two-sided transverse crossing'):
            exact(two_spans(outgoing_x=-4.), mixed_guide(knot=0.))

    def test_archive_pins_shared_knot_and_retains_exact_cache_after_decoincidence(self):
        graph, driver, guide, receiver = aligned_weighted_scene()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION)
        self.assertEqual(link[GUIDE_STATION_LAWS], ['affine', 'projective'])
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection({**link, 'direction_mode': EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('aligned.fcad', 'ordinary.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(
                version=EXACT_ALIGNED_PROJECTIVE_SKETCH_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            replay = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertFalse(replay.link_issues)
        replay.edit(guide.id, parameters=weighted_parameters(knot=.075))
        self.assertIn(link['id'], replay.link_issues[receiver.id])
        cached = replay.results[receiver.id].linked_edges
        for (want, old_edge), (have, retained) in zip(geometry.edges, cached, strict=True):
            self.assertEqual(want, have)
            self.assertAlmostEqual(old_edge.length, retained.length, places=8)
        fresh, _ = linked_recipe(replay, driver, guide)
        self.assertEqual(fresh['direction_mode'], EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION)
        replay.edit(guide.id, parameters=weighted_parameters(knot=0., b=1.72))
        self.assertFalse(replay.link_issues)
