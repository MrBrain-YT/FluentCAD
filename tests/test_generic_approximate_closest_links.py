"""Saved approximate closest references never become exact profile or Pipe paths."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.project_to_surface import (
    make_generic_closest_curve_projection,make_surface_projection,named_surface_projection_curves,
    validate_surface_projection,same_surface_projection,
)
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_CURVE_ARCHIVE,
    GENERIC_APPROXIMATE_TOLERANCE,GENERIC_APPROXIMATE_SUFFIX,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.thin_tangent_chain import candidate_curves
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_exact_spline_bounded_opening_links import body
from test_generic_trimmed_closest import mixed_trim
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_chamfered_rational_bspline_point_projection import TRIMMED
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_spline_projection_openings import with_openings
from test_tracked_generic_trim_sections import frozen


def fixture():
    surface,target=mixed_trim()
    original=body('Смешанная исходная обрезка',target)
    changed=body('Новая обрезка',with_openings(polygonal_face(surface,TRIMMED),
                                              ((2.65,3.,-.7,-.3),(4.1,4.45,-.65,-.25))))
    moving=Feature.create('Положение исходной грани','move',{'translation':[0.,0.,0.]},original.id)
    source_plane=Feature.create('Плоскость исходной линии','datum_plane',
                                 {'origin':[0.,.9,0.],'normal':[0.,1.,0.],'x_dir':[1.,0.,0.]})
    source=Feature.create('Исходная линия','planar_sketch',
                          {'points':{'a':[-2.3,-.5],'b':[1.2,-.8]},'entities':[{'type':'line','points':['a','b']}]},
                          source_plane.id)
    receiver_plane=Feature.create('Плоскость приёмника','datum_plane',{})
    receiver=Feature.create('Приближённая проекция','planar_sketch',{'entities':[]},receiver_plane.id)
    graph=FeatureGraph([original,changed,moving,source_plane,source,receiver_plane,receiver])
    return graph,original,changed,moving,source_plane,source,receiver_plane,receiver


def arguments(graph,source,target,face_index=None):
    key,=dict(named_surface_projection_curves(graph.results[source.id]))
    return source.id,graph.results[source.id],key,target.id,graph.results[target.id],(
        top(graph,target) if face_index is None else face_index),graph.body_names[target.id]


def assert_reference_only(test,sketch,name):
    test.assertNotIn(name,sketch.reference_section_curves)
    test.assertNotIn(name,sketch.live_planar_spline_boundaries)
    test.assertNotIn('derived:'+name,dict(projectable_sketch_curves(sketch)))
    test.assertNotIn('derived:'+name,candidate_curves(sketch,spatial_sections=True,embedded_spatial=True))


class GenericApproximateClosestLinksTest(TestCase):
    def test_explicit_curve_moves_with_own_source_and_face_and_reopens_under_889(self):
        graph,original,changed,moving,source_plane,source,receiver_plane,receiver=fixture()
        args=arguments(graph,source,moving)
        with self.assertRaises(ValueError):
            make_surface_projection(*args,closest=True)
        link,preview=make_generic_closest_curve_projection(*args,tolerance=.01)
        self.assertEqual(link['direction_mode'],GENERIC_APPROXIMATE_CURVE_CLOSEST)
        self.assertEqual(link[GENERIC_APPROXIMATE_TOLERANCE],.01)
        self.assertFalse(link['target_face']['track_survivors'])
        self.assertEqual(link['target_face']['version'],3)
        tolerance,error,stations=preview.approximation_review
        self.assertEqual(tolerance,.01)
        self.assertLessEqual(error,tolerance)
        self.assertGreaterEqual(stations,33)
        name,edge=preview.edges[0]
        self.assertEqual(name,link['id']+GENERIC_APPROXIMATE_SUFFIX)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertEqual(feature_dependencies(graph.feature_step(receiver.id)),{source.id,moving.id,receiver_plane.id})
        assert_reference_only(self,graph.results[receiver.id],name)
        with self.assertRaises(ValueError):
            pipe_input_edges({'path':[[receiver.id,'derived:'+name]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'linked reference'):
            detach_sketch_links(graph,receiver.id,[link['id']])
        offset=cad.Vector(.12,.07,.03)
        graph.edit(moving.id,parameters={'translation':list(offset)})
        graph.edit(source_plane.id,parameters={**source_plane.parameters,'origin':list(cad.Vector(*source_plane.parameters['origin'])+offset)})
        graph.edit(receiver_plane.id,parameters={'origin':[2.,-3.,8.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        name_live,live=graph.results[receiver.id].linked_edges[0]
        self.assertEqual(name_live,name)
        for t in (0.,.17,.54,.81,1.):
            self.assertLess((edge.position_at(t)+offset-live.position_at(t)).length,3.e-6)
        validate_surface_projection(graph.feature_step(receiver.id).parameters['links'][0])
        with TemporaryDirectory() as work:
            fresh,old=map(lambda name:Path(work)/name,('approximate.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_APPROXIMATE_CURVE_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,GENERIC_APPROXIMATE_CURVE_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(old)
        self.assertFalse(lost_projections(loaded,receiver.id))
        self.assertEqual(loaded.feature_step(receiver.id).parameters['links'][0][GENERIC_APPROXIMATE_TOLERANCE],.01)
        assert_reference_only(self,loaded.results[receiver.id],name)
        reopened=loaded.results[receiver.id].linked_edges[0][1]
        for t in (0.,.17,.54,.81,1.):
            self.assertLess((live.position_at(t)-reopened.position_at(t)).length,3.e-6)

    def test_changed_original_face_or_named_source_retains_unresolved_reference_only(self):
        graph,original,changed,moving,source_plane,source,receiver_plane,receiver=fixture()
        link,geometry=make_generic_closest_curve_projection(*arguments(graph,source,moving))
        name,edge=geometry.edges[0]
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=changed.id)
        row,=lost_projections(graph,receiver.id)
        self.assertFalse(row.can_relink)
        self.assertFalse(row.can_break)
        cached=graph.results[receiver.id].linked_edges[0][1]
        self.assertLess((cached.position_at(.43)-edge.position_at(.43)).length,3.e-6)
        assert_reference_only(self,graph.results[receiver.id],name)
        with TemporaryDirectory() as work:
            file=Path(work)/'lost.fcad'
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(opened,receiver.id)[0].can_break)
        assert_reference_only(self,opened.results[receiver.id],name)
        opened.edit(moving.id,input_id=original.id)
        self.assertFalse(lost_projections(opened,receiver.id))
        opened.edit(source.id,parameters={'entities':[],'points':{}})
        self.assertFalse(lost_projections(opened,receiver.id)[0].can_relink)
        opened.edit(source.id,parameters=deepcopy(source.parameters))
        self.assertFalse(lost_projections(opened,receiver.id))

    def test_approximate_recipe_disallows_forged_exact_identity_or_unsafe_tolerance(self):
        graph,_,_,moving,_,source,_,receiver=fixture()
        link,_=make_generic_closest_curve_projection(*arguments(graph,source,moving))
        other,_=make_generic_closest_curve_projection(*arguments(graph,source,moving),tolerance=.02)
        self.assertFalse(same_surface_projection(link,other))
        self.assertTrue(same_surface_projection(link,deepcopy(link)))
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        saved=graph.feature_step(receiver.id).parameters['links'][0]
        for mutate in (lambda value:value.update({GENERIC_APPROXIMATE_TOLERANCE:True}),
                       lambda value:value.update({GENERIC_APPROXIMATE_TOLERANCE:1.}),
                       lambda value:value.pop(GENERIC_APPROXIMATE_TOLERANCE),
                       lambda value:value.update(direction_mode='closest_planar'),
                       lambda value:value['target_face'].update(track_survivors=True),
                       lambda value:value['fallback']['edges'][0].__setitem__(0,link['id']+':section:1:1')):
            invalid=deepcopy(saved)
            mutate(invalid)
            with self.assertRaises(ValueError):
                validate_surface_projection(invalid)

    def test_coplanar_approximate_references_never_form_an_implicit_closed_profile(self):
        target=frozen('Плоская грань',cad.Solid.make_box(8.,8.,.4,cad.Plane(origin=(-4.,-4.,0.))))
        source_plane=Feature.create('Плоскость контура','datum_plane',{'origin':[0.,0.,1.]})
        source=Feature.create('Замкнутый исходный контур','planar_sketch',
                              {'points':{'a':[-1.,-1.],'b':[1.,-1.],'c':[1.,1.],'d':[-1.,1.]},
                               'entities':[{'type':'line','points':list('abcda')}]},source_plane.id)
        receiver_plane=Feature.create('Плоскость целевой грани','datum_plane',{'origin':[0.,0.,.4]})
        receiver=Feature.create('Только ссылочные линии','planar_sketch',{'entities':[]},receiver_plane.id)
        graph=FeatureGraph([target,source_plane,source,receiver_plane,receiver])
        face,=(i for i,f in enumerate(graph.results[target.id].faces()) if abs(f.center().Z-.4)<1.e-7 and f.geom_type==cad.GeomType.PLANE)
        links=[make_generic_closest_curve_projection(source.id,graph.results[source.id],key,target.id,
                    graph.results[target.id],face,graph.body_names[target.id])[0]
               for key,_ in named_surface_projection_curves(graph.results[source.id])]
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        sketch=graph.results[receiver.id]
        self.assertEqual(len(sketch.linked_edges),4)
        self.assertFalse(sketch.off_plane_edge_names)
        self.assertFalse(sketch.profiles)
        for name,_ in sketch.linked_edges:
            assert_reference_only(self,sketch,name)
        self.assertFalse(candidate_curves(sketch))
        invalid=deepcopy(graph.feature_step(receiver.id).parameters)
        item=invalid['links'].pop()
        invalid['detached_links']=[{'id':item['id'],'geometry':item['fallback']}]
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'linked reference'):
            graph.edit(receiver.id,parameters=invalid)
        self.assertEqual(graph.to_data(),before)
