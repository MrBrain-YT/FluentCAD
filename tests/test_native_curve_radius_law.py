"""Variable radius law along true open elliptical and polynomial spline edges."""
from math import isclose
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature,FeatureGraph,RebuildError
from UI.model.fillet_radius_law import (
    NATIVE_RADIUS_LAW,NATIVE_RADIUS_ARCHIVE,add_point_radius_law,verify_native_law,
    radius_point_endpoints,arc_station_positions,native_radius_bound,
)
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.surface_operations import fillet_edge_groups
from UI.model.snapshot import load_snapshot,save_snapshot
from test_spatial_coons_patch import edge
from test_sheet_base_flange import archive_version


def stock(mode):
    if mode=='ellipse':
        arc=cad.Edge.make_ellipse(10.,6.,start_angle=15.,end_angle=130.)
        a,b=arc.position_at(0.),arc.position_at(1.)
        wire=cad.Wire([arc,cad.Edge.make_line(b,(0.,0.,0.)),cad.Edge.make_line((0.,0.,0.),a)])
    else:
        arc=edge(((0.,0.,0.),(2.,-1.,0.),(6.,-1.,0.),(8.,0.,0.)))
        a,b=arc.position_at(0.),arc.position_at(1.)
        wire=cad.Wire([arc,cad.Edge.make_line(b,(8.,5.,0.)),cad.Edge.make_line((8.,5.,0.),(0.,5.,0.)),
                       cad.Edge.make_line((0.,5.,0.),a)])
    return cad.Solid.extrude(cad.Face(wire),cad.Vector(0,0,10.))


