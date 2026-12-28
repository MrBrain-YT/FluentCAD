"""Directed mixed-body donors and archive identity for finite cone cuts."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.cone_window_section_links import (
    CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION,
    CONE_CLIPPED_WINDOW_ARCHIVE, CONE_CLIPPED_TWO_WINDOW_ARCHIVE,
    CONE_ENDPOINT_DONORS, resolve_cone_window_witnesses,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import cone_operand,copy_with_version
from test_cylinder_opening_plane_links import operands
from test_cylinder_two_window_section_links import review,section_rebuild
from test_exact_cone_two_window_section import windowed_frustum,world
from test_exact_cone_window_plate_clipped import bounded_plate,inclined_side_cutter
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def fixture(*, two=True, shared=False, visible_cut=False):
    cone = frozen('Windowed conical body',windowed_frustum(two=two)[0])
    face = bounded_plate(bottom=.7) if shared else inclined_side_cutter(start=world(7.),end=world(190.))
    if visible_cut and face.normal_at().Z < 0:
        # Keep the authored cut plane on the exposed upper skin of the
        # solid in the native pointer test; do not click through the stock.
        face = cad.Face(face.wrapped.Reversed())
    normal = face.normal_at()
    base = frozen('Separate finite cutting plate',cad.Solid.extrude(face,-normal*.4))
    phase = math.radians(100.)
    # Change u=y-.8x without changing v=y+.8x or the supporting plane.
    ds = .35*(-.625*math.cos(phase)+.5*math.sin(phase))
    plate = Feature.create('Slide the plate in its own plane','move',
                           {'translation':['-.625 * shift','.5 * shift',f'{ds:.17g} * shift']},base.id)
    datum = Feature.create('Receiving workplane','datum_plane',{})
    sketch = Feature.create('Windowed arcs with finite cuts','planar_sketch',{'entities':[]},datum.id)
    graph = FeatureGraph([cone,base,plate,datum,sketch],{'shift':'0 mm'})
    return graph,cone,(plate,normal),sketch


def project(graph, cone, plate, *, two=True, swap=False, **kwargs):
    a,b = cone_operand(graph,cone),operands(graph,*plate)
    if swap:
        a,b = b,a
    return make_face_pair_intersection(*a,*b,exact_cone_clipped_window=not two,
                                       exact_cone_clipped_two_window=two,**kwargs)


class ConeWindowPlateClippedLinksTest(TestCase):
    def assert_physical_owners(self, graph, cone, plate, link, geometry):
        by_role = {'plate-edge':operands(graph,*plate)}
        wall = cone_operand(graph,cone)
        slots = tuple(link[CONE_ENDPOINT_DONORS])
        for branch,(_,arc) in enumerate(geometry.edges):
            witnesses = resolve_cone_window_witnesses(graph,link,branch+1,arc)
            for end,witness in enumerate(witnesses):
                pos = branch*2+end
                role = link['section_roles'][pos]
                feature,shape,names,face_idx = by_role.get(role,wall)
                ref = link[CONE_ENDPOINT_DONORS][slots[pos]]
                self.assertEqual(ref['feature_id'],feature)
                index = resolve_reference(ref,shape,feature,tolerance=1.e-6,body_names=names)
                native = shape.edges()[index]
                self.assertEqual(sum(edge.is_same(native) for edge in shape.faces()[face_idx].edges()),1)
                self.assertTrue(witness.edge.is_same(native))
                self.assertLess((witness.endpoint-arc.position_at(end)).length,1.e-7)

    def test_exact_archives_distinguish_one_and_two_windows_and_preserve_both_owners(self):
        for two,swap,mode,version in (
            (False,True,CONE_CLIPPED_WINDOW_SECTION,CONE_CLIPPED_WINDOW_ARCHIVE),
            (True,False,CONE_CLIPPED_TWO_WINDOW_SECTION,CONE_CLIPPED_TWO_WINDOW_ARCHIVE),
        ):
            with self.subTest(two=two):
                graph,cone,plate,sketch = fixture(two=two)
                link,selected = project(graph,cone,plate,two=two,swap=swap)
                self.assertEqual(link['direction_mode'],mode)
                self.assertEqual((link['section_roles'][0],link['section_roles'][-1]),('plate-edge','plate-edge'))
                self.assert_physical_owners(graph,cone,plate,link,selected)
                review(graph,sketch,link)
                self.assertTrue({cone.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
                with TemporaryDirectory() as work:
                    fresh,old = (Path(work)/name for name in ('fresh.fcad','old.fcad'))
                    save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
                    opened = load_snapshot(fresh,include_feature_graph=True)[-1]
                    copy_with_version(fresh,old,version-1)
                    with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                        load_snapshot(old)
                self.assertFalse(lost_projections(opened,sketch.id))
                assert_same_named_geometry(selected.edges,opened.results[sketch.id].linked_edges)
                replay,exact = project(opened,cone,plate,two=two,swap=swap,link_id=link['id'])
                self.assertEqual(replay[CONE_ENDPOINT_DONORS],link[CONE_ENDPOINT_DONORS])
                self.assert_physical_owners(opened,cone,plate,replay,exact)

    def test_one_plate_cut_disappears_without_replacing_cached_arcs_on_reopen(self):
        graph,cone,plate,sketch = fixture()
        link,selected = project(graph,cone,plate,swap=True)
        review(graph,sketch,link)
        graph.set_parameters({'shift':'.03 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertGreater((live[0][1].position_at(0.)-selected.edges[0][1].position_at(0.)).length,.01)
        self.assertLess((live[-1][1].position_at(1.)-selected.edges[-1][1].position_at(1.)).length,2.e-6)
        graph.set_parameters({'shift':'-2 mm'})
        changed,result = project(graph,cone,plate,swap=True,link_id=link['id'])
        self.assertEqual(changed['section_topology'],link['section_topology'])
        self.assertEqual(changed['section_roles'][0],'sector-start')
        self.assertEqual(changed['section_roles'][1:],link['section_roles'][1:])
        self.assertGreater((result.edges[0][1].position_at(0.)-live[0][1].position_at(0.)).length,.1)
        self.assertTrue(lost_projections(graph,sketch.id))
        assert_same_named_geometry(live,graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as work:
            fn = Path(work)/'cached.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fn,include_feature_graph=True)[-1]
        self.assertTrue(lost_projections(opened,sketch.id))
        assert_same_named_geometry(live,opened.results[sketch.id].linked_edges)
        opened.set_parameters({'shift':'.03 mm'})
        self.assertFalse(lost_projections(opened,sketch.id))
        assert_same_named_geometry(live,opened.results[sketch.id].linked_edges)

    def test_a_shared_straight_plate_edge_is_valid_but_foreign_or_swapped_donors_are_not(self):
        graph,cone,plate,_ = fixture(shared=True)
        link,geometry = project(graph,cone,plate)
        donors = link[CONE_ENDPOINT_DONORS]
        self.assertEqual(donors['sector-start'],donors['sector-end'])
        self.assert_physical_owners(graph,cone,plate,link,geometry)
        foreign = deepcopy(link)
        foreign[CONE_ENDPOINT_DONORS]['sector-start'] = deepcopy(donors['first-entry'])
        with self.assertRaisesRegex(ValueError,'strict edge on the original plate'):
            validate_surface_projection(foreign)
        wrong = deepcopy(link)
        feature,shape,names,_ = operands(graph,*plate)
        genuine = resolve_reference(donors['sector-start'],shape,feature,tolerance=1.e-6,body_names=names)
        another = next(i for i,edge in enumerate(shape.edges()) if i != genuine and edge.geom_type == cad.GeomType.LINE)
        ref = make_reference(feature,shape,'edge',another,names,body_frame=True,tolerance=1.e-6)
        ref['track_survivors'] = False
        wrong[CONE_ENDPOINT_DONORS]['sector-start'] = ref
        validate_surface_projection(wrong)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'different plate edge'):
            section_rebuild(graph,wrong)
