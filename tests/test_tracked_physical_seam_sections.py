"""Actual revolution sections crossing the original periodic trim seam."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_links import LinkedSketchGeometry
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_intersections import intersect_trimmed_faces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS, SectionOperand, resolve_tracked_trim_previews
from UI.model.tracked_physical_seam_sections import (
    TRACKED_PHYSICAL_SEAM_ARCHIVE, TRACKED_PHYSICAL_SEAM_SECTION, PHYSICAL_SEAM_JOINS,
    tracked_physical_seam_geometry, resolve_seam_chain_previews,
)
from test_elliptic_spline_projection_links import rewrite_manifest
from test_tracked_generic_trim_sections import frozen
from test_planar_patch_surface import _brep
from test_tracked_physical_open_sections import endpoints


def revolved_body():
    curved = cad.Edge.make_bezier((3., 0., 0.), (5., 0., 2.), (4., 0., 6.), weights=[1., 1.4, 1.])
    a, b = curved.position_at(0.), curved.position_at(1.)
    wire = cad.Wire([curved, cad.Edge.make_line(b, (0., 0., 6.)),
                     cad.Edge.make_line((0., 0., 6.), (0., 0., 0.)),
                     cad.Edge.make_line((0., 0., 0.), a)])
    return cad.revolve(cad.Face(wire), cad.Axis.Z, 360.).solids()[0]


def plate(y0=-2., y1=2.):
    return cad.Solid.make_box(5., y1-y0, .4, cad.Plane(origin=(1., y0, 2.4)))


def setup_graph():
    source = frozen('Исходная поверхность вращения', revolved_body())
    target = frozen('Плита вдоль периодического шва', plate())
    support = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Пространственная дуга через шов', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([source, target, support, sketch]), source, target, sketch


def select(graph, source, target, z=2.4):
    a, b = graph.results[source.id], graph.results[target.id]
    first, = (i for i, face in enumerate(a.faces()) if face.geom_type == cad.GeomType.REVOLUTION)
    second, = (i for i, face in enumerate(b.faces()) if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - z) < 1.e-7)
    return source.id, a, graph.body_names[source.id], first, target.id, b, graph.body_names[target.id], second


def actual_operands(graph, source, target, link, z=2.4):
    a = select(graph, source, target, z)
    return (SectionOperand(link['source_face'], a[1], a[2], a[1].faces()[a[3]]),
            SectionOperand(link['target_face'], a[5], a[6], a[5].faces()[a[7]]))


class TrackedPhysicalSeamSectionTest(TestCase):
    def test_native_chain_has_two_physical_terminal_edges_and_one_original_seam(self):
        graph, source, target, sketch = setup_graph()
        before = tuple(_brep(graph.results[key.id]) for key in (source, target))
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['BSPLINE', 'BSPLINE']}])
        self.assertEqual(tuple(key for key, _ in geometry.edges), (f"{link['id']}:section:1:1", f"{link['id']}:section:1:2"))
        owners, = link[GENERIC_TRIM_ENDPOINTS]
        first, last = owners
        self.assertEqual(first['operand'], 1)
        self.assertEqual(last['operand'], 1)
        self.assertNotEqual(first['edge'], last['edge'])
        seam, = link[PHYSICAL_SEAM_JOINS][0]
        self.assertEqual(seam['operand'], 0)
        self.assertFalse(seam['edge']['track_survivors'])
        self.assertEqual(seam['edge']['feature_id'], source.id)
        a, b = (edge for _, edge in geometry.edges)
        self.assertLess((a.position_at(1.) - b.position_at(0.)).length, 2.e-6)
        self.assertGreater(a.tangent_at(1.).dot(b.tangent_at(0.)), 1. - 1.e-6)
        operands = actual_operands(graph, source, target, link)
        native_seam, = (edge for edge in operands[0].face.edges()
                        if BRep_Tool.IsClosed_s(edge.wrapped, operands[0].face.wrapped))
        self.assertLess(native_seam.distance_to(cad.Vertex(*a.position_at(1.))), 2.e-6)
        pieces = intersect_trimmed_faces(*(item.face for item in operands))
        replay = tracked_physical_seam_geometry(link, pieces[::-1], operands, creating=False)
        self.assertEqual(endpoints(replay), endpoints(geometry))
        self.assertEqual(tuple(_brep(graph.results[key.id]) for key in (source, target)), before)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        markers, = resolve_tracked_trim_previews(graph, link, geometry)
        for (point, (donor,)), actual in zip(markers, (a.position_at(0.), b.position_at(1.)), strict=True):
            self.assertLess((point - actual).length, 2.e-7)
            self.assertLess(donor.distance_to(cad.Vertex(*point)), 2.e-6)
        (_, joins), = resolve_seam_chain_previews(graph, link, geometry, include_joins=True)
        (join, (owner,)), = joins
        self.assertTrue(owner.is_same(native_seam))
        self.assertLess((join - a.position_at(1.)).length, 2.e-7)

    def test_roundtrip_keeps_named_seam_pieces_and_real_trim_change_refuses(self):
        graph, source, target, sketch = setup_graph()
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        expected = endpoints(geometry)
        with TemporaryDirectory() as work:
            snapshot, older = (Path(work, name) for name in ('seam.fcad', 'older.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as package:
                self.assertEqual(json.loads(package.read('manifest.json'))['version'], TRACKED_PHYSICAL_SEAM_ARCHIVE)
            rewrite_manifest(snapshot, older, lambda manifest: manifest.update(version=886))
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(older, include_feature_graph=True)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(loaded, sketch.id))
            self.assertEqual(endpoints(LinkedSketchGeometry(tuple(loaded.results[sketch.id].linked_edges), (), spatial=True)), expected)
            loaded.edit(target.id, parameters={'brep': encode_body(plate(-1.6, 2.))})
            row, = lost_projections(loaded, sketch.id)
            self.assertFalse(row.can_relink)
            self.assertEqual(row.identifier, link['id'])
            self.assertEqual(endpoints(LinkedSketchGeometry(tuple(loaded.results[sketch.id].linked_edges), (), spatial=True)), expected)
            loaded.edit(target.id, parameters=deepcopy(target.parameters))
            self.assertFalse(lost_projections(loaded, sketch.id))

    def test_seam_record_cannot_be_substituted_or_faked_from_a_terminal(self):
        graph, source, target, _ = setup_graph()
        link, geometry = make_face_pair_intersection(*select(graph, source, target))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
        for corrupt in (
                lambda recipe: recipe.pop(PHYSICAL_SEAM_JOINS),
                lambda recipe: recipe[PHYSICAL_SEAM_JOINS][0].clear(),
                lambda recipe: recipe[PHYSICAL_SEAM_JOINS][0].append(recipe[PHYSICAL_SEAM_JOINS][0][0]),
                lambda recipe: recipe[PHYSICAL_SEAM_JOINS][0][0]['edge'].update(track_survivors=True),
                lambda recipe: recipe[PHYSICAL_SEAM_JOINS][0].__setitem__(0, recipe[GENERIC_TRIM_ENDPOINTS][0][0])):
            altered = deepcopy(link)
            corrupt(altered)
            with self.assertRaises(ValueError):
                validate_surface_projection(altered)
        operands = actual_operands(graph, source, target, link)
        a, b = (edge for _, edge in geometry.edges)
        with self.assertRaises(ValueError):
            tracked_physical_seam_geometry(link, (a.reversed(), b), operands, creating=False)
        with self.assertRaises(ValueError):
            tracked_physical_seam_geometry(link, (a, b.moved(cad.Pos(0., .3, 0.))), operands, creating=False)

    def test_actual_late_plate_translation_retains_periodic_join_and_moves_two_pieces(self):
        graph, source, target, sketch = setup_graph()
        move = Feature.create('Положение исходной плиты', 'move',
                              {'translation': [0., 0., .1], 'body_targets': [graph.body_names[target.id][0]]}, target.id)
        graph = graph.inserting(2, [move])
        link, geometry = make_face_pair_intersection(*select(graph, source, move, z=2.5))
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
        self.assertFalse(lost_projections(graph, sketch.id))
        live = graph.results[sketch.id].linked_edges
        self.assertEqual(tuple(key for key, _ in live), tuple(key for key, _ in geometry.edges))
        saved = graph.feature_step(sketch.id).parameters['links'][0]
        self.assertEqual(saved[PHYSICAL_SEAM_JOINS], link[PHYSICAL_SEAM_JOINS])
        self.assertEqual(saved[GENERIC_TRIM_ENDPOINTS], link[GENERIC_TRIM_ENDPOINTS])
        self.assertTrue(all(abs(edge.center().Z - 2.8) < 1.e-7 for _, edge in live))
        self.assertLess((live[0][1].position_at(1.) - live[1][1].position_at(0.)).length, 2.e-6)
