"""Nested DXF block placement preserves affine geometry and explicit layers."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import ezdxf
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_dxf_import_dialog import SketchDXFImportDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dxf import dxf_layer_names, import_sketch_dxf
from UI.model.snapshot import load_snapshot, save_snapshot


def pose(point, *, rotation, scale, insert, base=(0.,0.)):
    """Independently apply DXF's translate-after-scale/rotate formula."""
    dx=(point[0]-base[0])*scale[0]
    dy=(point[1]-base[1])*scale[1]
    angle=math.radians(rotation)
    c,s=math.cos(angle),math.sin(angle)
    return insert[0]+c*dx-s*dy, insert[1]+s*dx+c*dy


def emit(drawing, *, with_array=False):
    plate=drawing.blocks.new('Plate',base_point=(1.,-2.))
    plate.add_circle((2.,1.),1.8)
    plate.add_arc((2.,1.),2.3,25.,140.,dxfattribs={'layer':'Trim'})
    plate.add_line((1.,-2.),(7.,-2.),dxfattribs={'layer':'Construction'})
    plate.add_text('This annotation must not appear in the sketch',dxfattribs={'layer':'Notes'})
    plate.add_lwpolyline([(1.,5.,.5),(5.,5.,0.),(5.,8.,0.)],format='xyb',
                         dxfattribs={'layer':'Bend'})
    mount=drawing.blocks.new('Mount',base_point=(4.,3.))
    inner={'rotation':37.,'xscale':-1.4,'yscale':.9,'layer':'Panel'}
    if with_array:
        inner.update(row_count=2,column_count=2,row_spacing=12.,column_spacing=15.)
    mount.add_blockref('Plate',(11.,-2.),dxfattribs=inner)
    mount.add_line((4.,3.),(5.,3.))
    outer=drawing.modelspace().add_blockref('Mount',(-4.,9.),dxfattribs={
        'rotation':-23.,'xscale':2.2,'yscale':.55,'layer':'Placement',
    })
    return outer


def world(point):
    inner=pose(point,rotation=37.,scale=(-1.4,.9),insert=(11.,-2.),base=(1.,-2.))
    return pose(inner,rotation=-23.,scale=(2.2,.55),insert=(-4.,9.),base=(4.,3.))


def make_graph(record, plane=None):
    support=Feature.create('Target plane','datum_plane',plane or {})
    sketch=Feature.create('DXF contours','planar_sketch',record,support.id)
    return FeatureGraph([support,sketch]),support,sketch


def arc_point(center, radius, angle):
    return center[0]+radius*math.cos(angle),center[1]+radius*math.sin(angle)


