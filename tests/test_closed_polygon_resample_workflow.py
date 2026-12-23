"""Different authored side counts require their own exact Closed Loft recipe."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_polygon_ring import CLOSED_POLYGON_RESAMPLE, CLOSED_POLYGON_RESAMPLE_ARCHIVE, _straight_side_stations
from UI.model.snapshot import load_snapshot,save_snapshot
from test_closed_polygon_corners_recovered import independent_volume
from test_closed_polygon_corners_workflow import fixture as graph_fixture
from test_closed_polygon_resample_recovered import regular
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def fixture():
    graph,step,tracks=graph_fixture((regular(3,2.),regular(5,1.8),regular(4,2.1),regular(6,1.9)))
    return graph,replace(step,parameters={**step.parameters,CLOSED_POLYGON_RESAMPLE:True}),tracks


class ResampledRingHistoryTest(unittest.TestCase):
    def test_explicit_mixed_side_counts_archive_and_stable_native_anchors(self):
        graph,step,tracks=fixture()
        built=graph.inserting(len(graph.features),[step])
        wanted=independent_volume(_straight_side_stations(tracks,1.e-7))
        self.assertAlmostEqual(volume(built.latest_solid),wanted,delta=2.e-5)
        with self.assertRaisesRegex(ValueError,'same number'):
            built.replacing(replace(step,parameters={k:v for k,v in step.parameters.items() if k!=CLOSED_POLYGON_RESAMPLE}))
        with TemporaryDirectory() as loc:
            file=Path(loc,'closed-resampled-poly.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(volume(loaded.latest_solid),wanted,delta=2.e-5)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_POLYGON_RESAMPLE_ARCHIVE)
            meta['version']=511
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Resampled Closed Polygon Loft archive'):
                load_snapshot(file)


class ResampledRingViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_reopened_mixed_polygon_recipe_keeps_authored_corner_pins(self):
        graph,step,_=fixture()
        built=graph.inserting(len(graph.features),[step])
        manager=self.fixture(built)
        edit=LoftDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'polygon_resample')
        self.assertTrue(edit.match_corners.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        actual=edit.candidate.features[-1]
        self.assertEqual(actual.parameters['loft_corner_refs'],step.parameters['loft_corner_refs'])
        self.assertIs(actual.parameters[CLOSED_POLYGON_RESAMPLE],True)
        edit.reject()
        self.assertIs(manager.parametric_graph,built)
