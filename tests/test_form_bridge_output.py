"""Finish a Form Bridge as an exact standard surface without flattening history."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_bridge_output import (
    FORM_BRIDGE_OUTPUT_ARCHIVE, FORM_BRIDGE_OUTPUT_KIND, build_form_bridge_output,
)
from UI.model.parametric_surface_extension import TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_form_bridge import fixture, native
from test_form_warped_bridge import derivative_vectors, warped_fixture
from test_planar_patch_surface import _brep


def output_step(bridge):
    return Feature.create('Exact spline from Form Bridge',FORM_BRIDGE_OUTPUT_KIND,{},bridge.id)


class FormBridgeOutputTest(TestCase):
    def assert_exact(self,graph,bridge,result):
        source,surface=(graph.results[step.id] for step in (bridge,result))
        original,finished=source.face,surface.face
        self.assertEqual(surface.operation,FORM_BRIDGE_OUTPUT_KIND)
        self.assertFalse(original.is_same(finished))
        self.assertNotEqual(BRep_Tool.Surface_s(original.wrapped),BRep_Tool.Surface_s(finished.wrapped))
        self.assertEqual(original.wrapped.Orientation(),finished.wrapped.Orientation())
        self.assertAlmostEqual(original.area,finished.area,places=8)
        a,b=(BRepAdaptor_Surface(face.wrapped,True) for face in (original,finished))
        self.assertEqual((a.FirstUParameter(),a.LastUParameter(),a.FirstVParameter(),a.LastVParameter()),
                         (b.FirstUParameter(),b.LastUParameter(),b.FirstVParameter(),b.LastVParameter()))
        spline1,spline2=(native(graph,step) for step in (bridge,result))
        for u,v in ((.08,.11),(.25,.13),(.45,.61),(.87,.93),(.07,.89)):
            j1=derivative_vectors(spline1,u,v,(1.,1.))
            j2=derivative_vectors(spline2,u,v,(1.,1.))
            self.assertTrue(all((x-y).length<2.e-8 for x,y in zip(j1,j2,strict=True)))

    def test_planar_and_warped_c1_c2_outputs_keep_native_jets_and_trim(self):
        simple,a,b,bridge=fixture()
        variants=[(simple,bridge)]
        for axis in ('u','v'):
            for curvature in (False,True):
                graph,_,_,existing=warped_fixture(axis,curvature)
                variants.append((graph.inserting(len(graph.features),[existing]),existing))
        for graph,step in variants:
            with self.subTest(parameters=step.parameters):
                result=output_step(step)
                trim=Feature.create('Downstream ordinary trim',TRIM_PARAMETRIC_SURFACE_KIND,
                                    {'ranges':[.1,.9,.13,.85]},result.id)
                before=_brep(graph.results[step.id].face)
                draft=graph.inserting(len(graph.features),[result,trim])
                self.assert_exact(draft,step,result)
                self.assertEqual(before,_brep(draft.results[step.id].face))
                self.assertLess(draft.results[trim.id].face.area,draft.results[result.id].face.area)
                self.assertEqual(feature_dependencies(draft.feature_step(result.id)),{step.id})
                self.assertEqual(feature_dependencies(draft.feature_step(trim.id)),{result.id})
                self.assertIsNone(draft.latest_solid)

    def test_both_parent_edits_rebuild_exact_surface_and_suppression_propagates(self):
        base,a,b,bridge=fixture()
        result=output_step(bridge)
        trim=Feature.create('Dependent ordinary trim',TRIM_PARAMETRIC_SURFACE_KIND,
                            {'ranges':[.12,.85,.1,.9]},result.id)
        design=base.inserting(len(base.features),[result,trim])
        before=native(design,result)
        for source,u in ((a,0.),(b,1.)):
            args=deepcopy(source.parameters)
            args['heights']=[value+.4 for value in args['heights']]
            design.edit(source.id,parameters=args)
            after=native(design,result)
            self.assertAlmostEqual(after.Value(u,.32).Z()-before.Value(u,.32).Z(),.4,places=7)
            self.assert_exact(design,bridge,result)
            before=after
            design.edit(source.id,suppressed=True)
            for step in (bridge,result,trim):
                self.assertNotIn(step.id,design.results)
                self.assertIn(step.id,design.blocked)
            design.edit(source.id,suppressed=False)
            self.assert_exact(design,bridge,result)
        # A valid source still exists when its displaced edge no longer joins.
        design.edit(b.id,parameters={**b.parameters,'origin':[26.,2.,3.]})
        self.assertIn(b.id,design.results)
        for step in (bridge,result,trim):
            self.assertNotIn(step.id,design.results)
            self.assertIn(step.id,design.blocked)

    def test_tilted_support_plane_repositions_the_bridge_and_ordinary_face_together(self):
        _,a,b,bridge=fixture()
        plane=Feature.create('Shared tilted datum','datum_plane',
                             {'origin':[6.,10.,4.],'normal':[1.,2.,3.],'x_dir':[2.,-1.,0.]})
        a,b=(replace(step,input_id=plane.id) for step in (a,b))
        result=output_step(bridge)
        graph=FeatureGraph([plane,a,b,bridge,result])
        self.assert_exact(graph,bridge,result)
        before=native(graph,result).Value(.4,.7)
        graph.edit(plane.id,parameters={**plane.parameters,'origin':[7.,6.,12.]})
        after=native(graph,result).Value(.4,.7)
        self.assertLess(after.Distance(before.Translated(cad.Vector(1.,-4.,8.).wrapped)),2.e-8)
        self.assert_exact(graph,bridge,result)

    def test_supported_source_only_and_archive_downgrade_refusal(self):
        graph,a,b,bridge=fixture()
        original=graph.results[bridge.id]
        with self.assertRaisesRegex(ValueError,'extra settings'):
            build_form_bridge_output(original,{'offset':.2})
        for source in (graph.results[a.id],SurfaceBody(cad.Face.make_rect(2.,3.),FORM_BRIDGE_KIND)):
            with self.assertRaisesRegex(ValueError,'earlier editable Form Bridge'):
                build_form_bridge_output(source,{})
        wrong=output_step(a)
        with self.assertRaisesRegex(RebuildError,'earlier editable Form Bridge'):
            graph.inserting(len(graph.features),[wrong])
        result=output_step(bridge)
        graph=graph.inserting(len(graph.features),[result])
        with TemporaryDirectory() as folder:
            path,bad=(Path(folder)/name for name in ('Bridge.fcad','Wrong revision.fcad'))
            save_snapshot(path,None,[],[],feature_graph=graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),graph.to_data())
            self.assert_exact(restored,bridge,result)
            self.assertEqual(feature_dependencies(restored.feature_step(bridge.id)),{a.id,b.id})
            with ZipFile(path) as source, ZipFile(bad,'w') as out:
                for name in source.namelist():
                    content=source.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(content)
                        self.assertEqual(manifest['version'],FORM_BRIDGE_OUTPUT_ARCHIVE)
                        manifest['version']=766
                        content=json.dumps(manifest)
                    out.writestr(name,content)
            with self.assertRaisesRegex(ValueError,'Form archive'):
                load_snapshot(bad)

    def test_preview_history_hides_only_the_coincident_bridge_source(self):
        base,a,b,bridge=fixture()
        result=output_step(bridge)
        graph=base.inserting(len(base.features),[result])
        scene=SurfaceBodyScene(Mock())
        with patch('UI.main.surface_body_scene.b123d_to_pro_mesh',return_value=object()):
            scene.sync(graph)
            visible={key:shown for key,_,shown in scene.visible_rows()}
            self.assertEqual(visible,{a.id:True,b.id:True,bridge.id:False,result.id:True})
            scene.hidden.add(result.id)
            self.assertTrue({key:shown for key,_,shown in scene.visible_rows()}[bridge.id])
            scene.hidden.clear()
            scene.sync(graph,end=3)
            self.assertEqual({key:shown for key,_,shown in scene.visible_rows()},
                             {a.id:True,b.id:True,bridge.id:True})
