"""Portable Base Flange relief defaults are copied only into new ordinary bends."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.sheet_base_flange_dialog import SheetBaseFlangeDialog
from UI.main.sheet_edge_flange_dialog import EdgeFlangeDialog,open_sheet_edge_flange
from UI.model.sheet_base_flange import RULE_BEND_RELIEF,RULE_BEND_RELIEF_ARCHIVE,SheetRule,sheet_rule_flange_defaults
from UI.model.sheet_bend_relief import RELIEF_DEPTH,RELIEF_MODE,RELIEF_WIDTH
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_bend_relief import legacy_label
from test_sheet_edge_flange import flat
from test_sheet_flat_pattern import bent


_RECIPE={'mode':'rounded','width':'2.5','depth':'gauge + 1 mm'}


class SheetRuleBendReliefTest(unittest.TestCase):
    def test_strict_recipe_structure_and_optional_legacy_roundtrip(self):
        old={'name':'Legacy sheet','thickness':'gauge'}
        self.assertEqual(SheetRule.load(old).data(),old)
        self.assertEqual(sheet_rule_flange_defaults(old),{})
        rule={**old,'bend_radius':'inside','k_factor':.37,RULE_BEND_RELIEF:_RECIPE}
        actual=SheetRule.load(rule)
        self.assertEqual(actual.data(),rule)
        self.assertEqual(sheet_rule_flange_defaults(rule),{'radius':'inside',RELIEF_MODE:'rounded',
                                                         RELIEF_WIDTH:'2.5',RELIEF_DEPTH:'gauge + 1 mm'})
        self.assertEqual(sheet_rule_flange_defaults(rule,include_relief=False),{'radius':'inside'})
        straight={**rule,RULE_BEND_RELIEF:{**_RECIPE,'mode':'straight'}}
        self.assertNotIn(RELIEF_MODE,sheet_rule_flange_defaults(straight))
        for value in (None, {}, {'mode':'none','width':1.,'depth':1.},
                      {**_RECIPE,'width':True},{**_RECIPE,'depth':float('nan')},
                      {**_RECIPE,'width':-2.},{**_RECIPE,'depth': ' '},
                      {**_RECIPE,'width':'x\n'},{**_RECIPE,'extra':1.}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                SheetRule.load({**old,RULE_BEND_RELIEF:value})

    def test_graph_validates_recipe_dimensions_and_old_edge_is_not_rewritten(self):
        graph,edge=bent()
        base=graph.feature_step(edge.input_id)
        before=flat_pattern_input(graph,edge.id)
        new_rule={**base.parameters['rule'],RULE_BEND_RELIEF:_RECIPE,'k_factor':.38}
        edited=replace(base,parameters={**base.parameters,'rule':new_rule})
        updated=graph.replacing(edited)
        after=flat_pattern_input(updated,edge.id)
        self.assertIsNone(after.develop(.5).relief)
        self.assertEqual(before.develop(.5),after.develop(.5))
        self.assertAlmostEqual(after.default_k,.38)
        self.assertEqual(updated.feature_step(edge.id).parameters,edge.parameters)
        bad=replace(base,parameters={**base.parameters,'rule':
                    {**new_rule,RULE_BEND_RELIEF:{**_RECIPE,'depth':'-2 mm'}}})
        with self.assertRaisesRegex(ValueError,'relief width and depth'):
            graph.replacing(bad)
        with TemporaryDirectory() as work:
            target=Path(work)/'SheetRuleRelief.fcad'
            save_snapshot(target,updated.latest_solid,[],[],feature_graph=updated)
            self.assertEqual(archive_version(target),RULE_BEND_RELIEF_ARCHIVE)
            loaded=load_snapshot(target,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(base.id).parameters['rule'],new_rule)
            self.assertIsNone(flat_pattern_input(loaded,edge.id).develop(.5).relief)
            with self.assertRaisesRegex(ValueError,'sheet metal archive data'):
                load_snapshot(legacy_label(target,167),include_feature_graph=True)

    def test_base_rule_dialog_reformats_literals_and_preserves_named_expression_on_reopen(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        initial={'rule':{'name':'Mill sheet','thickness':'gauge',RULE_BEND_RELIEF:_RECIPE},'orientation':'normal'}
        saved=[]
        def build(rule,orientation):
            saved.append((rule,orientation))
            return object(),None
        dialog=SheetBaseFlangeDialog('Sheet profile','cm',build,Mock(),initial=initial)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.relief_mode.currentData(),'rounded')
        self.assertEqual(dialog.relief_fields['width'].text(),'0.25')
        self.assertEqual(dialog.relief_fields['depth'].text(),'gauge + 1 mm')
        self.assertTrue(dialog.update_preview())
        self.assertEqual(saved[-1],(initial['rule'],'normal'))
        dialog.relief_fields['width'].setText('0,35')
        dialog.relief_fields['depth'].setText('.4 cm')
        self.assertTrue(dialog.update_preview())
        recipe=saved[-1][0][RULE_BEND_RELIEF]
        self.assertEqual(recipe['mode'],'rounded')
        self.assertAlmostEqual(float(recipe['width']),3.5)
        self.assertEqual(recipe['depth'],'.4 cm')
        dialog.relief_mode.setCurrentIndex(dialog.relief_mode.findData('none'))
        self.assertTrue(dialog.relief_fields['width'].isHidden())
        self.assertTrue(dialog.update_preview())
        self.assertNotIn(RULE_BEND_RELIEF,saved[-1][0])
        app.processEvents()

    def test_new_flange_prefills_relief_and_handles_cancel_override_and_one_undo(self):
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        manager.document_units='cm'
        graph,base=flat(rotated=True)
        rule={**base.parameters['rule'],RULE_BEND_RELIEF:_RECIPE,'bend_radius':'inside'}
        graph=graph.replacing(replace(base,parameters={**base.parameters,'rule':rule}))
        manager.install_parametric_graph(graph,record=False)
        plotter.show(auto_close=False)
        baseline=manager.parametric_graph

        def drive(dialog,*,apply,override=False):
            self.assertEqual(dialog.relief_mode.currentData(),'rounded')
            self.assertEqual(dialog.relief_fields[RELIEF_WIDTH].text(),'0.25')
            self.assertEqual(dialog.relief_fields[RELIEF_DEPTH].text(),'gauge + 1 mm')
            self.assertEqual(dialog.fields['radius'].text(),'inside')
            if override:
                dialog.relief_mode.setCurrentIndex(dialog.relief_mode.findData('straight'))
                dialog.relief_fields[RELIEF_WIDTH].setText('.18')
            self.assertTrue(dialog.update_preview(),dialog.message.text())
            if apply:
                dialog.accept()
            return QtWidgets.QDialog.Accepted if apply else QtWidgets.QDialog.Rejected

        with patch.object(EdgeFlangeDialog,'exec',lambda panel:drive(panel,apply=False)):
            self.assertFalse(open_sheet_edge_flange(owner))
        self.assertIs(manager.parametric_graph,baseline)
        self.assertNotIn('sheet-edge-flange-preview',plotter.actors)
        with patch.object(EdgeFlangeDialog,'exec',lambda panel:drive(panel,apply=True)):
            self.assertTrue(open_sheet_edge_flange(owner))
        rounded=manager.parametric_graph
        rounded_edge=rounded.features[-1]
        self.assertEqual(rounded_edge.parameters[RELIEF_MODE],'rounded')
        rounded_spec=flat_pattern_input(rounded,rounded_edge.id)
        blank=rounded_spec.develop(.5)
        self.assertEqual(blank.relief,(2.5,3.))
        self.assertEqual(tuple(index for index,_ in blank.outline_arcs),(1,5))
        self.assertAlmostEqual(blank.area*rounded_spec.thickness,rounded.latest_solid.solids()[-1].volume)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline.to_data())
        with patch.object(EdgeFlangeDialog,'exec',lambda panel:drive(panel,apply=True,override=True)):
            self.assertTrue(open_sheet_edge_flange(owner))
        current=manager.parametric_graph
        operation=current.features[-1]
        self.assertEqual(operation.parameters[RELIEF_DEPTH],_RECIPE['depth'])
        self.assertAlmostEqual(float(operation.parameters[RELIEF_WIDTH]),1.8)
        self.assertNotIn(RELIEF_MODE,operation.parameters)
        width,depth=flat_pattern_input(current,operation.id).develop(.5).relief
        self.assertAlmostEqual(width,1.8)
        self.assertAlmostEqual(depth,3.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline.to_data())

        def hem_options(dialog):
            self.assertEqual(dialog.mode.currentData(),'open')
            self.assertEqual(dialog.relief_mode.currentData(),'none')
            return QtWidgets.QDialog.Rejected

        with patch.object(EdgeFlangeDialog,'exec',hem_options):
            self.assertFalse(open_sheet_edge_flange(owner,start_hem=True))

        def plain_flange(dialog):
            self.assertEqual(dialog.relief_mode.currentData(),'rounded')
            dialog.relief_mode.setCurrentIndex(dialog.relief_mode.findData('none'))
            dialog.accept()
            return dialog.result()

        with patch.object(EdgeFlangeDialog,'exec',plain_flange):
            self.assertTrue(open_sheet_edge_flange(owner))
        plain=manager.parametric_graph
        legacy,legacy_edge=bent()
        legacy_base=legacy.feature_step(legacy_edge.input_id)
        legacy=legacy.replacing(replace(legacy_base,parameters={**legacy_base.parameters,
            'rule':{**legacy_base.parameters['rule'],RULE_BEND_RELIEF:_RECIPE}}))

        def open_without_changes(dialog):
            self.assertEqual(dialog.relief_mode.currentData(),'none')
            self.assertTrue(dialog.relief_fields[RELIEF_WIDTH].isHidden())
            dialog.accept()
            return dialog.result()

        with TemporaryDirectory() as work:
            for index,prior in enumerate((plain,legacy)):
                with self.subTest(case=index):
                    target=Path(work)/f'Explicitly plain {index}.fcad'
                    save_snapshot(target,prior.latest_solid,[],[],feature_graph=prior)
                    loaded=load_snapshot(target,include_feature_graph=True)[-1]
                    manager.install_parametric_graph(loaded,reset_history=True)
                    fired=loaded.features[-1]
                    baseline_shape=manager.current_part
                    outline=flat_pattern_input(loaded,fired.id).develop(.5)
                    self.assertIsNone(outline.relief)
                    self.assertFalse({RELIEF_MODE,RELIEF_WIDTH,RELIEF_DEPTH}&fired.parameters.keys())
                    with patch.object(EdgeFlangeDialog,'exec',open_without_changes):
                        self.assertFalse(open_sheet_edge_flange(owner,edit_id=fired.id))
                    self.assertIs(manager.current_part,baseline_shape)
                    self.assertIs(manager.parametric_graph,loaded)
                    self.assertEqual(flat_pattern_input(loaded,fired.id).develop(.5),outline)
        app.processEvents()
