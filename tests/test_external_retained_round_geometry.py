"""Partial replacement keeps exact circular face profiles and oblique conic links."""
from dataclasses import replace
import math
from unittest import TestCase

import build123d as cad

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import box, save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest
from test_external_retained_vertices import projected_vertex, terminal_sketch
from UI.model.external_component import (
    PRESERVED_EXTERNAL_MEMBERS, _replace_active, _terminal_replacement_placement,
    prepare_external_insert, prepare_external_replacement,
)
from UI.model.external_replacement_face_pad import _same_open_boundary
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def component(first, width, ring, *, radius=4.):
    change = replace(box('Independently changed member', (width, 4., 7.), (-24., 0., 0.)), id=first * 32)
    tube = Feature.create('Original round member', 'primitive', {
        'type': 'cylinder', 'dimensions': [radius, 8.], 'position': [18., 0., 0.],
    }, change.id)
    tube = replace(tube, id='e' * 32)
    if not ring:
        return FeatureGraph([change, tube])
    drills = ((18., 0., 1.5),) if ring is True else ((16.5, 0., .7), (19.1, 0., 1.1), (18., 2.2, .5))
    features = [change, tube]
    for i, (x, y, tool_radius) in enumerate(drills):
        hole = Feature.create(f'Complete bore {i + 1}', 'primitive', {
            'type': 'cylinder', 'dimensions': [tool_radius, 28.], 'position': [x, y, -8.], 'operation': 'cut',
        }, features[-1].id)
        features.append(replace(hole, id=f'{i + 7:x}' * 32))
    return FeatureGraph(features)


def analytical_part(first, width, body):
    change = replace(box('Changed neighbor', (width, 5., 8.), (-25., 0., 0.)), id=first * 32)
    retained = Feature.create('Original native analytical cap', 'frozen_body', {
        'brep': encode_body(body), 'imported_project': True,
    }, change.id)
    return FeatureGraph([change, replace(retained, id='c' * 32)])


def analytical_assembly(parts, body, *, normal, roll=37.):
    old = parts.pin('Analytical original.fcad', analytical_part('a', 2., body))
    revised = parts.pin('Analytical revised.fcad', analytical_part('d', 4., body))
    datum = Feature.create('Fixed analytical projection plane', 'datum_plane', {
        'origin': [7., -4., 20.], 'x_dir': [0., 1., 0.], 'normal': list(normal),
    })
    graph, key = prepare_external_insert(FeatureGraph([datum]), old, (0, 30, 0), (0, 0, roll))
    return graph, key, datum, revised


def circular_segment_stock(angle, *, sector=False):
    frame = cad.Plane(origin=(18., 0., 0.))
    arc = cad.Edge.make_circle(4., frame, start_angle=18., end_angle=18. + angle)
    start, end = arc.position_at(0.), arc.position_at(1.)
    tails = [cad.Edge.make_line(end, frame.origin), cad.Edge.make_line(frame.origin, start)] if sector else [
        cad.Edge.make_line(end, start),
    ]
    contour = cad.Wire([arc, *tails], sequenced=True)
    return cad.Solid.extrude(cad.Face(contour), (0., 0., 8.))


def assembly(parts, ring, *, tilt=.0, roll=90., with_stock=False):
    old = parts.pin(f'Round {ring}.fcad', component('a', 2., ring))
    revision = parts.pin(f'Revised round {ring}.fcad', component('d', 3., ring))
    datum = Feature.create('Earlier independent sketch plane', 'datum_plane', {
        'origin': [7., -4., 20.], 'x_dir': [0., 1., 0.], 'normal': [tilt, 0., 1.],
    })
    prefix = [parts.neighbor, datum] if with_stock else [datum]
    graph, key = prepare_external_insert(FeatureGraph(prefix), old, (0, 30, 0), (0, 0, roll))
    return graph, key, datum, revision


def cap(graph, key):
    body = graph.results[key].solids()[-1]
    return next(face for face in body.faces() if face.normal_at().Z > .99)


