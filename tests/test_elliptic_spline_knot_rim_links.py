"""A saved circular rim arc retains its two originally adjacent spline spans."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_spline_elliptic_circular_rim import PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_CLOSEST
from UI.model.sketch_spline_elliptic_knot_rim import (
    PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_circular_rim_links import rim_scene
from test_elliptic_spline_projection_links import rewrite_manifest, scene
from test_sketch_independent_surface_projection import dest_sketch, projection


def knot_rim_scene():
    return scene(y=1.15, bore_radius=1.8)


class EllipticSplineKnotRimLinksTest(TestCase):
    def test_creation_picks_knot_path_and_recovers_named_edges_after_temporary_loss(self):
        graph, drawing, source, face = knot_rim_scene()
        link, preview = projection(graph, source, face, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST)
        self.assertEqual(link['section_roles'], ['projected', 'opening:1', 'projected'])
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS],
                         {'degrees': [2, 2], 'openings': ['circle', 'ellipse'],
                          'entry_span': 1, 'exit_span': 2, 'opening': 1})
        expected = [key for key, _ in preview.edges]
        graph, receiver = dest_sketch(graph, drawing, link)
        for radius, lost in ((1.95, False), (.55, True), (1.7, False)):
            graph.set_parameters({'bore': radius})
            self.assertEqual(link['id'] in graph.link_issues.get(receiver.id, {}), lost)
            edges = graph.results[receiver.id].linked_edges
            self.assertEqual([key for key, _ in edges], expected)
            self.assertAlmostEqual(BRepAdaptor_Curve(edges[1][1].wrapped).Circle().Radius(),
                                   1.95 if lost else radius, places=8)
            saved, = graph.feature_step(receiver.id).parameters['links']
            self.assertEqual(saved['direction_mode'], PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST)
            if lost:
                fresh, _ = projection(graph, source, face, closest=True)
                self.assertEqual(fresh['direction_mode'], PLANAR_SPLINE_ELLIPTIC_CLOSEST)

    def test_repair_never_switches_between_single_span_and_shared_knot(self):
        graph, _, source, face = knot_rim_scene()
        with self.assertRaises(ValueError):
            projection(graph, source, face, closest=True, preserve_spline_elliptic_rim=True)
        original, _ = projection(graph, source, face, closest=True, preserve_spline_elliptic_knot_rim=True)
        self.assertEqual(original['direction_mode'], PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST)
        graph, _, source, face = rim_scene()
        with self.assertRaisesRegex(ValueError, 'original spline knot'):
            projection(graph, source, face, closest=True, preserve_spline_elliptic_knot_rim=True)
        original, _ = projection(graph, source, face, closest=True)
        self.assertEqual(original['direction_mode'], PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST)

    def test_archive_version_and_forged_knot_witness(self):
        graph, drawing, source, face = knot_rim_scene()
        link, _ = projection(graph, source, face, closest=True)
        for key, value in [('exit_span', 1), ('entry_span', True), ('exit_span', 3), ('opening', 2)]:
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, 'knot rim witness'):
                modified = deepcopy(link)
                modified[ELLIPTIC_SPLINE_WITNESS][key] = value
                validate_surface_projection(modified)
        graph, receiver = dest_sketch(graph, drawing, link)
        with TemporaryDirectory() as folder:
            fresh, old = (Path(folder, name) for name in ('knot-rim.fcad', 'older-rim.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],
                                 PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE)
            rewrite_manifest(fresh, old, lambda manifest: manifest.update(
                version=PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        self.assertFalse(loaded.link_issues)
        recovered, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(recovered[ELLIPTIC_SPLINE_WITNESS], link[ELLIPTIC_SPLINE_WITNESS])
