"""Two independent native rails across a triangular Spatial Patch."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.rail_patch import RAIL_PATCH_KIND, native_bezier_rail
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.triangular_patch import triangular_spatial_patch
from UI.model.triangular_patch_rail import TRIANGULAR_RAIL_FAMILY, TRIANGULAR_RAIL_FAMILY_ARCHIVE
from test_planar_spline_patch import bezier, integrated_area
from test_point_patch_surface import point_args
from test_sheet_base_flange import archive_version
from test_triangular_patch_rail import model
from test_triangular_spatial_patch import outline


def chord(y,a,b):
    width=9.-y
    return bezier(((0.,y,0.),(width/3.,y,a),(2.*width/3.,y,b),(width,y,0.)))


def fixture():
    base,triangle,first,_=model()
    second=Feature.create('Second chord','bezier_surface',{
        'origin':[0.,5.,0.],'span':[4.,2.],'heights':[0.,.35,.65,0.]+[0.]*12,
    })
    base=base.inserting(len(base.features),[second])
    args={'rails':[[first.id,'V min'],[second.id,'V min']],TRIANGULAR_RAIL_FAMILY:True}
    return base,triangle,(first,second),Feature.create('Parallel rails',RAIL_PATCH_KIND,args,triangle.id)


def loci(test, face, edges):
    for edge in edges:
        for t in (0.,.07,.17,.32,.54,.81,.98,1.):
            test.assertLessEqual(face.distance_to(cad.Vertex(*edge.position_at(t))),1.e-7)


class TriangularParallelRailsTest(unittest.TestCase):
    def test_full_native_parallel_rails_are_order_independent_and_keep_the_rim(self):
        source=list(outline().edges())
        first,second=chord(2.,.5,.4),chord(5.,.6,.3)
        a=triangular_spatial_patch(source,rails=(first,second)).face
        b=triangular_spatial_patch(source,rails=(second.reversed(),first.reversed())).face
        for face in (a,b):
            self.assertTrue(face.is_valid)
            self.assertEqual(len(face.edges()),3)
            loci(self,face,(*source,first,second))
        self.assertAlmostEqual(integrated_area(a),integrated_area(b),places=7)
        first_support,second_support=(BRep_Tool.Surface_s(face.wrapped) for face in (a,b))
        for u,v in ((.1,.1),(.2,.6),(.55,.3),(.75,.15)):
            self.assertLess(first_support.Value(u,v).Distance(second_support.Value(u,v)),1.e-7)

    def test_two_parallel_rails_plus_points_interpolate_all_constraints(self):
        source=list(outline().edges())
        rails=chord(2.,.5,.4),chord(5.,.6,.3)
        baseline=triangular_spatial_patch(source,rails=rails).face
        support=BRep_Tool.Surface_s(baseline.wrapped)
        points=[]
        for u,v,dh in ((2./9.,3.5/9.,.025),(1.5/9.,6./9.,-.025)):
            points.append(cad.Vector(support.Value(u,v).Coord())+cad.Vector(0.,0.,dh))
        result=triangular_spatial_patch(source,rails=rails,points=points).face
        for point in points:
            self.assertLess(result.distance_to(cad.Vertex(*point)),1.e-7)
        loci(self,result,(*source,*rails))

    def test_separation_and_crossing_agreement_are_explicit_and_no_rail_is_dropped(self):
        source=list(outline().edges())
        with self.assertRaisesRegex(ValueError,'10%'):
            triangular_spatial_patch(source,rails=(chord(3.,.5,.3),chord(3.2,.35,.3)))
        cross=bezier(((3.,0.,.8888888888888888),(3.,2.,.9),(3.,4.,.45),(3.,6.,0.)))
        with self.assertRaisesRegex(ValueError,'disagree at their interior crossing'):
            triangular_spatial_patch(source,rails=(chord(3.,.5,.3),cross))
        with self.assertRaisesRegex(ValueError,'one or two'):
            triangular_spatial_patch(source,rails=(chord(2.,.5,.3),chord(3.,.35,.3),chord(5.,.2,.2)))

    def test_crossing_rails_share_exact_height_at_interior_intersection(self):
        original=list(outline().edges())
        horizontal=chord(3.,.8,.4)
        # The vertical chord starts on the bowed edge, whose analytic
        # height at x=3 is 8/9. Set its two inner poles for z(.5)=.45.
        height=.45
        start=8./9.
        q=(height-start/8.)/(3./8.)
        vertical=bezier(((3.,0.,start),(3.,2.,q*.4),(3.,4.,q*.6),(3.,6.,0.)))
        result=triangular_spatial_patch(original,rails=(horizontal,vertical)).face
        loci(self,result,(*original,horizontal,vertical))
        self.assertLess(result.distance_to(cad.Vertex(3.,3.,height)),1.e-7)
        swapped=triangular_spatial_patch(original,rails=(vertical.reversed(),horizontal.reversed())).face
        loci(self,swapped,(horizontal,vertical))
        first,second=(BRep_Tool.Surface_s(face.wrapped) for face in (result,swapped))
        for u,v in ((.1,.2),(.25,.4),(.5,.25)):
            self.assertLess(first.Value(u,v).Distance(second.Value(u,v)),1.e-7)
        request=cad.Vector(first.Value(.2,.55).Coord())+cad.Vector(0.,0.,.025)
        refined=triangular_spatial_patch(original,rails=(horizontal,vertical),points=(request,)).face
        loci(self,refined,(horizontal,vertical))
        self.assertLess(refined.distance_to(cad.Vertex(*request)),1.e-7)

    def test_crossing_extensions_outside_the_triangle_cannot_pass_as_actual_rails(self):
        base=list(outline().edges())
        x=5.
        t=x/9.
        z=3.*(1.-t)**2*t+6.*(1.-t)*t*t
        vertical=bezier(((x,0.,z),(x,4./3.,.4),(x,8./3.,.2),(x,4.,0.)))
        with self.assertRaisesRegex(ValueError,'strictly inside'):
            triangular_spatial_patch(base,rails=(chord(4.5,.3,.2),vertical))

    def test_archive_stable_two_source_dependencies_and_suppression(self):
        base,triangle,rails,operation=fixture()
        graph=base.inserting(len(base.features),[operation])
        self.assertIs(graph.latest_solid,base.latest_solid)
        self.assertEqual(feature_dependencies(operation),{triangle.id,*(item.id for item in rails)})
        edges=[native_bezier_rail(graph.results[item.id],'V min')[1] for item in rails]
        loci(self,graph.results[operation.id].face,edges)
        changed=graph.replacing(replace(rails[1],parameters={**rails[1].parameters,
                                                            'heights':[0.,.7,.4,0.]+[0.]*12}))
        rebound=native_bezier_rail(changed.results[rails[1].id],'V min')[1]
        loci(self,changed.results[operation.id].face,(edges[0],rebound))
        self.assertIn(operation.id,changed.replacing(replace(rails[0],suppressed=True)).blocked)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'parallel-triangle.fcad'
            save_snapshot(path,changed.latest_solid,[],[],feature_graph=changed)
            self.assertEqual(archive_version(path),TRIANGULAR_RAIL_FAMILY_ARCHIVE)
            *_, restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),changed.to_data())

    def test_dialog_two_rail_review_reopens_and_edit_rejects_without_replacing(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        base,triangle,rails,_=fixture()
        manager.install_parametric_graph(base,reset_history=True)

        def commit(_owner,dialog):
            dialog.count.setValue(2)
            for selector,rail in zip(dialog.selectors[:2],rails,strict=True):
                selector.setCurrentIndex(next(i for i in range(selector.count())
                                              if selector.itemData(i)==(rail.id,'V min')))
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            dialog.accept()
            return dialog.result()

        def reject(_owner,dialog):
            self.assertEqual(dialog.count.value(),2)
            self.assertEqual([selector.currentData() for selector in dialog.selectors[:2]],
                             [(rail.id,'V min') for rail in rails])
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            dialog.clear_buttons[1].click()
            self.assertIsNone(dialog.candidate)
            dialog.reject()
            return dialog.result()

        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=commit):
            self.assertTrue(owner.open_rail_patch(surface_id=triangle.id),owner.report_status.call_args_list)
        graph=manager.parametric_graph
        feature=graph.features[-1]
        self.assertTrue(feature.parameters[TRIANGULAR_RAIL_FAMILY])
        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=reject):
            self.assertFalse(owner.open_rail_patch(edit_id=feature.id))
        self.assertIs(manager.parametric_graph,graph)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id,manager.parametric_graph.results)
