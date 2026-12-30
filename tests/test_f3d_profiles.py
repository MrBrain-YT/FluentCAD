"""Synthetic OCCT selections and a generated desktop segment, without fixtures."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from test_f3d_cadir import circle, line, operations, outline, pad, plane, read, sketch
from UI.model.f3d_compile import compile_history
from UI.model.f3d_profiles import replace_profile
from UI.model.f3d_profiles_regions import selected_groups
from UI.model.f3d_records import Design
from UI.model.f3d_sketch import _AXIS, _CONTROL, _POLYGON, _SPLINE, _VERTEX
from UI.model.f3d_timeline import _Reader, _SEGMENT, _timeline, verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.fusion_history import history_plan


_XY = tuple(map(cad.Vector, ((1, 0, 0), (0, 1, 0), (0, 0, 1))))
_STREAMS = tuple(_SEGMENT + part + 'Stream.dat' for part in ('Meta', 'Bulk'))


def ellipse(center, rotation=0):
    return dict(type='ellipse', center=center, radius_x=4, radius_y=2, rotation=rotation)


def _graph(entities, choose, **kwargs):
    base = plane()
    profile = sketch(base, entities, **kwargs)
    solved = FeatureGraph([base, profile]).results[profile.id]
    selection = [dict(profile_index=i) for i in choose(solved.profiles)]
    return FeatureGraph([base, profile, pad(profile, 5, profiles=selection)])


def _groups(graph):
    _, profile, body = graph.features
    step = history_plan(graph)['steps'][1]
    return selected_groups(graph.results[profile.id], step, body.parameters,
                           range(len(step['curves'])), _XY)


class RegionTest(unittest.TestCase):
    def test_reflected_rectangle_traverses_the_written_edges_backwards(self):
        support = plane(normal=(0, 0, -1))
        profile = Feature.create('Box outline', 'rectangle_sketch', dict(width=16, height=8), support.id)
        graph = FeatureGraph([support, profile, pad(profile, 5)])
        group, = _groups(graph)
        self.assertEqual([(u.tag, u.reverse) for u in group.loops[0]],
                         [(3, True), (2, True), (1, True), (0, True)])

    def test_union_retains_atomic_faces_and_removes_shared_divider(self):
        graph = _graph([outline(0), line([6, -2], [6, 12]), circle([9, 5], 1)],
                       lambda faces: [i for i, face in enumerate(faces) if face.area > 5])
        group, = _groups(graph)
        self.assertEqual(len(group.atomic), 2)
        outer, hole = group.loops
        self.assertEqual(Counter(u.tag for u in outer), Counter([0, 0, 1, 2, 2, 3]))
        self.assertEqual([(u.tag, u.reverse) for u in hole], [(5, True)])
        dividers = [u for cell in group.atomic for ring in cell for u in ring if u.tag == 4]
        self.assertCountEqual([(u.part, u.count, u.reverse) for u in dividers],
                              [(2, 3, True), (2, 3, False)])

    def test_disconnected_cells_keep_pick_order_and_do_not_fill_the_middle(self):
        graph = _graph([circle([0, 0], 5), line([-3, -9], [-3, 9]), line([3, -9], [3, 9])],
                       lambda faces: sorted((i for i, f in enumerate(faces) if abs(f.center().X) > 1),
                                            key=lambda i: faces[i].center().X))
        left, right = _groups(graph)
        self.assertFalse(left.atomic or right.atomic)
        self.assertEqual([{u.tag for u in g.loops[0]} for g in (left, right)], [{0, 1}, {0, 2}])
        self.assertEqual([(u.part, u.count) for g in (left, right)
                          for u in g.loops[0] if u.tag == 0], [(3, 4), (1, 4)])

    def test_ellipse_seam_and_true_intersections(self):
        for angle in (0, 33):
            with self.subTest(angle=angle):
                graph = _graph([outline(0), ellipse([6, 0], angle)], lambda faces: [2, 0, 1])
                group, = _groups(graph)
                self.assertEqual([len(cell) for cell in group.atomic], [1, 1, 1])
                self.assertEqual(sorted(len(cell[0]) for cell in group.atomic), [2, 2, 6])
                outer, = group.loops
                self.assertEqual(len(outer), 6)
                self.assertEqual({(u.part, u.count) for u in outer if u.tag == 0}, {(1, 3), (3, 3)})
                arc, = [u for u in outer if u.tag == 4]
                self.assertEqual((arc.count, arc.reverse), (2, True))
                self.assertEqual({u.part for c in group.atomic for u in c[0] if u.tag == 4}, {1, 2})

    def test_clipped_bezier_is_selected_by_parameter_span(self):
        entities = [dict(type='spline', points=[[0, 0], [2, 8], [5, 8], [8, 0]]),
                    line([8, 0], [0, 0]), line([4, -1], [4, 10])]
        graph = _graph(entities, lambda faces: [i for i, f in enumerate(faces) if f.center().X > 4])
        group, = _groups(graph)
        ring, = group.loops
        self.assertEqual({u.tag: (u.part, u.count) for u in ring},
                         {0: (2, 2), 1: (1, 2), 2: (2, 3)})


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class NativeProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        cls.placeholder = cls.folder / 'source.f3d'
        base = plane()
        profile = sketch(base, [outline(-50)])
        graph = FeatureGraph([base, profile, pad(profile, 5)])
        compile_history(graph, history_plan(graph), [f.name for f in graph.features],
                        graph.latest_solid.solids(), cls.placeholder, False)

    def setUp(self):
        with ZipFile(self.placeholder) as archive:
            self.doc = Design(*(archive.read(key) for key in _STREAMS))

    def replace(self, graph):
        plan = history_plan(graph)
        previous = deepcopy(plan)
        timeline = _timeline(self.doc.rows, self.doc.roots)
        result = replace_profile(self.doc, graph, plan, 0)[graph.latest_solid_id]
        self.assertEqual(plan, previous)
        streams = dict(zip(_STREAMS, self.doc.serialize(), strict=True))
        restored = Design(*streams.values())
        self.assertEqual(timeline, _timeline(restored.rows, restored.roots))
        target = self.folder / (self._testMethodName + '.f3d')
        with ZipFile(self.placeholder) as archive, ZipFile(target, 'x') as out:
            for info in archive.infolist():
                key = info.filename
                out.writestr(info, streams[key] if key in streams else archive.read(info))
        self.assertEqual(verify_timeline(target, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        _convert(self.folder, target.name, target.with_suffix('.cadir').name, False)
        return result, read(target.with_suffix('.cadir'))

    def test_native_spline_arc_hole_and_shared_endpoints(self):
        entities = [line('a', 'b', 'c', 'd', 'a'),
                    dict(type='spline', points=[[1, 4], [2, 6], [4, 6], [5, 4]]),
                    dict(type='arc', points=[[1, 4], [5, 4], [3, 2]]), circle([9, 4], 1)]
        graph = _graph(entities, lambda fs: [i for i, f in enumerate(fs) if len(f.wires()) == 3],
                       points=dict(a=[0, 0], b=[13, 0], c=[13, 9], d=[0, 9]),
                       constraints=[dict(kind='horizontal', entities=[['a', 'b']]),
                                    dict(kind='perpendicular', entities=[['a', 'b'], ['b', 'c']])])
        result, document = self.replace(graph)
        self.assertEqual(len(result.curve_tags), 7)
        self.assertEqual(result.body_key, 10)
        self.assertEqual(len(result.sides), 7)
        self.assertEqual(set(u.tag for u in result.sides), set(result.curve_tags))
        self.assertEqual(sorted(map(len, result.groups[0].loops)), [1, 2, 4])
        classes = Counter(g for g, _ in self.doc.rows.values())
        self.assertEqual([classes[k] for k in (_SPLINE, _CONTROL, _POLYGON, _VERTEX)], [1, 3, 1, 11])
        design = document['design']
        self.assertEqual({c['relation']['kind'] for c in design['sketch_constraints']},
                         {'horizontal', 'perpendicular'})
        spline, = [e for e in design['sketch_entities'] if e['definition']['value']['kind'] == 'nurbs']
        data = spline['definition']['value']['value']
        self.assertEqual((data['degree'], data['knots']), (3, [0]*4 + [1]*4))
        self.assertEqual(len(data['poles']['points']), 4)
        pole_roles = [r for e in design['sketch_entities'] for r in e['roles']
                      if r['of'] == spline['id'] and r['role']['kind'] == 'pole']
        self.assertEqual(len(pole_roles), 4)
        pick, = operations(document)[-1]['value']['profile']['picks']['value']
        holes = pick['target']['value']['region']['holes']
        self.assertEqual(sorted(map(len, holes)), [1, 2])
        self.assertIn(spline['id'], [u['entity'] for hole in holes for u in hole])

    def test_serialized_multi_selection_and_ellipse(self):
        graph = _graph([outline(3), ellipse([9, 0], 25)], lambda faces: [2, 0, 1])
        result, document = self.replace(graph)
        self.assertEqual(sum(g == _AXIS for g, _ in self.doc.rows.values()), 2)
        profile, = [data for guid, data in self.doc.rows.values() if guid.startswith('0D57BD2F-')]
        reader = _Reader(profile, 17)

        def ring():
            self.assertEqual(reader.uint(), 1)
            entries = [unpack('<IQQIIIQ', reader.take(40)) for _ in range(reader.uint())]
            self.assertEqual(reader.uint(1), 1)
            return entries

        self.assertEqual(reader.uint(), 1)
        boundary = ring()
        self.assertEqual([e[1] for e in boundary], [u.tag for u in result.sides])
        self.assertEqual(reader.uint(), 3)
        self.assertEqual(sorted(len(ring()) for _ in range(3)), [2, 2, 6])
        reader.end()
        extrusions = [op for op in operations(document) if op['kind'] == 'extrude']
        self.assertEqual(len(extrusions), 1)
        design = document['design']
        conic, = [e for e in design['sketch_entities'] if e['definition']['value']['kind'] == 'ellipse']
        self.assertAlmostEqual(conic['definition']['value']['value']['radii'][0], 4)
        self.assertEqual([c['relation']['kind'] for c in design['sketch_constraints']], ['coincident'] * 4)

    def test_explicit_center_link_survives_when_ellipse_precedes_polygon(self):
        graph = _graph([ellipse('o', 35), line('a', 'b', 'c', 'd', 'a')], lambda faces: [0, 1, 2],
                       points=dict(a=[0, 0], b=[12, 0], c=[12, 8], d=[0, 8], o=[0, 0]),
                       constraints=[dict(kind='coincident', entities=['o', 'a'])])
        result, document = self.replace(graph)
        self.assertEqual(len(result.groups[0].atomic), 3)
        design = document['design']
        points = {e['id'] for e in design['sketch_entities'] if e['definition']['value']['kind'] == 'point'}
        pairs = [c['relation']['value'] for c in design['sketch_constraints']
                 if c['relation']['kind'] == 'coincident']
        self.assertEqual(len(pairs), 5)
        link, = [pair for pair in pairs if all(arg['value'] in points for arg in pair.values())]
        self.assertNotEqual(link['a'], link['b'])

    def test_rotated_axes_and_relations_use_native_operands(self):
        base = plane(x_dir=[0, 1, 0])
        profile = sketch(base, [line('a', 'b', 'c', 'd', 'e'), circle('p', 1), circle('q', 1)],
                         points=dict(a=[0, 0], b=[16, 0], c=[16, 10], d=[0, 10], e=[0, 0],
                                     p=[4, 4], q=[11, 5]),
                         constraints=[dict(kind='coincident', entities=['e', 'a']),
                                      dict(kind='coincident_origin', entities=['a']),
                                      dict(kind='horizontal', entities=[['a', 'b']]),
                                      dict(kind='parallel', entities=[['a', 'b'], ['d', 'c']]),
                                      dict(kind='equal_radius', entities=[['p', '@circle:1'], ['q', '@circle:2']])])
        graph = FeatureGraph([base, profile, pad(profile, 5)])
        _, document = self.replace(graph)
        design = document['design']
        self.assertCountEqual([c['relation']['kind'] for c in design['sketch_constraints']],
                              ['coincident', 'vertical', 'parallel', 'equal'])
        centers = [e['definition']['value']['value']['center'] for e in design['sketch_entities']
                   if e['definition']['value']['kind'] == 'circle']
        self.assertEqual(centers, [dict(u=-4, v=4), dict(u=-5, v=11)])

    def test_rejected_operation_leaves_no_detached_records(self):
        graph = _graph([ellipse([0, 0])], lambda faces: [0])
        plan = history_plan(graph)
        previous = self.doc.serialize()
        plan['steps'][1]['curves'].append({'type': 'unknown'})
        with self.assertRaisesRegex(ValueError, 'Unsupported planar curve'):
            replace_profile(self.doc, graph, plan, 0)
        self.assertEqual(previous, self.doc.serialize())

    def test_equal_areas_resolve_by_key_and_reject_stale_witness(self):
        support = plane()
        profile = sketch(support, [circle('left', 2), circle('right', 2)],
                         points=dict(left=[-8, 0], right=[8, 0]))
        solved = FeatureGraph([support, profile]).results[profile.id]
        index, = [i for i, face in enumerate(solved.profiles) if face.center().X > 0]
        operation = pad(profile, 5, profile_index=1-index, profile_key=solved.profile_keys[index])
        graph = FeatureGraph([support, profile, operation])
        plan = history_plan(graph)
        plan['steps'][-1]['regions'][0]['center'][0] = -8
        previous = self.doc.serialize()
        with self.assertRaisesRegex(ValueError, 'Selected regions changed'):
            replace_profile(self.doc, graph, plan, 0)
        self.assertEqual(previous, self.doc.serialize())
        result = replace_profile(self.doc, graph, history_plan(graph), 0)[graph.latest_solid_id]
        self.assertEqual([u.tag for u in result.sides], [result.curve_tags[1]])
