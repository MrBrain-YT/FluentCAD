import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.sketch_spline_cylinder_closest import closest_spline_on_cylinder,SPLINE_CYLINDER_CLOSEST,SPLINE_CYLINDER_ARCHIVE
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_project_ellipse_cylinder import side


class SplineCylinderClosestTest(unittest.TestCase):
    def assert_nearest(self,source,result,face):
        self.assertEqual(result.geom_type,cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        for t in np.linspace(0.,1.,65):
            point=cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(result.distance_to(point),face.distance_to(point),places=6)
        for t in (.1,.25,.5,.75,.9):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))),1.e-7)

    def test_closed_periodic_spline_is_one_circle_and_axial_rim_clamp(self):
        points=[(8.*math.cos(t)+.5,4.*math.sin(t)-.3,12.) for t in np.linspace(0.,math.tau,9)[:-1]]
        source=cad.Edge.make_spline(points,periodic=True)
        face=side()
        before,old_face=_brep(source),_brep(face)
        result=closest_spline_on_cylinder(source,face)
        self.assertTrue(result.is_closed)
        self.assertAlmostEqual(result.length,10.*math.pi)
        self.assertAlmostEqual(result.position_at(.4).Z,8.)
        self.assert_nearest(source,result,face)
        reverse=closest_spline_on_cylinder(source.reversed(),face)
        self.assertLess((reverse.position_at(.2)-result.position_at(.8)).length,1.e-7)
        self.assertEqual(_brep(source),before)
        self.assertEqual(_brep(face),old_face)

    def test_directed_rational_arc_angular_clamp_and_rigid_transformation(self):
        source=cad.Edge.make_bezier((8.,-3.,3.),(9.,2.,3.),(2.,7.,3.),(-2.,8.,3.),
                                   weights=[1.,.8,1.3,1.])
        face=side(angle=100.)
        result=closest_spline_on_cylinder(source,face)
        self.assertFalse(result.is_closed)
        self.assert_nearest(source,result,face)
        np.testing.assert_allclose(tuple(result.position_at(0.)),(5.,0.,3.),atol=1.e-7)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(20.,-40.,14.)
        moved=closest_spline_on_cylinder(source.moved(pose),face.moved(pose))
        self.assert_nearest(source.moved(pose),moved,face.moved(pose))
        for t in (0.,.3,.7,1.):
            self.assertLess((moved.position_at(t)-result.moved(pose).position_at(t)).length,1.e-7)

    def test_axis_touch_azimuth_reversal_and_skew_spline_refuse(self):
        face=side()
        through=cad.Edge.make_bezier((-3.,0.,3.),(-1.,0.,3.),(1.,0.,3.),(3.,0.,3.))
        with self.assertRaisesRegex(ValueError,'reaches the cylinder axis'):
            closest_spline_on_cylinder(through,face)
        reverse=cad.Edge.make_bezier((8.,-2.,3.),(8.,4.,3.),(8.,-3.,3.))
        with self.assertRaisesRegex(ValueError,'reverses|ambiguous'):
            closest_spline_on_cylinder(reverse,face)
        tilt=cad.Edge.make_bezier((8.,-2.,3.),(8.,0.,4.),(8.,2.,3.))
        with self.assertRaisesRegex(ValueError,'perpendicular'):
            closest_spline_on_cylinder(tilt,face)
        gap=cad.Edge.make_bezier((-1.,-8.,3.),(-4.,-8.,3.),(-8.,3.,3.))
        with self.assertRaisesRegex(ValueError,'ambiguous between'):
            closest_spline_on_cylinder(gap,side(angle=100.))

    def scene(self):
        cylinder=Feature.create('Cylinder','primitive',{'type':'cylinder','dimensions':[5.,8.]})
        datum=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,1.]})
        curve=Feature.create('Rational arc','planar_sketch',{'points':{'a':[8.,-3.],'b':[9.,2.],
                                'c':[2.,7.],'d':[-2.,8.]},'entities':[{'type':'nurbs','degree':3,
                                'points':list('abcd'),'knots':[0.]*4+[1.]*4,'weights':[1.,.8,1.3,1.]}]},datum.id)
        graph=FeatureGraph([cylinder,datum,curve])
        (key,_),=named_surface_projection_curves(graph.results[curve.id])
        index=next(i for i,face in enumerate(graph.latest_solid.faces()) if face.geom_type==cad.GeomType.CYLINDER)
        link,geom=make_surface_projection(curve.id,graph.results[curve.id],key,cylinder.id,graph.latest_solid,index,
                                      graph.body_names[cylinder.id],closest=True)
        dest=Feature.create('Projection','planar_sketch',{'entities':[],'links':[link]},datum.id)
        graph=graph.inserting(len(graph.features),[dest])
        return graph,cylinder,datum,curve,dest,index,link,geom

    def test_associative_archive_and_source_parameter_replay(self):
        graph,cylinder,datum,curve,dest,index,link,geom=self.scene()
        self.assertEqual(link['direction_mode'],SPLINE_CYLINDER_CLOSEST)
        with TemporaryDirectory() as loc:
            path=Path(loc,'closest.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),SPLINE_CYLINDER_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.edit(datum.id,parameters={'origin':[0.,0.,2.]})
        self.assertFalse(loaded.link_issues)
        self.assertEqual(loaded.results[dest.id].linked_edges[0][0],geom.edges[0][0])
        self.assertAlmostEqual(loaded.results[dest.id].linked_edges[0][1].position_at(.3).Z,2.)
        loaded.edit(cylinder.id,parameters={'type':'cylinder','dimensions':[6.,8.]})
        self.assertFalse(loaded.link_issues)
        self.assertAlmostEqual(loaded.results[dest.id].linked_edges[0][1].radius,6.)
        self.assertEqual(loaded.results[dest.id].linked_edges[0][0],geom.edges[0][0])

    def test_session_relink_preserves_native_spline_source_type(self):
        graph,cylinder,datum,curve,dest,index,link,geom=self.scene()
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,dest.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a,**kw:Mock())
        manager.refresh_camera_clipping=Mock()
        session=SketchSurfaceProjectionSession(manager,curve.id,cylinder.id,lambda:('closest',None),
                                               repair_id=link['id'])
        session.source=next(iter(session.lines))
        session.face=index
        session.closest_guides=True
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'],SPLINE_CYLINDER_CLOSEST)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertGreater(len(session.preview),1)
        session.close()
