"""One exact tracked trim group on a new independently witnessed planar body face."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import compatible_redefine_face_supports, redefine_sketch_plane_from_face
from UI.model.snapshot import load_snapshot, save_snapshot
from test_redefine_tracked_trim_section import design as existing
from test_tracked_generic_trim_sections import frozen
from test_tracked_multi_opening_trim_sections import THREE_OPENINGS, design as multi, plate as make_plate


def independent_stock():
    stock = cad.Solid.make_box(6., 4., 3.).rotate(cad.Axis.X, 31.).translate((14., 3., 6.))
    return frozen('Независимая опора', stock)


def before_sketch(graph, receiver, *supports):
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    return graph.inserting(index, supports)


def native_profile_stock(graph, receiver, anchor=None):
    if anchor is None:
        normal = cad.Vector(0.,0.,1.).rotate(cad.Axis.X,31.)
        anchor = Feature.create('Плоскость независимой заготовки','datum_plane',
                                {'origin':[14.,3.,6.],'normal':list(normal),'x_dir':[1.,0.,0.]})
    outline = Feature.create('Исходный профиль заготовки','planar_sketch',
                             {'points':{'a':[0.,0.],'b':[6.,0.],'c':[6.,4.],'d':[0.,4.]},
                              'entities':[{'type':'line','points':list('abcda')}]},anchor.id)
    partial = before_sketch(graph, receiver, anchor, outline)
    sketch = partial.results[outline.id]
    stock = Feature.create('Независимое выдавливание','extrude',
                           {'distance':3.,'profile_index':0,'profile_count':1,
                            'profile_key':sketch.profile_keys[0],
                            'profile_witness':sketch_profile_witness(sketch,0)},outline.id)
    return before_sketch(partial,receiver,stock),stock,anchor,outline


def top_face(graph, source):
    direction = cad.Vector(0., 0., 1.).rotate(cad.Axis.X, 31.)
    body = graph.results[source.id]
    face_index, = [index for index, face in enumerate(body.faces())
                   if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(direction) > .99999]
    return face_index


class TrackedTrimSolidSupportTest(TestCase):
    def assert_same_paths(self, graph, candidate, receiver):
        original = graph.results[receiver.id]
        current = candidate.results[receiver.id]
        self.assertFalse(lost_projections(candidate, receiver.id))
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'],
                         candidate.feature_step(receiver.id).parameters['links'])
        for (one, before), (two, after) in zip(original.linked_edges, current.linked_edges, strict=True):
            self.assertEqual(one, two)
            self.assertEqual(after.geom_type, cad.GeomType.LINE)
            for station in (0., .41, 1.):
                self.assertLess((before.position_at(station) - after.position_at(station)).length, 2.e-7)

    def test_existing_pipe_stays_world_fixed_local_pad_moves_and_datum_reopens(self):
        graph, receiver, _, _, plate, pad, pipe, _ = existing()
        stock = independent_stock()
        graph = before_sketch(graph, receiver, stock)
        before = graph.to_data()
        index = top_face(graph, stock)
        options = compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True)
        self.assertTrue(options)
        self.assertEqual({option.source_id for option in options}, {stock.id})
        self.assertIn(index, [option.index for option in options])
        with self.assertRaisesRegex(ValueError, 'different face plane'):
            redefine_sketch_plane_from_face(graph, receiver.id, stock.id, index)
        candidate = redefine_sketch_plane_from_face(graph, receiver.id, stock.id, index, allow_reorient=True)
        result = candidate.graph
        support = result.feature_step(result.feature_step(receiver.id).input_id)
        self.assertEqual(support.input_id, stock.id)
        pin = support.parameters['face']
        self.assertEqual(pin['version'], 3)
        self.assertTrue(pin['body_frame'])
        self.assertFalse(pin['track_survivors'])
        self.assertEqual(resolve_reference(pin, result.results[stock.id], stock.id,
                                           body_names=result.body_names[stock.id]), index)
        self.assertEqual(candidate.fixed_pipes, (pipe.name,))
        self.assertEqual(candidate.verified_extrusion_ids, (pad.id,))
        self.assertEqual(candidate.face_extrusion_ids, (pad.id,))
        mesh = _terminal_placement_geometry(candidate)
        self.assertGreater(mesh.n_lines, 0)
        moved = result.results[pad.id]
        for point in (cad.Vector(*value) for value in mesh.points):
            self.assertLess(moved.distance_to(cad.Vertex(*point)), 3.e-6)
        self.assertGreater(min(result.results[pipe.id].distance_to(cad.Vertex(*value)) for value in mesh.points), 1.)
        self.assert_same_paths(graph, result, receiver)
        self.assertEqual(result.feature_step(plate.id), graph.feature_step(plate.id))
        self.assertTrue(result.results[stock.id].is_same(graph.results[stock.id]))
        self.assertAlmostEqual(result.results[pad.id].volume, graph.results[pad.id].volume, places=7)
        self.assertGreater((result.results[pad.id].center() - graph.results[pad.id].center()).length, 10.)
        self.assertEqual(result.body_names[pipe.id], graph.body_names[pipe.id])
        self.assertEqual(graph.to_data(), before)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Грань опоры.fcad'
            save_snapshot(snapshot, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assert_same_paths(graph, reopened, receiver)
        axis, = pipe_input_edges(pipe.parameters, reopened.results, reopened.body_names)
        self.assertLess((axis.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)

    def test_five_branches_stay_exact_and_original_donor_is_not_a_valid_receiver(self):
        graph, _, plate, receiver, _, _, preview = multi(THREE_OPENINGS)
        self.assertEqual(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'independent solid'):
            redefine_sketch_plane_from_face(graph, receiver.id, plate.id, 0, allow_reorient=True)
        stock = independent_stock()
        graph = before_sketch(graph, receiver, stock)
        index = top_face(graph, stock)
        change = redefine_sketch_plane_from_face(graph, receiver.id, stock.id, index, allow_reorient=True)
        self.assertEqual(len(preview.edges), 5)
        self.assertFalse(change.face_extrusion_ids)
        self.assertIsNone(_terminal_placement_geometry(change))
        self.assert_same_paths(graph, change.graph, receiver)

    def test_disparate_body_or_lost_trim_do_not_offer_silent_new_support(self):
        graph, _, plate, receiver, _, _, _ = multi(THREE_OPENINGS)
        nonroot = Feature.create('Параметрическая опора вне проверенного случая', 'primitive',
                                 {'type': 'box', 'dimensions': [4., 4., 4.]})
        unsupported = before_sketch(graph, receiver, nonroot)
        self.assertEqual(compatible_redefine_face_supports(unsupported, receiver.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'independent solid'):
            redefine_sketch_plane_from_face(unsupported, receiver.id, nonroot.id, 0, allow_reorient=True)
        stock = independent_stock()
        graph = before_sketch(graph, receiver, stock)
        mirrored = tuple((-b, -a, bottom, top) for a, b, bottom, top in THREE_OPENINGS)
        graph.edit(plate.id, parameters={'brep': encode_body(make_plate(mirrored))})
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True), ())
        before = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_face(graph, receiver.id, stock.id, top_face(graph, stock), allow_reorient=True)
        self.assertEqual(graph.to_data(), before)


class TrackedTrimAuthoredSolidSupportTest(TestCase):
    assert_same_paths = TrackedTrimSolidSupportTest.assert_same_paths
    def test_native_profile_receiver_retains_derived_pad_and_stationary_pipe(self):
        graph,receiver,_,_,plate,pad,pipe,_=existing()
        graph,stock,anchor,outline=native_profile_stock(graph,receiver)
        before=graph.to_data()
        self.assertEqual(len(graph.results[stock.id].solids()),1)
        self.assertAlmostEqual(graph.results[stock.id].volume,72.,places=7)
        index=top_face(graph,stock)
        self.assertIn(index,[choice.index for choice in compatible_redefine_face_supports(
            graph,receiver.id,allow_reorient=True)])
        plan=redefine_sketch_plane_from_face(graph,receiver.id,stock.id,index,allow_reorient=True)
        result=plan.graph
        support=result.feature_step(result.feature_step(receiver.id).input_id)
        ref=support.parameters['face']
        self.assertEqual(ref['body_id'],graph.body_names[stock.id][0])
        self.assertFalse(ref['track_survivors'])
        self.assertEqual(resolve_reference(ref,result.results[stock.id],stock.id,
                                           body_names=result.body_names[stock.id]),index)
        for feature in (stock,anchor,outline,plate,pipe):
            self.assertEqual(graph.feature_step(feature.id),result.feature_step(feature.id))
        self.assert_same_paths(graph,result,receiver)
        self.assertEqual(plan.fixed_pipes,(pipe.name,))
        self.assertEqual(plan.face_extrusion_ids,(pad.id,))
        self.assertAlmostEqual(result.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertGreater((result.results[pad.id].center()-graph.results[pad.id].center()).length,10.)
        self.assertEqual(graph.to_data(),before)
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Выдавленная опора.fcad'
            save_snapshot(snapshot,result.latest_solid,[],[],feature_graph=result)
            reopened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assert_same_paths(graph,reopened,receiver)
        self.assertEqual(reopened.feature_step(stock.id),result.feature_step(stock.id))
        self.assertTrue(reopened.results[pipe.id].is_valid)
        old_origin=reopened.results[receiver.id].plane.origin
        old_pad=reopened.results[pad.id].center()
        axis_before,=pipe_input_edges(pipe.parameters,reopened.results,reopened.body_names)
        reopened.edit(anchor.id,parameters={**anchor.parameters,'origin':[14.,3.,7.]})
        self.assertFalse(reopened.blocked)
        self.assertFalse(reopened.link_issues)
        self.assertLess((reopened.results[receiver.id].plane.origin-old_origin-cad.Vector(0.,0.,1.)).length,2.e-7)
        self.assertLess((reopened.results[pad.id].center()-old_pad-cad.Vector(0.,0.,1.)).length,2.e-7)
        axis_after,=pipe_input_edges(pipe.parameters,reopened.results,reopened.body_names)
        for t in (0.,.37,1.):
            self.assertLess((axis_after.position_at(t)-axis_before.position_at(t)).length,2.e-7)
        self.assert_same_paths(graph,reopened,receiver)

    def test_native_extrusion_on_donor_face_is_not_independent_stock(self):
        graph,receiver,_,_,plate,_,_,_=existing()
        body=graph.results[plate.id]
        index=next(i for i,face in enumerate(body.faces()) if face.geom_type==cad.GeomType.PLANE)
        pin=make_reference(plate.id,body,'face',index,body_names=graph.body_names[plate.id],body_frame=True)
        pin['track_survivors']=False
        anchor=Feature.create('Опора на исходной пластине','datum_plane',{'face':pin},plate.id)
        graph,stock,_,_=native_profile_stock(graph,receiver,anchor)
        self.assertTrue(graph.results[stock.id].is_valid)
        self.assertEqual(compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True),())
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'independent solid'):
            redefine_sketch_plane_from_face(graph,receiver.id,stock.id,0,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)

    def test_native_stock_preserves_inclined_conic_group_and_pipe(self):
        from test_tracked_plate_ellipse_sections import design, ROUND_OPENINGS

        graph,_,_,receiver,link,geometry=design(ROUND_OPENINGS)
        graph,stock,_,_=native_profile_stock(graph,receiver)
        name,old=geometry.edges[1]
        pipe=Feature.create('Трубка по эллиптической дуге','pipe',
                            {'path':[[receiver.id,'derived:'+name]],'size':.12},receiver.id)
        graph=graph.inserting(len(graph.features),(pipe,))
        selected=top_face(graph,stock)
        plan=redefine_sketch_plane_from_face(graph,receiver.id,stock.id,selected,allow_reorient=True)
        changed=plan.graph
        self.assertEqual(plan.fixed_pipes,(pipe.name,))
        self.assertEqual(changed.feature_step(receiver.id).parameters['links'],graph.feature_step(receiver.id).parameters['links'])
        self.assertTrue(changed.results[pipe.id].is_valid)
        self.assertFalse(lost_projections(changed,receiver.id))
        recreated,=pipe_input_edges(pipe.parameters,changed.results,changed.body_names)
        for station in (0.,.19,.67,1.):
            self.assertLess((old.position_at(station)-recreated.position_at(station)).length,2.e-7)
