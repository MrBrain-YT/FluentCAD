"""Actual generated-solid intersections pin directed branches to their native trim edges."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_links import LinkedSketchGeometry
from UI.model.sketch_surface_intersections import intersect_trimmed_faces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS, SectionOperand, resolve_tracked_trim_previews
from UI.model.tracked_physical_open_sections import (
    TRACKED_PHYSICAL_OPEN_ARCHIVE, TRACKED_PHYSICAL_OPEN_SECTION, PHYSICAL_OPEN_LOST,
    tracked_physical_open_geometry, validate_physical_open_link,
)
from test_generated_isocurve_support import extrusion_solid
from test_elliptic_spline_projection_links import rewrite_manifest
from test_planar_patch_surface import _brep
from test_tracked_generic_trim_sections import frozen


def horizontal_wire(x0, x1, y0, y1, z=2.):
    return cad.Wire.make_polygon([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], close=True)


def plate(x0=2., x1=3., z=2.):
    face = cad.Face(horizontal_wire(-1., 6., -1., 4., z),
                    (horizontal_wire(x0, x1, -.5, 3., z),))
    return cad.Solid.extrude(face, (0., 0., .4))


def setup_graph():
    source = frozen('Исходная поверхность выдавливания', extrusion_solid())
    target = frozen('Плита с физическим отверстием', plate())
    support = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Пространственное пересечение', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([source, target, support, sketch]), source, target, sketch


def face_index(body, family, z=None):
    rows = [i for i, face in enumerate(body.faces()) if face.geom_type == family
            and (z is None or abs(face.center().Z - z) < 1.e-7)]
    index, = rows
    return index


def select(graph, source, target, z=2.):
    a, b = graph.results[source.id], graph.results[target.id]
    first = face_index(a, cad.GeomType.EXTRUSION)
    second = face_index(b, cad.GeomType.PLANE, z)
    return (source.id, a, graph.body_names[source.id], first,
            target.id, b, graph.body_names[target.id], second)


def actual_operands(graph, source, target, link, z=2.):
    values = select(graph, source, target, z)
    return (SectionOperand(link['source_face'], values[1], values[2], values[1].faces()[values[3]]),
            SectionOperand(link['target_face'], values[5], values[6], values[5].faces()[values[7]]))


def endpoints(geometry):
    return tuple((key, tuple(tuple(round(v, 6) for v in edge.position_at(at)) for at in (0., 1.)))
                 for key, edge in geometry.edges)


class TrackedPhysicalOpenSectionTest(TestCase):
    def test_creation_reorders_native_edges_by_pinned_original_owners_not_explorer_order(self):
        graph, source, target, sketch = setup_graph()
        before = tuple(_brep(graph.results[key.id]) for key in (source, target))
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
        self.assertEqual(len(geometry.edges), 2)
        owners = link[GENERIC_TRIM_ENDPOINTS]
        self.assertEqual(len(owners), 2)
        self.assertTrue(all({item['operand'] for item in pair} == {0, 1} for pair in owners))
        for pair in owners:
            for endpoint in pair:
                self.assertFalse(endpoint['edge']['track_survivors'])
                self.assertTrue(endpoint['edge']['body_frame'])
                self.assertEqual(endpoint['edge']['feature_id'], (source.id, target.id)[endpoint['operand']])
        operands = actual_operands(graph, source, target, link)
        edges = intersect_trimmed_faces(*(item.face for item in operands))
        restored = tracked_physical_open_geometry(link, edges[::-1], operands, creating=False)
        self.assertEqual(endpoints(restored), endpoints(geometry))
        self.assertEqual(tuple(_brep(graph.results[key.id]) for key in (source, target)), before)
        for _, edge in geometry.edges:
            self.assertFalse(edge.is_closed)
            for station in (0., .15, .55, .88, 1.):
                point = cad.Vertex(*edge.position_at(station))
                self.assertTrue(all(point.distance_to(item.face) <= 2.e-6 for item in operands))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        markers = resolve_tracked_trim_previews(graph, link, geometry)
        self.assertEqual(len(markers), 2)
        for branch, (_, edge) in zip(markers, geometry.edges, strict=True):
            for station, (point, (donor,)) in enumerate(branch):
                self.assertLess((point - edge.position_at(station)).length, 2.e-7)
                self.assertLess(donor.distance_to(cad.Vertex(*point)), 2.e-6)

    def test_archive_replay_keeps_branches_and_changed_hole_remains_unresolved(self):
        graph, source, target, sketch = setup_graph()
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        expected = endpoints(geometry)
        with TemporaryDirectory() as work:
            snapshot, older = (Path(work, name) for name in ('section.fcad', 'older.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], TRACKED_PHYSICAL_OPEN_ARCHIVE)
            rewrite_manifest(snapshot, older, lambda manifest: manifest.update(version=885))
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(older, include_feature_graph=True)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(loaded, sketch.id))
            self.assertEqual(endpoints(LinkedSketchGeometry(tuple(loaded.results[sketch.id].linked_edges), (), spatial=True)), expected)
            loaded.edit(target.id, parameters={'brep': encode_body(plate(2.2, 3.2))})
            row, = lost_projections(loaded, sketch.id)
            self.assertEqual(row.identifier, link['id'])
            self.assertFalse(row.can_relink)
            self.assertEqual(endpoints(LinkedSketchGeometry(tuple(loaded.results[sketch.id].linked_edges), (), spatial=True)), expected)
            loaded.edit(target.id, parameters=deepcopy(target.parameters))
            self.assertFalse(lost_projections(loaded, sketch.id))

    def test_malformed_direction_records_and_duplicate_curves_are_rejected(self):
        graph, source, target, _ = setup_graph()
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
        for corrupt in (
            lambda record: record.pop(GENERIC_TRIM_ENDPOINTS),
            lambda record: record['section_topology'][0].update(closed=True),
            lambda record: record['section_topology'][0].update(types=['LINE', 'LINE']),
            lambda record: record['source_face'].update(track_survivors=True),
            lambda record: record[GENERIC_TRIM_ENDPOINTS][0][0]['edge'].update(track_survivors=True),
        ):
            recipe = deepcopy(link)
            corrupt(recipe)
            with self.assertRaises(ValueError):
                validate_surface_projection(recipe)
        operands = actual_operands(graph, source, target, link)
        edges = tuple(edge for _, edge in geometry.edges)
        with self.assertRaisesRegex(ValueError, 'physical boundaries'):
            tracked_physical_open_geometry(link, (edges[0], edges[0]), operands, creating=False)
        altered = deepcopy(link)
        altered['section_topology'][0]['types'] = ['LINE'] if edges[0].geom_type.name != 'LINE' else ['BSPLINE']
        validate_physical_open_link(altered)
        with self.assertRaisesRegex(ValueError, 'physical boundaries'):
            tracked_physical_open_geometry(altered, edges, operands, creating=False)

    def test_actual_body_motion_keeps_native_donor_identity_and_moves_both_branches(self):
        graph, source, target, sketch = setup_graph()
        move = Feature.create('Положение исходной плиты', 'move',
                              {'translation': [0., 0., .1], 'body_targets': [graph.body_names[target.id][0]]}, target.id)
        graph = graph.inserting(2, [move])
        link, geometry = make_face_pair_intersection(*select(graph, source, move, z=2.1))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        expected_keys = tuple(key for key, _ in geometry.edges)
        old_faces = tuple(geometry.edges)
        original_refs = deepcopy(link[GENERIC_TRIM_ENDPOINTS])
        graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
        self.assertFalse(lost_projections(graph, sketch.id))
        live = graph.results[sketch.id].linked_edges
        self.assertEqual(tuple(key for key, _ in live), expected_keys)
        self.assertEqual(graph.feature_step(sketch.id).parameters['links'][0][GENERIC_TRIM_ENDPOINTS], original_refs)
        for (_, old), (_, new) in zip(old_faces, live, strict=True):
            self.assertEqual(old.geom_type, new.geom_type)
            for station in (0., .17, .51, .84, 1.):
                self.assertLess((new.position_at(station) - old.position_at(station) - cad.Vector(0, 0, .3)).length, 2.e-6)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'moved.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(loaded, sketch.id))
        self.assertEqual(tuple(key for key, _ in loaded.results[sketch.id].linked_edges), expected_keys)
        self.assertTrue(all(abs(edge.center().Z - 2.4) < 1.e-7 for _, edge in loaded.results[sketch.id].linked_edges))

    def test_native_c1_pipe_stays_on_named_branch_moves_and_refuses_changed_donor(self):
        from UI.model.sketch_pipe import NATIVE_C1_PIPE_PATH, native_spline_section_candidates, pipe_input_edges

        graph, source, target, sketch = setup_graph()
        move = Feature.create('Положение исходной плиты', 'move',
                              {'translation': [0., 0., .1], 'body_targets': [graph.body_names[target.id][0]]}, target.id)
        graph = graph.inserting(2, [move])
        link, geometry = make_face_pair_intersection(*select(graph, source, move, z=2.1))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        selected = (sketch.id, 'derived:' + geometry.edges[1][0])
        self.assertIn(selected, native_spline_section_candidates(sketch.id, graph.results[sketch.id]))
        pipe = Feature.create('Труба по исходной ветви', 'pipe',
                              {'path': [list(selected)], 'size': .08, NATIVE_C1_PIPE_PATH: True}, sketch.id)
        graph = graph.inserting(len(graph.features), [pipe])
        initial = graph.results[pipe.id]
        names = graph.body_names[pipe.id]
        self.assertTrue(initial.is_valid)
        graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
        self.assertFalse(graph.link_issues)
        self.assertEqual(graph.body_names[pipe.id], names)
        self.assertAlmostEqual(graph.results[pipe.id].volume, initial.volume, places=8)
        axis, = pipe_input_edges(pipe.parameters, graph.results, graph.body_names)
        self.assertAlmostEqual(axis.center().Z, 2.4, places=7)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'linked-native-pipe.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertFalse(loaded.link_issues)
            self.assertIn(pipe.id, loaded.results)
            loaded.edit(target.id, parameters={'brep': encode_body(plate(2.2, 3.2))})
            self.assertTrue(lost_projections(loaded, sketch.id))
            self.assertIn(pipe.id, loaded.blocked)
            self.assertNotIn(pipe.id, loaded.results)
            loaded.edit(target.id, parameters=deepcopy(target.parameters))
            self.assertFalse(loaded.link_issues)
            self.assertFalse(loaded.blocked)
            self.assertEqual(loaded.body_names[pipe.id], names)
            axis, = pipe_input_edges(pipe.parameters, loaded.results, loaded.body_names)
            self.assertAlmostEqual(axis.center().Z, 2.4, places=7)
