"""Two-dimensional Form chart networks with exact native seams and junctions."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Builder
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.form_plane import FORM_PLANE_KIND,_greville,_knots
from UI.model.form_plane_mosaic import (FORM_MOSAIC_KIND,FORM_MOSAIC_ARCHIVE,build_form_mosaic,
    mosaic_tiles,review_mosaic_sources,review_mosaic_shell)
from UI.model.form_bridge_quilt import _chart_boundary_edges,FormQuiltRejected
from UI.model.snapshot import save_snapshot,load_snapshot
from test_planar_patch_surface import _brep


def fixture(positions, *, tilted=False):
    support=Feature.create('Support','datum_plane',{'origin':[4.,-5.,7.],'normal':[0.,.6,.8],
        'x_dir':[1.,0.,0.]}) if tilted else None
    features=[]
    for x,y in positions:
        width=9.+x; height=8.+y
        ox=9.*x+x*(x-1)/2; oy=8.*y+y*(y-1)/2
        us,vs=1+(x+y)%2,1+(x+2*y)%3
        u,v=_greville(_knots(us)),_greville(_knots(vs))
        z=[.05*(ox+width*a)+.025*(oy+height*b)+(0.3 if 0<i<len(u)-1 and 0<j<len(v)-1 else 0.)
           for j,b in enumerate(v) for i,a in enumerate(u)]
        features.append(Feature.create(f'Chart {x},{y}',FORM_PLANE_KIND,
            {'origin':[ox,oy,0.],'span':[width,height],'spans':[us,vs],'heights':z},support.id if support else None))
    args={'tiles':[{'id':feature.id,'column':x,'row':y} for feature,(x,y) in zip(features,positions,strict=True)]}
    graph=FeatureGraph([*([support] if support else []),*features])
    result=Feature.create('Finished mosaic',FORM_MOSAIC_KIND,args)
    return graph,features,result,support


class FormMosaicTest(TestCase):
    def test_exact_four_chart_junction_and_different_native_knot_vectors(self):
        graph,features,step,_=fixture(((1,1),(0,0),(1,0),(0,1)),tilted=True)
        before=[_brep(graph.results[f.id].face) for f in features]
        state=graph.inserting(len(graph.features),[step])
        self.assertIn(step.id,state.results,state.blocked)
        body=state.results[step.id]
        self.assertEqual(body.source_ids,tuple(f.id for f in features))
        self.assertEqual(len(body.shell.faces()),4)
        self.assertEqual(len(body.shell.edges()),12)
        self.assertEqual(len(body.shell.vertices()),9)
        self.assertEqual(len(body.free_edges),8)
        self.assertAlmostEqual(body.shell.area,sum(graph.results[f.id].face.area for f in features),places=7)
        self.assertEqual(before,[_brep(graph.results[f.id].face) for f in features])
        sides=tuple(_chart_boundary_edges(face) for face in body.source_faces)
        self.assertTrue(sides[1]['u+'].is_same(sides[2]['u-']))
        self.assertTrue(sides[1]['v+'].is_same(sides[3]['v-']))
        self.assertTrue(sides[0]['v-'].is_same(sides[2]['v+']))
        self.assertTrue(sides[0]['u-'].is_same(sides[3]['u+']))
        self.assertEqual(set(feature_dependencies(step)),{f.id for f in features})

    def test_ring_has_two_perimeters_and_non_linear_adjacency(self):
        positions=tuple((x,y) for y in range(3) for x in range(3) if (x,y)!=(1,1))
        graph,features,step,_=fixture(positions)
        body=build_form_mosaic(step.parameters,graph.features,graph.results)
        self.assertEqual(len(body.shell.faces()),8)
        self.assertEqual(len(body.free_edges),16)
        self.assertEqual(len(body.shell.vertices()),16)
        self.assertFalse(body.shell.wrapped.Closed())
        # Exactly two closed independent perimeter components, not a filled hole.
        free=body.free_edges
        groups=[]; remaining=set(range(len(free)))
        while remaining:
            connected={remaining.pop()}
            while True:
                match={i for i in remaining if any(v.is_same(w) for j in connected
                    for v in free[i].vertices() for w in free[j].vertices())}
                if not match: break
                remaining-=match; connected|=match
            groups.append(connected)
        self.assertEqual(sorted(len(g) for g in groups),[4,12])

    def test_seam_loss_recovery_and_exact_archive(self):
        graph,features,step,support=fixture(((0,0),(1,0),(0,1)),tilted=True)
        state=graph.inserting(len(graph.features),[step]); self.assertIn(step.id,state.results,state.blocked)
        tile=features[0]; params=deepcopy(tile.parameters)
        edited=deepcopy(params); edited['heights'][5]+=1.
        state.edit(tile.id,parameters=edited)
        self.assertIn(step.id,state.results,state.blocked)
        invalid=deepcopy(edited); invalid['heights'][3]+=.02
        state.edit(tile.id,parameters=invalid)
        self.assertIn(step.id,state.blocked)
        self.assertNotIn(step.id,state.results)
        state.edit(tile.id,parameters=edited)
        self.assertIn(step.id,state.results,state.blocked)
        state.edit(support.id,parameters={**support.parameters,'origin':[7.,-4.,9.]})
        self.assertIn(step.id,state.results,state.blocked)
        with TemporaryDirectory() as root:
            path=Path(root,'Mosaic.fcad')
            save_snapshot(path,None,[],[],feature_graph=state)
            with ZipFile(path) as archive: payload={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(payload['manifest.json']); self.assertEqual(manifest['version'],FORM_MOSAIC_ARCHIVE)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),state.to_data())
            self.assertEqual(opened.results[step.id].source_ids,state.results[step.id].source_ids)
            payload['manifest.json']=json.dumps({**manifest,'version':151})
            with ZipFile(path,'w') as archive:
                for name,data in payload.items(): archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(path,include_feature_graph=True)

    def test_diagonal_pinch_and_wrong_authored_position_reject(self):
        graph,_,step,_=fixture(((0,0),(1,0),(0,1)))
        request=deepcopy(step.parameters); request['tiles'][2]['column']=2
        with self.assertRaisesRegex(ValueError,'connected'):
            mosaic_tiles(request)
        request=deepcopy(step.parameters); request['tiles'][1]['column']=0; request['tiles'][1]['row']=2
        with self.assertRaisesRegex(ValueError,'rectangular stations|share their complete boundary'):
            review_mosaic_sources(request,graph.features,graph.results)
        # At grid vertex (1,1), only southwest and northeast are present;
        # a long route joins those cells without filling either other quadrant.
        pinch=((1,1),(1,0),(2,0),(3,0),(3,1),(3,2),(2,2))
        with self.assertRaisesRegex(ValueError,'diagonal-only'):
            mosaic_tiles({'tiles':[{'id':str(i),'column':x,'row':y} for i,(x,y) in enumerate(pinch)]})

    def test_actual_saved_shell_tolerance_is_measured_after_owner_mapping(self):
        graph,_,step,_=fixture(((0,0),(1,0),(0,1),(1,1)))
        reviewed=review_mosaic_sources(step.parameters,graph.features,graph.results)
        body=build_form_mosaic(step.parameters,graph.features,graph.results)
        face=body.source_faces[0]; BRep_Builder().UpdateFace(face.wrapped,.0001)
        mapped,findings=review_mosaic_shell(body.shell,reviewed)
        self.assertEqual(mapped.source_ids,body.source_ids)
        self.assertTrue(any(f.kind=='face' and f.features==(body.source_ids[0],) and f.measured_mm>=.0001 for f in findings))

    def test_preflight_separates_actual_finished_shell_from_original_cage(self):
        from UI.model.form_body_preflight import inspect_form_body
        graph,features,step,_=fixture(((0,0),(1,0),(0,1),(1,1)))
        state=graph.inserting(len(graph.features),[step])
        self.assertIn(step.id,state.results,state.blocked)
        clean=inspect_form_body(state,step.id)
        self.assertTrue(clean.passed,clean.issue)
        self.assertTrue(clean.saved_geometry)
        BRep_Builder().UpdateFace(state.results[step.id].source_faces[1].wrapped,.0001)
        report=inspect_form_body(state,step.id)
        self.assertFalse(report.passed)
        self.assertTrue(report.saved_geometry)
        self.assertEqual([(f.kind,f.features) for f in report.findings],[('face',(features[1].id,))])
        self.assertTrue(inspect_form_body(state,features[1].id).passed)
        BRep_Builder().UpdateFace(state.results[features[0].id].face.wrapped,.0001)
        original=inspect_form_body(state,step.id)
        self.assertFalse(original.saved_geometry)
        self.assertEqual([(f.kind,f.features) for f in original.findings],[('face',(features[0].id,))])

    def test_preflight_refuses_changed_saved_identity_record_without_resewing(self):
        from dataclasses import replace
        from unittest.mock import patch
        from UI.model.form_body_preflight import inspect_form_body
        graph,features,step,_=fixture(((0,0),(1,0),(0,1),(1,1)))
        state=graph.inserting(len(graph.features),[step]); body=state.results[step.id]
        variants=(replace(body,source_faces=body.source_faces[::-1]),
                  replace(body,free_edges=(*body.free_edges[:-1],body.free_edges[0])),
                  replace(body,source_ids=body.source_ids[::-1]))
        with patch('UI.model.form_plane_mosaic.build_form_mosaic',side_effect=AssertionError('No resewing')):
            for broken in variants:
                state.results[step.id]=broken
                report=inspect_form_body(state,step.id)
                self.assertFalse(report.passed)
                self.assertFalse(report.saved_geometry)
                self.assertIn(report.issue.code,('mosaic-record','mosaic-result'))
            state.results[step.id]=body
            self.assertTrue(inspect_form_body(state,step.id).passed)
