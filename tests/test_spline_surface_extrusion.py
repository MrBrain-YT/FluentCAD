"""A named rational spline becomes an exact independent generated surface."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import SPLINE_SURFACE_EXTRUDE,SPLINE_SURFACE_EXTRUDE_ARCHIVE,extrude_sketch_segment
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


def spline_body_graph(*,fold=False):
    face = Feature.create('Inclined sketch plane','datum_plane',{'origin':[2.,3.,-4.],'normal':[1.,1.,1.]})
    geometry = {'type':'nurbs','degree':3,'points':list('abcd'),'weights':[1.,.65,1.5,1.],
                'knots':[0.]*4+[1.]*4}
    sketch = Feature.create('Named control spline','planar_sketch',{
        'points':{'a':[0.,0.],'b':[20. if fold else 2.,'rise'],'c':[-17. if fold else 6.,-1.],'d':[10.,1.]},
        'entities':[geometry],
    },face.id)
    graph=FeatureGraph([face,sketch],{'rise':3.,'travel':-6.})
    marker=sketch_curve_name(geometry,0)
    feature=Feature.create('Independent ribbon','extrude_surface',{
        'segment_key':marker,'distance':'travel',SPLINE_SURFACE_EXTRUDE:True,
    },sketch.id)
    return graph,sketch,feature


class SplineSurfaceExtrusionTest(unittest.TestCase):
    def test_exact_rational_native_curtain_retains_area_signed_travel_and_reference(self):
        graph,sketch,feature=spline_body_graph()
        results=graph.results[sketch.id]
        key=feature.parameters['segment_key']
        edge=dict(results.projectable_curves)[key]
        old=_brep(edge)
        rebuilt=graph.inserting(len(graph.features),[feature])
        face=rebuilt.results[feature.id].face
        self.assertEqual(face.geom_type,cad.GeomType.EXTRUSION)
        self.assertTrue(face.is_valid)
        self.assertEqual(len(face.edges()),4)
        self.assertAlmostEqual(native_face_area(face),edge.length*6.,places=6)
        self.assertEqual(_brep(edge),old)
        self.assertEqual(feature_dependencies(feature),{sketch.id})
        for s in (.08,.24,.53,.88):
            for h in (-6.,-3.12,-.41,0.):
                point=edge.position_at(s)+results.plane.z_dir*h
                self.assertLess(face.distance_to(cad.Vertex(*point)),1.e-6)
        self.assertIn(feature.id,rebuilt.with_suppression([sketch.id],True).blocked)
        with TemporaryDirectory() as loc:
            file=Path(loc,'spline-extrusion.fcad')
            save_snapshot(file,None,[],[],feature_graph=rebuilt)
            self.assertEqual(archive_version(file),SPLINE_SURFACE_EXTRUDE_ARCHIVE)
            recovered=load_snapshot(file,include_feature_graph=True)[-1]
            recovered.set_parameters({'rise':4.5,'travel':8.})
            changed=recovered.results[feature.id].face
            self.assertGreater(native_face_area(changed),native_face_area(face))
            source=dict(recovered.results[sketch.id].projectable_curves)[key]
            self.assertLess(changed.distance_to(cad.Vertex(*(source.position_at(.57)+results.plane.z_dir*8.))),1.e-6)
            with ZipFile(file) as original:
                parts={name:original.read(name) for name in original.namelist()}
            manifest=json.loads(parts['manifest.json'])
            manifest['version']=SPLINE_SURFACE_EXTRUDE_ARCHIVE-1
            parts['manifest.json']=json.dumps(manifest)
            with ZipFile(file,'w') as older:
                for name,data in parts.items():
                    older.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'spline Surface Extrude archive'):
                load_snapshot(file,include_feature_graph=True)

    def test_legacy_recipe_does_not_read_spline_and_foldback_is_rejected(self):
        graph,sketch,step=spline_body_graph()
        args={k:v for k,v in step.parameters.items() if k!=SPLINE_SURFACE_EXTRUDE}
        with self.assertRaisesRegex(ValueError,'line segment or circular arc'):
            extrude_sketch_segment(graph.results[sketch.id],args,float)
        folded,sk,step=spline_body_graph(fold=True)
        with self.assertRaisesRegex(ValueError,'without folding'):
            folded.inserting(len(folded.features),[step])
