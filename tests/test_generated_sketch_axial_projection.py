"""Associative sketch axial projections on native spline extrusion faces."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from zipfile import ZipFile
import json
import unittest

import build123d as cad

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    GENERATED_AXIAL_CLOSEST,GENERATED_AXIAL_VECTOR,GENERATED_AXIAL_SKETCH_ARCHIVE,
    make_surface_projection,named_surface_projection_lines,rebuild_surface_projection,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.surface_body import SurfaceBody
from test_generated_split_projection import fixture,native_face
from test_sheet_base_flange import archive_version


def setup():
    graph,body,index,_=fixture()
    source=graph.features[-1]
    plane=graph.features[-2]
    sketch=graph.results[source.id]
    (key,_),=named_surface_projection_lines(sketch)
    return graph,body,index,plane,source,sketch,key


def link_for(graph,body,index,source,sketch,key,closest):
    return make_surface_projection(source.id,sketch,key,body.id,graph.results[body.id],index,
                                   graph.body_names[body.id],None if closest else (0.,-1.,0.),
                                   closest=closest)


class GeneratedAxialSketchProjectionTest(unittest.TestCase):
    def test_both_modes_rebuild_named_link_on_source_edit_with_stable_identity(self):
        for closest in (False,True):
            with self.subTest(closest=closest):
                graph,body,index,plane,source,sketch,key=setup()
                link,geometry=link_for(graph,body,index,source,sketch,key,closest)
                self.assertEqual(link['direction_mode'],GENERATED_AXIAL_CLOSEST if closest else GENERATED_AXIAL_VECTOR)
                self.assertEqual(len(geometry.edges),1)
                name,edge=geometry.edges[0]
                self.assertAlmostEqual(edge.length,4.)
                self.assertTrue(geometry.spatial)
                dest=Feature.create('Associative axial projection','planar_sketch',{'entities':[],'links':[link]},plane.id)
                graph=graph.inserting(len(graph.features),[dest])
                self.assertEqual(graph.results[dest.id].linked_edges[0][0],name)
                graph.edit(source.id,parameters={**source.parameters,'points':{'0':[2.5,0.],'1':[2.5,4.]}})
                stored,updated=graph.results[dest.id].linked_edges[0]
                self.assertEqual(stored,name)
                self.assertAlmostEqual(updated.length,4.)
                self.assertGreater((updated.position_at(0.)-edge.position_at(0.)).length,.1)
                suppressed=graph.with_suppression([source.id],True)
                self.assertIn(link['id'],suppressed.link_issues[dest.id])
                restored=suppressed.with_suppression([source.id],False)
                self.assertFalse(restored.link_issues.get(dest.id))
                self.assertEqual(restored.results[dest.id].linked_edges[0][0],name)

    def test_independent_native_surface_reference_not_converted_to_ordinal(self):
        graph,body,index,plane,source,sketch,key=setup()
        target=SurfaceBody(native_face())
        for closest in (False,True):
            link,result=make_surface_projection(source.id,sketch,key,'native-panel',target,0,None,
                                                None if closest else (0.,-1.,0.),closest=closest)
            self.assertEqual(link['target_face']['kind'],'projection_surface_face')
            self.assertEqual(link['target_face']['geometry'],'EXTRUSION')
            rebuilt=rebuild_surface_projection(link,sketch,target,None)
            self.assertAlmostEqual(rebuilt.edges[0][1].length,result.edges[0][1].length)
            self.assertEqual(rebuilt.edges[0][0],result.edges[0][0])
            with self.assertRaises(ValueError):
                rebuild_surface_projection(link,sketch,SurfaceBody(cad.Face.make_rect(4.,4.)),None)

    def test_exact_archive_and_incompatible_downgrade(self):
        graph,body,index,plane,source,sketch,key=setup()
        links=[link_for(graph,body,index,source,sketch,key,closest)[0] for closest in (False,True)]
        dest=Feature.create('Two modes','planar_sketch',{'entities':[],'links':links},plane.id)
        built=graph.inserting(len(graph.features),[dest])
        with TemporaryDirectory() as loc:
            file=Path(loc,'projection.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_AXIAL_SKETCH_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(len(loaded.results[dest.id].linked_edges),2)
            archived=loaded.feature_step(dest.id).parameters['links']
            self.assertEqual([{k:v for k,v in entry.items() if k!='fallback'} for entry in archived],links)
            self.assertTrue(all(entry['fallback']['edges'] for entry in archived))
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=GENERATED_AXIAL_SKETCH_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaises(ValueError):
                load_snapshot(file,include_feature_graph=True)

    def test_session_preview_builds_all_exact_modes_and_rejects_relink_direction_change(self):
        graph,body,index,plane,source,sketch,key=setup()
        draft=Feature.create('Draft','planar_sketch',{'entities':[]},plane.id)
        graph=graph.inserting(len(graph.features),[draft])
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,draft.id
        self.assertIn(body.id,[feature.id for feature in manager.sketch_link_sources('projection_face')])
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock()
        manager.refresh_camera_clipping=Mock()
        session=SketchSurfaceProjectionSession(manager,source.id,body.id,lambda:('vector',(0.,-1.,0.)))
        self.addCleanup(session.close)
        self.assertIn(index,set(session.target_mesh.cell_data['face_id']))
        session.source=key
        link,geometry=session._build_link(index,graph,'vector',(0.,-1.,0.))
        self.assertEqual(link['direction_mode'],GENERATED_AXIAL_VECTOR)
        self.assertAlmostEqual(geometry.edges[0][1].length,4.)
        session.original_mode=GENERATED_AXIAL_VECTOR
        with self.assertRaisesRegex(ValueError,'keep the original'):
            session._build_link(index,graph,'closest',None)
        session.original_mode=GENERATED_AXIAL_CLOSEST
        link,geometry=session._build_link(index,graph,'closest',None)
        self.assertEqual(link['direction_mode'],GENERATED_AXIAL_CLOSEST)
        self.assertAlmostEqual(geometry.edges[0][1].length,4.)
