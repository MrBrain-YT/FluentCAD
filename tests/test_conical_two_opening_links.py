"""One real tapered solid, both windows, and exact moving history witnesses."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_conical_two_opening_point_projection,
    make_conical_two_opening_ray_projection,
)
from UI.model.sketch_conical_opening_point import (
    CONICAL_OPENING_DATUM_CLOSEST, CONICAL_TWO_OPENING_ARCHIVE, CONICAL_TWO_OPENING_DATUM_CLOSEST,
    CONICAL_TWO_OPENING_NAMED_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection, reviewed_ray_support_replacement
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CONICAL_TWO_OPENING_RAY_RECIPE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_opening_ray import native_distances
from test_cylindrical_point_projection_links import face_index
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen


U = math.pi/4.
FORWARD = -polar(1.,U,0.)
SLOPE = math.atan(.25)


def two_window_frustum(*, opposite_start=210., sector=None, second=True):
    size = {} if sector is None else {'angle':sector}
    solid = cad.Solid.make_cone(8.,10.5,10.,**size)
    cuts = [(30.,3.)] + ([(opposite_start,4.)] if second else [])
    for angle, elevation in cuts:
        window = cad.Solid.make_cylinder(14.,3.,angle=30.)
        solid = solid.cut(window.moved(cad.Pos(0.,0.,elevation)*cad.Rot(0.,0.,angle)))
    return solid


def design(*, sector=None):
    target = frozen('Two conical windows',two_window_frustum(sector=sector))
    plane = Feature.create('Source plane','datum_plane',{'origin':[0.,0.,3.5]})
    start = polar(14.,U,3.5)
    named = Feature.create('Named ray origin','planar_sketch',{'entities':[],'points':{'mark':[start.X,start.Y]}},plane.id)
    datum = Feature.create('Datum ray origin','datum_point',point_params(*start))
    axis = Feature.create('Live radial direction','datum_axis',axis_definition(*FORWARD))
    receive = Feature.create('Receiver plane','datum_plane',{'origin':[0.,0.,12.]})
    sketch = Feature.create('Attached result','planar_sketch',{'entities':[]},receive.id)
    return FeatureGraph([target,plane,named,datum,axis,receive,sketch]),target,named,datum,axis,receive,sketch


def support(graph, target):
    index = face_index(graph,target,cad.GeomType.CONE)
    return target.id,graph.results[target.id],index,graph.body_names[target.id]


def shot(graph, target, source, **settings):
    return make_conical_two_opening_ray_projection(source.id,graph.results[source.id],*support(graph,target),**settings)


def closest(graph,target,source,**settings):
    return make_conical_two_opening_point_projection(source.id,graph.results[source.id],*support(graph,target),**settings)


class ConicalTwoOpeningLinkTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual-expected).length,2.e-7)

    def test_one_live_axis_link_has_far_miss_near_and_exact_rims_on_one_support(self):
        graph,target,named,datum,axis,receiver,sketch = design()
        ref = make_projection_direction(axis.id,'axis')
        record, proof = shot(graph,target,datum,vector=PlanarPointConstructionDirection(ref,graph.results))
        literal, _ = shot(graph,target,named,vector=tuple(FORWARD),point_name='mark')
        self.assertEqual(record['direction_mode'],CONICAL_TWO_OPENING_RAY_RECIPE.mode(trimmed=False,named=False,axis=True))
        self.assertEqual(literal['direction_mode'],CONICAL_TWO_OPENING_RAY_RECIPE.mode(trimmed=False,named=True,axis=False))
        self.assert_point(proof.points[0],polar(8.875,U+math.pi,3.5))
        graph.edit(sketch.id,parameters={'entities':[],'links':[record,literal]})
        self.assertTrue({target.id,datum.id,named.id,axis.id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
        shape, index = support(graph,target)[1:3]
        face = shape.faces()[index]
        for z, distance, exit_hit in ((3.5,22.875,True),(4.,23.,True),(5.,None,None),
                                      (6.,4.5,False),(6.5,4.375,False)):
            with self.subTest(z=z):
                source = polar(14.,U,z)
                graph.edit(datum.id,parameters=point_params(*source))
                ray = native_distances(face,source,FORWARD)
                if distance is None:
                    self.assertEqual(ray,[])
                    (row,) = lost_projections(graph,sketch.id)
                    self.assertEqual(row.identifier,record['id'])
                    self.assertFalse(row.can_relink)
                    self.assert_point(graph.results[sketch.id].linked_points[0],polar(9.,U+math.pi,4.))
                else:
                    self.assertFalse(lost_projections(graph,sketch.id))
                    self.assertAlmostEqual(ray[0],distance,delta=2.e-7)
                    wanted = polar(8.+z/4.,U+(math.pi if exit_hit else 0.),z)
                    self.assert_point(graph.results[sketch.id].linked_points[0],wanted)
                self.assertEqual(graph.feature_step(sketch.id).parameters['links'][0]['id'],record['id'])
        graph.edit(receiver.id,parameters={'origin':[2.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assert_point(graph.results[sketch.id].linked_points[0],polar(9.625,U,6.5))

    def test_nearest_recipes_update_to_distinct_rims_and_one_window_is_not_a_valid_replacement(self):
        graph,target,named,datum,_,_,sketch = design()
        angle = math.radians(32.)
        p = polar(10.,angle,4.4)
        graph.edit(named.input_id,parameters={'origin':[0.,0.,p.Z]})
        graph.edit(named.id,parameters={'entities':[],'points':{'mark':[p.X,p.Y]}})
        q = polar(9.,U+math.pi,4.2)+polar(math.cos(SLOPE),U+math.pi,-math.sin(SLOPE))
        graph.edit(datum.id,parameters=point_params(*q))
        named_link, _ = closest(graph,target,named,point_name='mark')
        datum_link, datum_point = closest(graph,target,datum)
        self.assertEqual(named_link['direction_mode'],CONICAL_TWO_OPENING_NAMED_CLOSEST)
        self.assertEqual(datum_link['direction_mode'],CONICAL_TWO_OPENING_DATUM_CLOSEST)
        self.assert_point(datum_point.points[0],polar(9.,U+math.pi,4.))
        graph.edit(sketch.id,parameters={'entities':[],'links':[named_link,datum_link]})
        before = tuple(graph.results[sketch.id].linked_points)
        graph.edit(target.id,parameters=frozen('One remaining window',two_window_frustum(second=False)).parameters)
        self.assertEqual({row.identifier for row in lost_projections(graph,sketch.id)}, {named_link['id'],datum_link['id']})
        for actual, expected in zip(graph.results[sketch.id].linked_points,before,strict=True):
            self.assert_point(actual,expected)
        graph.edit(target.id,parameters=target.parameters)
        self.assertFalse(lost_projections(graph,sketch.id))
        wrong = {**datum_link,'direction_mode':CONICAL_OPENING_DATUM_CLOSEST}
        graph.edit(target.id,parameters=frozen('One remaining window',two_window_frustum(second=False)).parameters)
        with self.assertRaisesRegex(ValueError,'projection direction and mode'):
            relink_lost_projection(graph,sketch.id,datum_link['id'],wrong,datum_point)

    def test_direction_repair_rejects_credible_one_window_support_and_replays_both_families(self):
        graph,target,_,datum,_,_,sketch = design(sector=275.)
        one = frozen('One window sector',two_window_frustum(sector=275.,second=False))
        repaired_face = frozen('Two windows shifted',two_window_frustum(sector=275.,opposite_start=235.))
        graph = graph.inserting(len(graph.features)-1,[one,repaired_face])
        directed, _ = shot(graph,target,datum,vector=tuple(FORWARD),sector=True)
        graph.edit(sketch.id,parameters={'entities':[],'links':[directed]})
        graph.edit(datum.id,parameters=point_params(*polar(14.,U,5.)))
        self.assertFalse(lost_projections(graph,sketch.id)[0].can_relink)
        graph.edit(target.id,parameters=one.parameters)
        self.assertTrue(lost_projections(graph,sketch.id)[0].can_relink)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'two separate'):
            reviewed_ray_support_replacement(graph,sketch.id,directed['id'],one.id,
                                             face_index(graph,one,cad.GeomType.CONE))
        link, proof = reviewed_ray_support_replacement(graph,sketch.id,directed['id'],repaired_face.id,
                                                       face_index(graph,repaired_face,cad.GeomType.CONE))
        recovered = relink_lost_projection(graph,sketch.id,directed['id'],link,proof)
        self.assertFalse(lost_projections(recovered,sketch.id))
        self.assert_point(recovered.results[sketch.id].linked_points[0],polar(9.25,U+math.pi,5.))
        nearest, _ = closest(recovered,repaired_face,datum)
        recovered.edit(sketch.id,parameters={'entities':[],'links':[link,nearest]})

        with TemporaryDirectory() as folder:
            original, old = (Path(folder)/name for name in ('Two windows.fcad','Earlier.fcad'))
            save_snapshot(original,recovered.latest_solid,[],[],feature_graph=recovered)
            read = load_snapshot(original,include_feature_graph=True)[-1]
            self.assertEqual(read.to_data(),recovered.to_data())
            for actual, expected in zip(read.results[sketch.id].linked_points,
                                        recovered.results[sketch.id].linked_points,strict=True):
                self.assert_point(actual,expected)
            with ZipFile(original) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    payload = src.read(name)
                    if name=='manifest.json':
                        manifest = json.loads(payload)
                        self.assertEqual(manifest['version'],CONICAL_TWO_OPENING_ARCHIVE)
                        payload = json.dumps({**manifest,'version':CONICAL_TWO_OPENING_ARCHIVE-1})
                    dst.writestr(name,payload)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
