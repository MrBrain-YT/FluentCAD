"""Reviewed line–conic crossings retain the chosen finite branch under Move and edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
import test_reviewed_circle_intersection as panel_fixture
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.finite_edge_point import NeedsReviewedEdgeBranch, finite_edge_point_parameters
from UI.model.reviewed_line_conic import (
    POINT_REVIEWED_LINE_CONIC, REVIEWED_LINE_CONIC_ARCHIVE, reviewed_line_conic_branches,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, ellipse=True):
    box = cad.Box(16.,3.,3.).translate((0.,-1.5,1.5))
    if ellipse:
        face = cad.Face(cad.Wire([cad.Edge.make_ellipse(6.,3.)]))
        round_solid = cad.Solid.extrude(face,(0.,0.,3.))
    else:
        round_solid = cad.Cylinder(5.,3.).translate((0.,0.,1.5))
    stock = _frozen(box,round_solid)
    move = Feature.create('Position both bodies','move',{'translation':[0.,0.,0.]},stock.id)
    graph = FeatureGraph([stock,move])
    shape = graph.results[move.id]
    first = next(i for i,edge in enumerate(shape.edges())
                 if edge.geom_type == cad.GeomType.LINE
                 and all(abs(edge.position_at(t).Y) < 1.e-7 and abs(edge.position_at(t).Z-3.) < 1.e-7
                         for t in (0.,1.)))
    family = cad.GeomType.ELLIPSE if ellipse else cad.GeomType.CIRCLE
    second = next(i for i,edge in enumerate(shape.edges())
                  if edge.geom_type == family and abs(edge.position_at(.5).Z-3.) < 1.e-7)
    return graph,move,(first,second)


class ReviewedMixedGeometryTest(TestCase):
    def test_exact_finite_line_circle_and_ellipse_branch_and_refusal(self):
        line = cad.Edge.make_line((-8.,0.,0.),(8.,0.,0.))
        turn = cad.Pos(4.,-7.,11.)*cad.Rot(20.,-30.,40.)
        for curve, extent in ((cad.Edge.make_circle(5.),5.),(cad.Edge.make_ellipse(6.,3.),6.)):
            choices = reviewed_line_conic_branches(line,curve)
            shifted = reviewed_line_conic_branches(curve.moved(turn),line.moved(turn))
            for branch in (-1,1):
                expected = cad.Vector(branch*extent,0.,0.)
                np.testing.assert_allclose(tuple(choices[branch]),tuple(expected),atol=1.e-8)
                np.testing.assert_allclose(tuple(shifted[branch]),tuple(cad.Vertex(expected).moved(turn).center()),
                                           atol=1.e-8)
            with self.assertRaisesRegex(ValueError,'both exact intersections'):
                reviewed_line_conic_branches(cad.Edge.make_line((0.,0.,0.),(8.,0.,0.)),curve)

    def test_exact_brep_reopens_on_v683_after_rigid_placement(self):
        for ellipse in (False,True):
            with self.subTest(ellipse=ellipse):
                graph,move,indices = design(ellipse=ellipse)
                shape = graph.results[move.id]
                with self.assertRaises(NeedsReviewedEdgeBranch):
                    finite_edge_point_parameters(graph,move.id,shape,indices)
                params, original = finite_edge_point_parameters(graph,move.id,shape,indices[::-1],branch=1)
                self.assertEqual(params['method'],POINT_REVIEWED_LINE_CONIC)
                self.assertAlmostEqual(abs(original.X),6. if ellipse else 5.)
                self.assertAlmostEqual(original.Z,3.)
                line = shape.edges()[indices[0]]
                actual = line.position_at(1.)-line.position_at(0.)
                self.assertGreater(actual.dot(original-line.center()),0.)
                node = Feature.create('Reviewed gap location','datum_point',params)
                graph = graph.inserting(len(graph.features),[node])
                angles, delta = (12.,-27.,44.), (3.,-4.,1.)
                graph.edit(move.id,parameters={'rotation':list(angles),'translation':list(delta)})
                target = cad.Vertex(original).moved(cad.Pos(*delta)*cad.Rot(*angles)).center()
                np.testing.assert_allclose(tuple(graph.results[node.id]),tuple(target),atol=1.e-8)
                with TemporaryDirectory() as work:
                    snapshot = Path(work,'Reviewed line and conic.fcad')
                    save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                    with ZipFile(snapshot) as archive:
                        manifest=json.loads(archive.read('manifest.json'))
                        self.assertEqual(manifest['version'],REVIEWED_LINE_CONIC_ARCHIVE)
                self.assertEqual(opened.to_data(),graph.to_data())
                np.testing.assert_allclose(tuple(opened.results[node.id]),tuple(target),atol=1.e-8)


class ReviewedMixedPanelTest(TestCase):
    drive = panel_fixture.ReviewedCircularPanelTest.drive

    def setUp(self):
        import test_finite_edge_point_dialog as base
        base.FiniteEdgePointPanelTest.setUp(self)
        self.graph,self.pose,self.slots = design()
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.manager.selected_edge_indices = set(self.slots)
        self.before = self.graph.to_data()

    def test_choose_one_of_two_native_line_ellipse_crossings_and_undo(self):
        def review(dialog, confirm):
            self.assertIsNone(dialog.branch.currentData())
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(len(dialog.actors),4)
            self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
            dialog.branch.setCurrentIndex(dialog.branch.findData(-1))
            self.assertTrue(dialog.ok.isEnabled(),dialog.status.text())
            self.assertAlmostEqual(abs(dialog.point.X),6.)
            if confirm:
                dialog.ok.click()
            else:
                dialog.reject()

        self.assertFalse(self.drive(lambda dialog: review(dialog,False)))
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertTrue(self.drive(lambda dialog: review(dialog,True)))
        point = self.manager.parametric_graph.features[-1]
        self.assertEqual(point.parameters['method'],POINT_REVIEWED_LINE_CONIC)
        self.assertEqual(point.parameters['branch'],-1)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
