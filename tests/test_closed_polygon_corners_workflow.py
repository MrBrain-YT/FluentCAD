"""Named corner correspondence is a separate, exact, replayable closed Loft mode."""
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
from UI.model.closed_polygon_ring import CLOSED_POLYGON_RING, CLOSED_POLYGON_CORNERS, CLOSED_POLYGON_CORNERS_ARCHIVE
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from test_closed_polygon_corners_recovered import OUTLINES, independent_volume, sections_for_outlines
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def fixture(outlines=OUTLINES):
    _rows,_picks,tracks=sections_for_outlines(outlines)
    features,sections,refs=[],[],[]
    for i,coords in enumerate(tracks):
        theta=i*math.tau/len(tracks)
        radial=cad.Vector(math.cos(theta),math.sin(theta),0.)
        frame=Feature.create(f'Radial station {i}','datum_plane',{
            'origin':list(radial*13.),'normal':list(cad.Vector(0,0,1).cross(radial)),'x_dir':list(radial),
        })
        labels='abcdefghijklmnopqrstuvwxyz'[:len(coords)]
        sketch=Feature.create(f'Outline {i}','planar_sketch',{'points':dict(zip(
            labels,([x,-y] for x,y in coords),strict=True)),
            'entities':[{'type':'line','points':list(labels+labels[0])}]},frame.id)
        features.extend((frame,sketch))
        sections.append({'sketch_id':sketch.id,'profile_index':0})
        refs.append({'kind':'sketch_point','feature_id':sketch.id,'name':'a'})
    graph=FeatureGraph(features)
    step=Feature.create('Named periodic corners','loft',{
        'sections':sections,'closed':True,CLOSED_POLYGON_RING:True,CLOSED_POLYGON_CORNERS:True,
        'loft_corner_refs':refs,
    })
    return graph,step,tracks


class NamedPolygonRingHistoryTest(unittest.TestCase):
    def test_exact_pins_preview_rebuild_and_archive(self):
        graph,step,tracks=fixture()
        built=graph.inserting(len(graph.features),[step])
        wanted=independent_volume(tracks)
        self.assertAlmostEqual(volume(built.latest_solid),wanted,delta=2.e-5)
        invalid={**step.parameters,'loft_corner_refs':[dict(r, name='not-a-corner') for r in step.parameters['loft_corner_refs']]}
        with self.assertRaisesRegex(ValueError,'matched sketch corner'):
            built.replacing(replace(step,parameters=invalid))
        with TemporaryDirectory() as loc:
            file=Path(loc,'named-polygon-stations.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(volume(loaded.latest_solid),wanted,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_POLYGON_CORNERS_ARCHIVE)
            meta['version']=510
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Closed Polygon Corner Loft archive'):
                load_snapshot(file)


class NamedPolygonRingViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_actual_corner_picker_records_one_exact_anchor_per_closed_station(self):
        graph,step,_=fixture()
        manager=self.fixture(graph)
        keys=[(item['sketch_id'],item['profile_index']) for item in step.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(keys,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('polygon_corners'))
        self.assertTrue(dialog.match_corners.isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        for row,ref in enumerate(step.parameters['loft_corner_refs']):
            dialog.order.setCurrentRow(row)
            i=dialog.corner_choices.findData(ref)
            self.assertGreater(i,0)
            dialog.corner_choices.setCurrentIndex(i)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        candidate=dialog.candidate
        authored=candidate.features[-1]
        self.assertEqual(authored.parameters['loft_corner_refs'],step.parameters['loft_corner_refs'])
        self.assertIs(authored.parameters[CLOSED_POLYGON_CORNERS],True)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=True)
        edit=LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'polygon_corners')
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
