"""Exact multi-curve Surface Extrude shells retain reviewed joints and closure."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.native_spline_integrals import native_spline_moments
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import SewnSurfaceBody
from UI.model.surface_extrude_chain import (
    SURFACE_EXTRUDE_CHAIN,SURFACE_EXTRUDE_CHAIN_ARCHIVE,prepare_surface_extrusion_chain,
)
from test_sheet_base_flange import archive_version


def design(*,closed=False):
    plane=Feature.create('Sketch plane','datum_plane',{'origin':[4.,-2.,6.],'normal':[.4,-.2,1.]})
    if closed:
        pts={'a':[0.,0.],'b':[6.,0.],'c':[6.,'height'],'d':[0.,'height']}
        entities=[{'type':'line','points':list('abcda')}]
    else:
        pts={'a':[0.,0.],'b':[4.,0.],'c':[7.,3.],'m':[4.+3./math.sqrt(2.),3.-3./math.sqrt(2.)],
             'd':[9.,'height'],'e':[12.,6.]}
        entities=[{'type':'line','points':['a','b']},{'type':'arc','points':['b','c','m']},
                  {'type':'nurbs','points':['c','d','e'],'weights':[1.,.8,1.],
                   'degree':2,'knots':[0.]*3+[1.]*3}]
    sketch=Feature.create('Reviewed chain','planar_sketch',{'points':pts,'entities':entities},plane.id)
    graph=FeatureGraph([plane,sketch],{'height':4.,'distance':-5.})
    keys=[key for key,_ in graph.results[sketch.id].projectable_curves]
    feature=Feature.create('Exact collection of extruded faces','extrude_surface',{
        SURFACE_EXTRUDE_CHAIN:prepare_surface_extrusion_chain(graph.results[sketch.id], keys[::-1]),'distance':'distance',
    },sketch.id)
    return graph,sketch,feature


class SurfaceExtrusionChainTest(unittest.TestCase):
    def test_mixed_curve_chain_forms_native_planar_cylindrical_and_spline_spans(self):
        graph,sketch,feature=design()
        review=feature.parameters[SURFACE_EXTRUDE_CHAIN]
        result=graph.inserting(len(graph.features),[feature])
        shell=result.results[feature.id]
        self.assertIsInstance(shell,SewnSurfaceBody)
        self.assertTrue(shell.shell.is_valid)
        self.assertFalse(shell.shell.wrapped.Closed())
        self.assertEqual(len(shell.free_edges),8)
        self.assertEqual(len(shell.source_faces),3)
        self.assertEqual({face.geom_type for face in shell.shell.faces()},
                         {cad.GeomType.PLANE,cad.GeomType.CYLINDER,cad.GeomType.EXTRUSION})
        self.assertFalse(review['closed'])
        self.assertEqual(feature_dependencies(feature),{sketch.id})
        source=graph.results[sketch.id]
        curves=dict(source.projectable_curves)
        expected=sum(native_spline_moments(edge)[0] if edge.geom_type in (cad.GeomType.BSPLINE,cad.GeomType.BEZIER)
                     else edge.length for edge in curves.values())*5.
        self.assertAlmostEqual(sum(native_face_area(face) for face in shell.shell.faces()),expected,places=5)
        normal=source.plane.z_dir
        for key in curves:
            for f in (.12,.33,.72,.93):
                point=curves[key].position_at(f)-normal*2.3
                self.assertLess(shell.shell.distance_to(cad.Vertex(*point)),2.e-7)

    def test_closed_chain_has_two_rims_and_rebuilds_while_archives_refuse_downgrade(self):
        graph,sketch,step=design(closed=True)
        self.assertTrue(step.parameters[SURFACE_EXTRUDE_CHAIN]['closed'])
        result=graph.inserting(len(graph.features),[step])
        shell=result.results[step.id]
        self.assertFalse(shell.shell.wrapped.Closed())
        self.assertEqual(len(shell.free_edges),8)
        self.assertEqual(len(shell.shell.faces()),4)
        self.assertAlmostEqual(shell.shell.area,100.,places=6)
        with TemporaryDirectory() as loc:
            path=Path(loc,'native-surface-chain.fcad')
            save_snapshot(path,None,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),SURFACE_EXTRUDE_CHAIN_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),result.to_data())
            loaded.set_parameters({'height':7.,'distance':4.})
            self.assertAlmostEqual(loaded.results[step.id].shell.area,104.,places=6)
            with ZipFile(path) as original:
                files={name:original.read(name) for name in original.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']=SURFACE_EXTRUDE_CHAIN_ARCHIVE-1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as old:
                for name,data in files.items():old.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Surface Extrude chain archive'):
                load_snapshot(path,include_feature_graph=True)
        review={**step.parameters[SURFACE_EXTRUDE_CHAIN],'closed':False}
        with self.assertRaisesRegex(ValueError,'order or closure'):
            result.replacing(replace(step,parameters={**step.parameters,SURFACE_EXTRUDE_CHAIN:review}))

    def test_span_bookmark_keeps_native_face_after_save_pattern_and_signed_rebuild(self):
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.native_surface_selection import SurfaceDisplaySource
        from UI.model.shell_face_region import OpenShellTopology
        from UI.model.shell_region_bookmark import (
            EXTRUSION_SHELL_REGION_ARCHIVE, SHELL_REGION_SET_KIND, ShellRegionBookmark, extrusion_span_id,
        )
        from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND

        graph, sketch, step = design()
        copy = Feature.create('Translated chain', SURFACE_PATTERN_KIND,
                              {'offset': [30., 8., 7.], 'shell_copy': True}, step.id)
        built = graph.inserting(len(graph.features), [step, copy])

        def topology(running, feature):
            body = running.results[feature.id]
            source = SurfaceDisplaySource(feature.id, body, None, b123d_to_pro_mesh(body.shell))
            return OpenShellTopology(source)

        original = topology(built, step)
        placed = topology(built, copy)
        keys = [extrusion_span_id(record['key']) for record in step.parameters[SURFACE_EXTRUDE_CHAIN]['segments']]
        self.assertEqual(placed.extrusion_spans, dict(zip(keys, (1, 2, 3))))
        self.assertEqual(placed.extrusion_spans, original.extrusion_spans)
        self.assertFalse(placed.can_unstitch)
        outer_a, center, outer_b = map(placed.face_sources.index, keys)
        middle = placed.region_from_faces(center, {outer_a, outer_b})
        self.assertEqual(placed.faces[center].geom_type, cad.GeomType.CYLINDER)
        self.assertEqual(middle.source_face_ids, (keys[1],))
        self.assertEqual(middle.edges, placed.seams)
        bookmark = placed.bookmark(middle)
        with self.assertRaisesRegex(ValueError, 'extrusion span references'):
            ShellRegionBookmark.from_payload({**bookmark.to_payload(), 'faces': [bookmark.seed, 'unverified']})
        with self.assertRaisesRegex(ValueError, 'same source faces'):
            original.restore(bookmark)
        with TemporaryDirectory() as loc:
            saved = Path(loc, 'selected-span.fcad')
            legacy = Path(loc, 'invalid-version.fcad')
            sets = {'Arc span': [[SHELL_REGION_SET_KIND, bookmark.to_payload()]]}
            save_snapshot(saved, None, [], [], feature_graph=built, view={'sets': sets})
            _, _, _, reopened, view = load_snapshot(saved, include_feature_graph=True, include_view=True)
            recalled = ShellRegionBookmark.from_payload(view['sets']['Arc span'][0][1])
            self.assertEqual(recalled, bookmark)
            with ZipFile(saved) as archive, ZipFile(legacy, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXTRUSION_SHELL_REGION_ARCHIVE)
                manifest['version'] = SURFACE_EXTRUDE_CHAIN_ARCHIVE
                for name in archive.namelist():
                    old.writestr(name, json.dumps(manifest) if name == 'manifest.json' else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'extrusion shell selection archive'):
                load_snapshot(legacy)
        reopened.set_parameters({'height': 5., 'distance': 9.})
        moved = topology(reopened, copy)
        region = moved.restore(recalled)
        self.assertEqual(region.source_face_ids, (keys[1],))
        self.assertAlmostEqual(native_face_area(moved.faces[region.seed]), 9. * 3. * math.pi / 2., places=6)

        # A different named sketch arc has identical geometry but must not
        # silently retain a bookmark to the old authored sketch span.
        params = dict(sketch.parameters)
        params['points'] = {('replacement' if key == 'm' else key): value
                            for key, value in params['points'].items()}
        params['entities'] = [e if e['type'] != 'arc' else {**e, 'points': ['b','c','replacement']}
                              for e in params['entities']]
        changed_sketch = replace(sketch, parameters=params)
        new_root = graph.replacing(changed_sketch)
        token = [key for key, _ in new_root.results[sketch.id].projectable_curves]
        new_step = replace(step, parameters={**step.parameters,
                           SURFACE_EXTRUDE_CHAIN: prepare_surface_extrusion_chain(new_root.results[sketch.id], token[::-1])})
        changed = new_root.inserting(len(new_root.features), [new_step, copy])
        with self.assertRaisesRegex(ValueError, 'same source faces'):
            topology(changed, copy).restore(recalled)

    def test_branch_gap_and_intersection_are_not_hidden_by_kernel_sewing(self):
        plane=Feature.create('Plane','datum_plane',{})
        for points,selected,clue in (
            ({'a':[0.,0.],'b':[1.,0.],'c':[2.,0.],'d':[1.,1.]},('ab','bc','bd'),'without branches'),
            ({'a':[0.,0.],'b':[1.,0.],'c':[1.01,0.],'d':[2.,1.]},('ab','cd'),'without branches'),
            ({'a':[0.,0.],'b':[3.,3.],'c':[0.,3.],'d':[3.,0.]},('ab','bc','cd'),'crosses'),
        ):
            with self.subTest(clue=clue):
                sketch=Feature.create('Uncertain path','planar_sketch',{
                    'points':points,'entities':[{'type':'line','points':list(pair)} for pair in selected],
                },plane.id)
                graph=FeatureGraph([plane,sketch])
                source=graph.results[sketch.id]
                with self.assertRaisesRegex(ValueError,clue):
                    prepare_surface_extrusion_chain(source,[key for key,_ in source.projectable_curves])
