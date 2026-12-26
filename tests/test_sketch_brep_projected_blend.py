"""Blend follows distinct body-local vertices of an exact projected periodic trim."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.gp import gp_Pnt, gp_Vec

from test_round_face_modifications import _frozen
from test_sketch_periodic_span_orthographic import periodic_cap_edge, source_solid
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS, BREP_BLEND_ENDS_ARCHIVE, with_brep_blend_ends
from UI.model.sketch_curve_blend import add_curve_blend, inspect_blend_continuity, projected_blend_support
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link, validate_sketch_links
from UI.model.sketch_projected_endpoints import oriented_edge_endpoints
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, end_witness=True, stock_factory=source_solid, select=periodic_cap_edge):
    stock = _frozen(stock_factory())
    model = Feature.create('Position stock', 'move', {'translation': [0., 0., 0.]}, stock.id)
    plane = Feature.create('Receiving work plane', 'datum_plane', {
        'origin': [1., -2., 0.], 'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.],
    })
    base = FeatureGraph([stock, model, plane])
    source, target = base.results[model.id], base.results[plane.id]
    index = select(source)
    link, geometry = make_sketch_link('project', 'edge', model.id, source, index, base.body_names[model.id],
                                      target, end_witness=end_witness)
    name, edge = geometry.edges[0]
    if geometry.endpoint_anchors:
        ends = geometry.endpoint_anchors[0][1]
    else:
        ends = [tuple(edge.position_at(t)) for t in (0., 1.)]
    native = edge.geom_adaptor()
    station = oriented_edge_endpoints(edge, ends)[1]
    p, d1 = gp_Pnt(), gp_Vec()
    native.D1(station, p, d1)
    tangent = np.asarray(d1.Coord())
    if abs(station-native.FirstParameter()) < 1.e-10:
        tangent = -tangent
    tangent /= np.linalg.norm(tangent)
    world = np.array(ends[1])
    points = {}
    for key, distance in (('a', 8.), ('b', 14.)):
        points[key] = list(tuple(target.to_local_coords(tuple(world+distance*tangent)))[:2])
    line = {'type': 'line', 'points': ['a','b']}
    sketch = Feature.create('Projected blend target', 'planar_sketch',
                            {'points': points, 'entities': [line], 'links':[link]}, plane.id)
    return FeatureGraph([stock, model, plane, sketch]), model, plane, sketch, name, geometry


class BRepProjectedBlendTest(TestCase):
    def assert_g2(self, graph, sketch):
        rows = inspect_blend_continuity(graph.results[sketch.id], 1)[1]
        self.assertEqual(len(rows), 2)
        for join in rows:
            self.assertLess(join.gap_mm, 1.e-8)
            self.assertLess(join.tangent_angle_deg, 1.e-6)
            self.assertLess(join.curvature_error_per_mm, 1.e-8)

    def test_exact_endpoint_support_keeps_g2_after_source_rebuild_and_reopen(self):
        from UI.model.sketch_curve_blend import make_blend_support

        graph, model, plane, sketch, name, geometry = design()
        self.assertIn(name, graph.results[sketch.id].live_blend_projections)
        support = [projected_blend_support(name, 1),
                   make_blend_support(graph.feature_step(sketch.id).parameters['entities'][0], 0)]
        attached = add_curve_blend(graph, sketch.id, support, 'G2')
        self.assert_g2(attached, sketch)
        old_link = graph.feature_step(sketch.id).parameters['links'][0]
        self.assertEqual(len(old_link[BREP_BLEND_ENDS]), 2)
        self.assertNotEqual(*old_link[BREP_BLEND_ENDS])
        delta = np.array((.12, -.09, .11))
        attached.edit(model.id, parameters={'translation': delta.tolist()})
        self.assert_g2(attached, sketch)
        self.assertFalse(attached.link_issues)
        rebuilt = rebuild_sketch_link(old_link, attached.results[model.id], attached.body_names[model.id],
                                     attached.results[plane.id])
        normal = np.asarray(tuple(attached.results[plane.id].z_dir))
        expected = np.asarray(geometry.endpoint_anchors[0][1]) + delta - np.dot(delta,normal)*normal
        np.testing.assert_allclose(rebuilt.endpoint_anchors[0][1], expected, atol=1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Projected B-rep Blend.fcad')
            save_snapshot(snapshot, attached.latest_solid, [], [], feature_graph=attached)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], BREP_BLEND_ENDS_ARCHIVE)
                bad = Path(work, 'Incompatible projected Blend.fcad')
                with ZipFile(bad, 'w') as tampered:
                    for member in archive.namelist():
                        if member == 'manifest.json':
                            tampered.writestr(member, json.dumps({**manifest, 'version': 679}))
                        else:
                            tampered.writestr(member, archive.read(member))
            with self.assertRaisesRegex(ValueError, 'archive data'):
                load_snapshot(bad, include_feature_graph=True)
        self.assertEqual(reopened.to_data(), attached.to_data())
        self.assert_g2(reopened, sketch)
        reopened.edit(model.input_id, parameters=_frozen(cad.Box(3., 4., 5.)).parameters)
        self.assertIn(old_link['id'], reopened.link_issues[sketch.id])
        self.assertNotIn(name, reopened.results[sketch.id].live_blend_projections)
        self.assert_g2(reopened, sketch)

    def test_reversed_brep_preview_and_unrelated_vertex_cannot_swap_endpoint_slots(self):
        from dataclasses import replace

        graph, model, plane, sketch, _, geometry = design()
        link = graph.feature_step(sketch.id).parameters['links'][0]
        source, names = graph.results[model.id], graph.body_names[model.id]
        target = graph.results[plane.id]
        name, original = geometry.edges[0]
        swapped = replace(geometry, edges=((name, original.reversed()),), endpoint_anchors=())
        found = with_brep_blend_ends(swapped, link, source, names, target)
        np.testing.assert_allclose(found.endpoint_anchors[0][1], geometry.endpoint_anchors[0][1], atol=1.e-9)
        unrelated = next(i for i, vertex in enumerate(source.vertices()) if abs(vertex.center().Z-1.) < 1.e-8)
        witness = make_reference(model.id, source, 'vertex', unrelated, names, body_frame=True)
        witness['track_survivors'] = False
        corrupted = {**link, BREP_BLEND_ENDS: [link[BREP_BLEND_ENDS][0], witness]}
        validate_sketch_links([corrupted])
        with self.assertRaisesRegex(ValueError, 'original identifiable model vertices'):
            with_brep_blend_ends(geometry, corrupted, source, names, target)
        duplicate = {**link, BREP_BLEND_ENDS: [witness, witness]}
        with self.assertRaisesRegex(ValueError, 'endpoint recipe'):
            validate_sketch_links([duplicate])

    def test_legacy_finite_projection_does_not_silently_gain_blend_endpoint_witnesses(self):
        graph, _, _, sketch, name, geometry = design(end_witness=False)
        self.assertNotIn(name, graph.results[sketch.id].live_blend_projections)
        self.assertFalse(geometry.endpoint_anchors)
        self.assertNotIn(BREP_BLEND_ENDS, graph.feature_step(sketch.id).parameters['links'][0])
