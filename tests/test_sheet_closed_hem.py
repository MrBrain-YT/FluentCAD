import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import build123d as cad
from PySide6 import QtWidgets

from UI.model.sheet_edge_flange import CLOSED_HEM,CLOSED_HEM_ARCHIVE,closed_hem_parameters,open_hem_dimensions
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.sheet_unfold import UNFOLD_KIND,UNFOLD_HOLE_KIND,REFOLD_KIND,sheet_source_frame
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.main.sheet_edge_flange_dialog import EdgeFlangeDialog
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat
from test_sheet_unfold import append


class ClosedHemTest(unittest.TestCase):
    def test_exact_zero_gap_volume_and_unfold_both_stationary_legs(self):
        for side,direction,width in (('x-min','positive',20.),('y-max','negative',40.)):
            with self.subTest(side=side,direction=direction):
                graph,base=flat('reverse',rotated=True,stock_location=(-70.,5.,8.))
                original,blank=graph.latest_solid.solids()
                folded,step=append(graph,'sheet_edge_flange',closed_hem_parameters(side,direction,6.))
                unchanged,hem=folded.latest_solid.solids()
                self.assertTrue(original.is_same(unchanged))
                self.assertTrue(hem.is_valid)
                self.assertEqual(folded.body_names[step.id],graph.body_names[base.id])
                self.assertAlmostEqual(hem.volume,blank.volume+width*2.*(6.+math.pi),places=6)
                curls=[face for face in hem.faces() if face.geom_type==cad.GeomType.CYLINDER]
                self.assertEqual(len(curls),1)
                self.assertAlmostEqual(curls[0].radius,2.)
                spec=flat_pattern_input(folded,step.id)
                self.assertEqual((spec.radius,spec.angle,spec.straight),(0.,180.,6.))
                self.assertAlmostEqual(spec.develop(.5).area*2.,hem.volume,places=6)
                with self.assertRaisesRegex(ValueError,'positive K-factor'):
                    spec.develop(0.)
                for stationary in ('base','flange'):
                    opened,_=append(folded,UNFOLD_KIND,{'k':.5,'stationary':stationary})
                    self.assertAlmostEqual(opened.latest_solid.solids()[-1].volume,hem.volume,places=6)
                    refolded,_=append(opened,REFOLD_KIND,{})
                    self.assertTrue(refolded.latest_solid.solids()[-1].is_same(hem))

    def test_unfold_punch_refold_exactly_one_touching_layer_and_retains_other(self):
        for side,direction in (('x-max','positive'),('y-min','negative')):
            graph,_=flat('normal',rotated=True)
            folded,step=append(graph,'sheet_edge_flange',closed_hem_parameters(side,direction,8.))
            spec=flat_pattern_input(folded,step.id)
            blank=spec.develop(.5)
            opened,_=append(folded,UNFOLD_KIND,{'k':.5,'stationary':'flange'})
            cut,_=append(opened,UNFOLD_HOLE_KIND,{'x':blank.bend_end+3.,'y':10.,'diameter':1.})
            refolded,final=append(cut,REFOLD_KIND,{})
            self.assertAlmostEqual(folded.latest_solid.volume-refolded.latest_solid.volume,math.pi*.25*2.,places=6)
            self.assertEqual(refolded.body_names[final.id],folded.body_names[step.id])
            spec=flat_pattern_input(refolded,final.id)
            self.assertAlmostEqual(spec.develop(.5).area*2.,refolded.latest_solid.volume,places=6)
            holes=[face for face in refolded.latest_solid.faces() if face.geom_type==cad.GeomType.CYLINDER
                   and abs(face.radius-.5)<1.e-7]
            self.assertEqual(len(holes),1)
            self.assertAlmostEqual(holes[0].area,math.pi*2.,places=6)

    def test_touching_layer_punches_at_same_station_remove_only_authored_layers(self):
        graph,base=flat()
        folded,edge=append(graph,'sheet_edge_flange',closed_hem_parameters('x-max','positive',8.))
        frame=sheet_source_frame(base,edge,folded.results,folded.values_for,.5)
        pattern=frame.pattern
        return_center,return_axis=frame.drill(pattern.bend_end+3.,10.,'flange')
        base_center,base_axis=frame.drill(pattern.bend_start-3.,10.,'base')
        return_probe=return_center+return_axis*1.
        base_probe=base_center+base_axis*1.
        opened,_=append(folded,UNFOLD_KIND,{'k':.5})
        cut,_=append(opened,UNFOLD_HOLE_KIND,{'x':pattern.bend_end+3.,'y':10.,'diameter':1.})
        one,_=append(cut,REFOLD_KIND,{})
        body=one.latest_solid.solids()[-1]
        self.assertFalse(body.is_inside(return_probe))
        self.assertTrue(body.is_inside(base_probe))
        # Two independent flat positions map to the touching folded layers.
        cut2,_=append(cut,UNFOLD_HOLE_KIND,{'x':pattern.bend_start-3.,'y':10.,'diameter':1.})
        both,_=append(cut2,REFOLD_KIND,{})
        body=both.latest_solid.solids()[-1]
        self.assertFalse(body.is_inside(return_probe))
        self.assertFalse(body.is_inside(base_probe))
        self.assertAlmostEqual(folded.latest_solid.volume-both.latest_solid.volume,math.pi,places=6)

    def test_existing_base_cutouts_and_archive_zero_gap_record(self):
        graph,_=flat(circles=True)
        args=closed_hem_parameters('x-max','positive',3.,base_cutouts=True)
        folded,step=append(graph,'sheet_edge_flange',args)
        spec=flat_pattern_input(folded,step.id)
        self.assertEqual(len(spec.develop(.5).holes),2)
        with TemporaryDirectory() as loc:
            path=Path(loc,'closed.fcad')
            save_snapshot(path,folded.latest_solid,[],[],feature_graph=folded)
            self.assertEqual(archive_version(path),CLOSED_HEM_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(),folded.to_data())
        loaded.edit(step.id,parameters=closed_hem_parameters('x-max','positive',4.,base_cutouts=True))
        self.assertAlmostEqual(loaded.latest_solid.volume-folded.latest_solid.volume,40.,places=6)

    def test_invalid_length_gap_relief_and_overreach_fail_closed(self):
        graph,_=flat()
        args=closed_hem_parameters('x-max','positive',6.)
        for invalid in ({**args,CLOSED_HEM:False},{**args,'gap':0.},{**args,'radius':0.},
                        {**args,'bend_relief_width':1.}):
            with self.assertRaisesRegex(ValueError,'Invalid closed hem'):
                open_hem_dimensions(invalid,float)
        for length in (0.,-1.,40.):
            with self.assertRaises(ValueError):
                append(graph,'sheet_edge_flange',closed_hem_parameters('x-max','positive',length))

    def test_real_dialog_switch_and_reopen_no_gap_field(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner=Mock()
        owner.window=QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        args=closed_hem_parameters('y-max','negative','return_length')
        rebuild,preview=Mock(return_value=object()),Mock()
        dialog=EdgeFlangeDialog(owner,'Sheet','mm',args,rebuild,preview,str)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.mode.currentData(),'closed')
        self.assertFalse(dialog.layout().isRowVisible(dialog.fields['gap']))
        self.assertTrue(dialog.layout().isRowVisible(dialog.fields['length']))
        self.assertTrue(dialog.update_preview(),dialog.message.text())
        self.assertEqual(rebuild.call_args.args[0],args)
        dialog.mode.setCurrentIndex(dialog.mode.findData('open'))
        self.assertTrue(dialog.layout().isRowVisible(dialog.fields['gap']))
        dialog.mode.setCurrentIndex(dialog.mode.findData('closed'))
        self.assertEqual(dialog.fields['length'].text(),'return_length')
        dialog.reject()
        self.assertEqual(dialog.result(),QtWidgets.QDialog.Rejected)

    def test_actual_hem_ribbon_preview_cancel_commit_edit_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        plotter.suppress_rendering=True
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,base=flat()
        manager.install_parametric_graph(graph,reset_history=True)
        owner.command_actions={}
        ribbon=owner.create_sheet_metal_tab()
        self.addCleanup(ribbon.close)
        group=next(group for group in ribbon.findChildren(RibbonGroup) if 'sheet_hem' in group.buttons)
        original=manager.current_part
        picked=next(i for i,edge in enumerate(original.edges())
                    if abs(edge.length-40.)<1.e-7 and abs(edge.center().Y-4.)<1.e-7)

        def operate(dialog,accept):
            self.assertEqual(dialog.mode.currentData(),'open')
            dialog.mode.setCurrentIndex(dialog.mode.findData('closed'))
            dialog.fields['length'].setText('6')
            self.assertTrue(dialog.update_preview(),dialog.message.text())
            self.assertIn('sheet-edge-flange-preview',plotter.actors)
            self.assertIs(manager.current_part,original)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        for accepted in (False,True):
            manager.selected_edge_indices={picked}
            with patch.object(EdgeFlangeDialog,'exec',lambda dialog:operate(dialog,accepted)):
                group.buttons['sheet_hem'].click()
            self.assertNotIn('sheet-edge-flange-preview',plotter.actors)
            if not accepted:self.assertFalse(manager.graph_undo)
        feature=manager.parametric_graph.features[-1]
        self.assertTrue(feature.parameters[CLOSED_HEM])
        self.assertEqual(manager.parametric_graph.body_names[feature.id],graph.body_names[base.id])

        def edit(dialog):
            self.assertEqual(dialog.mode.currentData(),'closed')
            dialog.fields['length'].setText('7')
            dialog.accept()
            self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted)
            return dialog.result()

        with patch.object(EdgeFlangeDialog,'exec',edit):
            self.assertTrue(owner.edit_feature_settings(feature))
        self.assertEqual(manager.parametric_graph.features[-1].id,feature.id)
        self.assertAlmostEqual(float(manager.parametric_graph.features[-1].parameters['length']),7.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(float(manager.parametric_graph.features[-1].parameters['length']),6.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume,original.volume)
