"""Directed trim refs survive native BREP round trips without using edge ordinals."""
from copy import deepcopy
from zipfile import ZipFile
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_intersections import intersect_trimmed_faces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_SECTION_ARCHIVE, TRACKED_GENERIC_TRIM,
    SectionOperand, pin_generic_trim_endpoints, restore_generic_trim_branches, validate_generic_trim_endpoints,
)
from test_generic_section_branch_owners import vertical_wire


def solids(hole_bottom=3., hole_top=6., *, opposite=False):
    cylinder = cad.Solid.make_cylinder(2., 10.).rotate(cad.Axis.Z, 37.)
    x0, x1 = (-2.5, -1.5) if opposite else (1.5, 2.5)
    face = cad.Face(vertical_wire(-4., 4., -1., 11.), (vertical_wire(x0, x1, hole_bottom, hole_top),))
    return cylinder, cad.Solid.extrude(face, (0., .5, 0.))


def frozen(name, solid, *, identifier=None):
    original = Feature.create(name, 'frozen_body', {'brep': encode_body(solid)})
    return original if identifier is None else Feature(identifier, original.name, original.kind, original.parameters)


def operand_for(graph, identifier, kind):
    body = graph.results[identifier]
    names = graph.body_names[identifier]
    candidates = [(i, f) for i, f in enumerate(body.faces())
                  if f.geom_type == kind and (kind == cad.GeomType.CYLINDER or abs(f.center().Y) < 1.e-8)]
    index, face = candidates[0]
    ref = make_reference(identifier, body, 'face', index, names, body_frame=True, tolerance=1.e-6)
    return SectionOperand(ref, body, names, face)


def operands_for(graph, ids):
    return tuple(operand_for(graph, fid, kind) for fid, kind in zip(ids, (cad.GeomType.CYLINDER, cad.GeomType.PLANE)))


def spans(edges):
    return tuple((round(edge.center().X), tuple(round(edge.position_at(t).Z) for t in (0., 1.))) for edge in edges)


