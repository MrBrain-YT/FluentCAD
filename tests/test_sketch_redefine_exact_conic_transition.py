"""Explicit plane review may change a *closed* exact projection's conic family."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_sketch_redefine_live_projection import projected_ring
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, with_extrusion=True):
    graph, sketch, target, tilt, extrusion = projected_ring()
    current = graph.feature_step(sketch.id)
    previous = current.parameters['links'][0]
    source_id = previous['source_id']
    link, _ = make_sketch_link('project','sketch_curve',source_id,graph.results[source_id],0,None,
                           graph.results[sketch.id].plane,link_id=previous['id'],exact_conic=True)
    graph.edit(sketch.id,parameters={**current.parameters,'links':[link]})
    if not with_extrusion:
        graph = graph.before(extrusion.id)
    return graph,sketch,target,tilt,extrusion


class ExactConicRedefineTransitionTest(TestCase):
    def test_explicit_closed_circle_to_exact_ellipse_preserves_name_and_volume(self):
        graph,sketch,target,_,extrude=design()
        old=graph.results[sketch.id]
        baseline=graph.to_data()
        self.assertEqual(old.linked_edges[0][1].geom_type,cad.GeomType.CIRCLE)
        self.assertIs(graph.feature_step(sketch.id).parameters['links'][0][EXACT_ORTHOGRAPHIC_CONIC],True)
        regular=FeatureGraph.from_data(baseline)
        regular.edit(sketch.id,input_id=target.id)
        self.assertIn('ring',regular.link_issues[sketch.id])
        self.assertEqual(regular.results[sketch.id].linked_edges[0][1].geom_type,cad.GeomType.CIRCLE)
        review=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_reproject=True)
        changed=review.graph.results[sketch.id]
        self.assertEqual(review.reprojected_links,('ring',))
        self.assertFalse(review.graph.link_issues)
        self.assertEqual(changed.linked_edges[0][1].geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(changed.linked_edges[0][0],old.linked_edges[0][0])
        self.assertEqual(changed.profile_keys,old.profile_keys)
        self.assertEqual(graph.body_names[extrude.id],review.graph.body_names[extrude.id])
        self.assertAlmostEqual(review.graph.latest_solid.volume,math.pi*50./math.sqrt(2.),places=7)
        self.assertEqual(graph.to_data(),baseline)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Exact closed conic redesign.fcad')
            save_snapshot(snapshot,review.graph.latest_solid,[],[],feature_graph=review.graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),review.graph.to_data())
        reopened=opened.results[sketch.id].linked_edges[0][1]
        self.assertEqual(reopened.geom_type,cad.GeomType.ELLIPSE)
        for t in (0.,.21,.56,.9,1.):
            np.testing.assert_allclose(tuple(reopened.position_at(t)),tuple(changed.linked_edges[0][1].position_at(t)),atol=1.e-8)

    def test_reviewed_exact_ellipse_returns_to_circle_after_saveable_transition(self):
        graph, sketch, target, _, extrusion = design()
        first = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        archived = FeatureGraph.from_data(first.graph.to_data())
        baseline = archived.to_data()
        self.assertEqual(archived.results[sketch.id].linked_edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        original_plane = graph.feature_step(sketch.id).input_id
        result = redefine_sketch_plane(archived, sketch.id, original_plane,
                                       allow_reorient=True, allow_reproject=True)
        self.assertEqual(result.reprojected_links, ('ring',))
        restored = result.graph.results[sketch.id]
        old = graph.results[sketch.id]
        self.assertEqual(restored.linked_edges[0][1].geom_type, cad.GeomType.CIRCLE)
        self.assertEqual(restored.linked_edges[0][0], old.linked_edges[0][0])
        self.assertEqual(restored.profile_keys, old.profile_keys)
        self.assertEqual(result.graph.body_names[extrusion.id], graph.body_names[extrusion.id])
        self.assertAlmostEqual(result.graph.latest_solid.volume, math.pi * 50., places=7)
        self.assertEqual(archived.to_data(), baseline)
        result.graph.set_parameters({'r': 7.})
        self.assertAlmostEqual(result.graph.latest_solid.volume, math.pi * 98., places=7)
        self.assertFalse(result.graph.link_issues)

    def test_no_authorization_or_collapsed_conic_leave_input_unmodified(self):
        graph,sketch,target,tilt,_=design(with_extrusion=False)
        old=graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph,sketch.id,tilt.id,allow_reorient=True,allow_reproject=True)
        self.assertEqual(graph.to_data(),old)

    def test_native_russian_review_previews_exact_ellipse_and_volume_before_commit(self):
        from types import SimpleNamespace
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,_,extrude=design()
        host=QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        language=ShellLanguage(SimpleNamespace(window=host))
        language.locale='Russian'
        baseline=graph.to_data()
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,sketch.id,parent=host,preview=previews.append,translate=language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        plan=dialog.plan
        self.assertEqual(plan.graph.results[sketch.id].linked_edges[0][1].geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(tuple(item.name for item in plan.resized_extrusions),(extrude.name,))
        self.assertIn('→',dialog.review_label.text())
        self.assertIs(previews[-1],plan)
        self.assertEqual(graph.to_data(),baseline)
        QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(),baseline)
