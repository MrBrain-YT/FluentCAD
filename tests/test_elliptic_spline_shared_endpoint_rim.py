"""A circular opening can own two separated closest-point endpoint arcs."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BSplineCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    elliptic_spline_shared_endpoint_rim_projection, elliptic_spline_two_endpoint_rims_projection,
    valid_elliptic_spline_shared_endpoint_rim_witness, valid_elliptic_spline_two_endpoint_rims_witness,
)
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, make_curve_edge


def arch(*, height=2.8):
    positions = [(-1., .6, 3.), (-.6, 1.7, 3.), (0., height, 3.),
                 (.6, 1.7, 3.), (1., .6, 3.)]
    poles, weights = TColgp_Array1OfPnt(1, 5), TColStd_Array1OfReal(1, 5)
    for i, (point, weight) in enumerate(zip(positions, [1., .91, 1., .94, 1.], strict=True), 1):
        poles.SetValue(i, cad.Vector(*point).to_pnt())
        weights.SetValue(i, weight)
    knots, mult = TColStd_Array1OfReal(1, 3), TColStd_Array1OfInteger(1, 3)
    for i, (knot, multiplicity) in enumerate(((0., 3), (.38, 2), (1., 3)), 1):
        knots.SetValue(i, knot)
        mult.SetValue(i, multiplicity)
    return make_curve_edge(Geom_BSplineCurve(poles, weights, knots, mult, 2))


class SharedEndpointRimTest(TestCase):
    def test_two_arcs_on_one_circle_keep_material_knot_and_closest_world_feet(self):
        placement = cad.Location((2., 7., -3.), (11., 27., 19.))
        face = _face(_circle(0., 0., 1.8), _circle(4., -1., .5)).moved(placement)
        forward = arch().moved(placement)
        projected = []
        for source in (forward, forward.reversed()):
            group, roles, witness = elliptic_spline_shared_endpoint_rim_projection(source, face)
            edges = tuple(edge for _, edge in group.edges)
            projected.append((edges, witness))
            topology = [{'closed': closed, 'types': list(types)} for closed, types in group.topology]
            self.assertTrue(valid_elliptic_spline_shared_endpoint_rim_witness(topology, witness, roles))
            self.assertFalse(valid_elliptic_spline_two_endpoint_rims_witness(topology, witness, roles))
            self.assertEqual(roles, ['opening:1', 'projected', 'projected', 'opening:1'])
            self.assertEqual(witness['degrees'], [2, 2])
            self.assertEqual(tuple(edge.geom_type.name for edge in edges), ('CIRCLE', 'BEZIER', 'BEZIER', 'CIRCLE'))
            self.assertGreater(edges[0].distance_to(edges[-1]), .1)
            knot = cad.Vertex(0., 2.8, 0.).moved(placement).center()
            for at_knot in (edges[1].position_at(1.), edges[2].position_at(0.)):
                self.assertLess((at_knot - knot).length, 2.e-8)
            for station in np.linspace(0., 1., 65):
                point = cad.Vertex(*source.position_at(float(station)))
                self.assertAlmostEqual(min(edge.distance_to(point) for edge in edges), face.distance_to(point),
                                       places=6)
        (edges, witness), (reverse, reversed_witness) = projected
        self.assertEqual(reversed_witness['ends'], [[owner, -sense] for owner, sense in reversed(witness['ends'])])
        for a, b in zip(edges, reversed(reverse), strict=True):
            self.assertLess((a.position_at(0.) - b.position_at(1.)).length, 2.e-8)

    def test_single_weighted_span_keeps_two_terminal_arcs_and_one_exact_material_slice(self):
        placement = cad.Location((-3., 2., 4.), (8., -18., 22.))
        face = _face(_circle(0., 0., 1.8), _circle(3., -1., .5)).moved(placement)
        source = _spline([(-.4, 1.55, 3.), (0., 2.4, 3.), (.4, 1.55, 3.)], [1., .97, 1.]).moved(placement)
        ends = []
        for candidate in (source, source.reversed()):
            group, roles, witness = elliptic_spline_shared_endpoint_rim_projection(candidate, face)
            edges = tuple(edge for _, edge in group.edges)
            topology = [{'closed': closed, 'types': list(types)} for closed, types in group.topology]
            self.assertTrue(valid_elliptic_spline_shared_endpoint_rim_witness(topology, witness, roles))
            self.assertFalse(valid_elliptic_spline_two_endpoint_rims_witness(topology, witness, roles))
            self.assertEqual(roles, ['opening:1', 'projected', 'opening:1'])
            self.assertEqual(witness['degrees'], [2])
            self.assertEqual(tuple(edge.geom_type.name for edge in edges), ('CIRCLE', 'BEZIER', 'CIRCLE'))
            self.assertGreater(edges[0].distance_to(edges[-1]), .1)
            for station in np.linspace(0., 1., 61):
                point = cad.Vertex(*candidate.position_at(float(station)))
                self.assertAlmostEqual(min(edge.distance_to(point) for edge in edges), face.distance_to(point),
                                       places=6)
            ends.append((edges, witness))
        (normal, witness), (reverse, reversed_witness) = ends
        self.assertEqual(reversed_witness['ends'], [[owner, -sense] for owner, sense in reversed(witness['ends'])])
        for a, b in zip(normal, reversed(reverse), strict=True):
            self.assertLess((a.position_at(0.) - b.position_at(1.)).length, 2.e-8)
            self.assertLess((a.position_at(1.) - b.position_at(0.)).length, 2.e-8)

    def test_single_span_refuses_tangent_material_or_original_endpoint_on_rim(self):
        source = _spline([(-.4, 1.55, 3.), (0., 2.4, 3.), (.4, 1.55, 3.)], [1., 1., 1.])
        for radius in (1.975, 2., np.hypot(.4, 1.55)):
            with self.subTest(radius=radius), self.assertRaisesRegex(ValueError, 'exit and reenter'):
                elliptic_spline_shared_endpoint_rim_projection(source, _face(_circle(0., 0., radius)))

    def test_native_knot_on_or_inside_void_is_not_a_material_witness(self):
        face = _face(_circle(0., 0., 1.8))
        for height in (1.7, 1.8):
            with self.subTest(height=height), self.assertRaisesRegex(ValueError, 'exit and reenter'):
                elliptic_spline_shared_endpoint_rim_projection(arch(height=height), face)
        with self.assertRaisesRegex(ValueError, 'different circular openings'):
            elliptic_spline_two_endpoint_rims_projection(arch(), face)
        with self.assertRaisesRegex(ValueError, 'exit and reenter'):
            elliptic_spline_shared_endpoint_rim_projection(arch(), _face(_circle(0., 0., 1.1)))

    def test_archive_shape_refuses_distinct_owners_and_inconsistent_span_records(self):
        group, roles, witness = elliptic_spline_shared_endpoint_rim_projection(arch(), _face(_circle(0., 0., 1.8)))
        topology = [{'closed': closed, 'types': list(types)} for closed, types in group.topology]
        for forged in ({'degrees': [2]}, {'ends': [[1, -1], [1, 0]]}, {'ends': [[1, -1], [2, 1]]}):
            self.assertFalse(valid_elliptic_spline_shared_endpoint_rim_witness(topology, {**witness, **forged}, roles))
        self.assertFalse(valid_elliptic_spline_shared_endpoint_rim_witness(
            topology, witness, ['opening:1', 'projected', 'opening:1', 'projected']))


def shared_rim_scene():
    from UI.model.feature_graph import Feature, FeatureGraph
    from UI.model.surface_body import PATCH_KIND

    xy = Feature.create('Плоскость опорной грани', 'datum_plane', {})
    outline = Feature.create('Эллипс с круглым отверстием', 'planar_sketch', {
        'points': {'o': [0., 0.]},
        'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 12., 'radius_y': 8.},
                     {'type': 'circle', 'center': 'o', 'radius': 'bore'}],
    }, xy.id)
    graph = FeatureGraph([xy, outline], {'bore': 1.8})
    sketch = graph.results[outline.id]
    i = next(i for i, face in enumerate(sketch.profiles) if len(face.inner_wires()) == 1)
    target = Feature.create('Грань с круглым отверстием', PATCH_KIND, {
        'profile_key': sketch.profile_keys[i],
    }, outline.id)
    datum = Feature.create('Плоскость взвешенного сплайна', 'datum_plane', {'origin': [0., 0., 3.]})
    source = Feature.create('Две дуги одного отверстия', 'planar_sketch', {
        'points': dict(zip('abcde', [[-1., .6], [-.6, 1.7], [0., 2.8], [.6, 1.7], [1., .6]], strict=True)),
        'entities': [{'type': 'nurbs', 'degree': 2, 'points': list('abcde'),
                      'weights': [1., .91, 1., .94, 1.], 'knots': [0., 0., 0., .38, .38, 1., 1., 1.]}],
    }, datum.id)
    return graph.inserting(len(graph.features), [target, datum, source]), datum, source, target


def single_span_shared_rim_scene():
    graph, datum, source, target = shared_rim_scene()
    parameters = {'points': {'a': [-.4, 1.55], 'b': [0., 2.4], 'c': [.4, 1.55]},
                  'entities': [{'type': 'nurbs', 'degree': 2, 'points': list('abc'),
                                'weights': [1., .97, 1.], 'knots': [0., 0., 0., 1., 1., 1.]}]}
    graph.edit(source.id, parameters=parameters)
    return graph, datum, graph.feature_step(source.id), target


class SharedEndpointRimLinksTest(TestCase):
    def test_public_projection_and_archive_keep_two_arcs_and_refuse_mode_replacement(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
            PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST,
        )
        from UI.model.snapshot import load_snapshot, save_snapshot
        from test_elliptic_spline_inside_rim_links import signature
        from test_elliptic_spline_projection_links import rewrite_manifest
        from test_sketch_independent_surface_projection import dest_sketch, projection

        graph, datum, source, target = shared_rim_scene()
        link, preview = projection(graph, source, target, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST)
        graph, receiver = dest_sketch(graph, datum, link)
        with TemporaryDirectory() as work:
            fresh, stale = (Path(work, name) for name in ('shared-circle.fcad', 'old.fcad'))
            save_snapshot(fresh, None, [], [], feature_graph=graph)
            with ZipFile(fresh) as zip_file:
                self.assertEqual(json.loads(zip_file.read('manifest.json'))['version'],
                                 PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE)
            rewrite_manifest(fresh, stale, lambda m: m.update(version=PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(stale, include_feature_graph=True)
            loaded = load_snapshot(fresh, include_feature_graph=True)[-1]
        preview_names = tuple(name for name, _ in preview.edges)
        loaded.set_parameters({'bore': 1.9})
        self.assertFalse(loaded.link_issues)
        moved = signature(loaded.results[receiver.id].linked_edges)
        self.assertEqual(tuple(name for name, _ in moved), preview_names)
        loaded.set_parameters({'bore': 1.1})
        self.assertIn(link['id'], loaded.link_issues[receiver.id])
        cached = signature(loaded.results[receiver.id].linked_edges)
        self.assertEqual(tuple(name for name, _ in cached), preview_names)
        np.testing.assert_allclose([points for _, points in cached], [points for _, points in moved], atol=1.e-8)
        with self.assertRaisesRegex(ValueError, 'exit and reenter'):
            projection(loaded, source, target, closest=True, preserve_spline_elliptic_shared_endpoint_rim=True)
        alternate, _ = projection(loaded, source, target, closest=True)
        self.assertNotEqual(alternate['direction_mode'], link['direction_mode'])
        loaded.set_parameters({'bore': 1.9})
        self.assertFalse(loaded.link_issues)

    def test_single_span_public_projection_replays_exact_trim_and_keeps_three_names(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from UI.model.snapshot import load_snapshot, save_snapshot
        from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS
        from UI.model.sketch_spline_elliptic_two_endpoint_rims import PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST
        from test_sketch_independent_surface_projection import dest_sketch, projection

        graph, datum, source, target = single_span_shared_rim_scene()
        link, geometry = projection(graph, source, target, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST)
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS]['degrees'], [2])
        self.assertEqual(link['section_roles'], ['opening:1', 'projected', 'opening:1'])
        graph, receiver = dest_sketch(graph, datum, link)
        names = tuple(name for name, _ in geometry.edges)
        with TemporaryDirectory() as work:
            path = Path(work, 'single-span-shared-rim.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(graph.to_data(), loaded.to_data())
        graph = loaded
        graph.set_parameters({'bore': 1.9})
        self.assertFalse(graph.link_issues)
        changed = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in changed.linked_edges), names)
        self.assertAlmostEqual(changed.linked_edges[0][1].radius, 1.9)
        self.assertAlmostEqual(changed.linked_edges[-1][1].radius, 1.9)
        graph.set_parameters({'bore': 2.})
        self.assertIn(link['id'], graph.link_issues[receiver.id])
        graph.set_parameters({'bore': 1.9})
        self.assertFalse(graph.link_issues)

    def test_relink_keeps_both_piece_keys_and_rejects_reversing_the_same_owner(self):
        from copy import deepcopy
        from unittest.mock import Mock

        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
        from test_sketch_independent_surface_projection import dest_sketch, projection

        graph, datum, source, target = shared_rim_scene()
        original, _ = projection(graph, source, target, closest=True)
        graph, receiver = dest_sketch(graph, datum, original)
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = graph, receiver.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *args, **kwargs: Mock())
        manager.refresh_camera_clipping = Mock()
        manager.status_callback = Mock()

        def relink():
            session = SketchSurfaceProjectionSession(manager, source.id, target.id, lambda: ('closest', None),
                                                     repair_id=original['id'])
            session.source = next(iter(session.lines))
            session.face = 0
            return session

        session = relink()
        try:
            session._preview_faces((0,))
            self.assertEqual(session.preview_link['direction_mode'], original['direction_mode'])
            row, = session.review_rows
            self.assertEqual([(piece.native_type, piece.role) for piece in row.details],
                             [('CIRCLE', 'opening:1'), ('BEZIER', 'projected'),
                              ('BEZIER', 'projected'), ('CIRCLE', 'opening:1')])
            first, = session.section_piece_actors[row.details[0].key]
            last, = session.section_piece_actors[row.details[-1].key]
            self.assertIsNot(first, last)
        finally:
            session.close()

        altered = deepcopy(source.parameters)
        nurbs, = altered['entities']
        nurbs['points'].reverse()
        nurbs['weights'].reverse()
        nurbs['knots'] = [1. - value for value in reversed(nurbs['knots'])]
        graph.edit(source.id, parameters=altered)
        self.assertIn(original['id'], graph.link_issues[receiver.id])
        before = graph.to_data()
        session = relink()
        try:
            session._preview_faces((0,))
            self.assertFalse(session.preview_links)
            self.assertIn('shared circular opening and both directed endpoint arcs',
                          manager.status_callback.call_args.args[0])
            self.assertEqual(graph.to_data(), before)
        finally:
            session.close()
