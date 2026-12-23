"""Both curved sources remain live and the selected mode survives editing."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scipy.integrate import quad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.sweep_synchronized_curved_rail import SYNCHRONIZED_CURVED_RAIL, SYNCHRONIZED_CURVED_RAIL_ARCHIVE
from test_parallel_sweep_native import volume


def fixture():
    xy=Feature.create('Profile plane','datum_plane',{})
    profile=Feature.create('Elliptic annulus','planar_sketch',{'points':{'o':[0.,0.]},'entities':[
            {'type':'ellipse','center':'o','radius_x':4.,'radius_y':3.},
            {'type':'circle','center':'o','radius':1.}]},xy.id)
    xz=Feature.create('Path plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    def curve(name, coords, degree):
        keys=list('abcd')[:len(coords)]
        return Feature.create(name,'planar_sketch',{'points':dict(zip(keys,coords,strict=True)),
                    'entities':[{'type':'nurbs','points':keys,'degree':degree,'knots':[0.]*(degree+1)+[1.]*(degree+1),'weights':[1.]*len(keys)}]},xz.id)
    spine=curve('Curved spine',[(0.,0.),(2.,6.),(0.,12.)],2)
    rail=curve('Independent curved rail',[(3.,0.),(5.,4.),(6.,8.),(6.,12.)],3)
    graph=FeatureGraph([xy,profile,xz,spine,rail])
    ref={key[0]:list(key) for key,_ in sweep_curves(graph.results)}
    index=next(i for i,face in enumerate(graph.results[profile.id].profiles) if face.inner_wires())
    step=Feature.create('Synchronized native Sweep','sweep',{
        'profile_index':index,'path':[ref[spine.id]],'guide':[ref[rail.id]],'orientation':'parallel',
        SYNCHRONIZED_CURVED_RAIL:'stretch'},profile.id)
    return graph,step,spine,rail


class SynchronizedRailHistoryTest(unittest.TestCase):
    def test_archive_pins_transform_and_preserves_both_suppression_dependencies(self):
        graph,step,spine,rail=fixture()
        built=graph.inserting(len(graph.features),[step])
        area=11.*math.pi
        desired=area*12.*quad(lambda t:(3.+2.*t+t*t)/3.,0.,1.)[0]
        self.assertAlmostEqual(volume(built.latest_solid),desired,delta=2.e-5)
        self.assertSetEqual(feature_dependencies(step),{step.input_id,spine.id,rail.id})
        for item in (spine,rail):
            self.assertIn(step.id,built.with_suppression([item.id],True).blocked)
        with self.assertRaisesRegex(ValueError,'valid Exact Synchronized'):
            built.replacing(replace(step,parameters={**step.parameters,SYNCHRONIZED_CURVED_RAIL:True}))
        with self.assertRaisesRegex(ValueError,'no competing controls'):
            built.replacing(replace(step,parameters={**step.parameters,'twist':25.}))
        with TemporaryDirectory() as loc:
            file=Path(loc,'synchronized-guide.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(volume(loaded.latest_solid),desired,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],SYNCHRONIZED_CURVED_RAIL_ARCHIVE)
            meta['version']=508
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Exact Synchronized Rail archive'):
                load_snapshot(file)


class SynchronizedRailDialogTest(unittest.TestCase):
    def test_explicit_mode_panel_and_saved_timeline_reopen(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.sweep_dialog import SweepDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,step,_,_=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selected=([(step.input_id,step.parameters['profile_index'])],list(map(tuple,step.parameters['path'])))
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=selected):
            dialog=SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.form.isRowVisible(dialog.synchronized_rail))
        dialog.guide=list(map(tuple,step.parameters['guide']))
        dialog._refresh_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.synchronized_rail))
        dialog.synchronized_rail.setCurrentIndex(dialog.synchronized_rail.findData('scale'))
        self.assertEqual(dialog.orientation.currentData(),'parallel')
        self.assertFalse(dialog.scaling.isEnabled())
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        dialog.fraction.setValue(.65)
        candidate=dialog.candidate
        self.assertIsNotNone(candidate,dialog.message.text())
        feature=candidate.features[-1]
        self.assertEqual(feature.parameters[SYNCHRONIZED_CURVED_RAIL],'scale')
        self.assertNotIn('rail_scaling',feature.parameters)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=False)
        edit=SweepDialog(manager,feature=feature)
        self.addCleanup(edit.deleteLater)
        self.assertEqual(edit.synchronized_rail.currentData(),'scale')
        self.assertAlmostEqual(edit.fraction.value(),.65,places=5)
        self.assertIsNotNone(edit.candidate,edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,feature.id)
        edit.reject()
        app.sendPostedEvents()