class TrackedGenericTrimSectionsTest(TestCase):
    def setUp(self):
        cylinder, plate = solids()
        self.steps = frozen('Исходный цилиндр', cylinder), frozen('Пластина с окном', plate)
        self.ids = tuple(step.id for step in self.steps)
        self.graph = FeatureGraph(self.steps)
        self.operands = operands_for(self.graph, self.ids)
        self.pieces = intersect_trimmed_faces(*(item.face for item in self.operands))

    def test_pins_both_native_owners_and_reopens_without_piece_ordinals(self):
        witnesses, ordered = pin_generic_trim_endpoints(self.pieces, self.operands)
        self.assertEqual(len(witnesses), 3)
        self.assertTrue(any(end['operand'] == 1 for pair in witnesses for end in pair))
        for pair in witnesses:
            for endpoint in pair:
                self.assertEqual(endpoint['edge']['feature_id'], self.ids[endpoint['operand']])
                self.assertFalse(endpoint['edge']['track_survivors'])
        encoded = json.loads(json.dumps(witnesses))
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Сечения.fcad'
            save_snapshot(snapshot, self.graph.latest_solid, [], [], feature_graph=self.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        updated = operands_for(reopened, self.ids)
        after = intersect_trimmed_faces(*(item.face for item in updated))
        result = restore_generic_trim_branches(after[::-1], updated, encoded)
        self.assertEqual(spans(result), spans(ordered))
        self.assertEqual(sorted(round(edge.length) for edge in result), [3, 4, 10])

    def test_refuses_real_trim_change_even_when_branch_count_and_types_are_unchanged(self):
        witnesses, _ = pin_generic_trim_endpoints(self.pieces, self.operands)
        _, altered = solids(hole_bottom=3.4, hole_top=6.3)
        new_plate = frozen(self.steps[1].name, altered, identifier=self.ids[1])
        new_graph = FeatureGraph([self.steps[0], new_plate])
        prepared = operands_for(new_graph, self.ids)
        after = intersect_trimmed_faces(*(item.face for item in prepared))
        self.assertEqual([edge.geom_type for edge in after], [edge.geom_type for edge in self.pieces])
        with self.assertRaises((ValueError, RuntimeError)):
            restore_generic_trim_branches(after, prepared, witnesses)
        intact = restore_generic_trim_branches(self.pieces, self.operands, witnesses)
        self.assertEqual(sorted(round(edge.length) for edge in intact), [3, 4, 10])

    def test_wrong_operand_and_unpinned_references_are_rejected(self):
        witnesses, _ = pin_generic_trim_endpoints(self.pieces, self.operands)
        refs = tuple(item.reference for item in self.operands)
        wrong = deepcopy(witnesses)
        wrong[0][0]['operand'] = 1 - wrong[0][0]['operand']
        with self.assertRaises(ValueError):
            validate_generic_trim_endpoints(wrong, refs)
        wrong = deepcopy(witnesses)
        wrong[0][0]['edge']['track_survivors'] = True
        with self.assertRaises(ValueError):
            validate_generic_trim_endpoints(wrong, refs)

    def test_scoped_link_archive_and_mirrored_equal_length_rails_never_substitute(self):
        plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
        sketch = Feature.create('Ветви пересечения', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([*self.steps, plane, sketch])

        def selections(operands, ids):
            values = []
            for item, identifier in zip(operands, ids, strict=True):
                index = next(i for i, face in enumerate(item.body.faces()) if face.is_same(item.face))
                values.extend((identifier, item.body, item.body_names, index))
            return values

        link, geometry = make_face_pair_intersection(*selections(operands_for(graph, self.ids), self.ids))
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        self.assertEqual(len(link[GENERIC_TRIM_ENDPOINTS]), 3)
        with self.assertRaisesRegex(ValueError, 'directed'):
            validate_surface_projection({k: v for k, v in link.items() if k != GENERIC_TRIM_ENDPOINTS})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        expected_keys = tuple(key for key, _ in geometry.edges)
        expected = spans([edge for _, edge in geometry.edges])
        original_plate = deepcopy(self.steps[1].parameters)

        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Ветви.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as zipped:
                content = {name: zipped.read(name) for name in zipped.namelist()}
            meta = json.loads(content['manifest.json'])
            self.assertEqual(meta['version'], GENERIC_TRIM_SECTION_ARCHIVE)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(loaded, sketch.id))
            shown = loaded.results[sketch.id].linked_edges
            self.assertEqual(tuple(key for key, _ in shown), expected_keys)
            self.assertEqual(spans([edge for _, edge in shown]), expected)
            lowered = Path(work) / 'Прежний архив.fcad'
            content['manifest.json'] = json.dumps({**meta, 'version': 871})
            with ZipFile(lowered, 'w') as archive:
                for name, data in content.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(lowered, include_feature_graph=True)

            _, mirror = solids(opposite=True)
            loaded.edit(self.ids[1], parameters={'brep': encode_body(mirror)})
            mirror_owners = operands_for(loaded, self.ids)
            fresh_link, fresh = make_face_pair_intersection(*selections(mirror_owners, self.ids))
            self.assertEqual(fresh_link['direction_mode'], TRACKED_GENERIC_TRIM)
            self.assertEqual(sorted(round(edge.length) for _, edge in fresh.edges), [3, 4, 10])
            self.assertEqual(sorted(round(edge.center().X) for _, edge in fresh.edges), [-2, -2, 2])
            self.assertEqual(lost_projections(loaded, sketch.id)[0].identifier, link['id'])
            self.assertEqual(spans([edge for _, edge in loaded.results[sketch.id].linked_edges]), expected)
            save_snapshot(snapshot, loaded.latest_solid, [], [], feature_graph=loaded)
            lost = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(lost_projections(lost, sketch.id)[0].identifier, link['id'])
            lost.edit(self.ids[1], parameters=original_plate)
            self.assertFalse(lost_projections(lost, sketch.id))
            recovered = lost.results[sketch.id].linked_edges
            self.assertEqual(tuple(key for key, _ in recovered), expected_keys)
            self.assertEqual(spans([edge for _, edge in recovered]), expected)

    def test_pipe_on_original_short_rail_blocks_through_mirror_and_reopens_then_restores(self):
        from UI.model.sketch_pipe import pipe_input_edges, section_pipe_paths
        from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_LOST

        plane = Feature.create('Плоскость эскиза', 'datum_plane', {})
        sketch = Feature.create('Связанные оси труб', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([*self.steps, plane, sketch])
        selectors = []
        for operand, identifier in zip(operands_for(graph, self.ids), self.ids, strict=True):
            i = next(i for i, face in enumerate(operand.body.faces()) if face.is_same(operand.face))
            selectors.extend((identifier, operand.body, operand.body_names, i))
        link, geometry = make_face_pair_intersection(*selectors)
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        live = graph.results[sketch.id]
        guide = next((name, edge) for name, edge in geometry.edges if abs(edge.length - 3.) < 1.e-6)
        reference = (sketch.id, 'derived:' + guide[0])
        self.assertEqual(section_pipe_paths(sketch.id, live, {reference}), ((reference,),))
        pipe = Feature.create('Труба на исходной короткой ветви', 'pipe', {'path': [list(reference)], 'size': .2},
                              sketch.id)
        graph = graph.inserting(len(graph.features), [pipe])
        old_id = graph.body_names[pipe.id]

        def check_live(scene):
            self.assertFalse(lost_projections(scene, sketch.id))
            path, = pipe_input_edges(pipe.parameters, scene.results, scene.body_names)
            self.assertLess((path.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)
            positions = sorted(round(path.position_at(t).Z) for t in (0., 1.))
            self.assertEqual(positions, [0, 3])
            self.assertTrue(scene.results[pipe.id].is_valid)
            self.assertEqual(scene.body_names[pipe.id], old_id)

        def check_lost(scene):
            row, = lost_projections(scene, sketch.id)
            self.assertFalse(row.can_relink)
            self.assertEqual(row.issue, GENERIC_TRIM_LOST)
            self.assertNotIn(pipe.id, scene.results)
            self.assertIn('linked intersection curve', scene.blocked[pipe.id])
            cached = dict(scene.results[sketch.id].linked_edges)[guide[0]]
            self.assertLess((cached.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)

        check_live(graph)
        _, mirror = solids(opposite=True)
        graph.edit(self.ids[1], parameters={'brep': encode_body(mirror)})
        check_lost(graph)
        # There is a mathematically valid equal-length path at the other rail.
        mirrored = intersect_trimmed_faces(*(item.face for item in operands_for(graph, self.ids)))
        wrong = next(edge for edge in mirrored if abs(edge.length - 3.) < 1.e-6)
        self.assertLess((wrong.position_at(.5) - cad.Vector(-2., 0., 1.5)).length, 2.e-6)
        with TemporaryDirectory() as work:
            fn = Path(work) / 'Временно потерянная труба.fcad'
            save_snapshot(fn, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(fn, include_feature_graph=True)[-1]
        check_lost(opened)
        opened.edit(self.ids[1], parameters=self.steps[1].parameters)
        check_live(opened)
