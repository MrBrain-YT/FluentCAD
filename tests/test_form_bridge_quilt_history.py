"""Exact Form quilt is an independently resolved three-face history result."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_ARCHIVE, FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_ARCHIVE, FORM_BRIDGE_QUILT_KIND
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.sketch_projection_support import (
    projection_support_faces, resolve_surface_support_reference, surface_support_reference,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_bridge import fixture
from test_form_bridge_quilt import FormBridgeQuiltTest
from test_form_warped_bridge import warped_fixture
from test_form_bridge_repair import repair_fixture


def finish(bridge):
    return Feature.create('Exact open Form quilt',FORM_BRIDGE_QUILT_KIND,{},bridge.id)


class FormBridgeQuiltHistoryTest(TestCase):
    def test_stable_three_member_supports_follow_live_height_edit_and_shell_copy(self):
        graph,a,b,bridge=fixture()
        quilt=finish(bridge)
        copied=Feature.create('Downstream copy','surface_body_pattern',{'shell_copy':True,'offset':[0.,0.,15.]},quilt.id)
        graph=graph.inserting(len(graph.features),[quilt,copied])
        output=graph.results[quilt.id]
        FormBridgeQuiltTest.assert_quilt(self,graph,a,b,bridge,output,'u')
        self.assertEqual({row[1] for row in graph.surface_body_steps()},{a.id,b.id,bridge.id,quilt.id,copied.id})
        self.assertEqual(feature_dependencies(quilt),{bridge.id})
        self.assertIsNone(graph.latest_solid)
        refs=[surface_support_reference(quilt.id,output,i) for i in range(len(projection_support_faces(output)))]
        self.assertEqual({ref['member'] for ref in refs},{a.id,bridge.id,b.id})
        reference=next(ref for ref in refs if ref['member']==b.id)
        face, _=resolve_surface_support_reference(reference,output)
        prior=BRepAdaptor_Surface(face.wrapped).Value(.27,.53)
        graph.edit(b.id,parameters={**b.parameters,'heights':[height+.35 for height in b.parameters['heights']]})
        face, _=resolve_surface_support_reference(reference,graph.results[quilt.id])
        shifted=BRepAdaptor_Surface(face.wrapped).Value(.27,.53)
        self.assertAlmostEqual(shifted.Z()-prior.Z(),.35,places=8)
        downstream=graph.results[copied.id]
        ref=next(surface_support_reference(copied.id,downstream,i) for i in range(3)
                 if surface_support_reference(copied.id,downstream,i)['member']==b.id)
        translated,_=resolve_surface_support_reference(ref,downstream)
        self.assertLess(BRepAdaptor_Surface(translated.wrapped).Value(.27,.53).Distance(
            shifted.Translated(cad.Vector(0.,0.,15.).wrapped)),2.e-8)

    def test_suppression_or_invalid_seam_blocks_quilt_and_consumers_until_repaired(self):
        graph,a,b,bridge=fixture()
        quilt=finish(bridge)
        copied=Feature.create('Downstream copy','surface_body_pattern',{'shell_copy':True,'offset':[0.,1.,0.]},quilt.id)
        graph=graph.inserting(len(graph.features),[quilt,copied])
        before=graph.to_data()
        graph.edit(a.id,suppressed=True)
        self.assertTrue({bridge.id,quilt.id,copied.id} <= graph.blocked.keys())
        self.assertTrue({bridge.id,quilt.id,copied.id}.isdisjoint(graph.results))
        graph.edit(a.id,suppressed=False)
        self.assertEqual(graph.to_data(),before)
        graph.edit(b.id,parameters={**b.parameters,'origin':[26.,1.2,3.]})
        self.assertTrue({bridge.id,quilt.id,copied.id} <= graph.blocked.keys())
        self.assertIn(b.id,graph.results)
        graph.edit(b.id,parameters=b.parameters)
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(graph.results[quilt.id].source_ids,(a.id,bridge.id,b.id))

    def test_fcad_roundtrip_and_rejects_revision_before_quilt(self):
        graph,a,b,bridge=warped_fixture('v',True)
        quilt=finish(bridge)
        graph=graph.inserting(len(graph.features),[bridge,quilt])
        with TemporaryDirectory() as folder:
            path, old = (Path(folder)/name for name in ('Open quilt.fcad','Before quilts.fcad'))
            save_snapshot(path,None,[],[],feature_graph=graph)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            FormBridgeQuiltTest.assert_quilt(self,loaded,a,b,bridge,loaded.results[quilt.id],'v')
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],FORM_BRIDGE_QUILT_ARCHIVE)
                        data=json.dumps({**manifest,'version':FORM_BRIDGE_OUTPUT_ARCHIVE})
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Form archive'):
                load_snapshot(old)

    def test_rejects_bad_records_and_keeps_failed_curvature_quilt_blocked(self):
        graph,a,b,bridge=fixture()
        for bad in (finish(a),replace(finish(bridge),parameters={'sew_tolerance':.01})):
            with self.assertRaisesRegex(RebuildError,'only an earlier editable Form Bridge'):
                graph.inserting(len(graph.features),[bad])
        quilt=finish(bridge)
        with self.assertRaisesRegex(RebuildError,'already has'):
            graph.inserting(len(graph.features),[quilt,finish(bridge)])
        warped,_,_,driver=repair_fixture()
        output=finish(driver)
        warped=warped.inserting(len(warped.features),[driver,output])
        self.assertNotIn(driver.id,warped.results)
        self.assertNotIn(output.id,warped.results)
        self.assertIn(output.id,warped.blocked)

    def test_quilt_view_swaps_coincident_faces_without_mutating_authored_visibility(self):
        graph,a,b,bridge=fixture()
        finished_a=Feature.create('Ordinary A',FORM_PLANE_OUTPUT_KIND,{},a.id)
        finished_bridge=Feature.create('Ordinary bridge',FORM_BRIDGE_OUTPUT_KIND,{},bridge.id)
        quilt=finish(bridge)
        graph=graph.inserting(len(graph.features),[finished_a,finished_bridge,quilt])
        before=graph.to_data()
        scene=SurfaceBodyScene(Mock())
        shown=lambda: {identity for identity,_,visible in scene.visible_rows() if visible}
        with patch('UI.main.surface_body_scene.b123d_to_pro_mesh',return_value=object()):
            scene.sync(graph,end=len(graph.features)-1)
            self.assertEqual(shown(),{finished_a.id,b.id,finished_bridge.id})
            scene.sync(graph)
            self.assertEqual(shown(),{quilt.id})
            self.assertFalse(scene.hidden)
            self.assertTrue(scene.set_visible(finished_bridge.id,True))
            self.assertEqual(shown(),{finished_a.id,b.id,finished_bridge.id})
            self.assertEqual(scene.hidden,{quilt.id})
            self.assertTrue(scene.set_visible(quilt.id,True))
            self.assertEqual(shown(),{quilt.id})
            self.assertFalse(scene.hidden)
            self.assertTrue(scene.set_visible(a.id,True))
            self.assertEqual(shown(),{a.id,b.id,finished_bridge.id})
        self.assertEqual(graph.to_data(),before)
