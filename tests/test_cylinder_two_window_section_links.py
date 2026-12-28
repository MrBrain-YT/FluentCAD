"""Preserve the exact directed donors through graph replay and FCAD round trips."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_DONORS, TWO_WINDOW_SECTOR_ARCHIVE, TWO_WINDOW_SECTOR_SECTION, resolve_two_window_witnesses,
)
from UI.model.exact_cylinder_two_window_section import exact_two_window_sector_sections
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import resolve_reference
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import check_lost_relink_pick, lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_opening_plane_links import operands
from test_cylinder_sector_opening_plane_links import plate_solid
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def fixture(shared_rim=False):
    stock = cad.Solid.make_cylinder(10., 12., angle=200.)
    windows = ((15., 35., 4., 8.), (70., 130., 7.85, 9.)) if shared_rim else (
        (15., 55., 6.1, 9.), (145., 185., 6.1, 9.),
    )
    for u0, u1, bottom, top in windows:
        tool = cad.Solid.make_cylinder(14., top-bottom, angle=u1-u0)
        stock = stock.cut(tool.moved(cad.Pos(0.,0.,bottom) * cad.Rot(0.,0.,u0)))
    wall = frozen('Cylinder with two windows', stock)
    moved_wall = Feature.create('Shift the same cylinder', 'move', {'translation':[.02,0.,0.]},wall.id)
    other_wall = frozen('Separate reviewed cylinder', stock.moved(cad.Pos(.03,0.,0.)))
    original, normal = plate_solid('Inclined plate', 5.)
    plate = Feature.create('Shift plate', 'move', {'translation':[0.,0.,'change']},original.id)
    datum = Feature.create('Datum', 'datum_plane', {})
    sketch = Feature.create('Directed section', 'planar_sketch', {'entities':[]}, datum.id)
    graph = FeatureGraph([wall, moved_wall, other_wall, original, plate, datum, sketch], {'change':'0 mm'})
    return graph, wall, (plate,normal), sketch


def project(graph, wall, plate, *, swap=False, **kwargs):
    left, right = operands(graph,wall), operands(graph,*plate)
    if swap:
        left, right = right, left
    return make_face_pair_intersection(*left, *right, exact_two_window_sector=True, **kwargs)


def review(graph, sketch, record):
    graph.edit(sketch.id, parameters={'entities':[], 'links':[record]})


def section_rebuild(graph, record):
    first, second = record['source_id'], record['target_face']['feature_id']
    return rebuild_surface_projection(record, graph.results[first], graph.results[second], graph.body_names[second],
                                      source_names=graph.body_names[first])


class TwoWindowSectionLinksTest(TestCase):
    def assert_donors(self, graph, wall, plate, record):
        feature, shape, names, index = operands(graph,wall)
        _, other_shape, _, other_index = operands(graph,*plate)
        parts = exact_two_window_sector_sections(shape.faces()[index],other_shape.faces()[other_index])
        slots = ('sector-start','first-enter','first-exit','second-enter','second-exit','sector-end')
        expected = [side for part in parts for side in (part.start_edge,part.end_edge)]
        for slot,edge in zip(slots,expected,strict=True):
            reference = record[TWO_WINDOW_DONORS][slot]
            self.assertEqual((reference['feature_id'],reference['body_frame'],reference['track_survivors']),
                             (feature,True,False))
            donor = resolve_reference(reference,shape,feature,tolerance=1.e-6,body_names=names)
            self.assertTrue(shape.edges()[donor].is_same(edge))

    def test_graph_replays_both_operand_orders_under_small_plate_shift(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                graph, wall, plate, sketch = fixture()
                record, geometry = project(graph, wall, plate, swap=swap)
                self.assertEqual(record['direction_mode'],TWO_WINDOW_SECTOR_SECTION)
                self.assertEqual(record['section_roles'],
                                 ['sector-start','bottom','end-rail','start-rail','bottom','sector-end'])
                self.assert_donors(graph,wall,plate,record)
                review(graph,sketch,record)
                self.assertTrue({wall.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
                graph.set_parameters({'change':'.05 mm'})
                self.assertFalse(lost_projections(graph,sketch.id))
                live = graph.results[sketch.id].linked_edges
                self.assertEqual([x for x,_ in geometry.edges],[x for x,_ in live])
                self.assertGreater((live[0][1].position_at(1.)-geometry.edges[0][1].position_at(1.)).length,.03)
                self.assert_donors(graph,wall,plate,record)

    def test_donor_transition_preserves_cached_edges_and_recovers_on_original_side(self):
        graph, wall, plate, sketch = fixture()
        record, initial = project(graph,wall,plate)
        review(graph,sketch,record)
        graph.set_parameters({'change':'.05 mm'})
        cache = graph.results[sketch.id].linked_edges
        graph.set_parameters({'change':'.95 mm'})
        current, current_geometry = project(graph,wall,plate)
        self.assertNotEqual(current['section_roles'],record['section_roles'])
        self.assertEqual(len(current_geometry.edges),3)
        issues = lost_projections(graph,sketch.id)
        self.assertEqual([item.identifier for item in issues],[record['id']])
        assert_same_named_geometry(cache, graph.results[sketch.id].linked_edges)
        graph.set_parameters({'change':'0 mm'})
        self.assertFalse(lost_projections(graph,sketch.id))
        assert_same_named_geometry(initial.edges, graph.results[sketch.id].linked_edges)

    def test_repeated_rim_is_one_real_edge_and_roundtrips_with_two_directed_slots(self):
        graph, wall, plate, sketch = fixture(shared_rim=True)
        record, expected = project(graph,wall,plate)
        self.assertEqual(record['section_roles'],
                         ['sector-start','start-rail','end-rail','bottom','bottom','sector-end'])
        donors = record[TWO_WINDOW_DONORS]
        self.assertEqual(donors['second-enter'],donors['second-exit'])
        self.assert_donors(graph,wall,plate,record)
        for edge, u in ((expected.edges[1][1],100.-math.degrees(math.acos(.95))),
                        (expected.edges[2][1],100.+math.degrees(math.acos(.95)))):
            angle = math.radians(u)
            target = cad.Vector(10.*math.cos(angle),10.*math.sin(angle),7.85)
            station = 1. if u < 100. else 0.
            self.assertLess((edge.position_at(station)-target).length,2.e-6)
        review(graph,sketch,record)
        with TemporaryDirectory() as folder:
            path, old = (Path(folder)/f'{stem}.fcad' for stem in ('Section','Old'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            with ZipFile(path) as source, ZipFile(old,'w') as destination:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'],TWO_WINDOW_SECTOR_ARCHIVE)
                        data = json.dumps({**manifest,'version':TWO_WINDOW_SECTOR_ARCHIVE-1})
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertFalse(lost_projections(loaded,sketch.id))
        loaded_link, = loaded.feature_step(sketch.id).parameters['links']
        self.assertEqual(loaded_link[TWO_WINDOW_DONORS],donors)
        assert_same_named_geometry(expected.edges,loaded.results[sketch.id].linked_edges)

    def test_witness_refuses_reversed_arc_and_unrelated_review_branch(self):
        graph, wall, plate, _ = fixture(shared_rim=True)
        record, section = project(graph, wall, plate, swap=True)
        second = section.edges[1][1]
        third = section.edges[2][1]
        _, end = resolve_two_window_witnesses(graph,record,2,second)
        start, _ = resolve_two_window_witnesses(graph,record,3,third)
        self.assertTrue(end.edge.is_same(start.edge))
        self.assertGreater((end.endpoint-start.endpoint).length,5.)
        for number, arc in ((2,second.reversed()),(2,third),(0,second),(True,second)):
            with self.subTest(branch=number), self.assertRaises(ValueError):
                resolve_two_window_witnesses(graph,record,number,arc)

    def test_invalid_archive_donors_and_real_other_boundary_do_not_rebuild(self):
        graph, wall, plate, _ = fixture()
        record, _ = project(graph,wall,plate)
        for slot, key, value in (('first-enter','track_survivors',True),('first-enter','body_id','bad')):
            bad = deepcopy(record)
            bad[TWO_WINDOW_DONORS][slot][key] = value
            with self.assertRaisesRegex(ValueError,'strict edges'):
                validate_surface_projection(bad)
        bad = deepcopy(record)
        donors = bad[TWO_WINDOW_DONORS]
        donors['first-enter'], donors['second-exit'] = donors['second-exit'], donors['first-enter']
        validate_surface_projection(bad)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'different cylinder edge'):
            section_rebuild(graph,bad)


class TwoWindowSectionRepairTest(TestCase):
    def prepare_loss(self, *, swap=False):
        graph, wall, plate, sketch = fixture()
        record, original = project(graph,wall,plate,swap=swap)
        review(graph,sketch,record)
        graph.set_parameters({'change':'.05 mm'})
        cache = graph.results[sketch.id].linked_edges
        graph.set_parameters({'change':'.95 mm'})
        self.assertTrue(lost_projections(graph,sketch.id)[0].can_relink)
        assert_same_named_geometry(cache, graph.results[sketch.id].linked_edges)
        base = graph.feature_step(plate[0].input_id), plate[1]
        return graph, wall, plate, base, sketch, record, original, cache

    def test_exact_repair_preview_plan_and_relink_keep_live_wall(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                graph, wall, plate, base, sketch, record, initial, cache = self.prepare_loss(swap=swap)
                plan = GroupSurfaceRepairPlan(record)
                self.assertEqual(plan.settings,(TWO_WINDOW_SECTOR_SECTION,None))
                self.assertEqual(plan.face_kinds, ('PLANE','CYLINDER') if swap else ('CYLINDER','PLANE'))
                self.assertTrue(plan.allowed(graph,wall,target=swap))
                self.assertTrue(plan.allowed(graph,base[0],target=not swap))
                self.assertFalse(plan.allowed(graph,base[0],target=swap))
                replacement, selected = project(graph,wall,base,swap=swap,link_id=record['id'])
                self.assertEqual(replacement[TWO_WINDOW_DONORS],record[TWO_WINDOW_DONORS])
                state = graph.to_data()
                check_lost_relink_pick(graph,sketch.id,record['id'],replacement,selected)
                self.assertEqual(graph.to_data(),state)
                repaired = relink_lost_projection(graph,sketch.id,record['id'],replacement,selected)
                self.assertFalse(lost_projections(repaired,sketch.id))
                assert_same_named_geometry(initial.edges,repaired.results[sketch.id].linked_edges)
                assert_same_named_geometry(cache,graph.results[sketch.id].linked_edges)
                self.assertEqual(graph.to_data(),state)

    def test_new_feature_of_same_body_and_explicit_other_wall_are_reviewed_separately(self):
        graph, wall, _, base, sketch, record, _, _ = self.prepare_loss()
        moved = next(step for step in graph.features if step.name == 'Shift the same cylinder')
        separate = next(step for step in graph.features if step.name == 'Separate reviewed cylinder')
        for feature, same_body in ((moved,True),(separate,False)):
            with self.subTest(feature=feature.name):
                replacement, geometry = project(graph,feature,base,link_id=record['id'])
                self.assertEqual(replacement['source_face']['body_id'] == record['source_face']['body_id'],same_body)
                self.assertNotEqual(replacement['source_id'],wall.id)
                check_lost_relink_pick(graph,sketch.id,record['id'],replacement,geometry)
                candidate = relink_lost_projection(graph,sketch.id,record['id'],replacement,geometry)
                self.assertFalse(lost_projections(candidate,sketch.id))
                assert_same_named_geometry(geometry.edges,candidate.results[sketch.id].linked_edges)
                self.assertTrue(lost_projections(graph,sketch.id))

    def test_preview_and_apply_reject_wrong_mode_roles_and_same_body_donor_swap(self):
        graph, wall, plate, base, sketch, record, _, cache = self.prepare_loss()
        replacement, preview = project(graph,wall,base,link_id=record['id'])
        role_change, role_preview = project(graph,wall,plate,link_id=record['id'])
        generic = {**replacement,'direction_mode':'intersection_group'}
        swapped = deepcopy(replacement)
        donors = swapped[TWO_WINDOW_DONORS]
        donors['first-enter'], donors['second-exit'] = donors['second-exit'], donors['first-enter']
        before = graph.to_data()
        for candidate, geometry, reason in ((generic,preview,'keep the original surface projection'),
                                             (role_change,role_preview,'keep the original round boundary'),
                                             (swapped,preview,'switch a reviewed cylinder donor')):
            for action in (check_lost_relink_pick,relink_lost_projection):
                with self.subTest(action=action.__name__,reason=reason), self.assertRaisesRegex(ValueError,reason):
                    action(graph,sketch.id,record['id'],candidate,geometry)
        self.assertEqual(graph.to_data(),before)
        assert_same_named_geometry(cache,graph.results[sketch.id].linked_edges)
