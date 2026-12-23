"""Named closed hole matches include the last-to-first cycle constraint."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_polygon_ring import (
    CLOSED_POLYGON_RING,CLOSED_POLYGON_BORE,CLOSED_POLYGON_MULTI_BORE,CLOSED_POLYGON_MULTI_BORE_ARCHIVE,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.loft_rims import section_rims
from UI.model.snapshot import load_snapshot,save_snapshot
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def fixture():
    axis=cad.Vector(0,0,1)
    steps,sketches,directions=[],[],[]
    for i,angle in enumerate((0.,math.pi/2.,math.pi,3*math.pi/2.)):
        radial=cad.Vector(math.cos(angle),math.sin(angle),0.)
        frame=Feature.create(f'Radial station {i}','datum_plane',{
            'origin':list(radial*13.),'normal':list(axis.cross(radial)),'x_dir':list(radial),
        })
        sketch=Feature.create(f'Two bores {i}','planar_sketch',{'points':{
            'a':[-3.,-1.6], 'b':[3.,-1.6], 'c':[3.,1.6], 'd':[-3.,1.6],
            'e':[-1.7,-.35], 'f':[-.9,-.35], 'g':[-.9,.35], 'h':[-1.7,.35],
            'i':[.95,-.33], 'j':[1.65,-.33], 'k':[1.65,.33], 'l':[.95,.33]},
            'entities':[{'type':'line','points':list(loop)} for loop in ('abcda','efghe','ijkli')]},frame.id)
        steps.extend((frame,sketch))
        sketches.append(sketch)
        directions.append(radial)
    graph=FeatureGraph(steps)
    sections,keys=[],[]
    for sketch,axis_dir in zip(sketches,directions,strict=True):
        result=graph.results[sketch.id]
        idx=next(i for i,face in enumerate(result.profiles) if len(face.inner_wires())==2)
        sections.append({'sketch_id':sketch.id,'profile_index':idx})
        rings=sorted(section_rims(result,result.profiles[idx])[1:],key=lambda row:row[1].center().dot(axis_dir))
        keys.append(tuple(key for key,_ in rings))
    matches=[[level,first,second] for level,(a,b) in enumerate(zip(keys,(*keys[1:],keys[0]),strict=True))
             for first,second in zip(a,b,strict=True)]
    feature=Feature.create('Named periodic multi-bore','loft',{
        'sections':sections,'closed':True,CLOSED_POLYGON_RING:True,CLOSED_POLYGON_BORE:True,
        CLOSED_POLYGON_MULTI_BORE:True,'hole_matches':matches,
    })
    return graph,feature


class PeriodicBoreHistoryTest(unittest.TestCase):
    def test_exact_named_closing_matches_and_archive(self):
        graph,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        target=math.tau*(13.*6.*3.2-(13.-1.3)*.8*.7-(13.+1.3)*.7*.66)
        self.assertAlmostEqual(volume(built.latest_solid),target,delta=2.e-5)
        broken=[list(row) for row in step.parameters['hole_matches']]
        broken[-1][2],broken[-2][2]=broken[-2][2],broken[-1][2]
        with self.assertRaisesRegex(ValueError,'closing seam'):
            built.replacing(replace(step,parameters={**step.parameters,'hole_matches':broken}))
        with TemporaryDirectory() as loc:
            file=Path(loc,'named-two-bore-ring.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(volume(loaded.latest_solid),target,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_POLYGON_MULTI_BORE_ARCHIVE)
            meta['version']=511
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Closed Polygon Multi-Bore Loft archive'):
                load_snapshot(file)


class PeriodicBoreViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_timeline_editor_offers_closing_pair_without_changing_named_matches(self):
        graph,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        manager=self.fixture(built)
        dialog=LoftDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.ring_sections.currentData(),'polygon_multi_bore')
        self.assertEqual(dialog.match_interval.count(),4)
        self.assertIn('4 → 1',dialog.match_interval.itemText(3))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        actual=dialog.candidate.features[-1]
        self.assertEqual(actual.parameters['hole_matches'],step.parameters['hole_matches'])
        dialog.reject()
        self.assertIs(manager.parametric_graph,built)
