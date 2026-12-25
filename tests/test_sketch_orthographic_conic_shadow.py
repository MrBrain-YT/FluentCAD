"""A rank-one orthographic conic image is one finite line, not a retraced spline."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as independent_fixture
import test_sketch_scene_constraints as viewport_fixture
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_exact_orthographic import (
    EXACT_ORTHOGRAPHIC_CONIC, ORTHOGRAPHIC_CONIC_SHADOW, ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE,
    orthographic_conic_shadow,
)
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    plane = Feature.create('Original circle plane', 'datum_plane', {'origin': [0., 0., 3.]})
    side = Feature.create('Edge-on sketch datum', 'datum_plane', {'origin': [1., -2., 1.],
                          'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.]})
    source = Feature.create('Round profile', 'planar_sketch', {'points': {'c': [1., 1.]}, 'entities': [
        {'type': 'circle', 'center': 'c', 'radius': 'radius'},
    ]}, plane.id)
    receiver = Feature.create('Line shadow', 'planar_sketch', {'entities': []}, side.id)
    return FeatureGraph([plane, source, side, receiver], parameters={'radius': 3.}), side, source, receiver


class ExactConicShadowTest(TestCase):
    def assert_range(self, curve, plane, expected):
        self.assertEqual(curve.geom_type, cad.GeomType.LINE)
        self.assertAlmostEqual(curve.length, expected[1] - expected[0], places=9)
        for t, x in zip((0., 1.), expected, strict=True):
            point = plane.to_local_coords(curve.position_at(t))
            self.assertAlmostEqual(point.X, x, places=9)
            self.assertAlmostEqual(point.Z, 0., places=9)

    def test_exact_finite_coverage_uses_interior_extrema_without_retracing(self):
        plane = cad.Plane(origin=(1., -2., 3.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))
        circle = cad.Edge.make_circle(3.)
        arc = cad.Edge.make_circle(3., start_angle=50., end_angle=205.)
        ellipse = cad.Edge.make_ellipse(5., 2., plane=cad.Plane(origin=(2., 1., 4.),
                                                              x_dir=(math.sqrt(.5), math.sqrt(.5), 0.)),
                                        start_angle=15., end_angle=183.)
        for source, expected in ((circle, (-4., 2.)),
                                 (arc, (-4., 3. * math.cos(math.radians(50.)) - 1.)),
                                 (ellipse, (-2.8078865529319543, 4.049038105676658))):
            for direction in (source, source.reversed()):
                self.assert_range(orthographic_conic_shadow(direction, plane), plane, expected)
        not_edge_on = cad.Plane(origin=(1., -2., 3.), z_dir=(0., 1., 1.e-6))
        with self.assertRaisesRegex(ValueError, 'not edge-on'):
            orthographic_conic_shadow(circle, not_edge_on)

    def test_pinned_line_image_resizes_and_safely_stales_if_anchor_plane_tilts(self):
        graph, side, source, receiver = design()
        target, src = graph.results[side.id], graph.results[source.id]
        link, image = make_sketch_link('project', 'sketch_curve', source.id, src, 0, (), target)
        old_recipe, old_preview = make_sketch_link('project', 'sketch_curve', source.id, src, 0, (), target,
                                                 conic_shadow=False)
        self.assertIs(link[ORTHOGRAPHIC_CONIC_SHADOW], True)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, link)
        self.assert_range(image.edges[0][1], target, (-3., 3.))
        old_geometry = rebuild_sketch_link(old_recipe, src, (), target).edges[0][1]
        self.assertEqual(old_geometry.geom_type, old_preview.edges[0][1].geom_type)
        self.assertGreater(old_geometry.length, image.edges[0][1].length * 1.9)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact line shadow of circle.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        opened.set_parameters({'radius': 3.8})
        old_id, expanded = opened.results[receiver.id].linked_edges[0]
        self.assert_range(expanded, target, (-3.8, 3.8))
        saved = opened.feature_step(side.id).parameters
        opened.edit(side.id, parameters={**saved, 'normal': [0., 1., .1]})
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], old_id)
        self.assertEqual(opened.results[receiver.id].linked_edges[0][1].geom_type, cad.GeomType.LINE)
        opened.edit(side.id, parameters=saved)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assert_range(opened.results[receiver.id].linked_edges[0][1], target, (-3.8, 3.8))

    def test_real_project_panel_reviews_one_line_then_cancel_keeps_graph_intact(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, side, source, receiver = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = independent_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        session.source_id = source.id
        session.shape = graph.results[source.id]
        session.preselected = (0,)
        initial = manager.history_edit_graph.to_data()
        session.hover()
        link, = session.links
        self.assertIs(link[ORTHOGRAPHIC_CONIC_SHADOW], True)
        self.assert_range(session.projected_geometry[0].edges[0][1], graph.results[side.id], (-3., 3.))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
