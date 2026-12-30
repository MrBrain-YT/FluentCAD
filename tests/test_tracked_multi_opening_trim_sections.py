"""Finite line branches stay linked to physical trims on a multiply pierced plate."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    make_face_pair_intersection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_LOST, GENERIC_TRIM_SECTION_ARCHIVE,
    MULTI_OPENING_TRIM_SECTION_ARCHIVE, TRACKED_GENERIC_TRIM, resolve_tracked_trim_preview, resolve_tracked_trim_previews,
)
from test_generic_section_branch_owners import vertical_wire
from test_tracked_generic_trim_sections import frozen, operands_for


TWO_OPENINGS = ((1.5, 2.5, 2., 3.), (-2.5, -1.5, 5., 7.))
THREE_OPENINGS = (*TWO_OPENINGS, (1.5, 2.5, 6., 8.))
MIXED_OPENINGS = ((-2.5, 2.5, 2., 4.), (3., 3.5, 6., 8.))


def plate(holes):
    face = cad.Face(vertical_wire(-4., 4., -1., 11.), tuple(vertical_wire(*hole) for hole in holes))
    return cad.Solid.extrude(face, (0., .5, 0.))


def selectors(graph, cylinder, sheet, *, reverse=False):
    operands = operands_for(graph, (cylinder.id, sheet.id))
    args = []
    for operand in reversed(operands) if reverse else operands:
        index = next(i for i, face in enumerate(operand.body.faces()) if face.is_same(operand.face))
        args.extend((operand.reference['feature_id'], operand.body, operand.body_names, index))
    return args


def design(holes, *, reverse=False):
    cylinder = frozen('Исходный цилиндр', cad.Solid.make_cylinder(2., 10.).rotate(cad.Axis.Z, 37.))
    sheet = frozen('Пластина с несколькими окнами', plate(holes))
    datum = Feature.create('Плоскость эскиза', 'datum_plane', {})
    changed = Feature.create('Наклонная плоскость эскиза', 'datum_plane', {
        'origin': [3., 2., 15.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    sketch = Feature.create('Неподвижные линии на цилиндре', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([cylinder, sheet, datum, changed, sketch])
    link, geometry = make_face_pair_intersection(*selectors(graph, cylinder, sheet, reverse=reverse))
    graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
    return graph, cylinder, sheet, sketch, changed, link, geometry


def branch_spans(edges):
    return [(round(edge.center().X), tuple(sorted(round(edge.position_at(t).Z) for t in (0., 1.))))
            for _, edge in edges]


class TrackedMultiOpeningTrimSectionsTest(TestCase):
    def assert_world_paths(self, old, updated):
        self.assertEqual(len(old), len(updated))
        for (old_name, before), (new_name, after) in zip(old, updated, strict=True):
            self.assertEqual(old_name, new_name)
            self.assertEqual(after.geom_type, cad.GeomType.LINE)
            for station in (0., .37, 1.):
                self.assertLess((before.position_at(station) - after.position_at(station)).length, 2.e-7)

    def test_two_and_three_real_openings_have_four_and_five_stable_native_rails(self):
        for holes, expected, reverse in (
            (TWO_OPENINGS, [(-2, (0, 5)), (-2, (7, 10)), (2, (0, 2)), (2, (3, 10))], False),
            (THREE_OPENINGS, [(-2, (0, 5)), (-2, (7, 10)), (2, (0, 2)), (2, (3, 6)), (2, (8, 10))], True),
        ):
            with self.subTest(holes=len(holes)):
                graph, _, _, sketch, _, link, geometry = design(holes, reverse=reverse)
                self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
                self.assertCountEqual(branch_spans(geometry.edges), expected)
                self.assertEqual(len(link[GENERIC_TRIM_ENDPOINTS]), len(expected))
                for chain, (name, edge) in enumerate(geometry.edges, 1):
                    self.assertEqual(name, f"{link['id']}:section:{chain}:1")
                    witnesses = resolve_tracked_trim_preview(graph, link, chain, geometry)
                    expected_pair = link[GENERIC_TRIM_ENDPOINTS][chain - 1]
                    for end, (point, (owner,)) in enumerate(witnesses):
                        self.assertLess((point - edge.position_at(end)).length, 2.e-7)
                        self.assertLess(owner.distance_to(cad.Vertex(*point)), 2.e-7)
                        at_cylinder_rim = min(abs(point.Z), abs(point.Z - 10.)) < 2.e-7
                        self.assertEqual(expected_pair[end]['operand'], int(reverse == at_cylinder_rim))
                        self.assertEqual(owner.geom_type.name, 'CIRCLE' if at_cylinder_rim else 'LINE')
                with self.assertRaises(ValueError):
                    resolve_tracked_trim_preview(graph, link, len(expected) + 1, geometry)
                with TemporaryDirectory() as work:
                    snapshot = Path(work) / 'Пластина.fcad'
                    save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
                    with ZipFile(snapshot) as zipped:
                        data = {filename: zipped.read(filename) for filename in zipped.namelist()}
                    manifest = json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'], MULTI_OPENING_TRIM_SECTION_ARCHIVE)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    self.assertFalse(lost_projections(opened, sketch.id))
                    self.assert_world_paths(geometry.edges, opened.results[sketch.id].linked_edges)
                    downgraded = Path(work) / 'Archive without multiple openings.fcad'
                    data['manifest.json'] = json.dumps({**manifest, 'version': GENERIC_TRIM_SECTION_ARCHIVE})
                    with ZipFile(downgraded, 'w') as archive:
                        for name, value in data.items():
                            archive.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'projection archive data'):
                        load_snapshot(downgraded, include_feature_graph=True)

    def test_reviewed_pipe_stops_on_same_count_different_trim_then_restores(self):
        graph, cylinder, sheet, sketch, level, link, geometry = design(THREE_OPENINGS)
        original = deepcopy(sheet.parameters)
        pair, = [(name, edge) for name, edge in geometry.edges if edge.center().X > 0 and 4 < edge.center().Z < 5]
        pipe = Feature.create('Труба между окнами', 'pipe', {'path': [[sketch.id, 'derived:' + pair[0]]],
                                                            'size': .2}, sketch.id)
        graph = graph.inserting(len(graph.features), [pipe])
        kept = redefine_sketch_plane(graph, sketch.id, level.id, allow_reorient=True)
        self.assertEqual(kept.fixed_pipes, (pipe.name,))
        self.assert_world_paths(geometry.edges, kept.graph.results[sketch.id].linked_edges)
        self.assertTrue(kept.graph.results[pipe.id].is_valid)
        graph = kept.graph
        mirror = tuple((-b, -a, bottom, top) for a, b, bottom, top in THREE_OPENINGS)
        graph.edit(sheet.id, parameters={'brep': encode_body(plate(mirror))})
        fresh_link, fresh = make_face_pair_intersection(*selectors(graph, cylinder, sheet))
        self.assertEqual(fresh_link['direction_mode'], TRACKED_GENERIC_TRIM)
        self.assertEqual(sorted(round(edge.length) for _, edge in fresh.edges),
                         sorted(round(edge.length) for _, edge in geometry.edges))
        self.assertEqual(lost_projections(graph, sketch.id)[0].issue, GENERIC_TRIM_LOST)
        self.assertNotIn(pipe.id, graph.results)
        self.assert_world_paths(geometry.edges, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Окна временно изменены.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertNotIn(pipe.id, opened.results)
        opened.edit(sheet.id, parameters=original)
        self.assertFalse(lost_projections(opened, sketch.id))
        self.assert_world_paths(geometry.edges, opened.results[sketch.id].linked_edges)
        restored, = pipe_input_edges(pipe.parameters, opened.results, opened.body_names)
        self.assertLess((restored.position_at(.5) - cad.Vector(2., 0., 4.5)).length, 2.e-6)
        rebuilt = rebuild_surface_projection(link, opened.results[cylinder.id], opened.results[sheet.id],
                                             opened.body_names[sheet.id], source_names=opened.body_names[cylinder.id])
        self.assert_world_paths(geometry.edges, rebuilt.edges)

    def test_spare_opening_without_owned_edges_does_not_make_tracked_group(self):
        graph, _, _, sketch, _, link, geometry = design(MIXED_OPENINGS)
        self.assertEqual(len(geometry.edges), 4)
        self.assertNotEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        self.assertNotIn(GENERIC_TRIM_ENDPOINTS, link)
        self.assertFalse(lost_projections(graph, sketch.id))

    def test_count_or_types_cannot_disagree_with_saved_endpoint_pairs(self):
        _, _, _, _, _, link, _ = design(TWO_OPENINGS)
        for invalid in (
            {**link, GENERIC_TRIM_ENDPOINTS: link[GENERIC_TRIM_ENDPOINTS][:-1]},
            {**link, 'section_topology': link['section_topology'][:-1]},
            {**link, 'section_topology': [*link['section_topology'][:-1], {'closed': False, 'types': ['CIRCLE']}]},
        ):
            with self.assertRaisesRegex(ValueError, 'directed straight branches'):
                validate_surface_projection(invalid)


def dense_openings(count):
    # Alternate seven disjoint native rectangular openings per straight rail.
    # Both rails run from z=0 to 10 and no one opening touches two rails.
    return tuple((1.5, 2.5, z, z + .34) if index % 2 == 0 else
                 (-2.5, -1.5, z, z + .34)
                 for index in range(count) for z in (.5 + (index // 2) * 1.25,))


class DenseTrackedTrimSectionTest(TestCase):
    assert_world_paths = TrackedMultiOpeningTrimSectionsTest.assert_world_paths

    def test_exact_native_branches_and_full_order_survive_dense_plate_roundtrip(self):
        from UI.model.tracked_generic_trim_sections import DENSE_OPENING_TRIM_SECTION_ARCHIVE

        for count in (4, 8, 14):
            with self.subTest(count=count):
                holes = dense_openings(count)
                graph, _, _, sketch, _, link, geometry = design(holes, reverse=count == 14)
                self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
                self.assertEqual(len(geometry.edges), count + 2)
                self.assertEqual(len(link[GENERIC_TRIM_ENDPOINTS]), count + 2)
                verified = resolve_tracked_trim_previews(graph, link, geometry)
                for (_, edge), witnesses in zip(geometry.edges, verified, strict=True):
                    for t, (point, (owner,)) in enumerate(witnesses):
                        self.assertLess((edge.position_at(t) - point).length, 2.e-7)
                        self.assertLess(owner.distance_to(cad.Vertex(*point)), 2.e-7)
                for x in (-2., 2.):
                    on_rail = [(bottom, top) for a, b, bottom, top in holes if a < x < b]
                    actual = sorted(tuple(sorted((edge.position_at(0.).Z, edge.position_at(1.).Z)))
                                    for _, edge in geometry.edges if abs(edge.center().X - x) < 1.e-7)
                    required = list(zip([0., *(top for _, top in on_rail)],
                                        [*(bottom for bottom, _ in on_rail), 10.], strict=True))
                    self.assertEqual(len(actual), len(required))
                    for interval, expected in zip(actual, required, strict=True):
                        for endpoint, goal in zip(interval, expected, strict=True):
                            self.assertAlmostEqual(endpoint, goal, places=7)
                with TemporaryDirectory() as work:
                    snapshot = Path(work) / 'Плотная пластина.fcad'
                    save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
                    with ZipFile(snapshot) as zipped:
                        data = {filename: zipped.read(filename) for filename in zipped.namelist()}
                    manifest = json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'], DENSE_OPENING_TRIM_SECTION_ARCHIVE)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    self.assert_world_paths(geometry.edges, opened.results[sketch.id].linked_edges)
                    downgraded = Path(work) / 'Старый формат.fcad'
                    data['manifest.json'] = json.dumps({**manifest, 'version': MULTI_OPENING_TRIM_SECTION_ARCHIVE})
                    with ZipFile(downgraded, 'w') as archive:
                        for name, value in data.items():
                            archive.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'projection archive data'):
                        load_snapshot(downgraded, include_feature_graph=True)

    def test_same_count_mirrored_dense_plate_does_not_substitute_the_pipe(self):
        # Five alternating openings make left/right asymmetry observable.
        holes = dense_openings(5)
        graph, cylinder, sheet, sketch, level, link, geometry = design(holes)
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        original = deepcopy(sheet.parameters)
        pair, = [(name, edge) for name, edge in geometry.edges if edge.center().X > 0 and 1. < edge.center().Z < 1.5]
        pipe = Feature.create('Труба между окнами', 'pipe', {'path': [[sketch.id, 'derived:' + pair[0]]],
                                                            'size': .15}, sketch.id)
        graph = graph.inserting(len(graph.features), [pipe])
        graph = redefine_sketch_plane(graph, sketch.id, level.id, allow_reorient=True).graph
        self.assertTrue(graph.results[pipe.id].is_valid)
        mirror = tuple((-b, -a, bottom, top) for a, b, bottom, top in holes)
        graph.edit(sheet.id, parameters={'brep': encode_body(plate(mirror))})
        _, replacement = make_face_pair_intersection(*selectors(graph, cylinder, sheet))
        self.assertEqual(len(replacement.edges), len(geometry.edges))
        self.assertFalse(pipe.id in graph.results)
        self.assertEqual(lost_projections(graph, sketch.id)[0].issue, GENERIC_TRIM_LOST)
        graph.edit(sheet.id, parameters=original)
        self.assertFalse(lost_projections(graph, sketch.id))
        self.assert_world_paths(geometry.edges, graph.results[sketch.id].linked_edges)
        self.assertTrue(graph.results[pipe.id].is_valid)
