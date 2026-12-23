"""Preserve exact native angle, shortened path and timeline identity."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.model.parallel_sweep_native import EXACT_PARALLEL_SWEEP
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.sweep_exact_parallel_twist import EXACT_PARALLEL_TWIST, EXACT_PARALLEL_TWIST_ARCHIVE
from test_parallel_sweep_native import graph_with_path, volume


class ParallelTwistGraphTest(unittest.TestCase):
    def test_typed_angle_and_path_fraction_survive_archive_and_path_suppression(self):
        graph, original, path = graph_with_path()
        graph.set_parameters({'width':4.,'height':10.,'angle':'137 deg','fraction':'.6'})
        recipe={key:value for key,value in original.parameters.items() if key != EXACT_PARALLEL_SWEEP}
        step=replace(original,parameters={**recipe, EXACT_PARALLEL_TWIST:True,'twist':'angle'})
        built=graph.inserting(len(graph.features),[step])
        spine=next(edge for key,edge in sweep_curves(graph.results) if key[0]==path.id)
        start=spine.position_at(0.)
        terminal=spine.position_at(spine.length*.6,cad.PositionMode.LENGTH)
        desired=11.*math.pi*abs(terminal.Z-start.Z)
        self.assertAlmostEqual(volume(built.latest_solid),desired,delta=2.e-5)
        self.assertIn(step.id,built.with_suppression([path.id],True).blocked)
        with self.assertRaisesRegex(ValueError,'Invalid Exact Parallel Twist mode'):
            built.replacing(replace(step,parameters={**step.parameters,EXACT_PARALLEL_TWIST:1}))
        with self.assertRaisesRegex(ValueError,'no guide or taper'):
            built.replacing(replace(step,parameters={**step.parameters,'sweep_taper':'3 deg'}))
        with TemporaryDirectory() as loc:
            file=Path(loc,'exact-twist.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(volume(loaded.latest_solid),desired,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],EXACT_PARALLEL_TWIST_ARCHIVE)
            meta['version']=508
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Exact Parallel Twist archive'):
                load_snapshot(file)


class ParallelTwistDialogTest(unittest.TestCase):
    def test_panel_keeps_twist_exclusive_and_reopens_exact_timeline_recipe(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.sweep_dialog import SweepDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, existing, _=graph_with_path()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selection=([(existing.input_id,existing.parameters['profile_index'])],list(map(tuple,existing.parameters['path'])))
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=selection):
            dialog=SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.form.isRowVisible(dialog.exact_parallel_twist))
        dialog.orientation.setCurrentIndex(dialog.orientation.findData('parallel'))
        self.assertTrue(dialog.form.isRowVisible(dialog.exact_parallel_twist))
        dialog.exact_parallel.setChecked(True)
        dialog.exact_parallel_twist.setChecked(True)
        self.assertFalse(dialog.exact_parallel.isChecked())
        self.assertIsNone(dialog.candidate)
        dialog.twist.setValue(-141.)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        dialog.fraction.setValue(.65)
        candidate=dialog.candidate
        self.assertIsNotNone(candidate,dialog.message.text())
        feature=candidate.features[-1]
        self.assertTrue(feature.parameters[EXACT_PARALLEL_TWIST])
        self.assertNotIn(EXACT_PARALLEL_SWEEP,feature.parameters)
        self.assertEqual(feature.parameters['twist'],-141.)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=False)
        edit=SweepDialog(manager,feature=feature)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.exact_parallel_twist.isChecked())
        self.assertEqual(edit.twist.value(),-141.)
        self.assertAlmostEqual(edit.fraction.value(),.65,places=5)
        self.assertIsNotNone(edit.candidate,edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,feature.id)
        edit.reject()
        app.sendPostedEvents()
