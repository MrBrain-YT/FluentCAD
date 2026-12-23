"""Finite Bézier and spline normals are picked on the trimmed support."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.TopoDS import TopoDS
from PySide6 import QtWidgets

from UI.model.construction_geometry import AXIS_NORMAL_CURVED, build_construction
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_construction_normal import AXIS_NORMAL_SPLINE, SPLINE_NORMAL_ARCHIVE, axis_normal_on_native_spline
from test_exact_spline_spline_mixed_axis import mixed_pair
from test_exact_spline_spline_recovered import pair
from test_exact_weighted_spline_spline import weighted_pair
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_native_conic_hole,with_openings


def polynomial_point(u,v):
    return cad.Vector(8.*u,6.*v,.25*u*u+.2*v*v+u*v)


def polynomial_normal(u,v):
    return cad.Vector(8.,0.,.5*u+v).cross(cad.Vector(0.,6.,.4*v+u)).normalized()


def weighted_point_normal(u,v):
    numerator=.15*u*u+.24*v*v+.5*u*v
    weight=1.+.8*v
    dzdu=(.3*u+.5*v)/weight
    dzdv=((.48*v+.5*u)*weight-.8*numerator)/(weight*weight)
    normal=cad.Vector(8.,0.,dzdu).cross(cad.Vector(0.,6.,dzdv)).normalized()
    return cad.Vector(8.*u,6.*v,numerator/weight),normal


class SplineAxisNormalGeometryTest(unittest.TestCase):
    def test_exact_native_polynomial_direction_boundary_and_reversed_orientation(self):
        face,_=pair()
        original=_brep(face)
        flipped=cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
        for u,v in ((.1,.37),(.8,.33),(1.,0.),(.67,1.)):
            point=polynomial_point(u,v)
            normal=polynomial_normal(u,v)
            actual=axis_normal_on_native_spline(face,point)
            opposite=axis_normal_on_native_spline(flipped,point)
            self.assertLess((actual.position-point).length,1.e-9)
            self.assertLess((actual.direction-normal).length,1.e-8)
            self.assertLess((opposite.direction+normal).length,1.e-8)
        self.assertEqual(_brep(face),original)

    def test_weighted_native_direction_on_a_rigidly_moved_knot_grid(self):
        face,_=weighted_pair(tiled=True)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-17.,49.)
        rotated=face.moved(pose)
        for u,v in ((.38,.29),(.92,.56),(.43,.66)):
            point,normal=weighted_point_normal(u,v)
            world=cad.Vertex(point).moved(pose).center()
            toward=cad.Vertex(point+normal).moved(pose).center()
            target=axis_normal_on_native_spline(rotated,world)
            self.assertLess((target.position-world).length,1.e-9)
            self.assertLess((target.direction-(toward-world)).length,1.e-8)

    def test_holes_finite_trim_and_same_uv_off_surface_are_not_accepted(self):
        face,_=pair()
        face=with_native_conic_hole(face,center=(.57,.48),radii=(.13,.09),rotation=.2)
        original=_brep(face)
        for point in (polynomial_point(.57,.48),polynomial_point(1.05,.48),
                      polynomial_point(.24,.23)+cad.Vector(0.,0.,.001)):
            with self.subTest(point=point),self.assertRaisesRegex(ValueError,'finite trimmed spline'):
                axis_normal_on_native_spline(face,point)
        self.assertAlmostEqual(axis_normal_on_native_spline(face,polynomial_point(.24,.23))
                               .direction.dot(polynomial_normal(.24,.23)),1.,places=9)
        self.assertEqual(_brep(face),original)
        trimmed=with_openings(pair()[0],((.3,.44,.25,.5),))
        with self.assertRaisesRegex(ValueError,'finite trimmed spline'):
            axis_normal_on_native_spline(trimmed,polynomial_point(.37,.33))

    def test_subrectangle_uses_face_bounds_not_the_untrimmed_spline_basis(self):
        full,_=pair()
        support=BRep_Tool.Surface_s(full.wrapped)
        face=cad.Face(BRepBuilderAPI_MakeFace(support,.18,.79,.13,.69,1.e-7).Face())
        for u,v in ((.18,.13),(.44,.55),(.79,.69)):
            axis=axis_normal_on_native_spline(face,polynomial_point(u,v))
            self.assertLess((axis.direction-polynomial_normal(u,v)).length,1.e-8)
        for u,v in ((.1,.4),(.5,.8)):
            with self.assertRaisesRegex(ValueError,'finite trimmed spline'):
                axis_normal_on_native_spline(face,polynomial_point(u,v))

    def test_internal_c0_crease_is_rejected_but_adjacent_regular_points_work(self):
        _,surface=mixed_pair()
        native=BRep_Tool.Surface_s(surface.wrapped)
        seam=cad.Vector(native.Value(.5,.41).Coord())
        with self.assertRaisesRegex(ValueError,'internal knot'):
            axis_normal_on_native_spline(surface,seam)
        for u in (.49,.51):
            point=cad.Vector(native.Value(u,.41).Coord())
            direction=axis_normal_on_native_spline(surface,point).direction
            self.assertAlmostEqual(direction.length,1.)
            self.assertGreater(direction.Z,.9)


def datum_point_at(u,v):
    return {'method':'point','references':[{'kind':'coordinates','point':list(polynomial_point(u,v))}]}


def spline_stock():
    cap,_=pair()
    body=cad.Solid.extrude(cap,(0.,0.,-4.))
    source=Feature.create('Native spline stock','frozen_body',{'brep':encode_body(cad.Part([body]))})
    point=Feature.create('Witness point','datum_point',datum_point_at(.22,.39))
    graph=FeatureGraph([source,point])
    surface=max((i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.BEZIER),
                key=lambda i:graph.latest_solid.faces()[i].center().Z)
    return graph,source,point,surface


class SplineAxisNormalHistoryTest(unittest.TestCase):
    def test_real_feature_follows_named_point_preserves_body_identity_and_native_recipe(self):
        graph,source,point,index=spline_stock()
        face=make_reference(source.id,graph.latest_solid,'face',index,graph.body_names[source.id],body_frame=True)
        refs=[{'kind':'face','reference':face},{'kind':'datum_point','feature_id':point.id}]
        with self.assertRaisesRegex(ValueError,'original curved normal support'):
            build_construction('datum_axis',{'method':AXIS_NORMAL_CURVED,'references':refs},
                               graph.results,graph.body_names,float)
        axis=Feature.create('Native spline normal','datum_axis',{'method':AXIS_NORMAL_SPLINE,'references':refs})
        instantiated=graph.inserting(len(graph.features),[axis])
        self.assertSetEqual(feature_dependencies(axis),{source.id,point.id})
        self.assertEqual(instantiated.body_names[source.id],graph.body_names[source.id])
        self.assertLess((instantiated.results[axis.id].direction-polynomial_normal(.22,.39)).length,1.e-8)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Spline normal.fcad')
            save_snapshot(file,instantiated.latest_solid,[],[],feature_graph=instantiated)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(axis.id),axis)
            loaded.edit(point.id,parameters=datum_point_at(.72,.61))
            self.assertLess((loaded.results[axis.id].position-polynomial_point(.72,.61)).length,1.e-8)
            self.assertLess((loaded.results[axis.id].direction-polynomial_normal(.72,.61)).length,1.e-8)
            baseline=loaded.to_data()
            with self.assertRaisesRegex(ValueError,'finite trimmed spline'):
                loaded.edit(point.id,parameters=datum_point_at(.72,1.5))
            self.assertEqual(loaded.to_data(),baseline)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_NORMAL_ARCHIVE)
            meta['version']-=1
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in files.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'native spline normal axis archive'):
                load_snapshot(file)

    def test_real_viewport_selection_routes_native_face_and_rim_vertex_to_new_axis(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,source,_,index=spline_stock()
        plotter=pv.Plotter(off_screen=True,window_size=(530,390))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager=ActionManager(plotter)
        baseline=[]
        manager.timeline_callback=lambda:baseline.append(manager.parametric_graph.to_data())
        status=[]
        owner.report_status=status.append
        manager.install_parametric_graph(graph,reset_history=True)
        original=manager.parametric_graph.to_data()
        manager.selected_face_ids={index}
        manager.selected_face_id=index
        here=tuple(polynomial_point(0.,0.))
        vertex=next(v for v in manager.current_part.vertices() if (v.center()-cad.Vector(here)).length<1.e-8)
        manager.selected_vertices={tuple(vertex.center()):None}
        owner.create_axis_normal_through_point(manager.parametric_graph)
        self.assertTrue(status)
        feature=manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters.get('method'),AXIS_NORMAL_SPLINE,status)
        self.assertIn(source.id,feature_dependencies(feature))
        self.assertLess((manager.parametric_graph.results[feature.id].position-cad.Vector(here)).length,1.e-8)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].direction.Z,1.)
