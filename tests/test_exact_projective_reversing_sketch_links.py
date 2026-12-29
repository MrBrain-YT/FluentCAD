"""Projective guide links retain exact crossings without changing affine replay."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.exact_projective_reversing_sketch_section import (
    EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE, EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION,
)
from UI.model.exact_reversing_sketch_section import EXACT_REVERSING_SKETCH_SECTION
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_reversing_sketch_section import linked_spline_curtains


def guide_parameters(r=1.65, shift=0., perturbation=0.):
    return {'points': {'a': [-.5 + shift, 2.], 'b': [-1./6. + shift, 3.4],
                       'c': [1./6. + shift, 1.9], 'd': [.5 + shift, 4.8]},
            'entities': [{'type': 'nurbs', 'degree': 3, 'points': ['a', 'b', 'c', 'd'],
                          'weights': [1., r, r*r + perturbation, r**3], 'knots': [0.]*4 + [1.]*4}]}


def projective_scene():
    graph, driver, guide, receiver = linked_spline_curtains()
    graph.edit(guide.id, parameters=guide_parameters())
    return graph, driver, guide, receiver


class ProjectiveReversingSketchLinksTest(TestCase):
    def test_exact_recipe_persists_boundaries_and_cache_on_lost_projective_law(self):
        graph, driver, guide, receiver = projective_scene()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges), 3)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(guide.id, parameters=guide_parameters(1.42, shift=.03))
        self.assertFalse(graph.link_issues)
        shifted = graph.results[receiver.id].linked_edges
        self.assertEqual([name for name, _ in shifted], [name for name, _ in geometry.edges])
        self.assertGreater((shifted[0][1].position_at(0.) - geometry.edges[0][1].position_at(0.)).length, .02)
        graph.edit(guide.id, parameters=guide_parameters(1.42, shift=.03, perturbation=.003))
        self.assertIn(link['id'], graph.link_issues[receiver.id])
        lost, = lost_projections(graph, receiver.id)
        self.assertTrue(lost.can_relink)
        saved = graph.results[receiver.id].linked_edges
        for (expected, edge), (name, cached) in zip(shifted, saved, strict=True):
            self.assertEqual(name, expected)
            self.assertAlmostEqual(cached.length, edge.length, places=8)
        graph.edit(guide.id, parameters=guide_parameters(1.42, shift=.03))
        self.assertFalse(graph.link_issues)

    def test_archive_version_and_role_validation(self):
        graph, driver, guide, receiver = projective_scene()
        link, _ = linked_recipe(graph, driver, guide)
        incorrect = deepcopy(link)
        incorrect['section_roles'].reverse()
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection(incorrect)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('projective.fcad', 'older.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(
                version=EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertFalse(loaded.link_issues)
        saved, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['section_roles'], link['section_roles'])

    def test_relink_does_not_convert_between_affine_and_projective_modes(self):
        graph, driver, guide, _ = projective_scene()
        with self.assertRaisesRegex(ValueError, 'affine common-station'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_REVERSING_SKETCH_SECTION)
        graph.edit(guide.id, parameters=guide_parameters(1.))
        with self.assertRaisesRegex(ValueError, 'certified projective'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION)
        affine, _ = linked_recipe(graph, driver, guide)
        self.assertEqual(affine['direction_mode'], EXACT_REVERSING_SKETCH_SECTION)
