"""Physical pinning of two separate crossings of one closed conic opening."""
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
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import (
    GENERIC_ROUND_OPENING_WITNESSES, GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_LOST,
    ROUND_OPENING_TRIM_SECTION_ARCHIVE, MULTI_OPENING_TRIM_SECTION_ARCHIVE,
    TRACKED_GENERIC_TRIM, resolve_tracked_trim_previews, tracked_round_opening_descriptions,
)
from test_generic_section_branch_owners import vertical_wire
from test_tracked_generic_trim_sections import frozen
from test_tracked_multi_opening_trim_sections import selectors


def plate(openings):
    wires = []
    for x, z, major, minor in openings:
        frame = cad.Plane(origin=(x, 0., z), x_dir=(1., 0., 0.), z_dir=(0., -1., 0.))
        edge = (cad.Edge.make_circle(major, plane=frame) if major == minor
                else cad.Edge.make_ellipse(major, minor, plane=frame))
        wires.append(cad.Wire([edge]))
    face = cad.Face(vertical_wire(-4., 4., -1., 11.), tuple(wires))
    return cad.Solid.extrude(face, (0., .5, 0.))


OPENINGS = ((2., 2., .45, .45), (-2., 5., .63, .37), (2., 7., .55, .28))


def design(openings=OPENINGS, reverse=False):
    cylinder = frozen('Исходный цилиндр', cad.Solid.make_cylinder(2., 10.).rotate(cad.Axis.Z, 37.))
    sheet = frozen('Пластина с круглыми и эллиптическими окнами', plate(openings))
    datum = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Пересечение сквозь окна', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([cylinder, sheet, datum, sketch])
    link, geometry = make_face_pair_intersection(*selectors(graph, cylinder, sheet, reverse=reverse))
    graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
    return graph, cylinder, sheet, sketch, link, geometry


class TrackedRoundPlateOpeningTest(TestCase):
    def test_exact_circle_and_ellipse_ends_use_one_donor_each_and_two_distinct_addresses(self):
        for count, reverse in ((1, False), (2, True), (3, False)):
            with self.subTest(count=count, reverse=reverse):
                graph, _, _, sketch, link, geometry = design(OPENINGS[:count], reverse)
                self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
                self.assertEqual(len(geometry.edges), count + 2)
                pairs = link[GENERIC_ROUND_OPENING_WITNESSES]
                self.assertEqual(len(pairs), count)
                verified = resolve_tracked_trim_previews(graph, link, geometry)
                for number, (a, b) in enumerate(pairs, 1):
                    first, last = (link[GENERIC_TRIM_ENDPOINTS][branch][t] for branch, t in (a, b))
                    self.assertEqual(first, last)
                    desc = tracked_round_opening_descriptions(link, a[0]+1)[a[1]]
                    self.assertEqual(desc, tracked_round_opening_descriptions(link, b[0]+1)[b[1]])
                    self.assertEqual(desc[0], number)
                    p, (edge,) = verified[a[0]][a[1]]
                    q, (same,) = verified[b[0]][b[1]]
                    self.assertTrue(edge.is_same(same))
                    self.assertTrue(edge.is_closed)
                    self.assertGreater((p-q).length, .2)
                    self.assertAlmostEqual(p.X, q.X, places=7)
                    self.assertAlmostEqual(p.Y, q.Y, places=7)
                    self.assertLess(edge.distance_to(cad.Vertex(*p)), 2.e-7)
                    self.assertLess(edge.distance_to(cad.Vertex(*q)), 2.e-7)
                    relevant, = [(x,z,major,minor) for x,z,major,minor in OPENINGS[:count]
                                 if abs(p.X-x) < 1.e-7 and abs((p.Z + q.Z)/2.-z) < 1.e-7]
                    self.assertAlmostEqual(abs(p.Z-q.Z), 2.*relevant[3], places=7)
                with TemporaryDirectory() as work:
                    snapshot = Path(work) / 'Круглые окна.fcad'
                    save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    self.assertFalse(lost_projections(opened, sketch.id))
                    saved_link = opened.feature_step(sketch.id).parameters['links'][0]
                    self.assertEqual(saved_link[GENERIC_ROUND_OPENING_WITNESSES], pairs)
                    for index in range(1,len(geometry.edges)+1):
                        self.assertEqual(tracked_round_opening_descriptions(saved_link,index),
                                         tracked_round_opening_descriptions(link,index))
                    with ZipFile(snapshot) as zipped:
                        data = {filename:zipped.read(filename) for filename in zipped.namelist()}
                    manifest = json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'], ROUND_OPENING_TRIM_SECTION_ARCHIVE)
                    data['manifest.json'] = json.dumps({**manifest, 'version': MULTI_OPENING_TRIM_SECTION_ARCHIVE})
                    old = Path(work) / 'Старый заголовок.fcad'
                    with ZipFile(old, 'w') as archive:
                        for name, value in data.items():
                            archive.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'projection archive data'):
                        load_snapshot(old, include_feature_graph=True)

    def test_mirrored_hole_stops_selected_pipe_and_rejects_tampered_pair(self):
        graph, _, sheet, sketch, link, geometry = design()
        original = deepcopy(sheet.parameters)
        pair, = [(name, edge) for name, edge in geometry.edges if edge.center().X > 0 and 4. < edge.center().Z < 5.]
        pipe = Feature.create('Труба между окнами', 'pipe', {'path': [[sketch.id, 'derived:' + pair[0]]],
                                                            'size': .15}, sketch.id)
        graph = graph.inserting(len(graph.features), [pipe])
        self.assertTrue(graph.results[pipe.id].is_valid)
        graph.edit(sheet.id, parameters={'brep':encode_body(plate(tuple((-x,z,major,minor) for x,z,major,minor in OPENINGS)))})
        self.assertEqual(lost_projections(graph, sketch.id)[0].issue, GENERIC_TRIM_LOST)
        self.assertNotIn(pipe.id, graph.results)
        graph.edit(sheet.id, parameters=original)
        self.assertFalse(lost_projections(graph, sketch.id))
        self.assertTrue(graph.results[pipe.id].is_valid)
        bad = deepcopy(link)
        bad[GENERIC_ROUND_OPENING_WITNESSES][0][1] = bad[GENERIC_ROUND_OPENING_WITNESSES][1][0]
        with self.assertRaises(ValueError):
            validate_surface_projection(bad)

    def test_one_large_round_opening_cutting_two_rails_is_not_attached_as_one_generator(self):
        graph, _, _, sketch, link, geometry = design(((0., 5., 2.8, 2.8),))
        self.assertEqual(len(geometry.edges), 4)
        self.assertNotEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        self.assertNotIn(GENERIC_ROUND_OPENING_WITNESSES, link)
        self.assertFalse(lost_projections(graph, sketch.id))
