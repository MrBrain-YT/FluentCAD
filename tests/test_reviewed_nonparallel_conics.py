"""Reviewed native conic intersections in two drift-safe body-local planes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
from zipfile import ZipFile

import build123d as cad
import numpy as np

import test_finite_edge_point_dialog as base
import test_reviewed_circle_intersection as panel_fixture
from test_round_face_modifications import _frozen
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.finite_edge_point import NeedsReviewedEdgeBranch, finite_edge_point_parameters
from UI.model.reviewed_nonparallel_conics import (
    POINT_REVIEWED_NONPARALLEL_CONICS, REVIEWED_NONPARALLEL_CONICS_ARCHIVE, reviewed_nonparallel_conic_branches,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, circular=False, angle=39.):
    if circular:
        a = cad.Edge.make_circle(5.)
        b = cad.Edge.make_circle(5.)
    else:
        a = cad.Edge.make_ellipse(5.,3.)
        b = cad.Edge.make_ellipse(5.,4.)
    first = cad.Solid.extrude(cad.Face(cad.Wire([a])),(0.,0.,2.))
    second = cad.Solid.extrude(cad.Face(cad.Wire([b])),(0.,0.,3.)).rotate(cad.Axis.X,angle)
    stock = _frozen(first,second)
    move = Feature.create('Position both conic supports','move',{'translation':[0.,0.,0.]},stock.id)
    graph = FeatureGraph([stock,move])
    shape = graph.results[move.id]
    rims = sorted(i for i,edge in enumerate(shape.edges())
                  if edge.geom_type in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE) and edge.is_closed
                  and cad.Vector((edge.geom_adaptor().Circle() if circular
                                  else edge.geom_adaptor().Ellipse()).Location().Coord()).length < 1.e-7)
    if len(rims) != 2:
        raise AssertionError('The fixture must preserve both real conic rims.')
    return graph,move,tuple(rims)


class NonparallelConicBranchGeometryTest(TestCase):
    def test_exact_conic_pair_across_oblique_planes_tracks_sign_not_previous_camera(self):
        first = cad.Edge.make_ellipse(5.,3.)
        for angle in (39.,90.):
            with self.subTest(angle=angle):
                second = cad.Edge.make_ellipse(5.,4.).rotate(cad.Axis.X,angle)
                source = reviewed_nonparallel_conic_branches(first,second)
                for side in (-1,1):
                    np.testing.assert_allclose(tuple(source[side]),(side*5.,0.,0.),atol=1.e-8)
                transform = cad.Pos(4.,-7.,11.)*cad.Rot(20.,-30.,40.)
                moved = reviewed_nonparallel_conic_branches(first.reversed().moved(transform),second.moved(transform))
                for side in (-1,1):
                    target = cad.Vertex(5.*side,0.,0.).moved(transform).center()
                    np.testing.assert_allclose(tuple(moved[side]),tuple(target),atol=1.e-8)
                partial = cad.Edge.make_ellipse(5.,3.,start_angle=-45.,end_angle=45.)
                with self.assertRaisesRegex(ValueError,'both exact intersections'):
                    reviewed_nonparallel_conic_branches(partial,second)

    def test_lost_selected_branch_never_jumps_to_surviving_intersection(self):
        from UI.model.construction_geometry import point_through_circular_edges
        from UI.model.geometry_references import resolve_reference

        angle = np.deg2rad(39.)
        across = cad.Vector(0.,np.cos(angle),np.sin(angle))
        normal = cad.Vector(1.,0.,0.).cross(across)
        tilted = cad.Plane(origin=3.*across, x_dir=(1.,0.,0.), z_dir=normal)
        edge_a = cad.Edge.make_circle(5.)
        edge_b = cad.Edge.make_circle(np.sqrt(34.),plane=tilted)
        bodies = [cad.Solid.extrude(cad.Face(cad.Wire([edge])),direction)
                  for edge,direction in ((edge_a,(0.,0.,2.)),(edge_b,2.*normal))]
        stock = _frozen(*bodies)
        before_move = FeatureGraph([stock])
        body_a,body_b = before_move.body_names[stock.id]
        move = Feature.create('Position the second circular support', 'move',
                              {'body_targets':[body_b],'translation':[0.,0.,0.]}, stock.id)
        prefix = before_move.inserting(1,[move])
        shape = prefix.results[move.id]
        circles = [i for i,edge in enumerate(shape.edges()) if edge.geom_type == cad.GeomType.CIRCLE]
        indices = tuple(min(circles,key=lambda i:(cad.Vector(shape.edges()[i].geom_adaptor().Circle()
                        .Location().Coord())-center).length) for center in (cad.Vector(),3.*across))
        branches = reviewed_nonparallel_conic_branches(*(shape.edges()[i] for i in indices))
        kept = next(side for side,point in branches.items() if point.X < 0.)
        recipe, selected = finite_edge_point_parameters(prefix,move.id,shape,indices,branch=kept)
        np.testing.assert_allclose(tuple(selected),(-5.,0.,0.),atol=1.e-8)
        datum = Feature.create('Keep this branch, not its neighbor','datum_point',recipe)
        original = prefix.inserting(2,[datum])
        # Moving B by 2 X + 2 V preserves its circle and body identity.
        # Its intersection with X now satisfies (x-2)^2=34-25, so only +5
        # remains on the first circle. The saved branch at -5 is gone.
        changed = {'body_targets':[body_b], 'translation':list(cad.Vector(2.,0.,0.)+2.*across)}
        moved = FeatureGraph.from_data(prefix.to_data())
        moved.edit(move.id,parameters=changed)
        shifted = moved.results[move.id]
        resolved = [shifted.edges()[resolve_reference(ref,shifted,move.id,body_names=moved.body_names[move.id])]
                    for ref in recipe['references']]
        surviving = point_through_circular_edges(*resolved)
        np.testing.assert_allclose(tuple(surviving),(5.,0.,0.),atol=1.e-8)
        before = original.to_data()
        with self.assertRaisesRegex(ValueError,'both exact intersections'):
            original.edit(move.id,parameters=changed)
        self.assertEqual(original.to_data(),before)
        np.testing.assert_allclose(tuple(original.results[datum.id]),(-5.,0.,0.),atol=1.e-8)
        self.assertEqual(recipe['references'][0]['body_id'],body_a)

    def test_archived_real_circle_and_ellipse_pair_keep_body_local_order(self):
        for circular in (True,False):
            with self.subTest(circular=circular):
                graph,move,slots = design(circular=circular)
                shape = graph.results[move.id]
                with self.assertRaises(NeedsReviewedEdgeBranch):
                    finite_edge_point_parameters(graph,move.id,shape,slots)
                params, original = finite_edge_point_parameters(graph,move.id,shape,slots,branch=1)
                self.assertEqual(params['method'],POINT_REVIEWED_NONPARALLEL_CONICS)
                self.assertEqual(len({ref['body_id'] for ref in params['references']}),2)
                self.assertAlmostEqual(abs(original.X),5.)
                self.assertAlmostEqual(original.Z,0.)
                item = Feature.create('Reviewed angled conics','datum_point',params)
                graph = graph.inserting(len(graph.features),[item])
                angles, delta = (12.,-27.,44.), (3.,-4.,1.)
                graph.edit(move.id,parameters={'rotation':list(angles),'translation':list(delta)})
                target = cad.Vertex(original).moved(cad.Pos(*delta)*cad.Rot(*angles)).center()
                np.testing.assert_allclose(tuple(graph.results[item.id]),tuple(target),atol=1.e-8)
                with TemporaryDirectory() as work:
                    snapshot=Path(work,'Reviewed angled conic branch.fcad')
                    save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                    with ZipFile(snapshot) as archive:
                        manifest=json.loads(archive.read('manifest.json'))
                        self.assertEqual(manifest['version'],REVIEWED_NONPARALLEL_CONICS_ARCHIVE)
                self.assertEqual(opened.to_data(),graph.to_data())
                np.testing.assert_allclose(tuple(opened.results[item.id]),tuple(target),atol=1.e-8)


class NonparallelConicBranchPanelTest(TestCase):
    drive = panel_fixture.ReviewedCircularPanelTest.drive

    def setUp(self):
        base.FiniteEdgePointPanelTest.setUp(self)
        self.graph,self.pose,self.slots = design()
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.manager.selected_edge_indices = set(self.slots)
        self.before = self.graph.to_data()

    def test_angled_conic_options_use_panel_and_never_preselect_one(self):
        def review(dialog, confirm):
            self.assertIsNone(dialog.branch.currentData())
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(len(dialog.actors),4)
            self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
            dialog.branch.setCurrentIndex(dialog.branch.findData(-1))
            self.assertTrue(dialog.ok.isEnabled(),dialog.status.text())
            self.assertAlmostEqual(abs(dialog.point.X),5.)
            if confirm:
                dialog.ok.click()
            else:
                dialog.reject()

        self.assertFalse(self.drive(lambda dialog: review(dialog,False)))
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertTrue(self.drive(lambda dialog: review(dialog,True)))
        point = self.manager.parametric_graph.features[-1]
        self.assertEqual(point.parameters['method'],POINT_REVIEWED_NONPARALLEL_CONICS)
        self.assertEqual(point.parameters['branch'],-1)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
