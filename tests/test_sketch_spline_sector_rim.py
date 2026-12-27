"""One exact rim of a finite cylindrical sector, including a lifted seam."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_CylindricalSurface
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_project_ellipse_cylinder import side
import test_sketch_spline_cylinder_rim as rim_fixture
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_RIM_ARCHIVE, SPLINE_CYLINDER_SECTOR_LOWER_RIM, SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE,
    SPLINE_CYLINDER_SECTOR_UPPER_RIM, SPLINE_CYLINDER_UPPER_RIM, cylinder_rim_spline_mode,
    nearest_spline_on_cylinder_rim,
)
from UI.model.snapshot import load_snapshot,save_snapshot


def point(r, degrees):
    angle = math.radians(degrees)
    return r*math.cos(angle),r*math.sin(angle)


def sector_face(lo=345., hi=420.):
    surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0.,0.,0.),gp_Dir(0.,0.,1.),gp_Dir(1.,0.,0.)),5.)
    return cad.Face(BRepBuilderAPI_MakeFace(surface,math.radians(lo),math.radians(hi),0.,8.,1.e-9).Face())


def weighted_arc(z, *, first=351., last=44.):
    return cad.Edge.make_bezier((*point(7.,first),z),(*point(8.,3.),z+3.),
                                (*point(7.,20.),z+1.),(*point(9.,last),z-1.),
                                weights=[1.,.8,1.3,1.])


def fixture(*, z=13., angle=75.):
    shape = cad.Solid.make_cylinder(5.,8.,plane=cad.Plane.XY,angle=angle).rotate(cad.Axis.Z,345.)
    stock = Feature.create('Finite sector stock','frozen_body',{'brep':encode_body(shape)})
    datum = Feature.create('Inclined source','datum_plane',{'origin':[0.,0.,z],'normal':[0.,-.6,.8],
                                                            'x_dir':[1.,0.,0.]})
    points = {}
    for key,r,theta in zip('abcd',(7.,8.,7.,9.),(351.,3.,20.,44.),strict=True):
        x,y = point(r,theta)
        points[key] = [x,y/.8]
    source = Feature.create('Oblique weighted sector spline','planar_sketch',{
        'points':points,'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                                    'knots':[0.]*4+[1.]*4,'weights':[1.,.8,1.3,1.]}],
    },datum.id)
    support = Feature.create('Receiver datum','datum_plane',{'origin':[0.,0.,2.]})
    receiving = Feature.create('Pinned sector rim','planar_sketch',{'entities':[]},support.id)
    graph = FeatureGraph([stock,datum,source,support,receiving])
    (key,_), = named_surface_projection_curves(graph.results[source.id])
    index = next(i for i,f in enumerate(graph.results[stock.id].faces()) if f.geom_type==cad.GeomType.CYLINDER)
    return graph,stock,datum,source,receiving,key,index


class CylindricalSplineSectorRimTest(TestCase):
    def assert_locus(self, raw, target, result, rim, pose=cad.Location()):
        rim_fixture.CylindricalSplineRimTest.assert_locus(self,raw,target,result,rim,pose)

    def test_native_sector_above_two_pi_keeps_one_lift_and_reverse_on_both_rims(self):
        target = sector_face()
        support = BRepAdaptor_Surface(target.wrapped,True)
        self.assertAlmostEqual(support.FirstUParameter(),math.radians(345.))
        self.assertGreater(support.LastUParameter(),math.tau)
        pose = cad.Pos(9.,-4.,7.)*cad.Rot(20.,-17.,51.)
        for z,rim,mode in ((12.,8.,SPLINE_CYLINDER_SECTOR_UPPER_RIM),(-6.,0.,SPLINE_CYLINDER_SECTOR_LOWER_RIM)):
            with self.subTest(mode=mode):
                raw = weighted_arc(z)
                self.assertEqual(cylinder_rim_spline_mode(raw,target),mode)
                native = nearest_spline_on_cylinder_rim(raw,target,mode=mode)
                self.assert_locus(raw,target,native,rim)
                self.assertAlmostEqual(native.length,5.*math.radians(53.),places=8)
                reverse,moved = raw.reversed().moved(pose),target.moved(pose)
                result = nearest_spline_on_cylinder_rim(reverse,moved,mode=mode)
                self.assert_locus(reverse,moved,result,rim,pose)
                for t in (0.,.21,.47,.86,1.):
                    self.assertLess((result.position_at(t)-native.moved(pose).position_at(1.-t)).length,1.e-7)

    def test_crossed_side_boundary_grazing_side_and_full_band_replacements_refuse(self):
        target = sector_face()
        mode = SPLINE_CYLINDER_SECTOR_UPPER_RIM
        for edge in (weighted_arc(12.,first=338.),weighted_arc(12.,first=345.),
                     weighted_arc(12.,last=62.),weighted_arc(12.,last=60.)):
            with self.subTest(edge_start=tuple(edge.position_at(0.)),edge_end=tuple(edge.position_at(1.))):
                with self.assertRaisesRegex(ValueError,'strictly interior'):
                    nearest_spline_on_cylinder_rim(edge,target,mode=mode)
        with self.assertRaisesRegex(ValueError,'original finite cylindrical sector'):
            nearest_spline_on_cylinder_rim(weighted_arc(12.),side(),mode=mode)
        with self.assertRaisesRegex(ValueError,'complete cylindrical band'):
            nearest_spline_on_cylinder_rim(weighted_arc(12.),target,mode=SPLINE_CYLINDER_UPPER_RIM)
        with self.assertRaisesRegex(ValueError,'original axial cylinder rim'):
            nearest_spline_on_cylinder_rim(weighted_arc(-6.),target,mode=mode)

    def test_associative_roundtrip_preserves_native_name_and_rejects_clip_family_change(self):
        g,stock,datum,sketch,receiving,key,index = fixture()
        link,geom = make_surface_projection(sketch.id,g.results[sketch.id],key,stock.id,g.results[stock.id],
                                            index,g.body_names[stock.id],closest=True)
        self.assertEqual(link['direction_mode'],SPLINE_CYLINDER_SECTOR_UPPER_RIM)
        name,image = geom.edges[0]
        self.assertAlmostEqual(image.position_at(0.).Z,8.)
        g.edit(receiving.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as loc:
            snapshot = Path(loc,'Exact weighted spline sector rim.fcad')
            save_snapshot(snapshot,g.latest_solid,[],[],feature_graph=g)
            opened = load_snapshot(snapshot,include_feature_graph=True)[-1]
            with ZipFile(snapshot) as saved:
                entries = {member_name:saved.read(member_name) for member_name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta,'version':SPLINE_CYLINDER_RIM_ARCHIVE})
            with ZipFile(snapshot,'w') as legacy:
                for member_name,payload in entries.items():
                    legacy.writestr(member_name,payload)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(snapshot,include_feature_graph=True)
        self.assertEqual(opened.to_data(),g.to_data())
        span = opened.feature_step(sketch.id).parameters
        x,y = point(9.,63.)
        opened.edit(sketch.id,parameters={**span,'points':{**span['points'],'d':[x,y/.8]}})
        self.assertEqual(lost_projections(opened,receiving.id)[0].identifier,link['id'])
        changed = (sketch.id,opened.results[sketch.id],key,stock.id,opened.results[stock.id],
                   index,opened.body_names[stock.id])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'strictly interior'):
            make_surface_projection(*changed,closest=True,preserve_spline_cylinder_rim=SPLINE_CYLINDER_SECTOR_UPPER_RIM)
        opened.edit(sketch.id,parameters=span)
        self.assertFalse(lost_projections(opened,receiving.id))
        self.assertEqual(opened.results[receiving.id].linked_edges[0][0],name)
        opened.edit(datum.id,parameters={**datum.parameters,'origin':[0.,0.,-13.]})
        self.assertEqual(lost_projections(opened,receiving.id)[0].identifier,link['id'])
        low,_ = make_surface_projection(sketch.id,opened.results[sketch.id],key,stock.id,opened.results[stock.id],
                                        index,opened.body_names[stock.id],closest=True)
        self.assertEqual(low['direction_mode'],SPLINE_CYLINDER_SECTOR_LOWER_RIM)

    def test_native_russian_lower_sector_label_separate_preview_apply_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,_,source,receiver,key,index = fixture(z=-13.)
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget,owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        messages=[]
        manager.status_callback=messages.append
        original=manager.history_edit_graph.to_data()

        def choose(kind,title,*,allowed):
            selected=source.id if kind=='sketch_curve' else stock.id
            self.assertIn(selected,allowed)
            return selected

        owner.choose_sketch_link_source=choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller=panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source=lambda:key
        session._picked_target=lambda:index
        manager._on_click()
        manager._on_click()
        pending,=session.preview_links
        self.assertEqual(pending['direction_mode'],SPLINE_CYLINDER_SECTOR_LOWER_RIM)
        self.assertTrue(any('Точная проекция сплайна на нижнюю кромку сектора цилиндра' in s for s in messages))
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        edge=manager.history_edit_graph.results[receiver.id].linked_edges[0][1]
        self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.position_at(.24).Z,0.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
