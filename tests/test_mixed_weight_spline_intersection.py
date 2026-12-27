"""Exact intersections of one weighted and one polynomial native chart."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import (
    EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE, EXACT_DISTINCT_WEIGHT_SPLINE_U,
    MIXED_WEIGHT_SPLINE_ARCHIVE, MIXED_WEIGHT_SPLINE_U_SOURCE, MIXED_WEIGHT_SPLINE_U_TARGET,
    MIXED_WEIGHT_SPLINE_V_SOURCE, MIXED_WEIGHT_SPLINE_V_TARGET, exact_spline_spline_sections,
)
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot,save_snapshot
from test_distinct_weight_spline_intersection import face,model_fixture
from test_exact_spline_spline_openings import intervals
from test_spline_projection_openings import with_openings


def expected(v):
    start_a,start_b=.2+.16*v*v,.5+.03*v*v
    slope_a,slope_b=.6+.2*v,-.4+.1*v
    weight=1.+.8*v
    u=(start_b*weight-start_a)/(slope_a-slope_b*weight)
    return 8.*u,6.*v,(start_a+slope_a*u)/weight


class MixedWeightedSplinePairTest(unittest.TestCase):
    def test_exact_branches_on_finite_native_faces_keep_weight_and_signed_orientation(self):
        for swap in (False,True):
            for pose in (cad.Location(),cad.Pos(12.,-8.,4.)*cad.Rot(19.,37.,-12.)):
                first,second=face(False).moved(pose),face(True,swapped=swap,polynomial=True).moved(pose)
                f,s,side=(second,first,'target') if swap else (first,second,'source')
                edge,=exact_spline_spline_sections(f,s,mixed_weighted_side=side,
                                                  transverse_axis='v' if swap else 'u')
                self.assertTrue(native_curve(edge)[0].IsRational())
                for v in (0.,.11,.34,.63,.94,1.):
                    p=cad.Vertex(*expected(v)).moved(pose)
                    self.assertLess(max(edge.distance_to(p),f.distance_to(p),s.distance_to(p)),2.e-7)
                for t in (.11,.49,.73):
                    p=edge.position_at(t)
                    self.assertGreater(f.normal_at(p).cross(s.normal_at(p)).dot(edge.tangent_at(t)),1.e-6)

    def test_native_tiled_overlap_inner_opening_and_reversed_chart_preserve_two_branches(self):
        f,s=face(False,tiled=True),face(True,tiled=True,swapped=True,polynomial=True)
        for openings,wanted in (((),((.22,.92),)),(((.18,.70,.38,.58),),((.22,.38),(.58,.92)))):
            target=with_openings(f,openings) if openings else f
            parts=exact_spline_spline_sections(s,target,mixed_weighted_side='target',transverse_axis='v')
            np.testing.assert_allclose(intervals(parts),wanted,atol=2.e-7,rtol=0.)
            for lo,hi in wanted:
                for v in (lo,(lo+hi)*.5,hi):
                    p=cad.Vertex(*expected(v))
                    self.assertLess(min(edge.distance_to(p) for edge in parts),2.e-7)
            if openings:
                self.assertGreater(min(edge.distance_to(cad.Vertex(*expected(.48))) for edge in parts),.2)

    def test_recipes_cannot_switch_weighted_ownership_or_use_two_equal_chart_types(self):
        a,b=face(False),face(True,polynomial=True)
        for source,target,side in ((a,b,'target'),(a,face(True),'source'),
                                   (face(False,polynomial=True),b,'target')):
            with self.subTest(side=side):
                with self.assertRaisesRegex(ValueError,'original weighted support'):
                    exact_spline_spline_sections(source,target,mixed_weighted_side=side)
        with self.assertRaisesRegex(ValueError,'needs two weighted charts'):
            exact_spline_spline_sections(a,b,weighted=True,distinct_weights=True)
        args=model_fixture(polynomial=True)[-1]
        with self.assertRaisesRegex(ValueError,'original weighted support'):
            make_face_pair_intersection(*args,exact_spline_spline=True,
                                        preserve_spline_spline=MIXED_WEIGHT_SPLINE_U_TARGET)
        with self.assertRaisesRegex(ValueError,'needs two weighted charts'):
            make_face_pair_intersection(*args,exact_spline_spline=True,
                                        preserve_spline_spline=EXACT_DISTINCT_WEIGHT_SPLINE_U)

    def test_pinned_u_and_v_survive_stationary_redefine_reopen_and_older_archive_refusal(self):
        cases=((False,False,MIXED_WEIGHT_SPLINE_U_SOURCE),(False,True,MIXED_WEIGHT_SPLINE_U_TARGET),
               (True,False,MIXED_WEIGHT_SPLINE_V_SOURCE),(True,True,MIXED_WEIGHT_SPLINE_V_TARGET))
        for vertical,reverse,mode in cases:
            graph,sketch,datum,args=model_fixture(vertical=vertical,reverse=reverse,polynomial=True,align=True)
            link,direct=make_face_pair_intersection(*args,exact_spline_spline=True)
            self.assertEqual(link['direction_mode'],mode)
            names=tuple(name for name,_ in direct.edges)
            repeat,again=make_face_pair_intersection(*args,exact_spline_spline=True,preserve_spline_spline=mode)
            self.assertEqual(repeat['direction_mode'],mode)
            self.assertEqual(repeat['section_topology'],link['section_topology'])
            self.assertLess(again.edges[0][1].distance_to(cad.Vertex(*expected(.62))),2.e-7)
            graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
            current=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True).graph
            edges=current.results[sketch.id].linked_edges
            self.assertEqual(tuple(name for name,_ in edges),names)
            self.assertLess(edges[0][1].distance_to(cad.Vertex(*expected(.54))),2.e-7)
            with TemporaryDirectory() as work:
                name=Path(work,'Distinct weighted crossing.fcad')
                save_snapshot(name,current.latest_solid,[],[],feature_graph=current)
                reopened=load_snapshot(name,include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(),current.to_data())
                with ZipFile(name) as archive:
                    contents={path:archive.read(path) for path in archive.namelist()}
                manifest=json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'],MIXED_WEIGHT_SPLINE_ARCHIVE)
                contents['manifest.json']=json.dumps({**manifest,'version':EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE})
                old=Path(work,'Unknown mode.fcad')
                with ZipFile(old,'w') as archive:
                    for path,blob in contents.items():
                        archive.writestr(path,blob)
                with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                    load_snapshot(old)

    def test_native_russian_mixed_review_pins_weighted_support_through_relink_and_undo(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,_,args=model_fixture(vertical=True,polynomial=True,reverse=True)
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
        self.assertEqual(session.preview_link['direction_mode'],MIXED_WEIGHT_SPLINE_V_TARGET)
        self.assertTrue(any('полиномиального и взвешенного сплайнов' in text for text in messages),messages)
        session.original_mode=MIXED_WEIGHT_SPLINE_V_TARGET
        relink,geometry=session._build_link(args[7],graph,MIXED_WEIGHT_SPLINE_V_TARGET,None)
        self.assertEqual(relink['direction_mode'],MIXED_WEIGHT_SPLINE_V_TARGET)
        self.assertLess(geometry.edges[0][1].distance_to(cad.Vertex(*expected(.62))),2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
