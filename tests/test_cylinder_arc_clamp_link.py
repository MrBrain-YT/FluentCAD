"""Directed angular witnesses survive model replay and reject donor substitutions."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.cylinder_arc_clamp_link import (
    CYLINDER_ARC_CLAMP_ARCHIVE, CYLINDER_ARC_CLAMP_MODE, CYLINDER_ARC_CLAMP_WITNESS,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.native_section_owner_references import donor_index, pin_edge, reference_kind
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_trimmed_round_closest import CYLINDER_PATCH_CIRCLE_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot


def source_args(first, last):
    points = {}
    for key, angle in (('a', first), ('b', last), ('mid', (first + last) * .5)):
        angle = math.radians(angle)
        points[key] = [7. * math.cos(angle), 7. * math.sin(angle)]
    return {'points': points, 'entities': [{'type': 'arc', 'points': ['a', 'b', 'mid']}]}


def design(first=-40., last=65.):
    body = cad.Solid.make_cylinder(5., 8., angle=120.)
    stock = Feature.create('Цилиндрический сектор', 'frozen_body', {'brep': encode_body(body)})
    plane = Feature.create('Источник выше торца', 'datum_plane', {'origin': [0., 0., 10.]})
    source = Feature.create('Исходная дуга', 'planar_sketch', source_args(first, last), plane.id)
    receiver = Feature.create('Проекция на сектор', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, receiver])
    target = graph.results[stock.id]
    i = next(i for i, face in enumerate(target.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    key, _ = named_surface_projection_curves(graph.results[source.id])[0]
    link, geometry = make_surface_projection(source.id, graph.results[source.id], key, stock.id, target,
                                             i, graph.body_names[stock.id], closest=True)
    graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
    return graph, stock, source, receiver, link, geometry


class CylinderArcClampLinkTest(TestCase):
    def test_archive_replay_keeps_directed_end_and_same_arc_name_after_source_edit(self):
        graph, stock, source, receiver, link, geometry = design()
        self.assertEqual(link['direction_mode'], CYLINDER_ARC_CLAMP_MODE)
        witness = link[CYLINDER_ARC_CLAMP_WITNESS]
        self.assertEqual(witness['angular_ends'], ['lower', None])
        self.assertEqual(witness['axial_rim'], 'upper')
        self.assertEqual({key: reference_kind(ref) for key, ref in witness['donors'].items()},
                         {'angle-lower': 'LINE', 'rim-upper': 'CIRCLE'})
        self.assertTrue(all(ref['body_id'] == link['target_face']['body_id']
                            for ref in witness['donors'].values()))
        name, initial = geometry.edges[0]
        self.assertEqual(name, f"{link['id']}:section:1:1")
        self.assertLess((initial.position_at(0.) - cad.Vector(5., 0., 8.)).length, 2.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Проекция дуги.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as zipped:
                content = {n: zipped.read(n) for n in zipped.namelist()}
            meta = json.loads(content['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_ARC_CLAMP_ARCHIVE)
            modified = Path(work) / 'Прежняя версия.fcad'
            content['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_ARC_CLAMP_ARCHIVE - 1})
            with ZipFile(modified, 'w') as archive:
                for n, data in content.items():
                    archive.writestr(n, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(modified, include_feature_graph=True)
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assertFalse(lost_projections(opened, receiver.id))
        opened.edit(source.id, parameters=source_args(-35., 79.))
        key, current = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(key, name)
        self.assertAlmostEqual(current.length, 5. * math.radians(79.), places=7)
        self.assertLess((current.position_at(0.) - initial.position_at(0.)).length, 2.e-7)
        opened.edit(source.id, parameters=source_args(60., 170.))
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertFalse(row.can_relink)
        key, kept = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(key, name)
        self.assertAlmostEqual(kept.length, current.length, places=7)
        # Now the ray bisecting the missing sector is crossed, independently
        # of the earlier change in directed end-role.
        opened.edit(source.id, parameters=source_args(60., 270.))
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'ambiguous between'):
            rebuild_surface_projection(link, opened.results[source.id], opened.results[stock.id],
                                       opened.body_names[stock.id])
        opened.edit(source.id, parameters=source_args(-25., 70.))
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_pipe_cannot_use_last_displayed_arc_while_original_trim_is_lost(self):
        graph, _, source, receiver, _, geometry = design()
        name, initial = geometry.edges[0]
        pipe = Feature.create('Труба по ближайшей дуге', 'pipe', {
            'path': [[receiver.id, 'derived:' + name]], 'size': .2,
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        identity = graph.body_names[pipe.id]
        path, = pipe_input_edges(pipe.parameters, graph.results, graph.body_names)
        self.assertAlmostEqual(path.length, initial.length, places=7)
        graph.edit(source.id, parameters=source_args(60., 170.))
        self.assertIn(name, graph.results[receiver.id].unresolved_section_curves)
        self.assertNotIn(pipe.id, graph.results)
        self.assertIn(pipe.id, graph.blocked)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Потерянная дуга.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertIn(name, opened.results[receiver.id].unresolved_section_curves)
        self.assertNotIn(pipe.id, opened.results)
        opened.edit(source.id, parameters=source_args(-35., 71.))
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.body_names[pipe.id], identity)
        restored, = pipe_input_edges(pipe.parameters, opened.results, opened.body_names)
        self.assertAlmostEqual(restored.length, 5. * math.radians(71.), places=7)
        self.assertLess((restored.position_at(0.) - initial.position_at(0.)).length, 2.e-7)

    def test_well_formed_same_face_but_opposite_physical_generator_cannot_substitute(self):
        graph, stock, source, _, link, _ = design()
        wrong = deepcopy(link)
        target, names = graph.results[stock.id], graph.body_names[stock.id]
        face = next(face for face in target.faces() if face.geom_type == cad.GeomType.CYLINDER)
        old = wrong[CYLINDER_ARC_CLAMP_WITNESS]['donors']['angle-lower']
        previous = target.edges()[donor_index(old, target, names)]
        alternative, = [edge for edge in face.edges()
                        if edge.geom_type == cad.GeomType.LINE and not edge.is_same(previous)]
        wrong[CYLINDER_ARC_CLAMP_WITNESS]['donors']['angle-lower'] = pin_edge(
            alternative, link['target_face'], target, names)
        validate_surface_projection(wrong)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original cylindrical trim edges'):
            rebuild_surface_projection(wrong, graph.results[source.id], target, names)

    def test_contained_project_does_not_promote_legacy_mode_and_strict_recipe_shape(self):
        _, _, _, _, native, _ = design(15., 86.)
        self.assertEqual(native['direction_mode'], CYLINDER_PATCH_CIRCLE_CLOSEST)
        self.assertNotIn(CYLINDER_ARC_CLAMP_WITNESS, native)
        _, _, _, _, link, _ = design()
        wrong = deepcopy(link)
        wrong[CYLINDER_ARC_CLAMP_WITNESS]['donors'].pop('rim-upper')
        with self.assertRaisesRegex(ValueError, 'original directed sector trim'):
            validate_surface_projection(wrong)
        wrong = deepcopy(link)
        wrong['direction_mode'] = CYLINDER_PATCH_CIRCLE_CLOSEST
        with self.assertRaisesRegex(ValueError, 'Only a pinned cylindrical arc'):
            validate_surface_projection(wrong)
        wrong = deepcopy(link)
        wrong[CYLINDER_ARC_CLAMP_WITNESS]['donors']['angle-lower']['body_id'] = 'another-body'
        with self.assertRaisesRegex(ValueError, 'named face body'):
            validate_surface_projection(wrong)
