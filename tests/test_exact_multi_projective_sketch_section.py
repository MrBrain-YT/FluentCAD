"""One projective guide and a reversing multispan driver retain exact branch ownership."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_multi_reversing_sketch_section import (
    EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE, EXACT_MULTI_PROJECTIVE_SKETCH_SECTION,
    EXACT_MULTI_REVERSING_SKETCH_SECTION, exact_multi_projective_sketch_intersection,
    exact_multi_reversing_sketch_intersection, multi_reversing_sketch_witness,
)
from UI.model.parallel_sweep_native import _spans
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_multi_reversing_sketch_section import linked_multi_driver, two_spans
from test_exact_piecewise_projective_sketch_section import mixed_guide
from test_exact_projective_reversing_sketch_links import guide_parameters
from test_exact_projective_reversing_sketch_section import projective_guide


DRIVER_NORMAL, GUIDE_NORMAL = (0., 0., 1.), (0., -1., 0.)


def spatial(driver, guide, first=DRIVER_NORMAL, second=GUIDE_NORMAL):
    return exact_multi_projective_sketch_intersection(driver, first, guide, second)


def linked_design():
    graph, driver, guide, receiver = linked_multi_driver()
    graph.edit(guide.id, parameters=guide_parameters())
    return graph, driver, guide, receiver


class ExactMultiProjectiveSketchTest(TestCase):
    def assert_feet(self, driver, guide, branches):
        native = tuple(span.edge() for span in _spans((driver,)))
        for branch in branches:
            for index, (span, piece) in enumerate(zip(branch.driver_spans, branch.pieces, strict=True)):
                self.assertEqual(piece.geom_type, cad.GeomType.BEZIER)
                for parameter in (0., .19, .45, .73, 1.):
                    x, y, z = piece.position_at(parameter)
                    self.assertLess(native[span-1].distance_to(cad.Vertex(x, y, 0.)), 1.e-7)
                    self.assertLess(guide.distance_to(cad.Vertex(x, 0., z)), 1.e-7)
                if index:
                    self.assertLess((piece.position_at(0.) - branch.pieces[index-1].position_at(1.)).length, 1.e-7)

    def test_exact_native_feet_across_original_driver_knot_in_both_guide_directions(self):
        driver = two_spans()
        for growth in (.65, 1.65, 2.65):
            guide = projective_guide(growth)
            branches = spatial(driver, guide)
            self.assert_feet(driver, guide, branches)
            joined, = [branch for branch in branches if len(branch.pieces) > 1]
            self.assertEqual(joined.driver_spans, (1, 2))
            self.assertAlmostEqual(joined.pieces[0].position_at(1.).Y, 4., places=8)
            roles, topology = multi_reversing_sketch_witness(branches)
            self.assertIn('|1,2/2', joined.role)
            opposite = guide.reversed()
            reversed_branches = spatial(driver, opposite)
            self.assert_feet(driver, opposite, reversed_branches)
            reverse_roles, reverse_topology = multi_reversing_sketch_witness(reversed_branches)
            self.assertNotEqual(reverse_roles, roles)
            self.assertEqual(reverse_topology, topology)
            self.assertEqual(multi_reversing_sketch_witness(spatial(driver, guide, (0., 0., -1.))),
                             (roles, topology))

    def test_affine_recipe_stays_separate_and_uncertified_guide_fails_closed(self):
        driver = two_spans()
        with self.assertRaisesRegex(ValueError, 'affine common-station'):
            exact_multi_reversing_sketch_intersection(driver, DRIVER_NORMAL, projective_guide(), GUIDE_NORMAL)
        for guide in (projective_guide(1.), projective_guide(1.65, .004)):
            with self.subTest(guide=guide), self.assertRaisesRegex(ValueError, 'certified projective'):
                spatial(driver, guide)
        with self.assertRaisesRegex(ValueError, 'one native affine'):
            spatial(driver, mixed_guide())
        with self.assertRaisesRegex(ValueError, 'original driver knot'):
            spatial(two_spans(knot_x=-.5), projective_guide())


class ExactMultiProjectiveSketchLinkTest(TestCase):
    def test_named_archive_and_cache_remain_on_the_exact_authored_mode(self):
        graph, driver, guide, receiver = linked_design()
        link, review = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_MULTI_PROJECTIVE_SKETCH_SECTION)
        original_names = tuple(name for name, _ in review.edges)
        self.assertTrue(any(role.endswith('|1,2/2') for role in link['section_roles']))
        forged = deepcopy(link)
        index = next(i for i, role in enumerate(link['section_roles']) if role.endswith('|1,2/2'))
        forged['section_roles'][index] = forged['section_roles'][index].replace('|1,2/2', '|2,1/2')
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection(forged)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            fresh, old = (Path(work) / name for name in ('native.fcad', 'old.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE)
            rewrite_manifest(fresh, old, lambda value: value.update(version=EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertFalse(loaded.link_issues)
        self.assertEqual(tuple(name for name, _ in loaded.results[receiver.id].linked_edges), original_names)
        loaded.edit(guide.id, parameters=guide_parameters(1.42, shift=.03))
        shifted = loaded.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(loaded, receiver.id))
        self.assertEqual(tuple(name for name, _ in shifted), original_names)
        self.assertGreater((shifted[0][1].position_at(0.) - review.edges[0][1].position_at(0.)).length, .02)
        for altered in (guide_parameters(1.), guide_parameters(1.42, shift=.03, perturbation=.004)):
            loaded.edit(guide.id, parameters=altered)
            self.assertIn(link['id'], loaded.link_issues[receiver.id])
            cached = loaded.results[receiver.id].linked_edges
            self.assertEqual(tuple(name for name, _ in cached), original_names)
            for (_, exact), (_, frozen) in zip(shifted, cached, strict=True):
                self.assertLess((exact.position_at(.6) - frozen.position_at(.6)).length, 1.e-7)
        loaded.edit(guide.id, parameters=guide_parameters(1.42, shift=.03))
        self.assertFalse(lost_projections(loaded, receiver.id))

    def test_saved_multi_affine_mode_does_not_promote_and_projective_cannot_relink_to_affine(self):
        graph, driver, guide, _ = linked_design()
        with self.assertRaisesRegex(ValueError, 'affine common-station'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_MULTI_REVERSING_SKETCH_SECTION)
        graph.edit(guide.id, parameters=guide_parameters(1.))
        with self.assertRaisesRegex(ValueError, 'certified projective'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_MULTI_PROJECTIVE_SKETCH_SECTION)
        link, _ = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_MULTI_REVERSING_SKETCH_SECTION)
