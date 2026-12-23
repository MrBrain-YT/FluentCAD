"""Finite exact native crossings can change transverse chart direction at a proved junction."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.gp import gp_Pnt

from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_MIXED, EXACT_SPLINE_SPLINE_MIXED_ARCHIVE, SplineSectionAxisError,
    exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_openings


def array(cls, data):
    values=cls(1,len(data))
    for i,value in enumerate(data,1):
        values.SetValue(i,value)
    return values


def left(v):
    u=.5 * (1.-.8 * (v-.5)/(1.+.4*v*v))
    return 8.*u,6.*v,.12*v*v+.1*u*v


def right(u):
    v=.5-.625*(2.*u-1.)**2
    return 8.*u,6.*v,.12*v*v+.1*u*v


def mixed_pair(*, reverse_second=False, corner=False):
    """Difference changes from affine in local U to affine in V."""
    def face(second):
        poles=TColgp_Array2OfPnt(1,5,1,3)
        for i in range(5):
            for j in range(3):
                u,v=i/4.,j/2.
                v2=float(j==2)
                z=.12*v2+.1*u*v
                if second:
                    if i <= 2:
                        z+=(i/2.-1.)*(1.+.4*v2)+.8*(v-.5)
                    else:
                        z+=.8*(v-.5)+.5*float(i==4)
                poles.SetValue(i+1,j+1,gp_Pnt(8.*u,6.*v,z))
        native=Geom_BSplineSurface(
            poles,array(TColStd_Array1OfReal,(0.,.5,1.)),array(TColStd_Array1OfReal,(0.,1.)),
            array(TColStd_Array1OfInteger,(3,2,3)),array(TColStd_Array1OfInteger,(3,3)),2,2)
        for value in ((.5,) if corner else ((.17,.77) if second else (.23,.66))):
            native.InsertVKnot(value,1,1.e-10,True)
        if second and reverse_second:
            native.ExchangeUV()
            native.VReverse()
        return cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())
    return face(False),face(True)


def point_distance(curves, point):
    return min(edge.distance_to(cad.Vertex(*point)) for edge in curves)


class MixedAxisGeometryTest(unittest.TestCase):
    def test_exact_native_path_changes_axis_once_at_proved_cell_junction(self):
        for reversed_second in (False,True):
            a,b=mixed_pair(reverse_second=reversed_second)
            original=_brep(a),_brep(b)
            for axis in ('u','v'):
                with self.assertRaises(SplineSectionAxisError):
                    exact_spline_spline_sections(a,b,transverse_axis=axis)
            curves=exact_spline_spline_sections(a,b,transverse_axis='mixed')
            edge,=curves
            self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
            for v in (.5,.61,.8,.93,1.):
                self.assertLess(point_distance(curves,left(v)),2.e-7)
            for u in (.5,.62,.75,.9,(1.+math.sqrt(.8))/2.):
                self.assertLess(point_distance(curves,right(u)),2.e-7)
            self.assertGreater(point_distance(curves,(4.5,4.,0.)),.8)
            self.assertEqual((_brep(a),_brep(b)),original)

    def test_both_native_openings_clip_their_own_axis_segments_without_a_bridge(self):
        a,b=mixed_pair(reverse_second=True)
        a=with_openings(a,((.35,.49,.79,.86),))
        # Second U is first V; second V is one minus first U.
        b=with_openings(b,((.20,.31,.06,.24),))
        curves=exact_spline_spline_sections(a,b,transverse_axis='mixed')
        self.assertEqual(len(curves),3)
        for v in (.52,.75,.79,.86,.95):
            self.assertLess(point_distance(curves,left(v)),2.e-7)
        self.assertGreater(point_distance(curves,left(.82)),.1)
        for v in (.20,.31):
            u=(1.+math.sqrt((.5-v)/.625))/2.
            self.assertLess(point_distance(curves,right(u)),2.e-7)
        self.assertGreater(point_distance(curves,right(.81)),.1)
        self.assertLess(point_distance(curves,left(.5)),2.e-7)

    def test_diagonal_native_tile_corner_requires_a_separate_unambiguous_recipe(self):
        with self.assertRaisesRegex(ValueError,'unique transverse native tile junction'):
            exact_spline_spline_sections(*mixed_pair(corner=True),transverse_axis='mixed')


def model_fixture():
    bodies = tuple(Feature.create(f'Mixed-direction stock {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(mixed_pair(reverse_second=True)))
    plane=Feature.create('Target sketch plane','datum_plane',{})
    sketch=Feature.create('Spatial exact mixed crossing','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([*bodies,plane,sketch])
    shapes=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BSPLINE),
                 key=lambda i:shape.faces()[i].center().Z) for shape in shapes]
    args=(bodies[0].id,shapes[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,shapes[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,args


class MixedAxisHistoryTest(unittest.TestCase):
    def test_auto_selection_real_body_face_assignment_and_exact_archive(self):
        graph,sketch,args=model_fixture()
        link, direct=make_face_pair_intersection(*args,exact_spline_spline=True)
        self.assertEqual(link['direction_mode'],EXACT_SPLINE_SPLINE_MIXED)
        self.assertEqual(len(direct.edges),1)
        same, _=make_face_pair_intersection(*args,exact_spline_spline=True,
                                            preserve_spline_spline=EXACT_SPLINE_SPLINE_MIXED)
        self.assertEqual(same['section_topology'],link['section_topology'])
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        feature=graph.feature_step(sketch.id)
        with TemporaryDirectory() as loc:
            file=Path(loc,'mixed-crossing.fcad')
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(sketch.id),feature)
            saved,=loaded.results[sketch.id].linked_edges
            self.assertEqual(saved[0],direct.edges[0][0])
            self.assertLess(point_distance((saved[1],),right(.68)),2.e-7)
            with ZipFile(file) as old:
                files={name:old.read(name) for name in old.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],EXACT_SPLINE_SPLINE_MIXED_ARCHIVE)
            meta['version']-=1
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in files.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'mixed-axis exact spline-pair archive'):
                load_snapshot(file)


class MixedAxisViewportTest(unittest.TestCase):
    def test_exact_native_preview_apply_cancel_and_undo_for_a_curve_crossing_two_axes(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,args = model_fixture()
        manager,_ = SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner = IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=args[4] if title=='Choose the Second Solid' else args[0]
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        original=graph.to_data()
        self.addCleanup(manager.stop_sketch_modifier)
        for commit in (False,True):
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
            panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
            panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline').setChecked(True)
            session._picked_source=lambda:args[3]
            session._picked_target=lambda:args[7]
            manager._on_click()
            manager._on_click()
            self.assertEqual(len(session.review_rows),1)
            self.assertEqual(session.preview_link['direction_mode'],EXACT_SPLINE_SPLINE_MIXED)
            self.assertEqual(manager.history_edit_graph.to_data(),original)
            if commit:
                panel.apply_button.click()
                self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges),1)
            manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
