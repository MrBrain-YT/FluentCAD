"""Concentric same-center ellipse profile selectors survive expression edits."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from zipfile import ZipFile

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph,sketch_profile_index
from UI.model.profile_identity import ELLIPSE_PROFILE_ARCHIVE,has_ellipse_source_boundary
from UI.model.snapshot import load_snapshot,save_snapshot


def ellipse_pair():
    plane=Feature.create('Plane','datum_plane',{})
    sketch=Feature.create('Concentric ellipses','planar_sketch',{'points':{'o':[0.,0.]},'entities':[
        {'type':'ellipse','center':'o','radius_x':'outer_x','radius_y':4.},
        {'type':'ellipse','center':'o','radius_x':3.,'radius_y':'inner_y'},
    ]},plane.id)
    return FeatureGraph([plane,sketch],{'outer_x':6.,'inner_y':2.}),sketch


class ConcentricEllipseIdentityTest(unittest.TestCase):
    def test_native_annulus_and_disk_have_distinct_stable_keys_and_real_extrusion(self):
        graph,sketch=ellipse_pair()
        result=graph.results[sketch.id]
        self.assertEqual(len(result.profiles),2)
        annulus=next(i for i,face in enumerate(result.profiles) if face.inner_wires())
        disk=1-annulus
        annulus_key=result.profile_keys[annulus]
        disk_key=result.profile_keys[disk]
        self.assertNotEqual(annulus_key,disk_key)
        self.assertTrue(has_ellipse_source_boundary(annulus_key))
        self.assertTrue(has_ellipse_source_boundary(disk_key))
        params=ActionManager.profile_selection_parameters(result,annulus)
        extrude=Feature.create('Ring','extrude',{**params,'distance':4.,'along_sketch_normal':True},sketch.id)
        built=graph.inserting(len(graph.features),[extrude])
        self.assertAlmostEqual(built.latest_solid.volume,4.*math.pi*(6.*4.-3.*2.),places=5)
        built.set_parameters({'outer_x':7.,'inner_y':2.5})
        self.assertAlmostEqual(built.latest_solid.volume,4.*math.pi*(7.*4.-3.*2.5),places=5)
        changed=built.results[sketch.id]
        self.assertEqual(changed.profile_keys[sketch_profile_index(changed,params)],annulus_key)
        self.assertIn(disk_key,changed.profile_keys)
        reordered=replace(sketch,parameters={**sketch.parameters,'entities':sketch.parameters['entities'][::-1]})
        rebuilt=built.replacing(reordered)
        self.assertAlmostEqual(rebuilt.latest_solid.volume,built.latest_solid.volume,places=5)
        self.assertTrue(rebuilt.results[sketch.id].profiles[sketch_profile_index(rebuilt.results[sketch.id],params)].inner_wires())

    def test_duplicate_geometry_is_not_assigned_ordinal_identity(self):
        graph,sketch=ellipse_pair()
        duplicate={'type':'ellipse','center':'o','radius_x':'outer_x','radius_y':4.}
        changed=replace(sketch,parameters={**sketch.parameters,
                    'entities':[*sketch.parameters['entities'],duplicate]})
        try:
            result=graph.replacing(changed).results[sketch.id]
        except ValueError:
            return  # Rejecting invalid coincident authored geometry is also safe.
        if result.profiles:
            self.assertTrue(all(key is None or 'ellipse_source' not in key for face,key in
                                zip(result.profiles,result.profile_keys,strict=True) if face.inner_wires()))

    def test_archive_version_gates_actual_ellipse_identity_not_sketch_presence(self):
        graph,sketch=ellipse_pair()
        result=graph.results[sketch.id]
        index=next(i for i,face in enumerate(result.profiles) if face.inner_wires())
        extrude=Feature.create('Ring','extrude',{**ActionManager.profile_selection_parameters(result,index),
                         'distance':4.,'along_sketch_normal':True},sketch.id)
        built=graph.inserting(len(graph.features),[extrude])
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'ellipse-profile.fcad'
            save_snapshot(file,None,[],[],feature_graph=graph)
            with ZipFile(file) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                self.assertLess(manifest['version'],ELLIPSE_PROFILE_ARCHIVE)
            for live,history in ((built,None),(graph,{'undo':[],'redo':[built.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],ELLIPSE_PROFILE_ARCHIVE)
                manifest['version']=339
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'concentric ellipse profile identity archive'):
                    load_snapshot(file,include_feature_graph=True)