class NestedAffineDXFTest(unittest.TestCase):
    def assert_points_on(self, edge, points, support=None):
        for point in points:
            location=(*point,0.) if support is None else support.from_local_coords((*point,0.))
            self.assertLess(edge.distance_to(cad.Vertex(location)),2.e-6,point)

    def test_sheared_reflected_circle_and_partial_arc_are_exact_on_tilted_target(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        emit(drawing)
        self.assertEqual(dxf_layer_names(drawing),('Bend','Construction','Notes','Panel','Placement','Trim'))
        items=dict(import_sketch_dxf(drawing,layers=('panel','TrIM'),separate_layers=True))
        self.assertSetEqual(set(items),{'Panel','Trim'})
        plane={'origin':[8.,-3.,5.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]}
        for layer,record in items.items():
            graph,support,author=make_graph(record,plane)
            result=graph.results[author.id]
            edge,=tuple(edge for _,edge in result.projectable_curves)
            self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
            body=graph.results[support.id]
            if layer=='Panel':
                self.assertTrue(edge.is_closed)
                self.assertAlmostEqual(result.profiles[0].area,math.pi*1.8**2*1.4*.9*2.2*.55,places=7)
                stations=(0.,.27,.8,1.92,2.52,4.52,5.77)
                self.assert_points_on(edge,[world(arc_point((2.,1.),1.8,a)) for a in stations],body)
            else:
                self.assertFalse(edge.is_closed)
                self.assertFalse(result.profiles)
                stations=tuple(map(math.radians,(25.,38.,64.,89.,120.,140.)))
                self.assert_points_on(edge,[world(arc_point((2.,1.),2.3,a)) for a in stations],body)
                missed=body.from_local_coords((*world(arc_point((2.,1.),2.3,3.8)),0.))
                self.assertGreater(edge.distance_to(cad.Vertex(missed)),.25)
            self.assertEqual(record['entities'][0]['construction'],False)
        dot=tuple(drawing.blocks.get('Plate').query('CIRCLE'))[0]
        self.assertEqual(tuple(dot.dxf.center),(2.,1.,0.))
        self.assertEqual(dot.dxf.layer,'0')

    def test_rotated_inner_circle_does_not_rotate_outer_principal_axes(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        inner=drawing.blocks.new('Inner')
        inner.add_circle((1.,2.),1.)
        outer=drawing.blocks.new('Outer')
        outer.add_blockref('Inner',(4.,1.),dxfattribs={'rotation':37.,'layer':'Inner'})
        drawing.modelspace().add_blockref('Outer',(1.,5.),dxfattribs={
            'xscale':2.,'yscale':.5,'rotation':30.,'layer':'Outer',
        })
        result=import_sketch_dxf(drawing,layers=('Inner',))
        conic,=result['entities']
        self.assertAlmostEqual(conic['rotation']%180.,30.)
        self.assertAlmostEqual(conic['radius_x'],2.)
        self.assertAlmostEqual(conic['radius_y'],.5)
        self.assertEqual(dxf_layer_names(drawing),('Inner',))
        with self.assertRaisesRegex(ValueError,'no sketch geometry'):
            import_sketch_dxf(drawing,layers=('Outer',))

    def test_nested_bulge_and_explicit_construction_are_not_replaced_by_chords(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        emit(drawing)
        records=dict(import_sketch_dxf(drawing,layers=('Bend','Construction'),separate_layers=True))
        graph,_,sketch=make_graph(records['Bend'])
        bend,extension=tuple(edge for _,edge in graph.results[sketch.id].projectable_curves)
        self.assertEqual(bend.geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(extension.geom_type,cad.GeomType.LINE)
        self.assert_points_on(bend,[world(point) for point in ((1.,5.),(3.,4.),(5.,5.))])
        self.assert_points_on(extension,[world(point) for point in ((5.,5.),(5.,8.))])
        construction,=records['Construction']['entities']
        self.assertTrue(construction['construction'])
        self.assertEqual(construction['type'],'line')
        a,b=(records['Construction']['points'][name] for name in construction['points'])
        for got,wanted in ((a,world((1.,-2.))),(b,world((7.,-2.)))):
            self.assertLess(math.dist(got,wanted),1.e-9)

    def test_row_column_instances_keep_their_named_layer_and_affine_centres(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        emit(drawing,with_array=True)
        record=import_sketch_dxf(drawing,layers=('Panel',))
        self.assertEqual(len(record['entities']),4)
        centers=[record['points'][entity['center']] for entity in record['entities']]
        original=world((2.,1.))
        angle=math.radians(37.)
        for dx,dy in ((0.,0.),(15.,0.),(0.,12.),(15.,12.)):
            delta=(dx*math.cos(angle)-dy*math.sin(angle),dx*math.sin(angle)+dy*math.cos(angle))
            shifted=pose(delta,rotation=-23.,scale=(2.2,.55),insert=original)
            self.assertLess(min(math.dist(shifted,p) for p in centers),1.e-8)
        self.assertTrue(all(entity['type']=='ellipse' for entity in record['entities']))

    def test_nested_rational_spline_keeps_exact_weights_and_affine_control_points(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        emit(drawing)
        poles=((2.,9.),(5.,4.),(9.,10.))
        weights=(1.,.63,1.25)
        source=drawing.blocks.get('Plate').add_rational_spline(
            poles,weights,degree=2,knots=(0.,0.,0.,1.,1.,1.),dxfattribs={'layer':'Guide'})
        record=import_sketch_dxf(drawing,layers=('Guide',))
        entity,=record['entities']
        self.assertEqual(entity['type'],'nurbs')
        self.assertEqual(entity['degree'],2)
        self.assertEqual(entity['knots'],[0.,0.,0.,1.,1.,1.])
        self.assertEqual(tuple(entity['weights']),weights)
        self.assertEqual(tuple(source.weights),weights)
        for actual,original in zip(entity['points'],poles,strict=True):
            self.assertLess(math.dist(record['points'][actual],world(original)),1.e-9)
        graph,_,sketch=make_graph(record)
        edge,=tuple(edge for _,edge in graph.results[sketch.id].projectable_curves)
        self.assertIn(edge.geom_type,(cad.GeomType.BEZIER,cad.GeomType.BSPLINE))
        points=[]
        for t in (0.,.11,.34,.67,.91,1.):
            a,b,c=(1.-t)**2*weights[0],2.*t*(1.-t)*weights[1],t*t*weights[2]
            point=tuple((a*x+b*y+c*z)/(a+b+c) for x,y,z in zip(*poles,strict=True))
            points.append(world(point))
        self.assert_points_on(edge,points)

    def test_selected_unsupported_or_nonplanar_content_fails_without_partial_geometry(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        emit(drawing)
        with self.assertRaisesRegex(ValueError,'entity TEXT is not supported'):
            import_sketch_dxf(drawing,layers=('Panel','Notes'))
        block=drawing.blocks.new('Elevated')
        block.add_line((0.,0.),(2.,0.))
        drawing.modelspace().add_blockref('Elevated',(0.,0.,.5),dxfattribs={'layer':'Elevated'})
        with self.assertRaisesRegex(ValueError,'lie on the XY plane'):
            import_sketch_dxf(drawing,layers=('Panel','Elevated'))
        self.assertEqual(len(import_sketch_dxf(drawing,layers=('Panel',))['entities']),1)

    def test_malformed_block_tree_is_rejected_before_a_sketch_is_built(self):
        drawing=ezdxf.new(units=ezdxf.units.MM)
        a,b=drawing.blocks.new('First'),drawing.blocks.new('Second')
        a.add_blockref('Second',(0.,0.))
        b.add_blockref('First',(0.,0.))
        drawing.modelspace().add_blockref('First',(0.,0.))
        for visit in (dxf_layer_names,import_sketch_dxf):
            with self.assertRaisesRegex(ValueError,'circular block reference'):
                visit(drawing)

    def test_layer_choice_and_native_profile_survive_archive_reload(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        drawing=ezdxf.new(units=ezdxf.units.CM)
        emit(drawing)
        dialog=SketchDXFImportDialog(drawing,'mm',[])
        self.addCleanup(dialog.deleteLater)
        for i in range(dialog.layers.count()):
            item=dialog.layers.item(i)
            if item.text()!='Panel':
                item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        _,unit,chosen=dialog.options()
        self.assertEqual(chosen,('Panel',))
        records=import_sketch_dxf(drawing,source_unit=unit,layers=chosen)
        graph,_,sketch=make_graph(records)
        with TemporaryDirectory() as loc:
            file=Path(loc,'AffineBlock.fcad')
            save_snapshot(file,None,[],[],feature_graph=graph)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        result=loaded.results[sketch.id]
        edge,=tuple(edge for _,edge in result.projectable_curves)
        points=[tuple(x*10. for x in world(arc_point((2.,1.),1.8,a))) for a in (.21,1.23,3.89)]
        self.assert_points_on(edge,points)
        self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
        self.assertAlmostEqual(result.profiles[0].area,100.*math.pi*1.8**2*1.4*.9*2.2*.55,places=6)
