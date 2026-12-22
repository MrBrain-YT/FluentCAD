import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.modeled_taper_pipe_thread import MODELED_TAPER_TAP,MODELED_TAPER_TAP_ARCHIVE,modeled_taper_thread_tool
from UI.model.surface_operations import hole_at_face_center
from UI.model.taper_pipe_threads import NPT_THREADS,taper_thread_tool
from UI.model.snapshot import load_snapshot,save_snapshot
from test_hole_taper_tap import top,select
from test_sheet_base_flange import archive_version


class ModeledTaperTapTest(unittest.TestCase):
    def assert_angular_groove(self,tool,datum,thread,length,left):
        # Independent angular classification in a normal section. At a
        # radius between crest and root there must be both material and void
        # around every sampled axial station, and the next quarter-pitch
        # must move the groove in the specified handed direction.
        radial=datum.x_dir
        tangent=datum.y_dir
        radius=lambda z:thread.minor_radius(z)+.45*thread.basic_thread_depth
        def inside(z,theta):
            point=datum.origin+datum.z_dir*z+(radial*math.cos(theta)+tangent*math.sin(theta))*radius(z)
            return tool.is_inside(point,tolerance=1.e-7)
        z=.45*thread.pitch
        samples=24
        angles=[math.tau*i/samples for i in range(samples)]
        first=[inside(z,a) for a in angles]
        later=[inside(z+thread.pitch*.25,a) for a in angles]
        self.assertIn(True,first)
        self.assertIn(False,first)
        step=6*(-1 if left else 1)
        ideal=[first[(i-step)%samples] for i in range(samples)]
        self.assertGreater(sum(a==b for a,b in zip(ideal,later))/samples,.85)
        for t in (.25,.75):
            states=[inside(length*t,a) for a in angles]
            self.assertIn(True,states)
            self.assertIn(False,states)

    def test_exact_native_path_yields_real_nominal_right_and_left_helical_grooves(self):
        for size,turns,left in (('1/8',4,False),('1/8',4,True),('1/2',3,False)):
            with self.subTest(size=size,left=left):
                thread=NPT_THREADS[size]
                length=thread.pitch*turns
                datum=cad.Plane((3.,7.,11.),z_dir=(.2,.4,1.))
                normal=taper_thread_tool(thread,datum,length+3.,length)
                modeled=modeled_taper_thread_tool(thread,datum,length+3.,length,left=left)
                self.assertTrue(modeled.is_valid)
                self.assertGreater(modeled.volume,normal.volume)
                self.assertTrue(any(face.geom_type==cad.GeomType.BSPLINE for face in modeled.faces()))
                self.assert_angular_groove(modeled,datum,thread,length,left)
                z=length+1.
                self.assertTrue(modeled.is_inside(datum.origin+datum.z_dir*z))
                self.assertFalse(modeled.is_inside(datum.origin+datum.z_dir*z+datum.x_dir*thread.minor_radius(length)*1.01))

    def test_hole_cuts_real_thread_not_cosmetic_and_keeps_plain_pilot(self):
        stock=cad.Box(40.,40.,18.)
        thread=NPT_THREADS['1/8']
        length=thread.pitch*3.
        ordinary=hole_at_face_center(stock,top(stock),0.,10.,taper_tap=select('1/8'),taper_length=length)
        traces=[]
        modeled=hole_at_face_center(stock,top(stock),0.,10.,taper_tap=select('1/8'),taper_length=length,
                                    modeled_taper=True,thread_walls=traces)
        self.assertTrue(modeled.is_valid)
        self.assertLess(modeled.volume,ordinary.volume)
        self.assertFalse(traces)
        self.assertTrue(any(face.geom_type==cad.GeomType.BSPLINE for face in modeled.faces()))
        self.assertFalse(modeled.is_inside((0.,0.,9.-length-1.)))
        self.assertTrue(modeled.is_inside((thread.minor_radius(length)*1.05,0.,9.-length-1.)))

    def test_review_bounds_refuse_partial_body_head_and_excess_turn_count(self):
        thread=NPT_THREADS['1/8']
        stock=cad.Box(15.,15.,6.)
        with self.assertRaisesRegex(ValueError,'completely covered'):
            hole_at_face_center(stock,top(stock),0.,10.,taper_tap=select('1/8'),
                  taper_length=thread.pitch*3,modeled_taper=True)
        for args,error in (({'kind':'counterbore'},'Simple or Countersink tapered tap'),
                           ({'taper_length':thread.pitch*13},'2 to 12 turns'),
                           ({'taper_tap':None},'Simple or Countersink tapered tap')):
            with self.subTest(args=args),self.assertRaisesRegex(ValueError,error):
                hole_at_face_center(cad.Box(40.,40.,30.),top(cad.Box(40.,40.,30.)),0.,20.,
                                    **{'taper_tap':select('1/8'),'modeled_taper':True,**args})

    def test_graph_archive_rebuild_nominal_mode_and_cosmetic_toggle(self):
        stock=Feature.create('Stock','primitive',{'type':'box','dimensions':[40.,40.,18.]})
        graph=FeatureGraph([stock])
        name=graph.body_names[stock.id]
        index=top(graph.latest_solid)
        ref=make_reference(stock.id,graph.latest_solid,'face',index,name,body_frame=True)
        hole=Feature.create('Tapped hole','hole',{'face':ref,'depth':10.,'taper_tap':select('1/8'),
                             'taper_length':2*NPT_THREADS['1/8'].pitch,MODELED_TAPER_TAP:True},stock.id)
        built=graph.inserting(1,[hole])
        volume=built.latest_solid.volume
        with TemporaryDirectory() as loc:
            path=Path(loc,'modeled-npt.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),MODELED_TAPER_TAP_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertAlmostEqual(loaded.latest_solid.volume,volume,places=5)
        params={key:value for key,value in hole.parameters.items() if key!=MODELED_TAPER_TAP}
        loaded.edit(hole.id,parameters=params)
        self.assertGreater(loaded.latest_solid.volume,volume)
        self.assertEqual(loaded.body_names[hole.id],name)

    def test_actual_hole_ribbon_switches_nominal_thread_and_history_editor(self):
        from unittest.mock import Mock
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        stock=Feature.create('Stock','primitive',{'type':'box','dimensions':[32.,32.,24.]})
        graph=FeatureGraph([stock])
        manager.install_parametric_graph(graph,reset_history=True)
        original=manager.current_part
        dialog=fixture.open_hole()
        self.addCleanup(dispose_viewport_test_widget,dialog)
        c=dialog.controls
        manager._get_face_under_mouse=Mock(return_value=(top(original),None))
        manager.cell_picker=Mock()
        manager.cell_picker.GetPickPosition.return_value=(0.,0.,12.)
        manager._on_click()
        c['hole_tap_type'].setCurrentIndex(c['hole_tap_type'].findData('taper'))
        c['depth'].setValue(8.)
        c['custom_taper_length'].setChecked(True)
        c['taper_length'].setValue(2.)
        dialog.flush_preview()
        self.assertIn('Cosmetic',dialog.taper_description.text())
        plain=dialog.result_shape.volume
        self.assertTrue(dialog.form.isRowVisible(c['modeled_taper']))
        c['modeled_taper'].setChecked(True)
        dialog.flush_preview()
        self.assertIn('Modeled nominal',dialog.taper_description.text())
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertLess(dialog.result_shape.volume,plain)
        self.assertIs(manager.parametric_graph,graph)
        dialog.accept()
        hole=manager.parametric_graph.features[-1]
        self.assertTrue(hole.parameters[MODELED_TAPER_TAP])
        self.assertNotIn(hole.id,manager.parametric_graph.drilled_threads)
        owner.edit_feature_settings(hole)
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.fields[(MODELED_TAPER_TAP,)][0].isChecked())
        editor.fields[(MODELED_TAPER_TAP,)][0].setChecked(False)
        editor.accept()
        self.assertNotIn(MODELED_TAPER_TAP,manager.parametric_graph.features[-1].parameters)
        self.assertAlmostEqual(manager.current_part.volume,plain,places=5)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.parametric_graph.features[-1].parameters[MODELED_TAPER_TAP])
