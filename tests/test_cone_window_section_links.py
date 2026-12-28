"""Named cone donor edges and archive identity for two distinct window recipes."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.cone_window_section_links import (
    CONE_ENDPOINT_DONORS, CONE_WINDOW_ARCHIVE, CONE_WINDOW_SECTION,
    CONE_TWO_WINDOW_ARCHIVE, CONE_TWO_WINDOW_SECTION, resolve_cone_window_witnesses,
)
from UI.model.exact_cone_window_section import exact_cone_two_window_sections, exact_cone_window_sections
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import check_lost_relink_pick, lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cylinder_opening_plane_links import operands
from test_cylinder_two_window_section_links import review,section_rebuild
from test_exact_cone_two_window_section import section_plate,windowed_frustum
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def fixture(two=True, replacements=False):
    stock,_ = windowed_frustum(two=two)
    cone = frozen('Windowed conical sector',stock)
    face = section_plate()
    normal = face.normal_at()
    base = frozen('Inclined cone section plate',cad.Solid.extrude(face,-normal*.25))
    plate = Feature.create('Shift inclined cone section plate','move',{'translation':[0.,0.,'change']},base.id)
    datum = Feature.create('Receiving workplane','datum_plane',{})
    sketch = Feature.create('Cone branches','planar_sketch',{'entities':[]},datum.id)
    candidates = []
    if replacements:
        candidates = [
            Feature.create('Shift the same cone','move',{'translation':[.02,0.,0.]},cone.id),
            frozen('Independent conical sector',stock),
            frozen('Cone with the wrong window count',windowed_frustum(two=not two)[0]),
        ]
    graph = FeatureGraph([cone,base,plate,*candidates,datum,sketch],{'change':'0 mm'})
    return graph,cone,(plate,normal),sketch


def cone_operand(graph, feature):
    shape = graph.results[feature.id]
    index = next(i for i,face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CONE)
    return feature.id,shape,graph.body_names[feature.id],index


def project(graph, cone, plate, *, swap=False, two=True, **kwargs):
    a,b = cone_operand(graph,cone),operands(graph,*plate)
    if swap:
        a,b = b,a
    return make_face_pair_intersection(*a,*b,exact_cone_two_window=two,exact_cone_window=not two,**kwargs)


def copy_with_version(path, old, target_version):
    with ZipFile(path) as src, ZipFile(old,'w') as dst:
        for name in src.namelist():
            content = src.read(name)
            if name == 'manifest.json':
                data = json.loads(content)
                if data['version'] != target_version+1:
                    raise AssertionError('The fixture did not use the exact expected archive version.')
                content = json.dumps({**data,'version':target_version}).encode()
            dst.writestr(name,content)


class ConeWindowSectionLinksTest(TestCase):
    def assert_donors(self, graph, cone, plate, link, two):
        feature,shape,names,i = cone_operand(graph,cone)
        _,plate_shape,_,j = operands(graph,*plate)
        solve = exact_cone_two_window_sections if two else exact_cone_window_sections
        parts = solve(shape.faces()[i],plate_shape.faces()[j])
        physical = [edge for part in parts for edge in (part.start_edge,part.end_edge)]
        slots = ['sector-start','first-entry','first-exit']+(['second-entry','second-exit'] if two else [])+['sector-end']
        donors = link[CONE_ENDPOINT_DONORS]
        self.assertEqual(len(donors),len(physical))
        for slot,edge in zip(slots,physical,strict=True):
            reference = donors[slot]
            self.assertEqual((reference['feature_id'],reference['body_frame'],reference['track_survivors']),
                             (feature,True,False))
            index = resolve_reference(reference,shape,feature,tolerance=1.e-6,body_names=names)
            self.assertTrue(shape.edges()[index].is_same(edge))

    def test_one_window_roundtrip_keeps_two_arcs_and_refuses_two_window_recipe(self):
        graph,cone,plate,sketch = fixture(two=False)
        link,expected = project(graph,cone,plate,two=False,swap=True)
        self.assertEqual(link['direction_mode'],CONE_WINDOW_SECTION)
        self.assertEqual(link['section_roles'],['sector-start','window-start-rail','window-end-rail','sector-end'])
        self.assert_donors(graph,cone,plate,link,False)
        review(graph,sketch,link)
        self.assertTrue({cone.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('one.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,CONE_WINDOW_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertFalse(lost_projections(opened,sketch.id))
        assert_same_named_geometry(expected.edges,opened.results[sketch.id].linked_edges)
        with self.assertRaisesRegex(ValueError,'two separate internal'):
            project(opened,cone,plate,two=True)
        bad = deepcopy(link)
        bad['direction_mode'] = CONE_TWO_WINDOW_SECTION
        with self.assertRaisesRegex(ValueError,'all directed ellipse slots'):
            validate_surface_projection(bad)

    def test_tapered_solid_keeps_fallback_when_three_new_arcs_switch_two_donors(self):
        graph,cone,plate,sketch = fixture()
        link,expected = project(graph,cone,plate)
        self.assertEqual(link['direction_mode'],CONE_TWO_WINDOW_SECTION)
        self.assertEqual(link[CONE_ENDPOINT_DONORS]['second-entry'],link[CONE_ENDPOINT_DONORS]['second-exit'])
        self.assert_donors(graph,cone,plate,link,True)
        review(graph,sketch,link)
        graph.set_parameters({'change':'.03 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assert_donors(graph,cone,plate,link,True)
        self.assertGreater((live[1][1].position_at(1.)-expected.edges[1][1].position_at(1.)).length,.03)
        graph.set_parameters({'change':'.35 mm'})
        current,raw = project(graph,cone,plate,link_id=link['id'],swap=True)
        self.assertEqual([name for name,_ in raw.edges],[name for name,_ in live])
        self.assertEqual(link['section_topology'],current['section_topology'])
        self.assertEqual(current['section_roles'][3:5],['window-start-rail','window-end-rail'])
        self.assertTrue(lost_projections(graph,sketch.id))
        assert_same_named_geometry(live,graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('two.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,CONE_TWO_WINDOW_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(opened,sketch.id))
        assert_same_named_geometry(live,opened.results[sketch.id].linked_edges)
        opened.set_parameters({'change':'0 mm'})
        self.assertFalse(lost_projections(opened,sketch.id))
        assert_same_named_geometry(expected.edges,opened.results[sketch.id].linked_edges)

    def test_same_roles_do_not_authorize_replacing_one_real_native_rail_by_another(self):
        graph,cone,plate,_ = fixture()
        link,_ = project(graph,cone,plate,swap=True)
        bad = deepcopy(link)
        donors = bad[CONE_ENDPOINT_DONORS]
        owner,shape,names,_ = cone_operand(graph,cone)
        candidates = [i for i,edge in enumerate(shape.edges()) if edge.geom_type == cad.GeomType.LINE]
        used = {resolve_reference(ref,shape,owner,tolerance=1.e-6,body_names=names) for ref in donors.values()}
        wrong_index = next(i for i in candidates if i not in used)
        wrong = make_reference(owner,shape,'edge',wrong_index,names,body_frame=True,tolerance=1.e-6)
        wrong['track_survivors'] = False
        donors['first-entry'] = wrong
        validate_surface_projection(bad)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'different cone edge'):
            section_rebuild(graph,bad)
        bad = deepcopy(link)
        bad[CONE_ENDPOINT_DONORS]['second-exit']['track_survivors'] = True
        with self.assertRaisesRegex(ValueError,'strict edge'):
            validate_surface_projection(bad)

    def test_exact_conical_group_repair_supports_both_operand_orders_and_distinct_bodies(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                graph,cone,plate,sketch = fixture(replacements=True)
                link,_ = project(graph,cone,plate,swap=swap)
                review(graph,sketch,link)
                graph.set_parameters({'change':'.03 mm'})
                cached = graph.results[sketch.id].linked_edges
                graph.set_parameters({'change':'.35 mm'})
                row, = lost_projections(graph,sketch.id)
                self.assertTrue(row.can_relink)
                plan = GroupSurfaceRepairPlan(link)
                self.assertEqual(plan.settings,(CONE_TWO_WINDOW_SECTION,None))
                features = {step.name:step for step in graph.features}
                base = graph.feature_step(plate[0].input_id),plate[1]
                self.assertTrue(plan.allowed(graph,base[0],target=not swap))
                self.assertFalse(plan.allowed(graph,base[0],target=swap))
                self.assertFalse(plan.allowed(graph,features['Cone with the wrong window count'],target=swap))
                before = graph.to_data()
                for feature,same_body in ((cone,True),(features['Shift the same cone'],True),
                                          (features['Independent conical sector'],False)):
                    self.assertTrue(plan.allowed(graph,feature,target=swap))
                    repaired,selected = project(graph,feature,base,swap=swap,link_id=link['id'])
                    key = 'target_face' if swap else 'source_face'
                    self.assertEqual(repaired[key]['body_id'] == link[key]['body_id'],same_body)
                    check_lost_relink_pick(graph,sketch.id,row.identifier,repaired,selected)
                    candidate = relink_lost_projection(graph,sketch.id,row.identifier,repaired,selected)
                    self.assertFalse(lost_projections(candidate,sketch.id))
                    assert_same_named_geometry(selected.edges,candidate.results[sketch.id].linked_edges)
                    self.assertEqual(before,graph.to_data())
                    assert_same_named_geometry(cached,graph.results[sketch.id].linked_edges)

    def test_loss_review_refuses_reversed_preview_changed_boundary_and_a_same_body_rail_swap(self):
        graph,cone,plate,sketch = fixture(replacements=True)
        link,_ = project(graph,cone,plate)
        review(graph,sketch,link)
        graph.set_parameters({'change':'.35 mm'})
        row, = lost_projections(graph,sketch.id)
        base = graph.feature_step(plate[0].input_id),plate[1]
        moved = next(step for step in graph.features if step.name == 'Shift the same cone')
        changed,changed_geometry = project(graph,cone,plate,link_id=link['id'])
        repair,selected = project(graph,moved,base,link_id=link['id'])
        swapped = deepcopy(repair)
        donors = swapped[CONE_ENDPOINT_DONORS]
        donors['first-entry'],donors['first-exit'] = donors['first-exit'],donors['first-entry']
        name,arc = selected.edges[0]
        reversed_geometry = replace(selected,edges=((name,arc.reversed()),*selected.edges[1:]))
        before = graph.to_data()
        for candidate,geometry,reason in (
            (changed,changed_geometry,'original round boundary'),
            (swapped,selected,'switch a reviewed conical donor'),
            (repair,reversed_geometry,'does not match its verified native section edge'),
        ):
            for apply in (check_lost_relink_pick,relink_lost_projection):
                with self.subTest(action=apply.__name__,reason=reason), self.assertRaisesRegex(ValueError,reason):
                    apply(graph,sketch.id,row.identifier,candidate,geometry)
        self.assertEqual(before,graph.to_data())

    def test_verified_endpoints_are_interior_on_the_ordered_native_edges(self):
        for two in (False,True):
            graph,cone,plate,_ = fixture(two=two)
            record,geometry = project(graph,cone,plate,two=two,swap=True)
            slots = tuple(record[CONE_ENDPOINT_DONORS].values())
            _,shape,names,_ = cone_operand(graph,cone)
            for i,(_,arc) in enumerate(geometry.edges):
                found = resolve_cone_window_witnesses(graph,record,i+1,arc)
                for end,witness in enumerate(found):
                    expected = slots[2*i+end]
                    index = resolve_reference(expected,shape,cone.id,tolerance=1.e-6,body_names=names)
                    self.assertTrue(witness.edge.is_same(shape.edges()[index]))
                    self.assertLess((witness.endpoint-arc.position_at(end)).length,1.e-9)
            first,second = (edge for _,edge in geometry.edges[:2])
            for branch,edge in ((1,first.reversed()),(1,second),(True,first),(len(geometry.edges)+1,first)):
                with self.subTest(two=two,branch=branch), self.assertRaises(ValueError):
                    resolve_cone_window_witnesses(graph,record,branch,edge)
