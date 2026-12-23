"""Reviewed polygon-ring choice persists across the actual Loft editor and archive."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_polygon_ring import CLOSED_POLYGON_RING, CLOSED_POLYGON_RING_ARCHIVE
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from test_closed_polygon_ring_recovered import expected
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def fixture():
    axis=cad.Vector(0,0,1)
    steps,sections=[],[]
    for i,angle in enumerate((0.,math.pi/2.,math.pi,3*math.pi/2.)):
        radial=cad.Vector(math.cos(angle),math.sin(angle),0.)
        frame=Feature.create(f'Radial station {i}','datum_plane',{
            'origin':list(radial*13.),'normal':list(axis.cross(radial)),'x_dir':list(radial),
        })
        scale=i*.12+.8
        sketch=Feature.create(f'Polygon {i}','planar_sketch',{'points':{
            'a':[f'-2*{scale}*width',-1.], 'b':[f'2*{scale}*width',-1.],
            'c':[f'2*{scale}*width',1.], 'd':[f'-2*{scale}*width',1.]},
            'entities':[{'type':'line','points':list('abcda')}]},frame.id)
        steps.extend((frame,sketch))
        sections.append({'sketch_id':sketch.id,'profile_index':0})
    base=FeatureGraph(steps,{'width':'1'})
    feature=Feature.create('Polygon ring','loft',{'sections':sections,'closed':True,CLOSED_POLYGON_RING:True})
    return base,feature


class ClosedPolygonRingHistoryTest(unittest.TestCase):
    def test_graph_parameter_replay_and_new_archive(self):
        graph,feature=fixture()
        built=graph.inserting(len(graph.features),[feature])
        target=expected(tuple((i*.12+.8,1.) for i in range(4)),(math.pi/2.,)*4)
        self.assertAlmostEqual(volume(built.latest_solid),target,delta=2.e-5)
        with self.assertRaisesRegex(ValueError,'explicit closed polygon'):
            built.replacing(replace(feature,parameters={**feature.parameters,CLOSED_POLYGON_RING:1}))
        built.set_parameters({'width':'1.4'})
        self.assertAlmostEqual(volume(built.latest_solid),1.4*target,delta=2.e-5)
        with TemporaryDirectory() as loc:
            file=Path(loc,'closed-exact-polygon.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(feature.id),feature)
            self.assertAlmostEqual(volume(loaded.latest_solid),1.4*target,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_POLYGON_RING_ARCHIVE)
            meta['version']=508
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Closed Polygon Loft archive'):
                load_snapshot(file)


class ClosedPolygonRingViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_polygon_ring_panel_choice_and_history_reopen(self):
        graph,feature=fixture()
        manager=self.fixture(graph)
        keys=[(item['sketch_id'],item['profile_index']) for item in feature.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(keys,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('polygon'))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        candidate=dialog.candidate
        authored=candidate.features[-1]
        self.assertIs(authored.parameters[CLOSED_POLYGON_RING],True)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=True)
        edit=LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'polygon')
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,authored.id)
        edit.reject()
        self.assertTrue(manager.undo_solid())
