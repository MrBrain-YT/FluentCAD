"""Both named face owners survive only their reviewed directed section slots."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_DONORS, TWO_WINDOW_PLATE_ARCHIVE, TWO_WINDOW_PLATE_SECTION, resolve_two_window_witnesses,
)
from UI.model.exact_two_window_plate_clipped_section import exact_plate_clipped_two_window_sector
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_opening_plane_links import operands
from test_cylinder_sector_opening_plane_links import PHASE
from test_cylinder_two_window_section_links import fixture, review, section_rebuild
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def setup_section():
    graph,wall,_,sketch = fixture()
    x,y = .3*math.cos(PHASE),.3*math.sin(PHASE)
    normal = cad.Vector(-x,-y,1.).normalized()
    points = [(a,b,5.+x*a+y*b) for a,b in ((-18.,.65),(18.,.65),(18.,14.),(-18.,14.))]
    face = cad.Face(cad.Wire.make_polygon(points,close=True))
    base = frozen('Two-window cutting plate',cad.Solid.extrude(face,-normal*.25))
    move = Feature.create('Slide cutting plate','move',{'translation':[0.,'slide',f'{y} * slide']},base.id)
    graph.set_parameters({'change':'0 mm','slide':'0 mm'})
    graph = graph.inserting(len(graph.features)-2,[base,move])
    return graph,wall,(move,normal),(base,normal),sketch


def project(graph, wall, plate, *, swap=False, **kwargs):
    a,b = operands(graph,wall),operands(graph,*plate)
    if swap:
        a,b = b,a
    return make_face_pair_intersection(*a,*b,exact_two_window_plate=True,**kwargs)


class TwoWindowPlateClippedLinksTest(TestCase):
    def assert_donors(self, graph, wall, plate, record):
        a,b = operands(graph,wall),operands(graph,*plate)
        exact = exact_plate_clipped_two_window_sector(a[1].faces()[a[3]],b[1].faces()[b[3]])
        slots = ('sector-start','first-enter','first-exit','second-enter','second-exit','sector-end')
        for slot,endpoint in zip(slots,[end for arc in exact for end in (arc.start,arc.end)],strict=True):
            owner,shape,names,_ = b if endpoint.on_plate else a
            reference = record[TWO_WINDOW_DONORS][slot]
            self.assertEqual((reference['feature_id'],reference['track_survivors']),(owner,False))
            index = resolve_reference(reference,shape,owner,tolerance=1.e-6,body_names=names)
            self.assertTrue(shape.edges()[index].is_same(endpoint.edge))

    def test_graph_moving_plate_preserves_four_wall_donors_and_both_directed_plate_cuts(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                graph,wall,plate,_,sketch = setup_section()
                record,section = project(graph,wall,plate,swap=swap)
                self.assertEqual(record['direction_mode'],TWO_WINDOW_PLATE_SECTION)
                plan = GroupSurfaceRepairPlan(record)
                self.assertEqual(plan.settings,(TWO_WINDOW_PLATE_SECTION,None))
                self.assertTrue(plan.allowed(graph,wall,target=swap))
                self.assertTrue(plan.allowed(graph,plate[0],target=not swap))
                self.assertFalse(plan.allowed(graph,plate[0],target=swap))
                self.assertEqual(record['section_roles'],
                                 ['plate-edge','bottom','end-rail','start-rail','bottom','plate-edge'])
                self.assertEqual(record[TWO_WINDOW_DONORS]['sector-start'],record[TWO_WINDOW_DONORS]['sector-end'])
                self.assert_donors(graph,wall,plate,record)
                review(graph,sketch,record)
                self.assertTrue({wall.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
                graph.set_parameters({'change':'0 mm','slide':'.1 mm'})
                self.assertFalse(lost_projections(graph,sketch.id))
                self.assert_donors(graph,wall,plate,record)
                live = graph.results[sketch.id].linked_edges
                for i,t in ((0,0.),(2,1.)):
                    self.assertGreater((live[i][1].position_at(t)-section.edges[i][1].position_at(t)).length,.09)
                for i,t in ((0,1.),(1,0.),(1,1.),(2,0.)):
                    self.assertLess((live[i][1].position_at(t)-section.edges[i][1].position_at(t)).length,2.e-6)

    def test_loss_of_one_cut_keeps_cache_after_fcad829_reopen_and_allows_exact_repair(self):
        graph,wall,plate,base,sketch = setup_section()
        record, original = project(graph,wall,plate)
        review(graph,sketch,record)
        graph.set_parameters({'change':'0 mm','slide':'.15 mm'})
        cache = graph.results[sketch.id].linked_edges
        graph.set_parameters({'change':'0 mm','slide':'-1 mm'})
        one_cut, one_geometry = project(graph,wall,plate,link_id=record['id'])
        self.assertEqual(one_cut['section_roles'][0],'sector-start')
        self.assertEqual(one_cut['section_roles'][-1],'plate-edge')
        self.assertTrue(lost_projections(graph,sketch.id))
        assert_same_named_geometry(cache, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            path, old = (Path(folder)/f'{stem}.fcad' for stem in ('Section','Old'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(path,include_feature_graph=True)[-1]
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'],TWO_WINDOW_PLATE_ARCHIVE)
                        data = json.dumps({**manifest,'version':TWO_WINDOW_PLATE_ARCHIVE-1})
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(opened,sketch.id))
        assert_same_named_geometry(cache,opened.results[sketch.id].linked_edges)
        with self.assertRaisesRegex(ValueError,'original round boundary'):
            relink_lost_projection(opened,sketch.id,record['id'],one_cut,one_geometry)
        restored, exact = project(opened,wall,base,link_id=record['id'])
        self.assertEqual(restored['target_face']['body_id'],record['target_face']['body_id'])
        result = relink_lost_projection(opened,sketch.id,record['id'],restored,exact)
        self.assertFalse(lost_projections(result,sketch.id))
        assert_same_named_geometry(original.edges,result.results[sketch.id].linked_edges)
        self.assertTrue(lost_projections(opened,sketch.id))

    def test_reject_foreign_owner_and_real_wrong_edge_of_the_same_plate(self):
        graph,wall,plate,_,_ = setup_section()
        record,_ = project(graph,wall,plate)
        foreign = deepcopy(record)
        foreign[TWO_WINDOW_DONORS]['sector-start'] = foreign[TWO_WINDOW_DONORS]['first-exit']
        with self.assertRaisesRegex(ValueError,'original plate body'):
            validate_surface_projection(foreign)
        wrong = deepcopy(record)
        owner,shape,names,_ = operands(graph,*plate)
        donors = wrong[TWO_WINDOW_DONORS]
        current = resolve_reference(donors['sector-start'],shape,owner,tolerance=1.e-6,body_names=names)
        other = next(i for i,edge in enumerate(shape.edges())
                     if i != current and edge.geom_type == cad.GeomType.LINE)
        donors['sector-start'] = make_reference(owner,shape,'edge',other,names,body_frame=True,tolerance=1.e-6)
        donors['sector-start']['track_survivors'] = False
        validate_surface_projection(wrong)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'different plate edge'):
            section_rebuild(graph,wrong)


    def test_redo_only_clipped_section_requires_new_archive_and_reopens_exact_donors(self):
        undone,wall,plate,_,sketch = setup_section()
        record, expected = project(undone,wall,plate,swap=True)
        after = FeatureGraph.from_data(undone.to_data())
        review(after,sketch,record)
        self.assertFalse(undone.results[sketch.id].linked_edges)
        self.assertTrue(after.results[sketch.id].linked_edges)
        with TemporaryDirectory() as work:
            control, path, old = (Path(work)/f'{stem}.fcad' for stem in ('Control','Redo','Older'))
            save_snapshot(control,undone.latest_solid,[],[],feature_graph=undone)
            with ZipFile(control) as handle:
                self.assertLess(json.loads(handle.read('manifest.json'))['version'],TWO_WINDOW_PLATE_ARCHIVE)
            save_snapshot(path,undone.latest_solid,[],[],feature_graph=undone,
                          graph_history={'undo':[],'redo':[after.to_data()]})
            *_, reopened, history = load_snapshot(path,include_feature_graph=True,include_graph_history=True)
            self.assertFalse(reopened.results[sketch.id].linked_edges)
            self.assertEqual(history['undo'],[])
            redo, = history['redo']
            resumed = FeatureGraph.from_data(redo)
            saved, = resumed.feature_step(sketch.id).parameters['links']
            self.assertEqual(saved[TWO_WINDOW_DONORS],record[TWO_WINDOW_DONORS])
            self.assert_donors(resumed,wall,plate,saved)
            assert_same_named_geometry(expected.edges,resumed.results[sketch.id].linked_edges)
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    payload = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(payload)
                        self.assertEqual(manifest['version'],TWO_WINDOW_PLATE_ARCHIVE)
                        payload = json.dumps({**manifest,'version':TWO_WINDOW_PLATE_ARCHIVE-1})
                    dst.writestr(name,payload)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old,include_feature_graph=True,include_graph_history=True)

    def test_row_witnesses_resolve_plate_and_wall_at_their_respective_live_edges(self):
        graph,wall,plate,_,_ = setup_section()
        record, geometry = project(graph,wall,plate,swap=True)
        slots = ('sector-start','first-enter','first-exit','second-enter','second-exit','sector-end')
        for branch, (_,arc) in enumerate(geometry.edges,1):
            witnesses = resolve_two_window_witnesses(graph,record,branch,arc)
            for t, (slot,witness) in enumerate(zip(slots[2*branch-2:2*branch],witnesses,strict=True)):
                donor = record[TWO_WINDOW_DONORS][slot]
                expected_feature = plate[0].id if slot in ('sector-start','sector-end') else wall.id
                self.assertEqual(donor['feature_id'],expected_feature)
                shape, names = graph.results[expected_feature], graph.body_names[expected_feature]
                index = resolve_reference(donor,shape,expected_feature,tolerance=1.e-6,body_names=names)
                self.assertTrue(witness.edge.is_same(shape.edges()[index]))
                self.assertLess((witness.endpoint-arc.position_at(t)).length,2.e-6)
            with self.assertRaisesRegex(ValueError,'original donor|verified native section edge'):
                resolve_two_window_witnesses(graph,record,branch,arc.reversed())
