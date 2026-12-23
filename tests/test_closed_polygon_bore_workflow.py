"""One independently moving polygon bore retains its explicit recipe and topology."""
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
from UI.model.closed_polygon_ring import CLOSED_POLYGON_RING, CLOSED_POLYGON_BORE, CLOSED_POLYGON_BORE_ARCHIVE
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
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
        sketch=Feature.create(f'Annular polygon {i}','planar_sketch',{'points':{
            'a':[-2.,-1.], 'b':[2.,-1.], 'c':[2.,1.], 'd':[-2.,1.],
            'e':[f'eccentric+{.1*i}-.4',-.35], 'f':[f'eccentric+{.1*i}+.4',-.35],
            'g':[f'eccentric+{.1*i}+.4',.35], 'h':[f'eccentric+{.1*i}-.4',.35]},
            'entities':[{'type':'line','points':list(loop)} for loop in ('abcda','efghe')]},frame.id)
        steps.extend((frame,sketch))
        sections.append(sketch)
    base=FeatureGraph(steps,{'eccentric':'.15 mm'})
    refs=[{'sketch_id':s.id,'profile_index':next(i for i,face in enumerate(base.results[s.id].profiles)
                                                 if len(face.inner_wires())==1)} for s in sections]
    feature=Feature.create('Eccentric polygon ring','loft',{
        'sections':refs,'closed':True,CLOSED_POLYGON_RING:True,CLOSED_POLYGON_BORE:True,
    })
    return base,feature


class ClosedPolygonBoreHistoryTest(unittest.TestCase):
    def test_live_eccentricity_rebuild_and_exact_archive(self):
        graph,feature=fixture()
        built=graph.inserting(len(graph.features),[feature])
        initial=volume(built.latest_solid)
        self.assertEqual(len(built.latest_solid.shells()),2)
        built.set_parameters({'eccentric':'.55 mm'})
        desired=initial-math.tau*.4*.8*.7
        self.assertAlmostEqual(volume(built.latest_solid),desired,delta=2.e-5)
        with self.assertRaisesRegex(ValueError,'moving polygon bore'):
            changed=dict(feature.parameters)
            changed.pop(CLOSED_POLYGON_RING)
            built.replacing(replace(feature,parameters=changed))
        with TemporaryDirectory() as loc:
            file=Path(loc,'eccentric-polygon-ring.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(feature.id),feature)
            self.assertAlmostEqual(volume(loaded.latest_solid),desired,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_POLYGON_BORE_ARCHIVE)
            meta['version']=509
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Closed Polygon Loft Bore archive'):
                load_snapshot(file)


class ClosedPolygonBoreViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_panel_switch_keeps_moving_bore_distinct_and_reopens_exact_choice(self):
        graph,feature=fixture()
        manager=self.fixture(graph)
        keys=[(item['sketch_id'],item['profile_index']) for item in feature.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(keys,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('polygon'))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('polygon_bore'))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        candidate=dialog.candidate
        authored=candidate.features[-1]
        self.assertIs(authored.parameters[CLOSED_POLYGON_BORE],True)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=True)
        edit=LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'polygon_bore')
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,authored.id)
        edit.reject()
        self.assertTrue(manager.undo_solid())
