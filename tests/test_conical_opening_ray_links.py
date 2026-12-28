"""Typed conical-window rays preserve forward roots, guide and support on replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_conical_opening_ray_projection
from UI.model.sketch_conical_ray import CONICAL_OPENING_RAY_ARCHIVE
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection, reviewed_ray_support_replacement
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CONICAL_OPENING_RAY_RECIPE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_conical_opening_point_links import design
from test_cylindrical_point_projection_links import face_index
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen


def shoot(graph, support, source, **settings):
    face = face_index(graph,support,cad.GeomType.CONE)
    return make_conical_opening_ray_projection(source.id,graph.results[source.id],support.id,
                                              graph.results[support.id],face,graph.body_names[support.id],
                                              **settings)


def sector_stock(name, u0, u1):
    frustum = cad.Solid.make_cone(4.,7.,10.,angle=math.degrees(2.6))
    cutter = cad.Solid.make_cylinder(10.,6.,angle=math.degrees(u1-u0)).moved(
        cad.Pos(0.,0.,2.) * cad.Rot(0.,0.,math.degrees(u0)))
    return frozen(name,frustum.cut(cutter))


class ConicalOpeningRayLinkTest(TestCase):
    def assert_hit(self, actual, expected):
        self.assertLess((actual-expected).length,2.e-7)

    def test_literal_and_live_axis_replay_across_exit_entry_miss_and_fcad(self):
        graph, stock, named, datum, receiver, sketch = design()
        u = 1.3
        forward = -polar(1.,u,0.)
        axis = Feature.create('Axis through opening','datum_axis',axis_definition(*forward))
        graph = graph.inserting(len(graph.features)-1,[axis])
        graph.edit(named.input_id,parameters={'origin':[0.,0.,4.]})
        p = polar(9.,u,4.)
        graph.edit(named.id,parameters={'points':{'mark':[p.X,p.Y]},'entities':[]})
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,5.)))
        direction = make_projection_direction(axis.id,'axis')
        a, a_proof = shoot(graph,stock,named,point_name='mark',vector=tuple(forward))
        b, b_proof = shoot(graph,stock,datum,vector=PlanarPointConstructionDirection(direction,graph.results))
        self.assertEqual(a['direction_mode'],CONICAL_OPENING_RAY_RECIPE.mode(trimmed=False,named=True,axis=False))
        self.assertEqual(b['direction_mode'],CONICAL_OPENING_RAY_RECIPE.mode(trimmed=False,named=False,axis=True))
        self.assert_hit(a_proof.points[0],polar(5.2,u+math.pi,4.))
        self.assert_hit(b_proof.points[0],polar(5.5,u+math.pi,5.))
        graph.edit(sketch.id,parameters={'entities':[],'links':[a,b]})
        self.assertIn(axis.id,feature_dependencies(graph.feature_step(sketch.id)))
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,8.)))
        graph.edit(receiver.id,parameters={'origin':[-2.,4.,12.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assert_hit(graph.results[sketch.id].linked_points[1],polar(6.4,u,8.))
        graph.edit(axis.id,parameters=axis_definition(*(-forward)))
        row, = lost_projections(graph,sketch.id)
        self.assertEqual(row.identifier,b['id'])
        self.assertFalse(row.can_relink)
        self.assert_hit(graph.results[sketch.id].linked_points[1],polar(6.4,u,8.))
        graph.edit(axis.id,parameters=axis_definition(*forward))
        self.assertFalse(lost_projections(graph,sketch.id))
        with TemporaryDirectory() as directory:
            path, old = (Path(directory)/name for name in ('Conical opening rays.fcad','Older.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            first, last = loaded.results[sketch.id].linked_points
            self.assert_hit(first,polar(5.2,u+math.pi,4.))
            self.assert_hit(last,polar(6.4,u,8.))
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name=='manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'],CONICAL_OPENING_RAY_ARCHIVE)
                        data=json.dumps({**manifest,'version':CONICAL_OPENING_RAY_ARCHIVE-1})
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)

    def test_sector_support_repair_preserves_direction_and_never_uses_legacy_cone(self):
        graph, periodic, _, datum, _, sketch = design()
        stock = sector_stock('Sector with cutout', .8, 1.8)
        replacement = sector_stock('Different cutout on a sector', 1.55, 2.2)
        plain = frozen('No cutout',cad.Solid.make_cone(4.,7.,10.,angle=math.degrees(2.6)))
        graph = graph.inserting(len(graph.features)-1,[stock,replacement,plain])
        u = 1.3
        vector = tuple(-polar(1.,u,0.))
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,9.)))
        original, proof = shoot(graph,stock,datum,sector=True,vector=vector)
        graph.edit(sketch.id,parameters={'entities':[],'links':[original]})
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,5.)))
        row, = lost_projections(graph,sketch.id)
        self.assertFalse(row.can_relink)
        self.assert_hit(graph.results[sketch.id].linked_points[0],proof.points[0])
        graph.edit(stock.id,parameters=plain.parameters)
        lost, = lost_projections(graph,sketch.id)
        self.assertTrue(lost.can_relink)
        for invalid, message in ((periodic,'sector trim'),(plain,'rectangular UV opening')):
            with self.subTest(invalid=invalid.name),self.assertRaisesRegex(SurfaceProjectionReferenceLost,message):
                reviewed_ray_support_replacement(graph,sketch.id,original['id'],invalid.id,
                                                 face_index(graph,invalid,cad.GeomType.CONE))
        new, result = reviewed_ray_support_replacement(graph,sketch.id,original['id'],replacement.id,
                                                        face_index(graph,replacement,cad.GeomType.CONE))
        self.assertEqual({key:new[key] for key in ('id','source_id','direction_mode','vector')},
                         {key:original[key] for key in ('id','source_id','direction_mode','vector')})
        self.assert_hit(result.points[0],polar(5.5,u,5.))
        repaired = relink_lost_projection(graph,sketch.id,original['id'],new,result)
        self.assertFalse(lost_projections(repaired,sketch.id))
        self.assertTrue(lost_projections(graph,sketch.id))
