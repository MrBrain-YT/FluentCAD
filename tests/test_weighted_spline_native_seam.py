"""One exact common-weight rational iso seam, owned by adjacent native tiles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import (
    WEIGHTED_SPLINE_SEAM_ARCHIVE, WEIGHTED_SPLINE_U_SEAM, WEIGHTED_SPLINE_V_SEAM,
    SplineSectionSeamError,_same_weighted_seam,exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot,save_snapshot
from test_exact_spline_spline_native_seam import SEAM,height,spans
from test_exact_spline_spline_tiles import tiled
from test_exact_weighted_spline_spline import weighted_pair
from test_spline_projection_openings import with_openings


def fixture(second,*,outer=False,transpose=False,untrimmed=False,weight_change=0.):
    points=TColgp_Array2OfPnt(1,3,1,3)
    weights=TColStd_Array2OfReal(1,3,1,3)
    for i in range(3):
        for j in range(3):
            u,v=i/2.,j/2.
            u2,v2=float(i==2),float(j==2)
            z=.2*u2+.3*v2+u*v
            if second:
                z+=(u-SEAM)*(1.+.3*v+.2*v2)
            w=1.+.6*v+(weight_change if j==1 else 0.)
            points.SetValue(i+1,j+1,gp_Pnt(8.*u,6.*(v+.6*v2)/(1.+.6*v),z/(1.+.6*v)))
            weights.SetValue(i+1,j+1,w)
    surface=Geom_BezierSurface(points,weights)
    if untrimmed:
        return surface
    if transpose:
        surface.ExchangeUV()
    if second:
        surface.VReverse() if transpose else surface.UReverse()
    cap=cad.Face(BRepBuilderAPI_MakeFace(surface,0.,1.,0.,1.,1.e-7).Face())
    if transpose:
        return tiled(cap,(.28,.77) if second else (.17,.61),(.23,) if second else (SEAM,.79),
                     trim=(0.,1.,SEAM,1.) if outer else (0.,1.,0.,1.))
    return tiled(cap,(.23,) if second else (SEAM,.79),(.28,.77) if second else (.17,.61),
                 trim=(SEAM,1.,0.,1.) if outer else (0.,1.,0.,1.))



def point(v):
    return cad.Vertex(8.*SEAM,6.*v,height(SEAM,v)/(1.+.6*v))


def sections(first,second,axis='u'):
    return exact_spline_spline_sections(first,second,transverse_axis=axis,
                                        allow_internal_seams=True,weighted=True,weighted_seam=True)


def model_fixture(vertical=False):
    bodies=tuple(Feature.create(f'Weighted seam surface {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate((fixture(False,transpose=vertical),fixture(True,transpose=vertical))))
    plane=Feature.create('Target sketch plane','datum_plane',{})
    next_plane=Feature.create('Earlier tilted receiving datum','datum_plane',
                             {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
    sketch=Feature.create('Shared weighted seam','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([*bodies,plane,next_plane,sketch])
    shapes=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BSPLINE),
                 key=lambda i:shape.faces()[i].center().Z) for shape in shapes]
    args=(bodies[0].id,shapes[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,shapes[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,next_plane,args


class WeightedNativeSplineSeamTest(unittest.TestCase):
    def test_exact_native_iso_seam_emitted_once_on_either_axis_and_in_rigid_poses(self):
        for transpose,axis in ((False,'u'),(True,'v')):
            a,b=(fixture(second,transpose=transpose) for second in (False,True))
            with self.assertRaises(SplineSectionSeamError):
                exact_spline_spline_sections(a,b,transverse_axis=axis,weighted=True)
            for pose in (cad.Location(),cad.Pos(12.,-8.,4.)*cad.Rot(19.,37.,-12.)):
                f,s=a.moved(pose),b.moved(pose)
                edge,=sections(f,s,axis)
                self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
                self.assertTrue(native_curve(edge)[0].IsRational())
                for v in (0.,.17,.28,.61,.77,.94,1.):
                    p=point(v).moved(pose)
                    self.assertLess(max(edge.distance_to(p),f.distance_to(p),s.distance_to(p)),2.e-7)
                for t in (.15,.45,.8):
                    p=edge.position_at(t)
                    self.assertGreater(f.normal_at(p).cross(s.normal_at(p)).dot(edge.tangent_at(t)),1.e-6)

    def test_exact_finite_openings_split_one_shared_rational_seam_into_three(self):
        a,b=fixture(False),fixture(True)
        a=with_openings(a,((.35,.55,.31,.39),))
        b=with_openings(b,((.49,.62,.68,.73),))
        parts=sections(a,b)
        np.testing.assert_allclose(spans(parts),((0.,.31),(.39,.68),(.73,1.)),atol=2.e-7,rtol=0.)
        for t in (.0,.2,.39,.61,.73,1.):
            self.assertLess(min(edge.distance_to(point(t)) for edge in parts),2.e-7)
        for t in (.35,.71):
            self.assertGreater(min(edge.distance_to(point(t)) for edge in parts),.09)

    def test_ownership_refuses_outer_trim_and_same_controls_with_different_weights(self):
        with self.assertRaisesRegex(ValueError,'two adjacent tiles'):
            sections(fixture(False,outer=True),fixture(True))
        with self.assertRaisesRegex(ValueError,'no longer follows'):
            sections(*weighted_pair())
        native=fixture(False,untrimmed=True)
        changed=fixture(False,untrimmed=True,weight_change=.05)
        for j in range(1,native.NbVPoles()+1):
            self.assertEqual(native.Pole(1,j).Distance(changed.Pole(1,j)),0.)
        raised=native.Copy()
        raised.Increase(3,4)
        self.assertTrue(_same_weighted_seam(((native,0),(raised,0)),4))
        self.assertFalse(_same_weighted_seam(((native,0),(changed,0)),2))

    def test_archive_distinguishes_both_axes_and_stationary_redefinition(self):
        for vertical,mode in ((False,WEIGHTED_SPLINE_U_SEAM),(True,WEIGHTED_SPLINE_V_SEAM)):
            graph,sketch,datum,args=model_fixture(vertical)
            link,direct=make_face_pair_intersection(*args,exact_spline_spline=True)
            self.assertEqual(link['direction_mode'],mode)
            same,_=make_face_pair_intersection(*args,exact_spline_spline=True,preserve_spline_spline=mode)
            self.assertEqual(same['section_topology'],link['section_topology'])
            graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
            moved=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True).graph
            self.assertEqual(moved.results[sketch.id].linked_edges[0][0],direct.edges[0][0])
            self.assertLess(moved.results[sketch.id].linked_edges[0][1].distance_to(point(.51)),2.e-7)
            with TemporaryDirectory() as work:
                name=Path(work,'Native weighted seam.fcad')
                save_snapshot(name,moved.latest_solid,[],[],feature_graph=moved)
                self.assertEqual(load_snapshot(name,include_feature_graph=True)[-1].to_data(),moved.to_data())
                with ZipFile(name) as archive:
                    contents={item:archive.read(item) for item in archive.namelist()}
                manifest=json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'],WEIGHTED_SPLINE_SEAM_ARCHIVE)
                contents['manifest.json']=json.dumps({**manifest,'version':WEIGHTED_SPLINE_SEAM_ARCHIVE-1})
                old=Path(work,'Unknown rational seam.fcad')
                with ZipFile(old,'w') as archive:
                    for item,value in contents.items():
                        archive.writestr(item,value)
                with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                    load_snapshot(old)

    def test_native_russian_weighted_seam_review_same_mode_and_undo(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,_,args=model_fixture(vertical=True)
        manager,_=SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner=IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        from UI.main.shell_language import ShellLanguage
        owner.shell_language=ShellLanguage(owner)
        owner.shell_language.locale='Russian'
        messages=[]
        manager.status_callback=messages.append

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=args[4] if 'второе' in title.lower() or 'Second' in title else args[0]
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        checkbox=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
        checkbox.setChecked(True)
        session._picked_source=lambda:args[3]
        session._picked_target=lambda:args[7]
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows),1)
        self.assertEqual(session.preview_link['direction_mode'],WEIGHTED_SPLINE_V_SEAM)
        self.assertTrue(any('по внутреннему шву сплайна' in text for text in messages),messages)
        session.original_mode=WEIGHTED_SPLINE_V_SEAM
        relink,geometry=session._build_link(args[7],graph,WEIGHTED_SPLINE_V_SEAM,None)
        self.assertEqual(relink['direction_mode'],WEIGHTED_SPLINE_V_SEAM)
        self.assertLess(geometry.edges[0][1].distance_to(point(.62)),2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
