"""Conical aperture feet retain precise, versioned sketch relationships."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_conical_opening_point_projection, make_conical_point_projection,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_conical_opening_point import (
    CONICAL_OPENING_CLOSEST_ARCHIVE, CONICAL_OPENING_DATUM_CLOSEST, CONICAL_OPENING_NAMED_CLOSEST,
)
from UI.model.sketch_conical_point_projection import CONICAL_DATUM_POINT_CLOSEST
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import face_index
from test_sketch_conical_point_projection import expected_on_cone, offset_on_meridian
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen


SLOPE = math.atan(.3)
COS = math.cos(SLOPE)


def pierced_frustum(*, start=.8, sweep=1.):
    stock = cad.Solid.make_cone(4., 7., 10.)
    tool = cad.Solid.make_cylinder(10., 6., angle=math.degrees(sweep))
    tool = tool.moved(cad.Pos(0., 0., 2.) * cad.Rot(0., 0., math.degrees(start)))
    return stock.cut(tool)


def design():
    stock = frozen('Конус с вырезом', pierced_frustum())
    p = offset_on_meridian(.84, 4./COS, SLOPE, 1.3)
    plane = Feature.create('Source plane','datum_plane', {'origin': [0., 0., p.Z]})
    named = Feature.create('Named source','planar_sketch', {
        'points': {'mark': [p.X, p.Y]}, 'entities': [],
    }, plane.id)
    datum = Feature.create('Datum source','datum_point', point_params(
        *offset_on_meridian(1.3, 7.85/COS, SLOPE, .9)))
    panel = Feature.create('Receiving plane', 'datum_plane', {'origin': [0., 0., 12.]})
    sketch = Feature.create('Linked results', 'planar_sketch', {'entities': []}, panel.id)
    return FeatureGraph([stock, plane, named, datum, panel, sketch]), stock, named, datum, panel, sketch


def project(graph, stock, source, *, point_name=None, link_id=None):
    return make_conical_opening_point_projection(
        source.id, graph.results[source.id], stock.id, graph.results[stock.id],
        face_index(graph, stock, cad.GeomType.CONE), graph.body_names[stock.id],
        point_name=point_name, link_id=link_id)


def generator_foot(source, side):
    radial = source.X*math.cos(side) + source.Y*math.sin(side)
    station = (radial-4.)*math.sin(SLOPE) + source.Z*COS
    return expected_on_cone(side, station, SLOPE)


class ConicalOpeningPointLinkTest(TestCase):
    def assert_world(self, actual, expected):
        self.assertLess((actual-expected).length, 2.e-7)

    def test_two_native_source_modes_follow_point_and_stay_in_world_when_receiver_moves(self):
        graph, stock, named, datum, receiver, sketch = design()
        a, a_proof = project(graph, stock, named, point_name='mark')
        b, b_proof = project(graph, stock, datum)
        self.assertEqual((a['direction_mode'], a['kind']), (CONICAL_OPENING_NAMED_CLOSEST, 'sketch_point'))
        self.assertEqual((b['direction_mode'], b['kind']), (CONICAL_OPENING_DATUM_CLOSEST, 'datum_point'))
        first = offset_on_meridian(.84,4./COS,SLOPE,1.3)
        self.assert_world(a_proof.points[0], generator_foot(first,.8))
        self.assert_world(b_proof.points[0], polar(6.4,1.3,8.))
        for link, proof in ((a,a_proof),(b,b_proof)):
            self.assertTrue(proof.spatial and proof.live and not proof.edges)
            self.assertEqual((link['target_face']['version'], link['target_face']['track_survivors']), (3, False))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [a,b]})
        self.assertTrue({stock.id,named.id,datum.id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
        moved = offset_on_meridian(1.76,4./COS,SLOPE,1.3)
        graph.edit(named.id, parameters={'points': {'mark': [moved.X,moved.Y]}, 'entities': []})
        graph.edit(receiver.id, parameters={'origin': [4.,-8.,7.], 'normal': [0.,2.,1.], 'x_dir': [1.,0.,0.]})
        self.assertFalse(lost_projections(graph,sketch.id))
        first, second = graph.results[sketch.id].linked_points
        self.assert_world(first, generator_foot(moved,1.8))
        self.assert_world(second, polar(6.4,1.3,8.))

    def test_tied_aperture_foot_is_lost_and_explicit_relink_cannot_switch_to_unholed_mode(self):
        graph, stock, _, datum, _, sketch = design()
        link, proof = project(graph,stock,datum)
        graph.edit(sketch.id,parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id,parameters=point_params(*offset_on_meridian(1.3,5./COS,SLOPE,.25)))
        (issue,) = lost_projections(graph,sketch.id)
        self.assertEqual(issue.identifier,link['id'])
        self.assertTrue(issue.can_relink)
        self.assertIn('distinct conical opening boundaries',issue.issue)
        self.assert_world(graph.results[sketch.id].linked_points[0],proof.points[0])
        alternative = Feature.create('Different datum','datum_point',point_params(
            *offset_on_meridian(1.3,2.1/COS,SLOPE,.25)))
        graph = graph.inserting(len(graph.features)-1,[alternative])
        replacement, rebuilt = project(graph,stock,alternative,link_id=link['id'])
        with self.assertRaisesRegex(ValueError,'projection direction and mode'):
            relink_lost_projection(graph,sketch.id,link['id'],
                                   {**replacement,'direction_mode':CONICAL_DATUM_POINT_CLOSEST},rebuilt)
        candidate = relink_lost_projection(graph,sketch.id,link['id'],replacement,rebuilt)
        self.assertFalse(lost_projections(candidate,sketch.id))
        self.assertEqual(candidate.feature_step(sketch.id).parameters['links'][0]['id'],link['id'])
        self.assert_world(candidate.results[sketch.id].linked_points[0],polar(4.6,1.3,2.))
        self.assertTrue(lost_projections(graph,sketch.id))

    def test_unpierced_replacement_or_cap_is_not_an_acceptable_support(self):
        graph, stock, _, datum, _, sketch = design()
        link, proof = project(graph,stock,datum)
        body, source, names = graph.results[stock.id],graph.results[datum.id],graph.body_names[stock.id]
        cap = face_index(graph,stock,cad.GeomType.PLANE)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'rectangular UV opening'):
            make_conical_opening_point_projection(datum.id,source,stock.id,body,cap,names)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'without holes'):
            make_conical_point_projection(datum.id,source,stock.id,body,
                                          face_index(graph,stock,cad.GeomType.CONE),names)
        for record in ({**link,'kind':'sketch_point'}, {**link,'vector':[1.,0.,0.]},
                       {**link,'target_face':{**link['target_face'],'track_survivors':True}}):
            with self.assertRaises(ValueError):
                validate_surface_projection(record)
        uncut = cad.Solid.make_cone(4.,7.,10.)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(link,source,uncut,None)
        graph.edit(sketch.id,parameters={'entities': [], 'links': [link]})
        graph.edit(stock.id,parameters=frozen('Uncut',uncut).parameters)
        self.assertEqual(lost_projections(graph,sketch.id)[0].identifier,link['id'])
        self.assert_world(graph.results[sketch.id].linked_points[0],proof.points[0])
        graph.edit(stock.id,parameters=stock.parameters)
        self.assertFalse(lost_projections(graph,sketch.id))

    def test_archive_roundtrip_of_both_modes_and_rejects_older_schema(self):
        graph, stock, named, datum, _, sketch = design()
        a, proof_a = project(graph,stock,named,point_name='mark')
        b, proof_b = project(graph,stock,datum)
        graph.edit(sketch.id,parameters={'entities': [], 'links': [a,b]})
        with TemporaryDirectory() as folder:
            path, prior = (Path(folder)/name for name in ('Cone window.fcad','Downgraded.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            self.assertFalse(lost_projections(loaded,sketch.id))
            for actual, proof in zip(loaded.results[sketch.id].linked_points,(proof_a,proof_b),strict=True):
                self.assert_world(actual,proof.points[0])
            with ZipFile(path) as source, ZipFile(prior,'w') as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'],CONICAL_OPENING_CLOSEST_ARCHIVE)
                        data = json.dumps({**manifest,'version':CONICAL_OPENING_CLOSEST_ARCHIVE-1})
                    target.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(prior)
