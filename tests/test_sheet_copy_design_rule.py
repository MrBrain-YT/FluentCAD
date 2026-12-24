"""Existing evaluated sheet rules are explicitly copied, not linked by name."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.sheet_base_flange_dialog import SheetBaseFlangeDialog,open_sheet_base_flange
from UI.model.feature_graph import Feature
from UI.model.sheet_base_flange import BASE_FLANGE_KIND,RULE_BEND_RELIEF,earlier_sheet_rules,flange_parameters
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_edge_flange import flat


FULL_RULE={'name':'Mill rule','thickness':'gauge','bend_radius':'inside','k_factor':.37,
           RULE_BEND_RELIEF:{'mode':'rounded','width':'2.5','depth':'gauge + 1 mm'}}


def source_design():
    graph,base=flat()
    base=replace(base,parameters={**base.parameters,'rule':FULL_RULE})
    return graph.replacing(base),base


def append_profile(graph):
    plane=Feature.create('Target plane','datum_plane',{'origin':[70.,0.,3.]})
    sketch=Feature.create('Target sheet outline','planar_sketch',
                          {'points':{'a':[0.,0.],'b':[10.,0.],'c':[10.,6.],'d':[0.,6.]},
                           'entities':[{'type':'line','points':['a','b','c','d','a']}]},plane.id)
    return graph.inserting(len(graph.features),(plane,sketch)),sketch


class SheetCopyDesignRuleTest(unittest.TestCase):
    def test_only_evaluated_earlier_rules_and_same_name_is_not_a_reference(self):
        graph,base=source_design()
        graph,sketch=append_profile(graph)
        key=graph.results[sketch.id].profile_keys[0]
        different={**FULL_RULE,'thickness':3.}
        another=Feature.create('Other sheet',BASE_FLANGE_KIND,flange_parameters(
            key,graph.latest_solid_id,different,'normal'),sketch.id)
        combined=graph.inserting(len(graph.features),(another,))
        newest,older=earlier_sheet_rules(combined)
        self.assertEqual((newest[0],older[0]),(another.id,base.id))
        self.assertEqual((newest[3]['name'],older[3]['name']),('Mill rule','Mill rule'))
        self.assertEqual((newest[3]['thickness'],older[3]['thickness']),(3.,'gauge'))
        self.assertEqual(earlier_sheet_rules(combined,combined.features.index(another)),(older,))
        suppressed=combined.with_suppression([another.id],True)
        self.assertEqual(earlier_sheet_rules(suppressed),(older,))
        older[3][RULE_BEND_RELIEF]['width']=7.
        self.assertEqual(combined.feature_step(base.id).parameters['rule'],FULL_RULE)

    def test_copy_is_explicit_overwrites_all_rule_fields_and_keeps_orientation(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base=source_design()
        initial={'rule':{'name':'Draft','thickness':1.2,'bend_radius':4.,'k_factor':.42},
                 'orientation':'reverse'}
        builds=[]
        preview=Mock()
        def candidate(rule,orientation):
            builds.append((rule,orientation))
            return object(),object()
        dialog=SheetBaseFlangeDialog('Profile','cm',candidate,preview,initial=initial,
                                    saved_rules=earlier_sheet_rules(graph))
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.load_rule.isEnabled())
        self.assertTrue(dialog.update_preview())
        first=dialog.candidate
        dialog.existing_rule.setCurrentIndex(dialog.existing_rule.findData(base.id))
        self.assertIs(dialog.candidate,first)
        self.assertEqual(dialog.rule_name.text(),'Draft')
        dialog.load_rule.click()
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(preview.call_args.args[0])
        self.assertEqual(dialog.rule_name.text(),'Mill rule')
        self.assertEqual(dialog.k_factor.text(),'0.37')
        self.assertEqual(dialog.relief_fields['width'].text(),'0.25')
        self.assertEqual(dialog.relief_fields['depth'].text(),'gauge + 1 mm')
        self.assertEqual(dialog.orientation.currentData(),'reverse')
        self.assertTrue(dialog.update_preview())
        self.assertEqual(builds[-1],(FULL_RULE,'reverse'))
        dialog.relief_mode.setCurrentIndex(dialog.relief_mode.findData('none'))
        self.assertTrue(dialog.update_preview())
        self.assertNotIn(RULE_BEND_RELIEF,builds[-1][0])
        self.assertEqual(graph.feature_step(base.id).parameters['rule'],FULL_RULE)
        app.processEvents()

    def test_published_flange_copies_project_recipe_without_new_dependency_and_reopens(self):
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,prior=source_design()
        graph,sketch=append_profile(graph)
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=plotter
        owner.report_status=Mock()
        owner.action_manager=manager=ActionManager(plotter)
        manager.document_units='cm'
        manager.install_parametric_graph(graph,record=False)
        owner._selected_saved_planar_profile=lambda active:(sketch.id,active.results[sketch.id].profile_keys[0])
        original=manager.parametric_graph
        original_shape=manager.current_part

        def drive(panel,*,apply):
            choice=panel.existing_rule.findData(prior.id)
            self.assertGreater(choice,0)
            panel.existing_rule.setCurrentIndex(choice)
            panel.load_rule.click()
            panel.orientation.setCurrentIndex(panel.orientation.findData('center'))
            self.assertTrue(panel.update_preview(),panel.message.text())
            self.assertIn('sheet-base-flange-preview',plotter.actors)
            if apply:
                panel.accept()
            return QtWidgets.QDialog.Accepted if apply else QtWidgets.QDialog.Rejected

        with patch.object(SheetBaseFlangeDialog,'exec',lambda panel:drive(panel,apply=False)):
            self.assertFalse(open_sheet_base_flange(owner))
        self.assertIs(manager.parametric_graph,original)
        self.assertIs(manager.current_part,original_shape)
        self.assertNotIn('sheet-base-flange-preview',plotter.actors)
        with patch.object(SheetBaseFlangeDialog,'exec',lambda panel:drive(panel,apply=True)):
            self.assertTrue(open_sheet_base_flange(owner))
        created=manager.parametric_graph
        new=created.features[-1]
        self.assertEqual((new.kind,new.input_id),(BASE_FLANGE_KIND,sketch.id))
        self.assertEqual(new.parameters['rule'],FULL_RULE)
        self.assertEqual(set(new.parameters),{'profile_key','base_id','rule','orientation'})
        self.assertEqual(created.feature_step(prior.id).parameters['rule'],FULL_RULE)
        self.assertAlmostEqual(created.latest_solid.solids()[-1].volume,120.)
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Copied sheet rule.fcad'
            save_snapshot(snapshot,manager.current_part,[],[],feature_graph=created)
            *_,loaded=load_snapshot(snapshot,include_feature_graph=True)
            self.assertEqual(loaded.feature_step(new.id).parameters['rule'],FULL_RULE)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original.to_data())
        app.processEvents()
