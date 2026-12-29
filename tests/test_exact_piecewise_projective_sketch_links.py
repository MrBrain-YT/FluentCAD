"""Saved weighted knot paths keep the station law of each original guide span."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.exact_paired_reversing_sketch_section import (
    EXACT_PAIRED_REVERSING_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE,
    EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
)
from UI.model.exact_piecewise_projective_sketch_section import GUIDE_STATION_LAWS
from UI.model.project_to_surface import validate_surface_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_paired_reversing_sketch_section import guide_parameters, linked_paired_sources


def weighted_parameters(*, a=1., b=1.55, knot=.15):
    params = guide_parameters(knot)
    params['entities'][0]['weights'] = [1., a, a*a, a*a*b, a*a*b*b]
    return params


def weighted_piecewise_scene():
    graph, driver, guide, receiver = linked_paired_sources()
    graph.edit(guide.id, parameters=weighted_parameters())
    return graph, driver, guide, receiver


class PiecewiseProjectiveSketchLinksTest(TestCase):
    def test_equal_locus_with_swapped_law_ownership_does_not_relink_silently(self):
        graph, driver, guide, receiver = weighted_piecewise_scene()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION)
        self.assertEqual(link[GUIDE_STATION_LAWS], ['affine', 'projective'])
        keys = [key for key, _ in geometry.edges]
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(guide.id, parameters=weighted_parameters(b=1.48))
        self.assertFalse(graph.link_issues)
        self.assertEqual([key for key, _ in graph.results[receiver.id].linked_edges], keys)
        graph.edit(guide.id, parameters=weighted_parameters(a=1.5, b=1.))
        self.assertIn(link['id'], graph.link_issues[receiver.id])
        fresh, alternate = linked_recipe(graph, driver, guide)
        self.assertEqual(fresh['section_roles'], link['section_roles'])
        self.assertEqual(fresh[GUIDE_STATION_LAWS], ['projective', 'affine'])
        for (_, cached), (_, actual) in zip(graph.results[receiver.id].linked_edges, alternate.edges, strict=True):
            self.assertLess((cached.position_at(.41) - actual.position_at(.41)).length, 1.e-7)
        graph.edit(guide.id, parameters=weighted_parameters())
        self.assertFalse(graph.link_issues)

    def test_roundtrip_preserves_span_laws_and_refuses_downgrade_or_forged_fields(self):
        graph, driver, guide, receiver = weighted_piecewise_scene()
        link, _ = linked_recipe(graph, driver, guide)
        for forged_laws in (None, ['affine', 'affine'], ['projective']*3, ['fitted', 'projective']):
            forged = deepcopy(link)
            forged[GUIDE_STATION_LAWS] = forged_laws
            with self.subTest(laws=forged_laws), self.assertRaisesRegex(ValueError, 'directed boundary witness'):
                validate_surface_projection(forged)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('weighted-guide.fcad', 'previous-guide.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(version=EXACT_PIECEWISE_PROJECTIVE_SKETCH_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertFalse(loaded.link_issues)
        saved, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[GUIDE_STATION_LAWS], link[GUIDE_STATION_LAWS])

    def test_affine_recipe_repair_never_switches_to_projective(self):
        graph, driver, guide, _ = weighted_piecewise_scene()
        with self.assertRaisesRegex(ValueError, 'affine native guide spans'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        graph.edit(guide.id, parameters=weighted_parameters(a=1., b=1.))
        legacy, _ = linked_recipe(graph, driver, guide)
        self.assertEqual(legacy['direction_mode'], EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        legacy[GUIDE_STATION_LAWS] = ['affine', 'projective']
        with self.assertRaisesRegex(ValueError, 'original guide station laws'):
            validate_surface_projection(legacy)
