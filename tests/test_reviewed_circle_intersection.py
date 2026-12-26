"""A reviewed circular branch is explicit, body-local, and never chosen silently."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore

import test_finite_edge_point_dialog as panel_fixture
from test_round_face_modifications import _frozen
from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.finite_edge_point import NeedsReviewedEdgeBranch, finite_edge_point_parameters
from UI.model.reviewed_circle_point import (
    POINT_REVIEWED_CIRCLE_PAIR, REVIEWED_CIRCLE_PAIR_ARCHIVE, circular_intersection_branches, reviewed_circle_point,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    stock = _frozen(cad.Cylinder(5.,3.).translate((0.,0.,1.5)),
                    cad.Cylinder(5.,3.).translate((6.,0.,1.5)))
    pose = Feature.create('Position both circles','move',{'translation':[0.,0.,0.]},stock.id)
    graph = FeatureGraph([stock,pose])
    shape = graph.results[pose.id]
    slots = [next(i for i,edge in enumerate(shape.edges())
                  if edge.geom_type == cad.GeomType.CIRCLE
                  and (cad.Vector(edge.geom_adaptor().Circle().Location().Coord()) - cad.Vector(x,0.,3.)).length < 1.e-7)
             for x in (0.,6.)]
    return graph,pose,tuple(slots)


class ReviewedCircularGeometryTest(TestCase):
    def test_exact_two_branches_reverse_and_rigid_move_without_camera(self):
        first = cad.Edge.make_circle(5.)
        second = cad.Edge.make_circle(5.,plane=cad.Plane(origin=(6.,0.,0.)))
        pose = cad.Pos(4.,-7.,11.) * cad.Rot(20.,-30.,40.)
        for side in (-1,1):
            wanted = (3.,side*4.,0.)
            np.testing.assert_allclose(tuple(reviewed_circle_point(first,second,side)),wanted,atol=1.e-8)
            np.testing.assert_allclose(tuple(reviewed_circle_point(first.reversed(),second,side)),wanted,atol=1.e-8)
            expected = cad.Vertex(*wanted).moved(pose).center()
            np.testing.assert_allclose(tuple(reviewed_circle_point(first.moved(pose),second.moved(pose),side)),
                                       tuple(expected),atol=1.e-8)
        arc = cad.Edge.make_circle(5.,start_angle=0.,end_angle=90.)
        with self.assertRaisesRegex(ValueError,'both exact intersections'):
            circular_intersection_branches(arc,second)
        with self.assertRaisesRegex(ValueError,'stable transverse'):
            circular_intersection_branches(first,second.translate((4.,0.,0.)))
        with self.assertRaisesRegex(ValueError,'explicit circular'):
            reviewed_circle_point(first,second,True)

    def test_pinned_branch_local_orientation_recomputes_and_reopens(self):
        graph,pose,slots = design()
        shape = graph.results[pose.id]
        with self.assertRaises(NeedsReviewedEdgeBranch):
            finite_edge_point_parameters(graph,pose.id,shape,slots)
        params, point = finite_edge_point_parameters(graph,pose.id,shape,slots,branch=1)
        self.assertEqual(params['method'],POINT_REVIEWED_CIRCLE_PAIR)
        self.assertEqual(len({ref['body_id'] for ref in params['references']}),2)
        self.assertTrue(all(ref['body_frame'] and not ref['track_survivors'] for ref in params['references']))
        item = Feature.create('Reviewed circular crossing','datum_point',params)
        graph = graph.inserting(len(graph.features),[item])
        np.testing.assert_allclose(tuple(point),(3.,4.,3.),atol=1.e-8)
        angles = (12.,-27.,44.)
        shift = (3.,-4.,1.)
        graph.edit(pose.id,parameters={'rotation':list(angles),'translation':list(shift)})
        location = cad.Pos(*shift)*cad.Rot(*angles)
        expected = cad.Vertex(*tuple(point)).moved(location).center()
        np.testing.assert_allclose(tuple(graph.results[item.id]),tuple(expected),atol=1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work,'Reviewed branch.fcad')
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(snapshot,include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'],REVIEWED_CIRCLE_PAIR_ARCHIVE)
                bad = Path(work,'Premature downgrade.fcad')
                with ZipFile(bad,'w') as tampered:
                    for member in archive.namelist():
                        if member == 'manifest.json':
                            tampered.writestr(member,json.dumps({**manifest,'version':681}))
                        else:
                            tampered.writestr(member,archive.read(member))
            with self.assertRaisesRegex(ValueError,'archive data'):
                load_snapshot(bad,include_feature_graph=True)
        self.assertEqual(opened.to_data(),graph.to_data())
        np.testing.assert_allclose(tuple(opened.results[item.id]),tuple(expected),atol=1.e-8)
        before = opened.to_data()
        with self.assertRaisesRegex(ValueError,'original oriented support'):
            opened.edit(item.id,parameters={**params,'local_branch_normal':[1.,0.,0.]})
        self.assertEqual(opened.to_data(),before)


class ReviewedCircularPanelTest(TestCase):
    def setUp(self):
        panel_fixture.FiniteEdgePointPanelTest.setUp(self)
        self.graph,self.pose,self.slots = design()
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.manager.selected_edge_indices = set(self.slots)
        self.before = self.graph.to_data()

    def drive(self, callback, edit=None):
        failures = []

        def step():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog,FiniteEdgePointDialog)
                self.assertTrue(dialog.branch.isVisibleTo(dialog))
                self.assertTrue(dialog.property('anchorUnderCube'))
                self.assertEqual(dialog.branch.count(),3)
                callback(dialog)
            except BaseException as exc:
                failures.append(exc)
                if dialog is not None:
                    dialog.reject()
        watchdog = QtCore.QTimer(self.owner.window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: self.owner.panel_inputs.active_dialog.reject()
                                 if self.owner.panel_inputs.active_dialog is not None else None)
        watchdog.start(8000)
        QtCore.QTimer.singleShot(0,step)
        try:
            if edit is None:
                result = self.owner.create_point_through_two_edges(self.manager.parametric_graph)
            else:
                result = self.owner.edit_feature_settings(edit)
        finally:
            watchdog.stop()
        if failures:
            raise failures[0]
        self.assertFalse(self.manager.interaction_locked)
        self.assertTrue(self.owner.operation_panel.isHidden())
        return result

    def test_preselection_reviews_two_points_before_commit_and_edit_switches_branch(self):
        def review(dialog, confirm):
            self.assertIsNone(dialog.branch.currentData())
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(len(dialog.actors),4)
            self.assertTrue(all(not actor.GetPickable() for actor in dialog.actors))
            self.assertEqual(self.manager.parametric_graph.to_data(), self.before)
            dialog.branch.setCurrentIndex(dialog.branch.findData(1))
            self.assertTrue(dialog.ok.isEnabled())
            first, second = sorted(self.slots)
            direction = self.manager.current_part.edges()[second].geom_adaptor().Circle().Location().X()
            orientation = 1. if direction > 3. else -1.
            np.testing.assert_allclose(tuple(dialog.point),(3.,4.*orientation,3.),atol=1.e-8)
            if confirm:
                dialog.ok.click()
            else:
                dialog.reject()

        self.assertFalse(self.drive(lambda dialog: review(dialog,False)))
        self.assertEqual(self.manager.parametric_graph.to_data(), self.before)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.selected_edge_indices,set(self.slots))
        self.assertTrue(self.drive(lambda dialog: review(dialog,True)))
        point = self.manager.parametric_graph.features[-1]
        stored = self.manager.parametric_graph.results[point.id]
        self.assertEqual(point.parameters['branch'],1)
        self.assertEqual(len(self.manager.graph_undo),1)

        def switch(dialog):
            self.assertEqual(dialog.branch.currentData(),1)
            dialog.branch.setCurrentIndex(dialog.branch.findData(-1))
            self.assertTrue(dialog.ok.isEnabled())
            np.testing.assert_allclose(tuple(dialog.point),(3.,-stored.Y,3.),atol=1.e-8)
            dialog.ok.click()

        self.assertTrue(self.drive(switch,point))
        self.assertEqual(self.manager.parametric_graph.feature_step(point.id).parameters['branch'],-1)
        self.assertEqual(len(self.manager.graph_undo),2)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.feature_step(point.id).parameters['branch'],1)