def locate(body,mode):
    kinds=(cad.GeomType.ELLIPSE,) if mode=='ellipse' else (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
    return next(i for i,e in enumerate(body.edges()) if e.geom_type in kinds and abs(e.center().Z-10.)<1.e-6)


class NativeCurveLawTest(unittest.TestCase):
    def test_curvilinear_marker_positions_and_orientation_preserved_after_rigid_placement(self):
        for mode in ('ellipse','polynomial'):
            with self.subTest(mode=mode):
                source=stock(mode)
                i=locate(source,mode)
                selected=source.edges()[i]
                start,end=radius_point_endpoints(source,i,native=mode)
                percentages=(0.,20.,43.,75.,100.)
                points=arc_station_positions(source,i,start,end,percentages)
                adaptor=BRepAdaptor_Curve(selected.wrapped)
                curve,first,last=native_curve(selected)
                forward=(cad.Vector(start)-cad.Vector(adaptor.Value(first).Coord())).length<1.e-7
                for p,point in zip(percentages,points,strict=True):
                    location=cad.Vector(point)
                    projector=GeomAPI_ProjectPointOnCurve(location.to_pnt(),curve,first,last)
                    self.assertLess(projector.LowerDistance(),1.e-7)
                    t=projector.LowerDistanceParameter()
                    length=GCPnts_AbscissaPoint.Length_s(adaptor,first,t) if forward else GCPnts_AbscissaPoint.Length_s(adaptor,t,last)
                    self.assertAlmostEqual(length/selected.length,p/100,places=6)
                pose=cad.Location((20.,5.,0.),(0.,0.,172.))
                moved=source.moved(pose)
                k=locate(moved,mode)
                actual=arc_station_positions(moved,k,*radius_point_endpoints(moved,k,native=mode),percentages)
                for a,b in zip(points,actual,strict=True):
                    self.assertLess((cad.Vertex(*a).moved(pose).center()-cad.Vector(b)).length,1.e-7)

    def test_native_kernel_law_at_actual_length_stations_and_valid_solid(self):
        for mode in ('ellipse','polynomial'):
            with self.subTest(mode=mode):
                source=stock(mode)
                idx=locate(source,mode)
                selected=source.edges()[idx]
                builder=BRepFilletAPI_MakeFillet(source.wrapped)
                contour,spans=add_point_radius_law(builder,selected,.5,.8,((40.,1.1),(75.,.9)),
                                                  curved_source=source,native=mode)
                self.assertEqual(builder.NbEdges(contour),1)
                builder.Build()
                self.assertTrue(builder.IsDone())
                verify_native_law(builder,selected,contour,spans,mode)
                law=builder.GetLaw(contour,selected.wrapped)
                for p,r in spans:
                    self.assertAlmostEqual(law.Value(p*builder.Length(contour)),r,places=6)
                self.assertTrue(cad.Compound(builder.Shape()).is_valid)
                result=fillet_edge_groups(source,[((idx,),.5,.8,((40.,1.1),(75.,.9)),False,True,mode)])
                self.assertLess(result.volume,source.volume)
                self.assertTrue(result.is_valid)

    def test_native_explicit_archive_rebuild_radius_edit_and_untouched_other_body(self):
        for mode in ('ellipse','polynomial'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as loc:
                other=cad.Solid.make_box(2,3,4,cad.Plane((30,0,0)))
                original=cad.Part([stock(mode),other])
                source=Feature.create('Stock','frozen_body',{'brep':encode_body(original)})
                base=FeatureGraph([source])
                part=base.results[source.id]
                idx=locate(part,mode)
                ref=make_reference(source.id,part,'edge',idx,base.body_names[source.id],body_frame=True)
                group={'edges':[ref],'radius':.5,'end_radius':.8,'radius_points':[{'position_percent':42.,'radius':.7}],
                       'reviewed_edges':True,NATIVE_RADIUS_LAW:mode}
                feature=Feature.create('Native Fillet','fillet',{'edge_groups':[group]},source.id)
                graph=base.inserting(len(base.features),[feature])
                first=graph.latest_solid
                self.assertTrue(first.solids()[1].is_same(part.solids()[1]))
                new_group={**group,'radius_points':[{'position_percent':42.,'radius':1.3}]}
                revised=graph.replacing(Feature(feature.id,feature.name,feature.kind,{'edge_groups':[new_group]},source.id))
                self.assertLess(revised.latest_solid.volume,first.volume)
                self.assertTrue(revised.latest_solid.solids()[1].is_same(part.solids()[1]))
                path=Path(loc,'native.fcad')
                save_snapshot(path,revised.latest_solid,[],[],feature_graph=revised)
                self.assertEqual(archive_version(path),NATIVE_RADIUS_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(),revised.to_data())
                self.assertAlmostEqual(loaded.latest_solid.volume,revised.latest_solid.volume,places=5)
                for invalid in (False,'arc','invalid'):
                    with self.assertRaises((ValueError,RebuildError)):
                        revised.replacing(Feature(feature.id,feature.name,feature.kind,
                            {'edge_groups':[dict(new_group,**{NATIVE_RADIUS_LAW:invalid})]},source.id))
                with ZipFile(path) as archive:
                    contents={name:archive.read(name) for name in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                manifest['version']=277
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(path,'w') as archive:
                    for name,data in contents.items():archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'archive version'):
                    load_snapshot(path,include_feature_graph=True)

    def test_radius_clearance_rejects_non_monotone_and_incorrect_modes(self):
        for mode in ('ellipse','polynomial'):
            shape=stock(mode)
            i=locate(shape,mode)
            maximum=native_radius_bound(shape.edges()[i],mode)
            self.assertGreater(maximum,1.)
            with self.assertRaisesRegex(ValueError,'curvature clearance'):
                fillet_edge_groups(shape,[((i,),.5,.8,((40.,maximum*1.1),),False,True,mode)])
            other='ellipse' if mode=='polynomial' else 'polynomial'
            with self.assertRaisesRegex(ValueError,'saved radius law'):
                radius_point_endpoints(shape,i,native=other)
        from UI.model.fillet_radius_law import polynomial_radius_bound
        returning=edge(((0.,0.,0.),(7.,3.,0.),(-2.,3.,0.),(4.,0.,0.)))
        with self.assertRaisesRegex(ValueError,'monotone'):
            polynomial_radius_bound(returning)
        closed=cad.extrude(cad.Ellipse(10.,6.),amount=4.)
        i=next(i for i,e in enumerate(closed.edges()) if e.geom_type==cad.GeomType.ELLIPSE)
        with self.assertRaisesRegex(ValueError,'open elliptical arc'):
            radius_point_endpoints(closed,i,native='ellipse')


class NativeRadiusPanelTest(unittest.TestCase):
    def test_real_variable_radius_panel_station_control_and_saved_mode(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.extrude_dialog import SolidFeatureDialog
        from UI.model.ActionManager import ActionManager
        from UI.main.parametric_operations import commit_parametric_operation

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        shape=cad.Part([stock('ellipse')])
        source=Feature.create('Elliptic stock','frozen_body',{'brep':encode_body(shape)})
        graph=FeatureGraph([source])
        manager.install_parametric_graph(graph,reset_history=True)
        index=locate(manager.current_part,'ellipse')
        window=QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        dialog=SolidFeatureDialog(manager,'fillet_selected',window,edge_indices=[index])
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.clear_preview)
        dialog.radius_type.setCurrentIndex(dialog.radius_type.findData('variable'))
        dialog.controls['value'].setValue(.5)
        dialog.controls['end_radius'].setValue(.8)
        dialog.fillet_sets[0].points[:]=[(42.,1.2)]
        dialog.update_preview()
        self.assertIsNotNone(dialog._fillet_endpoints())
        self.assertEqual(dialog.fillet_values()[0][6],'ellipse')
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        commit_parametric_operation(manager,dialog)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(saved.kind,'fillet')
        self.assertEqual(saved.parameters['edge_groups'][0][NATIVE_RADIUS_LAW],'ellipse')
        self.assertEqual(saved.parameters['edge_groups'][0]['radius_points'][0]['position_percent'],42.)
        self.assertTrue(manager.undo_solid())
