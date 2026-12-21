"""Cone source links replay pinned native branches and keep model-space geometry."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad

from test_round_face_modifications import _frozen
from UI.model.cone_line_projection import (
    CONE_VECTOR_LINK_VERSION,VECTOR_CONE_AXIAL,VECTOR_CONE_FAR,VECTOR_CONE_NEAR,project_line_along_vector_to_cone,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (
    make_surface_projection,named_surface_projection_lines,rebuild_surface_projection,validate_surface_projection,
)
from UI.model.snapshot import load_snapshot,save_snapshot


def layout(start=(-12.,-2.),end=(-12.,2.),*,angle=360.,height=6.):
    cone=_frozen(cad.Solid.make_cone(8.,4.,12.,angle=angle))
    plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,height]})
    sketch=Feature.create('Straight source','planar_sketch',
                          {'points':{'a':list(start),'b':[end[0],'endpoint']},
                           'entities':[{'type':'line','points':['a','b']}]},plane.id)
    target=Feature.create('Linked spatial cone curve','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([cone,plane,sketch,target],{'endpoint':end[1]})
    return graph,cone,sketch,target


def link_for(graph,stock,sketch,vector):
    source=graph.results[sketch.id]
    shape=graph.results[stock.id]
    index=next(i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.CONE)
    name,=tuple(name for name,_ in named_surface_projection_lines(source))
    return make_surface_projection(sketch.id,source,name,stock.id,shape,index,graph.body_names[stock.id],vector)


class ConeVectorLinkTest(unittest.TestCase):
    def test_source_formula_and_archive_replay_keep_named_spatial_lineage(self):
        graph,cone,sketch,target=layout()
        link,proof=link_for(graph,cone,sketch,(1.,0.,.14))
        self.assertEqual(link['direction_mode'],VECTOR_CONE_NEAR)
        self.assertTrue(proof.spatial)
        validate_surface_projection(link)
        key=proof.edges[0][0]
        self.assertTrue(key.endswith(':section'))
        graph.edit(target.id,parameters={'entities':[],'links':[link]})
        cached=dict(graph.results[target.id].linked_edges)[key]
        self.assertEqual(cached.geom_type,cad.GeomType.ELLIPSE)
        self.assertAlmostEqual(cached.position_at(1.).Y,2.)
        graph.set_parameters({'endpoint':3.})
        spatial=dict(graph.results[target.id].linked_edges)[key]
        self.assertAlmostEqual(spatial.position_at(1.).Y,3.)
        self.assertGreater(spatial.position_at(1.).Z,6.)
        with TemporaryDirectory() as work:
            path=Path(work)/'Live cone arc.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],CONE_VECTOR_LINK_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(dict(restored.results[target.id].linked_edges)[key].position_at(1.).Y,3.)
            manifest['version']=CONE_VECTOR_LINK_VERSION-1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(path,include_feature_graph=True)

    def test_far_exit_crosses_native_periodic_seam_without_splitting_curve_name(self):
        graph,stock,source,target=layout((0.,-2.),(0.,2.))
        link,proof=link_for(graph,stock,source,(1.,0.,0.))
        self.assertEqual(link['direction_mode'],VECTOR_CONE_FAR)
        name,edge=proof.edges[0]
        self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius,6.)
        self.assertGreater(edge.position_at(.5).X,5.99)
        with self.assertRaisesRegex(ValueError,'original forward conical'):
            rebuild_surface_projection({**link,'direction_mode':VECTOR_CONE_NEAR},graph.results[source.id],
                                       graph.results[stock.id],graph.body_names[stock.id])
        graph.edit(target.id,parameters={'entities':[],'links':[link]})
        repaired=dict(graph.results[target.id].linked_edges)[name]
        self.assertAlmostEqual(repaired.position_at(0.).Y,-2.)

    def test_axial_hyperbola_accepts_original_named_line_through_reversed_edit(self):
        graph,stock,source,target=layout((-4.5,-3.),(-4.5,3.),height=-5.)
        link,proof=link_for(graph,stock,source,(0.,0.,1.))
        self.assertEqual(link['direction_mode'],VECTOR_CONE_AXIAL)
        self.assertEqual(proof.edges[0][1].geom_type,cad.GeomType.HYPERBOLA)
        graph.edit(target.id,parameters={'entities':[],'links':[link]})
        graph.set_parameters({'endpoint':2.})
        edge=dict(graph.results[target.id].linked_edges)[proof.edges[0][0]]
        self.assertAlmostEqual(edge.position_at(1.).Z,3.*(8.-math.hypot(4.5,2.)))

    def test_noncone_native_target_cannot_replay_cone_recipe(self):
        graph,stock,source,_=layout()
        link,_=link_for(graph,stock,source,(1.,0.,0.))
        # The referenced solid is a deliberate wrong native geometry. The
        # exact linked source must be marked lost, not guessed on its side.
        wrong=cad.Part([cad.Solid.make_cylinder(8.,12.)])
        with self.assertRaises(ValueError):
            rebuild_surface_projection(link,graph.results[source.id],wrong,graph.body_names[stock.id])

    def test_oblique_generatrix_and_partial_trim_can_never_jump_to_another_branch(self):
        face=next(f for f in cad.Solid.make_cone(8.,4.,12.).faces() if f.geom_type==cad.GeomType.CONE)
        source=cad.Edge.make_line((-12.,-2.,3.),(-12.,2.,7.))
        with self.assertRaisesRegex(ValueError,'too close to a cone generator'):
            project_line_along_vector_to_cone(source,face,(1.,0.,3.))
        with self.assertRaisesRegex(ValueError,'leaves|changes branch'):
            project_line_along_vector_to_cone(source,face,(1.,0.,.8))
