"""Reviewed exact arc projection preserves directed authored endpoints."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_plane_reprojection import _live_directed_conic_witness
from UI.model.sketch_projected_endpoints import oriented_edge_endpoints
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    original = Feature.create('Original', 'datum_plane', {})
    tilted = Feature.create('Tilted', 'datum_plane', {'origin': [1., 1., 1.], 'normal': [0., 1., 1.]})
    edge_on = Feature.create('Edge-on', 'datum_plane', {'normal': [0., 1., 0.]})
    arc = Feature.create('Earlier authored arc', 'planar_sketch', {
        'points': {'s': [5., 0.], 'e': [-3., 4.], 'm': [0., 5.]},
        'entities': [{'type': 'arc', 'points': ['s', 'e', 'm']}],
    }, original.id)
    base = FeatureGraph([original, tilted, edge_on, arc])
    link, _ = make_sketch_link('project', 'sketch_curve', arc.id, base.results[arc.id],
                               0, None, base.results[original.id], exact_conic=True, link_id='arc')
    receiver = Feature.create('Independent receiver', 'planar_sketch', {'entities': [], 'links': [link]}, original.id)
    return base.inserting(4, [receiver]), receiver, tilted, edge_on


class ExactOpenArcRedefineTest(TestCase):
    def assert_directed(self, graph, receiver, expected_kind):
        sketch = graph.results[receiver.id]
        link, = graph.feature_step(receiver.id).parameters['links']
        (name, edge), = sketch.linked_edges
        self.assertEqual(edge.geom_type, expected_kind)
        self.assertFalse(edge.is_closed)
        self.assertIn(name, sketch.live_blend_projections)
        self.assertTrue(_live_directed_conic_witness(link, sketch, name, edge))
        _, endpoints = sketch.blend_projected_edges[name]
        adaptor = edge.geom_adaptor()
        for parameter, point, authored in zip(oriented_edge_endpoints(edge, endpoints), endpoints,
                                               ((5., 0., 0.), (-3., 4., 0.)), strict=True):
            local = sketch.plane.to_local_coords(authored)
            expected = tuple(sketch.plane.from_local_coords((local.X, local.Y, 0.)))
            np.testing.assert_allclose(adaptor.Value(parameter).Coord(), expected, atol=1e-8)
            np.testing.assert_allclose(point, expected, atol=1e-8)
        return name

    def test_explicit_transition_keeps_native_arc_and_order_across_archive(self):
        graph, receiver, tilted, _ = design()
        baseline = graph.to_data()
        name = self.assert_directed(graph, receiver, cad.GeomType.CIRCLE)
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        self.assertEqual(plan.reprojected_links, ('arc',))
        self.assertEqual(self.assert_directed(plan.graph, receiver, cad.GeomType.ELLIPSE), name)
        self.assertFalse(plan.graph.link_issues)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Directed Exact Arc.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assertEqual(self.assert_directed(reopened, receiver, cad.GeomType.ELLIPSE), name)
        result = redefine_sketch_plane(reopened, receiver.id, receiver.input_id,
                                       allow_reorient=True, allow_reproject=True)
        self.assertEqual(self.assert_directed(result.graph, receiver, cad.GeomType.CIRCLE), name)

    def test_no_opt_in_stale_edges_collapsed_arc_and_reversed_witness_are_rejected(self):
        graph, receiver, tilted, edge_on = design()
        baseline = graph.to_data()
        for destination, options in ((tilted, {}), (edge_on, {'allow_reproject': True})):
            with self.assertRaises(ValueError):
                redefine_sketch_plane(graph, receiver.id, destination.id, allow_reorient=True, **options)
        ordinary = FeatureGraph.from_data(baseline)
        ordinary.edit(receiver.id, input_id=tilted.id)
        self.assertIn('arc', ordinary.link_issues[receiver.id])
        self.assertEqual(graph.to_data(), baseline)
        old = graph.results[receiver.id]
        (name, edge), = old.linked_edges
        link, = graph.feature_step(receiver.id).parameters['links']
        witness, = link['fallback']['endpoint_anchors']
        for alternate in ([], [[name, list(reversed(witness[1]))]]):
            fake = {**link, 'fallback': {**link['fallback'], 'endpoint_anchors': alternate}}
            self.assertFalse(_live_directed_conic_witness(fake, old, name, edge))

    def test_native_russian_dialog_previews_directed_open_arc_and_cancel_is_read_only(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, tilted, _ = design()
        baseline = graph.to_data()
        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language = ShellLanguage(SimpleNamespace(window=host))
        language.locale = 'Russian'
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, parent=host, preview=previews.append,
                                           translate=language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(previews[-1], dialog.plan)
        self.assert_directed(dialog.plan.graph, receiver, cad.GeomType.ELLIPSE)
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), baseline)
