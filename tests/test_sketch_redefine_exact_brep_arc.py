"""Strict native B-rep conic transitions retain the original directed vertices."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_brep_open_blend_families import cap, conic_arc, prism
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, pin=True):
    circle = cad.GeomType.CIRCLE
    stock = _frozen(prism(conic_arc(circle, cad.Plane(origin=(2., -3., 1.)))))
    move = Feature.create('Position stock', 'move', {'translation': [0., 0., 0.]}, stock.id)
    xy = Feature.create('Original XY', 'datum_plane', {})
    tilted = Feature.create('Earlier tilted plane', 'datum_plane', {'origin': [1., -2., 0.], 'normal': [.2, .8, 1.]})
    base = FeatureGraph([stock, move, xy, tilted])
    body = base.results[move.id]
    link, _ = make_sketch_link('project', 'edge', move.id, body, cap(body, circle), base.body_names[move.id],
                               base.results[xy.id], exact_conic=True, end_witness=pin, link_id='arc')
    target = Feature.create('Projected solid arc', 'planar_sketch', {'entities': [], 'links': [link]}, xy.id)
    graph = base.inserting(4, [target])
    return graph, target, tilted, move, link


class ExactBRepArcRedefineTest(TestCase):
    def assert_verified_ends(self, graph, receiver, move, original_link):
        after = graph.results[receiver.id]
        (name, edge), = after.linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        self.assertFalse(edge.is_closed)
        self.assertIn(name, after.live_blend_projections)
        self.assertFalse(graph.link_issues)
        link, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual({k: v for k, v in link.items() if k != 'fallback'}, original_link)
        _, endpoints = after.blend_projected_edges[name]
        for witness, endpoint in zip(link[BREP_BLEND_ENDS], endpoints, strict=True):
            shape = graph.results[move.id]
            index = resolve_reference(witness, shape, move.id, body_names=graph.body_names[move.id])
            uv = after.plane.to_local_coords(shape.vertices()[index].center())
            expected = after.plane.from_local_coords((uv.X, uv.Y, 0.))
            np.testing.assert_allclose(endpoint, tuple(expected), atol=1e-8)
        return name

    def test_exact_body_ends_survive_reorientation_move_and_reopen(self):
        graph, receiver, tilted, move, link = design()
        baseline = graph.to_data()
        self.assertEqual(graph.results[receiver.id].linked_edges[0][1].geom_type, cad.GeomType.CIRCLE)
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        self.assertEqual(plan.reprojected_links, ('arc',))
        rebuilt = plan.graph
        name = self.assert_verified_ends(rebuilt, receiver, move, link)
        self.assertEqual(name, graph.results[receiver.id].linked_edges[0][0])
        rebuilt.edit(move.id, parameters={'translation': [.11, -.08, .12]})
        self.assertEqual(self.assert_verified_ends(rebuilt, receiver, move, link), name)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact Reprojected Native Edge.fcad')
            save_snapshot(snapshot, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), rebuilt.to_data())
        self.assertEqual(self.assert_verified_ends(reopened, receiver, move, link), name)

    def test_existing_unpinned_open_arc_does_not_gain_implicit_consent(self):
        graph, receiver, tilted, _, link = design(pin=False)
        self.assertNotIn(BREP_BLEND_ENDS, link)
        baseline = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_native_russian_preview_keeps_body_vertices_and_cancel_does_not_move_stock(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, tilted, move, link = design()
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
        self.assert_verified_ends(dialog.plan.graph, receiver, move, link)
        self.assertEqual(graph.to_data(), baseline)
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), baseline)