def add_pad(graph, key, datum, *, take_inner=False, add_vertex=False, distance=2.):
    shape = graph.results[key]
    upper = cap(graph, key)
    face_index = next(i for i, face in enumerate(shape.faces()) if face.is_same(upper))
    link, _ = make_sketch_link('project', 'face', key, shape, face_index, graph.body_names[key], graph.results[datum.id])
    vertex = [projected_vertex(graph, graph.body_names[key][-1], datum.id, 0)[0]] if add_vertex else []
    advanced, sketch = terminal_sketch(graph, datum, [link, *vertex])
    sketch_result = advanced.results[sketch.id]
    i, = [i for i, face in enumerate(sketch_result.profiles)
          if math.isclose(face.area, math.pi*2.25 if take_inner else upper.area, abs_tol=1.e-8)]
    pad = Feature.create('Independent round solid', 'extrude', {
        'profile_index': i, 'profile_key': sketch_result.profile_keys[i], 'base_id': key,
        'distance': distance, 'operation': 'new_body',
    }, sketch.id)
    return advanced.inserting(len(advanced.features), [pad]), sketch, pad, link


def projected_cap_edge(graph, key, datum, **options):
    source = graph.results[key]
    circle, = cap(graph, key).outer_wire().edges()
    index = next(i for i, edge in enumerate(source.edges()) if edge.is_same(circle))
    link, _ = make_sketch_link('project', 'edge', key, source, index, graph.body_names[key], graph.results[datum.id], **options)
    return link


class ExternalRetainedRoundGeometryTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_exact_disk_and_annulus_pad_preserve_local_member_profiles_and_reopen(self):
        for ring, roll, stock, distance in ((False, 67., False, 2.), (True, -37., True, -2.5)):
            with self.subTest(ring=ring, stock=stock):
                base, key, datum, revision = assembly(self.parts, ring, roll=roll, with_stock=stock)
                before, sketch, pad, link = add_pad(base, key, datum, add_vertex=ring, distance=distance)
                baseline = before.to_data()
                self.assertEqual(len(link['anchors']), 1 + int(ring))
                saved = before.feature_step(key)
                kept = base.body_names[key][-1]
                witness = independent_suffix(before, saved, {kept})
                self.assertIsNotNone(witness)
                self.assertEqual(witness.face_pad.profile_index, pad.parameters['profile_index'])
                self.assertEqual(len(witness.face_pad.vertices), int(ring))
                changed = prepare_external_replacement(before, key, revision)
                self.assertEqual(before.to_data(), baseline)
                self.assertIs(changed.results[datum.id], before.results[datum.id])
                self.assertEqual(changed.features[-2:], before.features[-2:])
                self.assertFalse(changed.link_issues)
                expected = math.pi * (16. - (2.25 if ring else 0.))
                original_solid, new_solid = (g.results[pad.id].solids()[-1] for g in (before, changed))
                self.assertAlmostEqual(new_solid.volume, expected*abs(distance), places=8)
                self.assertEqual(_exact_shape_without_display_mesh(original_solid), _exact_shape_without_display_mesh(new_solid))
                self.assertEqual(before.body_names[pad.id][-1], changed.body_names[pad.id][-1])
                original, result = (g.results[sketch.id] for g in (before, changed))
                self.assertEqual(result.profile_keys, original.profile_keys)
                chosen = result.profiles[pad.parameters['profile_index']]
                self.assertAlmostEqual(chosen.area, expected, places=8)
                self.assertEqual(len(chosen.inner_wires()), int(ring))
                self.assertTrue(all(edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed
                                    for _, edge in result.linked_edges))
                if stock:
                    self.assertTrue(before.results[self.parts.neighbor.id].is_same(changed.results[self.parts.neighbor.id]))
                archive = self.parts.directory / f'Separate round feature {ring}.fcad'
                save(archive, changed)
                (self.parts.directory / revision.basename).unlink()
                restored = load_snapshot(archive, include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(), changed.to_data())
                self.assertFalse(restored.link_issues)
                self.assertAlmostEqual(restored.results[pad.id].solids()[-1].volume, expected*abs(distance), places=8)

    def test_rotated_round_face_with_three_unequal_eccentric_holes_keeps_full_selected_region(self):
        graph, key, datum, revised = assembly(self.parts, 'eccentric', roll=41., with_stock=True)
        before, sketch, pad, link = add_pad(graph, key, datum, add_vertex=True, distance=3.)
        self.assertEqual(len(link['anchors']), 4)
        after = prepare_external_replacement(before, key, revised)
        self.assertFalse(after.link_issues)
        old, new = (item.results[sketch.id] for item in (before, after))
        index = pad.parameters['profile_index']
        self.assertEqual(old.profile_keys, new.profile_keys)
        self.assertEqual(len(new.profiles), 4)
        self.assertEqual(index, after.feature_step(pad.id).parameters['profile_index'])
        selected = new.profiles[index]
        native_holes = [wire.edges()[0].geom_adaptor().Circle() for wire in selected.inner_wires()]
        self.assertEqual(sorted(round(circle.Radius(), 7) for circle in native_holes), [.5, .7, 1.1])
        centers = [cad.Vector(*circle.Location().Coord()) for circle in native_holes]
        for j, a in enumerate(centers):
            for b in centers[:j]:
                self.assertGreater((a - b).length, 2.)
        final = after.results[pad.id].solids()[-1]
        self.assertAlmostEqual(final.volume, 3.*math.pi*(16.-.7**2-1.1**2-.5**2), places=8)
        self.assertTrue(final.is_valid)
        self.assertEqual(after.body_names[pad.id][-1], before.body_names[pad.id][-1])

    def test_wrong_inner_disk_or_missing_outer_anchor_cannot_prove_annulus(self):
        graph, key, datum, revision = assembly(self.parts, True)
        wrong, sketch, disk, _ = add_pad(graph, key, datum, take_inner=True)
        self.assertAlmostEqual(wrong.results[disk.id].solids()[-1].volume, math.pi*4.5, places=8)
        supported, sketch, _, _ = add_pad(graph, key, datum)
        # Keep the actual sketch and pad valid while removing the witness for one boundary.
        original = supported.feature_step(sketch.id)
        face, = original.parameters['links']
        self.assertEqual(len(face['anchors']), 2)
        malformed = {**face, 'anchors': face['anchors'][1:]}
        bad = supported.replacing(replace(original, parameters={**original.parameters, 'links': [malformed]}))
        for candidate in (wrong, bad):
            with self.subTest(sketch=candidate.features[-2].id):
                baseline = candidate.to_data()
                self.assertIsNone(independent_suffix(candidate, candidate.feature_step(key), {graph.body_names[key][-1]}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(candidate, key, revision)
                self.assertEqual(candidate.to_data(), baseline)

    def test_tilted_marked_cap_edge_stays_a_directed_exact_ellipse_beside_live_vertex(self):
        for tilt, roll in ((.5, 90.), (-.8, -39.)):
            with self.subTest(tilt=tilt, roll=roll):
                graph, key, datum, revision = assembly(self.parts, False, tilt=tilt, roll=roll)
                link = projected_cap_edge(graph, key, datum)
                kept = graph.body_names[key][-1]
                vertex, point = projected_vertex(graph, kept, datum.id, 0)
                self.assertIs(link.get(EXACT_ORTHOGRAPHIC_CONIC), True)
                before, sketch = terminal_sketch(graph, datum, [vertex, link])
                approved = prepare_external_replacement(before, key, revision)
                self.assertEqual(approved.feature_step(sketch.id), before.feature_step(sketch.id))
                self.assertFalse(approved.link_issues)
                (name, original), = before.results[sketch.id].linked_edges
                (label, edge), = approved.results[sketch.id].linked_edges
                self.assertEqual(name, label)
                self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
                self.assertTrue(edge.is_closed)
                self.assertEqual(edge.is_forward, original.is_forward)
                analytic = edge.geom_adaptor().Ellipse()
                self.assertAlmostEqual(analytic.MajorRadius(), 4., places=8)
                self.assertAlmostEqual(analytic.MinorRadius(), 4./math.sqrt(1. + tilt**2), places=8)
                for t in (0., .19, .6, .84, 1.):
                    self.assertLess((edge.position_at(t) - original.position_at(t)).length, 1.e-8)
                projected, = approved.results[sketch.id].linked_points
                self.assertLess((projected - point).length, 1.e-8)

    def test_unmarked_orthographic_edge_and_changed_circle_do_not_pass_marked_conic_certificate(self):
        graph, key, datum, revised = assembly(self.parts, False, tilt=.5)
        plain = projected_cap_edge(graph, key, datum, exact_conic=False)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, plain)
        unmarked, sketch = terminal_sketch(graph, datum, [plain])
        self.assertFalse(unmarked.link_issues)
        self.assertEqual(len(unmarked.results[sketch.id].linked_edges), 1)
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(unmarked, key, revised)
        marked = projected_cap_edge(graph, key, datum)
        before, sketch = terminal_sketch(graph, datum, [marked])
        saved = before.feature_step(key)
        losing = self.parts.pin('Changed circular radius.fcad', component('d', 2., False, radius=5.))
        aliases, retained = _terminal_replacement_placement(saved, losing)
        self.assertNotIn(graph.body_names[key][-1], retained)
        unsafe = _replace_active(before, saved, {
            **saved.parameters, **losing.parameters(), PRESERVED_EXTERNAL_MEMBERS: aliases,
        })
        self.assertEqual(len(unsafe.results[sketch.id].linked_edges), 1)
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(before, key, losing)

    def test_exact_elliptical_disk_pad_keeps_rotated_axis_and_named_extrude(self):
        ellipse = cad.Wire.make_ellipse(5., 2.5, cad.Plane(origin=(18., 0., 0.)))
        body = cad.Solid.extrude(cad.Face(ellipse), (0., 0., 8.))
        for roll in (-29., 48.):
            with self.subTest(roll=roll):
                graph, key, datum, revised = analytical_assembly(self.parts, body, normal=(0., 0., 1.), roll=roll)
                before, sketch, pad, _ = add_pad(graph, key, datum)
                candidate = prepare_external_replacement(before, key, revised)
                self.assertEqual(candidate.feature_step(sketch.id), before.feature_step(sketch.id))
                self.assertEqual(candidate.body_names[pad.id][-1], before.body_names[pad.id][-1])
                projected, = candidate.results[sketch.id].linked_edges
                edge = projected[1]
                self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
                self.assertTrue(edge.is_closed)
                native = edge.geom_adaptor().Ellipse()
                self.assertAlmostEqual(native.MajorRadius(), 5., places=8)
                self.assertAlmostEqual(native.MinorRadius(), 2.5, places=8)
                expected_axis = cad.Vector(math.cos(math.radians(roll)), math.sin(math.radians(roll)), 0.)
                self.assertGreater(abs(expected_axis.dot(cad.Vector(*native.XAxis().Direction().Coord()))), 1. - 1.e-9)
                self.assertAlmostEqual(candidate.results[pad.id].solids()[-1].volume, math.pi*25., places=8)
                self.assertIs(candidate.results[datum.id], before.results[datum.id])
                self.assertFalse(candidate.link_issues)

    def test_parallel_unmarked_full_circle_and_ellipse_preserve_the_native_closed_edge(self):
        original_wire = cad.Wire.make_ellipse(6., 2., cad.Plane(origin=(18., 0., 0.)))
        ellipse = cad.Solid.extrude(cad.Face(original_wire), (0., 0., 9.))
        for elliptical in (False, True):
            with self.subTest(elliptical=elliptical):
                if elliptical:
                    graph, key, datum, revised = analytical_assembly(self.parts, ellipse, normal=(0., 0., 1.))
                else:
                    graph, key, datum, revised = assembly(self.parts, False, roll=22.)
                link = projected_cap_edge(graph, key, datum)
                self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, link)
                before, sketch = terminal_sketch(graph, datum, [link])
                result = prepare_external_replacement(before, key, revised)
                self.assertFalse(result.link_issues)
                expected_kind = cad.GeomType.ELLIPSE if elliptical else cad.GeomType.CIRCLE
                (_, a), = before.results[sketch.id].linked_edges
                (_, b), = result.results[sketch.id].linked_edges
                self.assertEqual(b.geom_type, expected_kind)
                self.assertTrue(b.is_closed)
                self.assertEqual(a.is_forward, b.is_forward)
                for t in (0., .2, .5, .82, 1.):
                    self.assertLess((a.position_at(t) - b.position_at(t)).length, 1.e-8)
                self.assertEqual(before.results[sketch.id].profile_keys, result.results[sketch.id].profile_keys)
                self.assertEqual(result.feature_step(sketch.id), before.feature_step(sketch.id))

    def test_native_finite_circular_arc_keeps_distinct_endpoints_with_the_correct_projection_mode(self):
        body = circular_segment_stock(122., sector=True)
        for normal in ((.4, 0., 1.), (0., 0., 1.)):
            with self.subTest(normal=normal):
                graph, key, datum, revised = analytical_assembly(self.parts, body, normal=normal)
                shape = graph.results[key]
                source_arc, = [edge for edge in cap(graph, key).edges() if edge.geom_type == cad.GeomType.CIRCLE]
                index = next(i for i, edge in enumerate(shape.edges()) if edge.is_same(source_arc))
                link, _ = make_sketch_link('project', 'edge', key, shape, index, graph.body_names[key], graph.results[datum.id])
                before, sketch = terminal_sketch(graph, datum, [link])
                self.assertFalse(before.link_issues)
                if normal[0] == 0.:
                    self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, link)
                else:
                    self.assertIs(link.get(EXACT_ORTHOGRAPHIC_CONIC), True)
                candidate = prepare_external_replacement(before, key, revised)
                (name, old), = before.results[sketch.id].linked_edges
                (new_name, edge), = candidate.results[sketch.id].linked_edges
                self.assertEqual(name, new_name)
                self.assertFalse(edge.is_closed)
                self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE if normal[0] else cad.GeomType.CIRCLE)
                self.assertEqual(edge.is_forward, old.is_forward)
                self.assertGreater((edge.position_at(0.) - edge.position_at(1.)).length, 3.)
                plane = candidate.results[datum.id]
                for t in (0., .17, .53, .9, 1.):
                    source = plane.to_local_coords(source_arc.position_at(t))
                    expected = plane.from_local_coords((source.X, source.Y, 0.))
                    self.assertLess(edge.distance_to(cad.Vertex(*expected)), 1.e-7)
                    if t in (0., 1.):
                        self.assertLess((expected - edge.position_at(t)).length, 1.e-7)

    def test_exact_mixed_sector_and_semicircle_faces_keep_their_own_boundaries_and_pad_after_reopen(self):
        for angle, sector, roll in ((122., True, -31.), (180., False, 58.)):
            with self.subTest(angle=angle, sector=sector):
                body = circular_segment_stock(angle, sector=sector)
                graph, key, datum, revised = analytical_assembly(self.parts, body, normal=(0., 0., 1.), roll=roll)
                before, sketch, pad, link = add_pad(graph, key, datum, distance=1.6)
                candidate = prepare_external_replacement(before, key, revised)
                self.assertEqual(len(link['anchors']), 3 if sector else 2)
                self.assertFalse(candidate.link_issues)
                expected_area = 8.*math.radians(angle) if sector else 8.*math.pi
                profile, = candidate.results[sketch.id].profiles
                self.assertAlmostEqual(profile.area, expected_area, places=8)
                self.assertFalse(profile.inner_wires())
                edges = profile.outer_wire().edges()
                arcs = [edge for edge in edges if edge.geom_type == cad.GeomType.CIRCLE]
                arc, = arcs
                self.assertFalse(arc.is_closed)
                self.assertAlmostEqual(arc.length, 4.*math.radians(angle), places=8)
                self.assertEqual(sum(edge.geom_type == cad.GeomType.LINE for edge in edges), 2 if sector else 1)
                solid = candidate.results[pad.id].solids()[-1]
                self.assertAlmostEqual(solid.volume, expected_area*1.6, places=8)
                self.assertEqual(before.body_names[pad.id][-1], candidate.body_names[pad.id][-1])
                target = self.parts.directory / f'separate exact mixed section {angle}.fcad'
                save(target, candidate)
                restored = load_snapshot(target, include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(), candidate.to_data())
                self.assertFalse(restored.link_issues)
                self.assertEqual(_exact_shape_without_display_mesh(restored.results[pad.id].solids()[-1]),
                                 _exact_shape_without_display_mesh(solid))

    def test_opposite_semicircles_with_shared_endpoints_do_not_prove_same_face_interval(self):
        plane = cad.Plane(origin=(2., 3., 1.))
        upper = cad.Edge.make_circle(3., plane, start_angle=0., end_angle=180.)
        lower = cad.Edge.make_circle(3., plane, start_angle=180., end_angle=360.)
        self.assertAlmostEqual(upper.length, lower.length, places=8)
        self.assertLess((upper.position_at(0.) - lower.position_at(1.)).length, 1.e-8)
        self.assertLess((upper.position_at(1.) - lower.position_at(0.)).length, 1.e-8)
        self.assertTrue(_same_open_boundary(upper, upper.reversed(), plane))
        self.assertFalse(_same_open_boundary(upper, lower, plane))
        self.assertFalse(_same_open_boundary(upper.reversed(), lower.reversed(), plane))
        full = cad.Edge.make_circle(3., plane)
        self.assertFalse(_same_open_boundary(upper, full, plane))

    def test_tilted_face_with_supported_edge_projection_is_not_approved_as_parallel_pad(self):
        graph, key, datum, revised = assembly(self.parts, False, tilt=.45)
        shape = graph.results[key]
        face = cap(graph, key)
        index = next(i for i, current in enumerate(shape.faces()) if face.is_same(current))
        link, _ = make_sketch_link('project', 'face', key, shape, index, graph.body_names[key], graph.results[datum.id])
        graph, sketch = terminal_sketch(graph, datum, [link])
        profile_key, = graph.results[sketch.id].profile_keys
        pad = Feature.create('Pad with a tilted ellipse shadow', 'extrude', {
            'profile_index': 0, 'profile_key': profile_key, 'base_id': key, 'distance': 2., 'operation': 'new_body',
        }, sketch.id)
        graph = graph.inserting(len(graph.features), [pad])
        self.assertFalse(graph.link_issues)
        self.assertTrue(graph.results[pad.id].solids()[-1].is_valid)
        self.assertIsNone(independent_suffix(graph, graph.feature_step(key), {graph.body_names[key][-1]}))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(graph, key, revised)

    def test_half_ellipse_owned_by_a_separate_pad_keeps_chord_and_native_arc(self):
        frame = cad.Plane(origin=(18., 0., 0.))
        half = cad.Edge.make_ellipse(5., 2.5, frame, start_angle=0., end_angle=180.)
        chord = cad.Edge.make_line(half.position_at(1.), half.position_at(0.))
        body = cad.Solid.extrude(cad.Face(cad.Wire([half, chord], sequenced=True)), (0., 0., 8.))
        graph, key, datum, revised = analytical_assembly(self.parts, body, normal=(0., 0., 1.), roll=27.)
        before, sketch, pad, _ = add_pad(graph, key, datum, distance=1.8, add_vertex=True)
        changed = prepare_external_replacement(before, key, revised)
        self.assertFalse(changed.link_issues)
        self.assertEqual(changed.features[-2:], before.features[-2:])
        result = changed.results[sketch.id]
        profile, = result.profiles
        self.assertAlmostEqual(profile.area, 6.25*math.pi, places=8)
        line, = [e for e in profile.edges() if e.geom_type == cad.GeomType.LINE]
        ellipse, = [e for e in profile.edges() if e.geom_type == cad.GeomType.ELLIPSE]
        self.assertFalse(ellipse.is_closed)
        self.assertAlmostEqual(line.length, 10., places=8)
        self.assertAlmostEqual(ellipse.geom_adaptor().Ellipse().MajorRadius(), 5., places=8)
        self.assertAlmostEqual(ellipse.geom_adaptor().Ellipse().MinorRadius(), 2.5, places=8)
        self.assertAlmostEqual(changed.results[pad.id].solids()[-1].volume, 11.25*math.pi, places=8)
        self.assertEqual(changed.body_names[pad.id][-1], before.body_names[pad.id][-1])

    def test_rank_one_shadow_of_retained_circle_does_not_pass_nonsingular_edge_proof(self):
        body = cad.Solid.extrude(cad.Face(cad.Wire.make_circle(3., cad.Plane(origin=(18., 0., 0.)))),
                                 (0., 0., 8.))
        graph, key, datum, revised = analytical_assembly(self.parts, body, normal=(1., 0., 0.))
        link = projected_cap_edge(graph, key, datum)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_CONIC, link)
        before, sketch = terminal_sketch(graph, datum, [link])
        self.assertFalse(before.link_issues)
        (name, shadow), = before.results[sketch.id].linked_edges
        self.assertTrue(name.startswith(link['id']))
        self.assertEqual(shadow.geom_type, cad.GeomType.LINE)
        self.assertAlmostEqual(shadow.length, 6., places=8)
        baseline = before.to_data()
        self.assertIsNone(independent_suffix(before, before.feature_step(key), {graph.body_names[key][-1]}))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(before, key, revised)
        self.assertEqual(before.to_data(), baseline)

    def test_mixed_early_conic_and_later_face_pad_remain_independent_with_exact_active_history(self):
        body = circular_segment_stock(133., sector=True)
        graph, key, parallel, revised = analytical_assembly(self.parts, body, normal=(0., 0., 1.), roll=-54.)
        tilt = Feature.create('Independent later receiving plane', 'datum_plane', {
            'origin': [7., 4., 13.], 'x_dir': [0., 1., 0.], 'normal': [.55, 0., 1.],
        })
        graph = graph.inserting(len(graph.features), [tilt])
        source = graph.results[key]
        anchor, = [e for e in cap(graph, key).edges() if e.geom_type == cad.GeomType.CIRCLE]
        pick = next(i for i, edge in enumerate(source.edges()) if edge.is_same(anchor))
        conic, _ = make_sketch_link('project', 'edge', key, source, pick, graph.body_names[key], graph.results[tilt.id])
        graph, ellipse_sketch = terminal_sketch(graph, tilt, [conic])
        graph, face_sketch, pad, _ = add_pad(graph, key, parallel, add_vertex=True, distance=-2.)
        saved = graph.feature_step(key)
        plan = independent_suffix(graph, saved, {graph.body_names[key][-1]})
        self.assertEqual([row.sketch_id for row in plan.projections], [ellipse_sketch.id])
        self.assertEqual(plan.projections[0].links[0][-1], True)
        self.assertEqual(plan.face_pad.sketch_id, face_sketch.id)
        self.assertEqual(tuple(plan.prefix_datums), (parallel.id,))
        result = prepare_external_replacement(graph, key, revised)
        self.assertFalse(result.link_issues)
        self.assertIs(result.results[parallel.id], graph.results[parallel.id])
        self.assertEqual(result.results[tilt.id].location, graph.results[tilt.id].location)
        self.assertEqual(result.latest_solid_id, pad.id)
        first, = result.results[ellipse_sketch.id].linked_edges
        self.assertEqual(first[1].geom_type, cad.GeomType.ELLIPSE)
        self.assertFalse(first[1].is_closed)
        next_edges = result.results[face_sketch.id].linked_edges
        self.assertEqual({edge.geom_type for _, edge in next_edges}, {cad.GeomType.CIRCLE, cad.GeomType.LINE})
        self.assertAlmostEqual(result.results[pad.id].solids()[-1].volume, 16.*math.radians(133.), places=8)
        f = self.parts.directory / 'two exact distinct projection frames.fcad'
        save(f, result, {'undo': [graph.to_data()], 'redo': []})
        (self.parts.directory / revised.basename).unlink()
        _, _, _, loaded, history = load_snapshot(f, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(loaded.to_data(), result.to_data())
        self.assertEqual(loaded.feature_step(ellipse_sketch.id).input_id, tilt.id)
        self.assertEqual(loaded.feature_step(face_sketch.id).input_id, parallel.id)
        self.assertEqual(history['undo'], [graph.to_data()])
        for t in (0., .4, .75, 1.):
            actual = loaded.results[ellipse_sketch.id].linked_edges[0][1]
            self.assertLess((actual.position_at(t) - first[1].position_at(t)).length, 1.e-8)

    def test_removal_of_live_cap_vertex_cannot_be_ignored_while_round_face_itself_stays_exact(self):
        graph, key, datum, revised = assembly(self.parts, 'eccentric')
        discarded, chosen = graph.body_names[key]
        dependent, sketch, pad, _ = add_pad(graph, key, datum)
        vertex, cache = projected_vertex(graph, discarded, datum.id, 0)
        step = dependent.feature_step(sketch.id)
        dependent.edit(sketch.id, parameters={**step.parameters, 'links': [vertex, *step.parameters['links']]})
        self.assertFalse(dependent.link_issues)
        original_pad = dependent.results[pad.id].solids()[-1]
        baseline = dependent.to_data()
        saved = dependent.feature_step(key)
        aliases, kept = _terminal_replacement_placement(saved, revised)
        self.assertEqual(kept, {chosen})
        ghost = _replace_active(dependent, saved, {
            **saved.parameters, **revised.parameters(), PRESERVED_EXTERNAL_MEMBERS: aliases,
        })
        new_pad = ghost.results[pad.id].solids()[-1]
        self.assertTrue(new_pad.is_valid)
        self.assertEqual(_exact_shape_without_display_mesh(new_pad), _exact_shape_without_display_mesh(original_pad))
        self.assertEqual(ghost.results[sketch.id].profile_keys, dependent.results[sketch.id].profile_keys)
        self.assertFalse(ghost.link_issues.get(pad.id))
        self.assertIn(vertex['id'], ghost.link_issues[sketch.id])
        stale, = ghost.results[sketch.id].linked_points
        self.assertLess((stale - cache).length, 1.e-8)
        self.assertIsNone(independent_suffix(dependent, saved, kept))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(dependent, key, revised)
        self.assertEqual(dependent.to_data(), baseline)

    def test_vertical_edge_collapsed_to_a_point_is_not_a_pinned_vertex_recipe(self):
        body = circular_segment_stock(112., sector=True)
        graph, key, datum, revised = analytical_assembly(self.parts, body, normal=(0., 0., 1.), roll=51.)
        shape = graph.results[key]
        owner = shape.solids()[-1]
        plane = graph.results[datum.id]
        vertical = next(edge for edge in owner.edges() if edge.geom_type == cad.GeomType.LINE
                        and abs(edge.tangent_at(.5).dot(plane.z_dir)) > 1. - 1.e-10)
        vertical_pick = next(i for i, current in enumerate(shape.edges()) if vertical.is_same(current))
        collapsed, _ = make_sketch_link('project', 'edge', key, shape, vertical_pick, graph.body_names[key], plane)
        self.assertEqual(collapsed['kind'], 'edge')
        round_edge = next(edge for edge in cap(graph, key).edges() if edge.geom_type == cad.GeomType.CIRCLE)
        arc_pick = next(i for i, current in enumerate(shape.edges()) if round_edge.is_same(current))
        curve, _ = make_sketch_link('project', 'edge', key, shape, arc_pick, graph.body_names[key], plane)
        valid, sketch = terminal_sketch(graph, datum, [curve])
        self.assertFalse(prepare_external_replacement(valid, key, revised).link_issues)
        rejected, sketch = terminal_sketch(graph, datum, [curve, collapsed])
        self.assertFalse(rejected.link_issues)
        self.assertEqual(len(rejected.results[sketch.id].linked_edges), 1)
        point, = rejected.results[sketch.id].linked_points
        local = plane.to_local_coords(vertical.position_at(.5))
        self.assertLess((point - plane.from_local_coords((local.X, local.Y, 0.))).length, 1.e-8)
        original = rejected.to_data()
        self.assertIsNone(independent_suffix(rejected, rejected.feature_step(key), {graph.body_names[key][-1]}))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(rejected, key, revised)
        self.assertEqual(rejected.to_data(), original)

    def test_russian_native_review_for_round_face_and_pad_applies_as_one_undo(self):
        graph, key, datum, revised = assembly(self.parts, True)
        before, sketch, pad, _ = add_pad(graph, key, datum, add_vertex=True)
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        updated = review._check_russian_replacement_review(before, 2, key=key, revision=revised)
        self.assertEqual(updated.latest_solid_id, pad.id)
        self.assertFalse(updated.link_issues)
        self.assertEqual(updated.results[sketch.id].profile_keys, before.results[sketch.id].profile_keys)
        self.assertAlmostEqual(updated.results[pad.id].solids()[-1].volume, math.pi*27.5, places=8)
