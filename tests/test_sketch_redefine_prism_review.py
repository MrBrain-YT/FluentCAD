"""Reprojecting connected sketches also reviews every isolated straight extrusion body."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_plane_reprojection import review_resized_extrusion
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def projected_disks(options, *, hole=False, second=True, origin=(0.,3.,3.)):
    base=Feature.create('Source XY','datum_plane',{})
    target=Feature.create('Tilted offset','datum_plane',{
        'origin':list(origin), 'x_dir':[1.,0.,0.], 'normal':[0.,1.,1.],
    })
    disks=[('left',[-11.,0.],'r')]
    if second:
        disks.append(('right',[9.,0.],2.))
    source=Feature.create('Source discs','planar_sketch',{
        'points':{name:point for name,point,_ in disks},
        'entities':[{'type':'circle','center':name,'radius':radius} for name,_,radius in disks],
    },base.id)
    parent=FeatureGraph([base,target,source],{'r':4.,'thickness':5.})
    links=[make_sketch_link('project','sketch_curve',source.id,parent.results[source.id],
                            index,None,cad.Plane.XY,link_id=name)[0]
           for index,(name,_,_) in enumerate(disks)]
    fixed={'points':{'bore':[-11.,0.]},
           'entities':[{'type':'circle','center':'bore','radius':1.}]} if hole else {'entities':[]}
    sketch=Feature.create('Live projected discs','planar_sketch',{**fixed,'links':links},base.id)
    with_sketch=parent.inserting(len(parent.features),[sketch])
    result=with_sketch.results[sketch.id]
    # The circular bore also has an independent selectable profile. Omit
    # that face, so the first selected stock has a genuine through bore.
    faces=[{'profile_key':key} for key,face in zip(result.profile_keys,result.profiles,strict=True) if face.area>4.]
    extrude=Feature.create('Reviewed stock','extrude',{
        'profiles':faces,'distance':'thickness',**options,
    },sketch.id)
    graph=with_sketch.inserting(len(with_sketch.features),[extrude])
    return graph,sketch,target,extrude


class RedefinePrismReviewTest(unittest.TestCase):
    def reproject(self, graph, sketch, target):
        return redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_reproject=True)

    def test_symmetric_whole_distance_matches_two_bodies_and_exact_bore(self):
        graph,sketch,target,extrude=projected_disks({
            'distance_measurement':'whole','symmetric':True,'offset':1.5,
        },hole=True)
        before=graph.to_data()
        self.assertEqual(len(graph.results[extrude.id].solids()),2)
        plan=self.reproject(graph,sketch,target)
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(plan.graph.body_names[extrude.id],graph.body_names[extrude.id])
        self.assertCountEqual(plan.reprojected_links,('left','right'))
        review,=plan.resized_extrusions
        self.assertEqual(len(review.bodies),2)
        self.assertAlmostEqual(review.old_volume,math.pi*19.*5.)
        self.assertAlmostEqual(review.new_volume,math.pi*(20./math.sqrt(2.)-1.)*5.)
        self.assertEqual(tuple(row.position for row in review.bodies),(1,2))
        for row in review.bodies:
            self.assertAlmostEqual(row.span[0],-1.)
            self.assertAlmostEqual(row.span[1],4.)
        bodies=plan.graph.results[extrude.id].solids()
        ring=min(bodies,key=lambda body:body.center().X)
        plane=plan.graph.results[target.id]
        self.assertFalse(ring.is_inside(plane.from_local_coords((-11.,0.,2.))))
        self.assertTrue(ring.is_inside(plane.from_local_coords((-9.,0.,2.))))
        self.assertEqual(len(plan.graph.results[sketch.id].linked_edges),2)
        self.assertEqual(plan.graph.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        with TemporaryDirectory() as loc:
            file=Path(loc,'multi-body-redefined.fcad')
            save_snapshot(file,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            reopened=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(reopened.body_names[extrude.id],graph.body_names[extrude.id])
        reopened.set_parameters({'r':5.,'thickness':7.})
        self.assertEqual(len(reopened.latest_solid.solids()),2)
        self.assertAlmostEqual(reopened.latest_solid.volume,math.pi*(29./math.sqrt(2.)-1.)*7.)

    def test_reversed_independent_sides_and_legacy_two_distance_both_keep_signed_extent(self):
        for options,bounds in (({'offset':.7,'reverse':True,'second_extent':'distance','second_distance':2.},
                                (-4.3,2.7)),
                               ({'offset':.7,'second_distance':2.},(-1.3,5.7))):
            with self.subTest(options=options):
                graph,sketch,target,extrude=projected_disks(options,second=False)
                plan=self.reproject(graph,sketch,target)
                prism,=plan.resized_extrusions[0].bodies
                for a,b in zip(prism.span,bounds,strict=True):
                    self.assertAlmostEqual(a,b,places=7)
                self.assertAlmostEqual(prism.old_volume,math.pi*16.*7.)
                self.assertAlmostEqual(prism.new_volume,math.pi*16.*7./math.sqrt(2.))
                self.assertEqual(plan.graph.feature_step(extrude.id),graph.feature_step(extrude.id))

    def test_review_rejects_reordered_bodies_and_a_same_volume_wrong_cross_section(self):
        first=cad.Face(cad.Wire.make_circle(3.,cad.Plane(origin=(-8.,0.,0.))))
        second=cad.Face(cad.Wire.make_circle(2.,cad.Plane(origin=(8.,0.,0.))))
        prisms=tuple(cad.Solid.extrude(face,(0.,0.,4.)) for face in (first,second))
        choices=(('left',first,first),('right',second,second))
        step=Feature.create('Stock','extrude',{'distance':4.})
        args=(cad.Plane.XY,cad.Plane.XY,_overlap)
        with self.assertRaisesRegex(ValueError,'different extrusion body identity'):
            review_resized_extrusion(step,prisms,tuple(reversed(prisms)),choices,*args)
        # A square of the same area, center, and extent must fail the exact
        # swept-volume check even though a volume-only test accepts it.
        width=3.*math.sqrt(math.pi)
        square=cad.Face.make_rect(width,width,cad.Plane(origin=(-8.,0.,0.)))
        fake=cad.Solid.extrude(square,(0.,0.,4.))
        self.assertAlmostEqual(fake.volume,prisms[0].volume)
        self.assertLess((fake.center()-prisms[0].center()).length,1.e-7)
        with self.assertRaisesRegex(ValueError,'separate exact extrusion bodies'):
            review_resized_extrusion(step,prisms,(fake,prisms[1]),choices,*args)
        displaced=prisms[0].translate((0.,0.,.1))
        with self.assertRaisesRegex(ValueError,'exact extrusion extent'):
            review_resized_extrusion(step,prisms,(displaced,prisms[1]),choices,*args)
        with self.assertRaisesRegex(ValueError,'one separate valid solid'):
            review_resized_extrusion(step,prisms,prisms[:1],choices,*args)

    def test_reprojection_that_changes_hole_ownership_stays_unapplied(self):
        graph,sketch,target,_=projected_disks({'second_distance':2.},hole=True,origin=(2.,-3.,6.))
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'missing or ambiguous'):
            self.reproject(graph,sketch,target)
        self.assertEqual(graph.to_data(),before)

    def test_dialog_previews_each_body_and_cancel_restores_the_original_review(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,_=projected_disks({'second_distance':2.})
        before=graph.to_data()
        previews=[]
        dialog=SketchRedefinePlaneDialog(graph,sketch.id,preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIsNone(previews[-1])
        dialog.allow_reproject.setChecked(True)
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        self.assertIs(previews[-1],dialog.plan)
        self.assertIn('Reviewed stock:',dialog.review_label.text())
        self.assertIn('Body 1:',dialog.review_label.text())
        self.assertIn('Body 2:',dialog.review_label.text())
        dialog.preview_enabled.setChecked(False)
        self.assertIsNone(previews[-1])
        dialog.reject()
        self.assertEqual(graph.to_data(),before)

    def test_browser_commit_reprojects_both_bodies_in_one_undoable_change(self):
        from types import SimpleNamespace
        import pyvista as pv
        from PySide6 import QtCore, QtTest
        from UI.main.content import LayoutManager
        from UI.main.model_browser import ModelBrowser
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,extrude=projected_disks({'second_distance':2.})
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QWidget()
        plotter=pv.Plotter(off_screen=True,window_size=(550,420))
        self.addCleanup(plotter.close)
        self.addCleanup(owner.window.close)
        owner.action_manager=manager=ActionManager(plotter)
        owner.model_browser=browser=ModelBrowser(owner.window)
        manager.timeline_callback=lambda:browser.refresh(manager)
        messages=[]
        owner.report_status=messages.append
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(graph)
        before=manager.parametric_graph.to_data()
        expected=graph.latest_solid.volume/math.sqrt(2.)

        states=[]

        def run(dialog):
            def choose():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                states.append(dialog.confirm.isEnabled())
                dialog.allow_reproject.setChecked(True)
                states.append(dialog.confirm.isEnabled())
                states.append(manager.parametric_graph.to_data())
                if dialog.confirm.isEnabled():
                    QtTest.QTest.mouseClick(dialog.confirm,QtCore.Qt.LeftButton)
                else:
                    dialog.reject()
            QtCore.QTimer.singleShot(0,choose)
            return dialog.exec()

        owner.panel_inputs=SimpleNamespace(exec_dialog=run)
        menu=browser._object_menu(browser.object_rows[('sketch',sketch.id)])
        self.addCleanup(menu.deleteLater)
        action=next(item for item in menu.actions() if item.text()=='Redefine Sketch Plane…')
        action.trigger()
        self.assertEqual(states,[False,True,before],messages)
        self.assertEqual(len(manager.graph_undo),1)
        after=manager.parametric_graph
        self.assertEqual(after.feature_step(sketch.id).input_id,target.id)
        self.assertEqual(after.body_names[extrude.id],graph.body_names[extrude.id])
        self.assertAlmostEqual(after.latest_solid.volume,expected)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume,expected)
