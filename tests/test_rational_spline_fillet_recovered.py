"""Weighted native splines retain authored radius stations and topology."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fillet_radius_law import (
    NATIVE_RADIUS_LAW, RATIONAL_RADIUS_ARCHIVE, add_point_radius_law, verify_native_law, native_radius_bound,
)
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.rational_fillet_clearance import rational_radius_bound
from UI.model.snapshot import load_snapshot, save_snapshot
from test_native_curve_radius_law import locate


def rational_stock():
    arc = cad.Edge.make_bezier((0.,0.,0.),(4.,-1.6,0.),(8.,0.,0.),weights=[1.,.8,1.])
    start, end = arc.position_at(0.), arc.position_at(1.)
    wire = cad.Wire([arc,cad.Edge.make_line(end,(8.,5.,0.)),cad.Edge.make_line((8.,5.,0.),(0.,5.,0.)),
                     cad.Edge.make_line((0.,5.,0.),start)])
    return cad.Solid.extrude(cad.Face(wire),cad.Vector(0,0,10.))


class RationalSplineFilletTest(unittest.TestCase):
    def test_exact_native_radius_stations_and_curve_bound(self):
        source=rational_stock()
        edge=source.edges()[locate(source,'rational')]
        bound=rational_radius_bound(edge)
        self.assertGreater(bound, .8)
        self.assertAlmostEqual(bound,rational_radius_bound(edge.moved(cad.Location((32.,-21.,11.),(25.,14.,36.)))),
                               delta=1.e-7)
        maker=BRepFilletAPI_MakeFillet(source.wrapped)
        contour, authored=add_point_radius_law(maker,edge,.3,.44,((42.,.55),),curved_source=source,native='rational')
        maker.Build()
        self.assertTrue(maker.IsDone())
        verify_native_law(maker,edge,contour,authored,'rational')
        native=maker.GetLaw(contour,edge.wrapped)
        for station,radius in authored:
            self.assertAlmostEqual(native.Value(station*maker.Length(contour)),radius,places=6)
        self.assertTrue(cad.Compound(maker.Shape()).is_valid)
        self.assertLess(cad.Compound(maker.Shape()).volume,source.volume)
        with self.assertRaisesRegex(ValueError,'curvature clearance'):
            add_point_radius_law(BRepFilletAPI_MakeFillet(source.wrapped),edge,.3,.44,
                                 ((42.,1.1*native_radius_bound(edge,'rational')),),
                                 curved_source=source,native='rational')
        folded=cad.Edge.make_bezier((0.,0.,0.),(8.,0.,0.),(-3.,2.,0.),(4.,2.,0.),weights=[1.,.8,1.3,1.])
        with self.assertRaisesRegex(ValueError,'monotone'):
            rational_radius_bound(folded)

    def test_body_local_recipe_and_exact_archive(self):
        source=Feature.create('Weighted stock','frozen_body',{'brep':encode_body(cad.Part([rational_stock()]))})
        graph=FeatureGraph([source])
        ref=make_reference(source.id,graph.latest_solid,'edge',locate(graph.latest_solid,'rational'),
                           graph.body_names[source.id],body_frame=True)
        args={'edges':[ref],'reviewed_edges':True,'radius':.3,'end_radius':.44,
              'radius_points':[{'position_percent':42.,'radius':'mid'}],NATIVE_RADIUS_LAW:'rational'}
        feature=Feature.create('Rational variable fillet','fillet',{'edge_groups':[args]},source.id)
        built=graph.inserting(len(graph.features),[feature],parameters={'mid':'.55 mm'})
        initial=built.latest_solid.volume
        built.set_parameters({'mid':'.68 mm'})
        self.assertLess(built.latest_solid.volume,initial)
        with TemporaryDirectory() as loc:
            file=Path(loc,'rational-fillet.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(feature.id),feature)
            self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume,delta=1.e-7)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],RATIONAL_RADIUS_ARCHIVE)
            meta['version']=508
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'rational spline varying-radius law archive version'):
                load_snapshot(file)
