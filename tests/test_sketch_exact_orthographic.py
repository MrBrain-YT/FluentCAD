"""Directed analytic orthographic conics, pinned in new Project links only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_scene_constraints as viewport_fixture
import test_independent_sketch_projection as independent_fixture
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_exact_orthographic import (
    EXACT_ORTHOGRAPHIC_CONIC, EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE, exact_orthographic_conic,
)
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link, validate_sketch_links
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot


def projected(point, plane):
    local = plane.to_local_coords(point)
    return plane.from_local_coords((local.X, local.Y, 0.))


def at_fraction(edge, t):
    curve, lo, hi = native_curve(edge)
    return cad.Vector(curve.Value(lo + (hi - lo) * (t if edge.is_forward else (1. - t))).Coord())


def design():
    original = Feature.create('Original circle plane', 'datum_plane', {'origin': [0., 0., 3.]})
    tilted = Feature.create('Наклонная плоскость эскиза', 'datum_plane', {'origin': [1., -2., 0.],
                            'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.]})
    source = Feature.create('Source circle', 'planar_sketch', {'points': {'c': [1., 1.]}, 'entities': [
        {'type': 'circle', 'center': 'c', 'radius': 'radius'},
    ]}, original.id)
    sketch = Feature.create('Receiver', 'planar_sketch', {'entities': []}, tilted.id)
    graph = FeatureGraph([original, source, tilted, sketch], parameters={'radius': 2.})
    return graph, original, tilted, source, sketch


class ExactOrthographicTest(TestCase):
    def assert_directed(self, source, image, target):
        self.assertEqual(source.is_closed, image.is_closed)
        for t in (0., .12, .29, .45, .68, .87, 1.):
            self.assertLess((at_fraction(image, t) - projected(at_fraction(source, t), target)).length, 1.e-10)

    def test_tilted_circle_and_ellipse_finite_arcs_keep_directed_native_stations(self):
        target = cad.Plane(origin=(31., -7., 8.), x_dir=(1., -.25, 0.), z_dir=(.2, .8, 1.))
        circle = cad.Edge.make_three_point_arc((1., 0., 2.), (5., 3., 6.), (9., 0., 7.))
        ellipse = cad.Edge.make_ellipse(5., 2., plane=cad.Plane(origin=(7., 8., 1.), z_dir=(.3, .25, 1.)),
                                        start_angle=230., end_angle=355.)
        full = cad.Edge.make_circle(3.)
        for curve in (circle, ellipse, full):
            for source in (curve, curve.reversed()):
                with self.subTest(family=source.geom_type, forward=source.is_forward, full=source.is_closed):
                    result = exact_orthographic_conic(source, target)
                    self.assertEqual(result.geom_type, cad.GeomType.ELLIPSE)
                    self.assert_directed(source, result, target)
        parallel = exact_orthographic_conic(full, cad.Plane(origin=(0., 0., 4.)))
        self.assertEqual(parallel.geom_type, cad.GeomType.CIRCLE)
        edge_on = cad.Plane(origin=(0., 0., 0.), z_dir=(1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'edge-on'):
            exact_orthographic_conic(full, edge_on)

    def test_exact_link_updates_and_cannot_reopen_as_older_approximation(self):
        graph, _, tilted, source, receiving = design()
        target, original = graph.results[tilted.id], graph.results[source.id]
        link, preview = make_sketch_link('project', 'sketch_curve', source.id, original, 0, (), target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_CONIC], True)
        old_link, old = make_sketch_link('project', 'sketch_curve', source.id, original, 0, (), target,
                                         exact_conic=False)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, old_link)
        self.assertEqual(rebuild_sketch_link(old_link, original, (), target).edges[0][1].geom_type,
                         old.edges[0][1].geom_type)
        legacy = FeatureGraph.from_data(graph.to_data())
        legacy.edit(receiving.id, parameters={'entities': [], 'links': [old_link]})
        graph.edit(receiving.id, parameters={'entities': [], 'links': [link]})
        expected, = graph.results[receiving.id].linked_edges
        self.assertEqual(expected[0], preview.edges[0][0])
        self.assertEqual(expected[1].geom_type, cad.GeomType.ELLIPSE)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact orthographic conic.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE)
            legacy_file = Path(work, 'Legacy orthographic conic.fcad')
            save_snapshot(legacy_file, legacy.latest_solid, [], [], feature_graph=legacy)
            with ZipFile(legacy_file) as archive:
                manifest['version'] = json.loads(archive.read('manifest.json'))['version']
            self.assertLess(manifest['version'], EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE)
            loaded_legacy = load_snapshot(legacy_file, include_feature_graph=True)[-1]
            self.assertEqual(loaded_legacy.to_data(), legacy.to_data())
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(snapshot, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(opened.to_data(), graph.to_data())
        opened.set_parameters({'radius': 2.7})
        name, rebuilt = opened.results[receiving.id].linked_edges[0]
        self.assertEqual(name, expected[0])
        self.assertEqual(rebuilt.geom_type, cad.GeomType.ELLIPSE)
        self.assertGreater(rebuilt.length, expected[1].length)
        initial_plane = opened.feature_step(tilted.id).parameters
        opened.edit(tilted.id, parameters={'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
        self.assertEqual(lost_projections(opened, receiving.id)[0].identifier, link['id'])
        opened.edit(tilted.id, parameters=initial_plane)
        self.assertFalse(lost_projections(opened, receiving.id))
        self.assertEqual(opened.results[receiving.id].linked_edges[0][0], name)

    def test_pinned_mode_is_retained_when_relinking_a_lost_conic(self):
        for exact in (True, False):
            with self.subTest(exact=exact):
                graph, _, tilted, source, receiving = design()
                source_plane = graph.feature_step(source.id).input_id
                replacement_source = Feature.create('Replacement circle', 'planar_sketch', {
                    'points': {'other': [1.1, 1.2]},
                    'entities': [{'type': 'circle', 'center': 'other', 'radius': 2.2}],
                }, source_plane)
                graph = graph.inserting(len(graph.features) - 1, [replacement_source])
                target = graph.results[tilted.id]
                link, _ = make_sketch_link('project', 'sketch_curve', source.id, graph.results[source.id], 0,
                                            (), target, exact_conic=exact)
                graph.edit(receiving.id, parameters={'entities': [], 'links': [link]})
                graph.edit(source.id, parameters={'entities': []})
                row, = lost_projections(graph, receiving.id)
                self.assertEqual(row.identifier, link['id'])
                args = ('project', 'sketch_curve', replacement_source.id, graph.results[replacement_source.id],
                        0, (), target, link['id'])
                wrong, image = make_sketch_link(*args, exact_conic=not exact)
                baseline = graph.to_data()
                with self.assertRaisesRegex(ValueError, 'original orthographic projection mode'):
                    relink_lost_projection(graph, receiving.id, row.identifier, wrong, image)
                self.assertEqual(graph.to_data(), baseline)
                right, image = make_sketch_link(*args, exact_conic=exact)
                relinked = relink_lost_projection(graph, receiving.id, row.identifier, right, image)
                self.assertFalse(lost_projections(relinked, receiving.id))
                current, = relinked.feature_step(receiving.id).parameters['links']
                self.assertEqual(current.get(EXACT_ORTHOGRAPHIC_CONIC), True if exact else None)
                self.assertEqual(current['id'], link['id'])
                self.assertEqual(current['source_id'], replacement_source.id)

    def test_solid_edge_link_uses_original_brep_identity_and_exact_ellipse(self):
        solid = cad.Cylinder(4., 7.)
        index = next(i for i, edge in enumerate(solid.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        edge = solid.edges()[index]
        target = cad.Plane(origin=(-1., 3., 1.), z_dir=(.2, .4, 1.))
        link, preview = make_sketch_link('project', 'edge', 'stock', solid, index, (), target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_CONIC], True)
        rebuilt = rebuild_sketch_link(link, solid, (), target)
        self.assertEqual(rebuilt.edges[0][0], preview.edges[0][0])
        self.assertEqual(rebuilt.edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        self.assert_directed(edge, rebuilt.edges[0][1], target)

    def test_unrelated_recipe_does_not_accept_exact_conic_marker(self):
        base = {'id': 'link', 'source_id': 'source', 'operation': 'project', 'kind': 'edge'}
        for incompatible in ({'kind': 'face'}, {'operation': 'include'}, {EXACT_ORTHOGRAPHIC_CONIC: False}):
            with self.subTest(incompatible=incompatible), self.assertRaisesRegex(ValueError, 'orthographic'):
                validate_sketch_links([{**base, EXACT_ORTHOGRAPHIC_CONIC: True, **incompatible}])

    def test_actual_project_panel_previews_exact_ellipse_and_cancel_leaves_graph_untouched(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, tilted, source, receiving = design()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiving, graph)
        owner = independent_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        # The real preview route resolves the same active source reference used
        # by a preselected edge; no candidate geometry is injected into the panel.
        session.source_id = source.id
        session.shape = graph.results[source.id]
        session.preselected = (0,)
        initial = manager.history_edit_graph.to_data()
        session.hover()
        self.assertTrue(session.links[0][EXACT_ORTHOGRAPHIC_CONIC])
        self.assertEqual(session.projected_geometry[0].edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
