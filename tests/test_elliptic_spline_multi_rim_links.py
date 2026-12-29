"""Persist an ordered closest path across two nonadjacent circular owners."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_spline_elliptic_circular_rim import PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS
from UI.model.sketch_spline_elliptic_multi_rim import (
    PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sketch_independent_surface_projection import dest_sketch, projection


def multi_rim_scene():
    support = Feature.create('Плоскость грани', 'datum_plane', {})
    boundary = Feature.create('Эллипс с тремя отверстиями', 'planar_sketch', {
        'points': {'o': [0., 0.], 'left': [-4., 0.], 'middle': [0., -2.5], 'right': [4., 0.]},
        'entities': [
            {'type': 'ellipse', 'center': 'o', 'radius_x': 12., 'radius_y': 8.},
            {'type': 'circle', 'center': 'left', 'radius': 1.4},
            {'type': 'ellipse', 'center': 'middle', 'radius_x': 1.2, 'radius_y': .6, 'rotation': 22.},
            {'type': 'circle', 'center': 'right', 'radius': 'bore'},
        ],
    }, support.id)
    graph = FeatureGraph([support, boundary], {'bore': 1.45})
    result = graph.results[boundary.id]
    index = next(i for i, face in enumerate(result.profiles) if len(face.inner_wires()) == 3)
    face = Feature.create('Грань с тремя отверстиями', PATCH_KIND, {'profile_key': result.profile_keys[index]}, boundary.id)
    datum = Feature.create('Плоскость сплайна', 'datum_plane', {'origin': [0., 0., 3.]})
    spline = Feature.create('Взвешенный сплайн', 'planar_sketch', {
        'points': {'a': [-8., .65], 'b': [0., .95], 'c': [8., .75]},
        'entities': [{'type': 'nurbs', 'degree': 2, 'points': ['a', 'b', 'c'],
                      'weights': [1., .96, 1.], 'knots': [0., 0., 0., 1., 1., 1.]}],
    }, datum.id)
    return graph.inserting(len(graph.features), [face, datum, spline]), datum, spline, face


class EllipticSplineMultiRimLinksTest(TestCase):
    def test_two_owned_rims_keep_native_cache_when_one_visit_is_lost(self):
        graph, datum, spline, face = multi_rim_scene()
        link, preview = projection(graph, spline, face, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST)
        self.assertEqual(link['section_roles'], ['projected', 'opening:1', 'projected', 'opening:3', 'projected'])
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS], {
            'degrees': [2], 'openings': ['circle', 'ellipse', 'circle'], 'visits': [[1, 1, 1], [3, 1, 1]],
        })
        graph, receiving = dest_sketch(graph, datum, link)
        names = [name for name, _ in preview.edges]
        for radius, lost in ((1.7, False), (.55, True), (1.2, False)):
            graph.set_parameters({'bore': radius})
            result = graph.results[receiving.id].linked_edges
            self.assertEqual([key for key, _ in result], names)
            self.assertEqual([edge.geom_type.name for _, edge in result], ['BEZIER', 'CIRCLE', 'BEZIER', 'CIRCLE', 'BEZIER'])
            self.assertEqual(link['id'] in graph.link_issues.get(receiving.id, {}), lost)
            if lost:
                fresh, _ = projection(graph, spline, face, closest=True)
                self.assertEqual(fresh['direction_mode'], PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST)
                with self.assertRaisesRegex(ValueError, 'at least two'):
                    projection(graph, spline, face, closest=True, preserve_spline_elliptic_multi_rim=True)

    def test_archive_downgrade_and_forged_owner_order_fail(self):
        graph, datum, spline, face = multi_rim_scene()
        link, _ = projection(graph, spline, face, closest=True)
        for visits in ([[3, 1, 1], [1, 1, 1]], [[1, 1, 1], [2, 1, 1]], [[1, 1, 1], [1, 1, 1]]):
            forged = deepcopy(link)
            forged[ELLIPTIC_SPLINE_WITNESS]['visits'] = visits
            with self.subTest(visits=visits), self.assertRaisesRegex(ValueError, 'multiple rim witness'):
                validate_surface_projection(forged)
        graph, receiving = dest_sketch(graph, datum, link)
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('multiple.fcad', 'previous.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(version=PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            restored = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues)
        saved, = restored.feature_step(receiving.id).parameters['links']
        self.assertEqual(saved[ELLIPTIC_SPLINE_WITNESS], link[ELLIPTIC_SPLINE_WITNESS])

    def test_pinned_single_rim_mode_is_not_promoted_during_repair(self):
        graph, _, spline, face = multi_rim_scene()
        with self.assertRaisesRegex(ValueError, 'one crossed circular opening'):
            projection(graph, spline, face, closest=True, preserve_spline_elliptic_rim=True)
