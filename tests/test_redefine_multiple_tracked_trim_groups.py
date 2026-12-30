"""Rebind one receiving sketch without moving either distinct model intersection."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS, pipe_input_edges
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_face, redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_LOST
from test_redefine_tracked_trim_on_solid import before_sketch, native_profile_stock, top_face
from test_redefine_tracked_trim_section import design as initial
from test_tracked_generic_trim_sections import frozen
from test_tracked_plate_ellipse_sections import ROUND_OPENINGS, plate, selections


def combined():
    graph,receiver,_,patch,original_plate,pad,first_pipe,_=initial()
    cylinder=frozen('Второй цилиндр',cad.Solid.make_cylinder(2.,10.).translate((35.,0.,0.)))
    sheet=frozen('Вторая наклонная пластина',plate(ROUND_OPENINGS).translate((35.,0.,0.)))
    graph=before_sketch(graph,receiver,cylinder,sheet)
    link,geometry=make_face_pair_intersection(*selections(graph,cylinder,sheet))
    step=graph.feature_step(receiver.id)
    graph.edit(receiver.id,parameters={**step.parameters,'links':[*step.parameters['links'],link]})
    name,_=geometry.edges[1]
    second_pipe=Feature.create('Труба по второй эллиптической дуге','pipe',
                               {'path':[[receiver.id,'derived:'+name]],'size':.12},receiver.id)
    graph=graph.inserting(len(graph.features),(second_pipe,))
    graph,stock,anchor,outline=native_profile_stock(graph,receiver)
    return graph,receiver,patch,stock,anchor,outline,cylinder,sheet,original_plate,pad,first_pipe,second_pipe


class MultipleTrackedTrimGroupsTest(TestCase):
    def assert_stationary(self, before, after, receiver, pipes):
        self.assertFalse(lost_projections(after,receiver.id))
        self.assertEqual(before.feature_step(receiver.id).parameters['links'],
                         after.feature_step(receiver.id).parameters['links'])
        original=before.results[receiver.id].linked_edges
        restored=after.results[receiver.id].linked_edges
        self.assertEqual(len(original),6)
        self.assertEqual({edge.geom_type for _,edge in original},{cad.GeomType.LINE,cad.GeomType.ELLIPSE})
        for (one,a),(two,b) in zip(original,restored,strict=True):
            self.assertEqual(one,two)
            self.assertEqual(a.geom_type,b.geom_type)
            for station in (0.,.19,.67,1.):
                self.assertLess((a.position_at(station)-b.position_at(station)).length,2.e-7)
        for pipe in pipes:
            previous=before.feature_step(pipe.id)
            replayed=after.feature_step(pipe.id)
            self.assertEqual((replayed.id,replayed.name,replayed.kind,replayed.input_id,replayed.suppressed),
                             (previous.id,previous.name,previous.kind,previous.input_id,previous.suppressed))
            params=deepcopy(replayed.parameters)
            if FIXED_SECTION_PIPE_AXIS in params and FIXED_SECTION_PIPE_AXIS not in previous.parameters:
                axis=cad.Vector(*params.pop(FIXED_SECTION_PIPE_AXIS))
                self.assertLess((axis-before.results[receiver.id].plane.z_dir).length,2.e-7)
            self.assertEqual(params,previous.parameters)
            self.assertEqual(before.body_names[pipe.id],after.body_names[pipe.id])
            self.assertTrue(after.results[pipe.id].is_valid)
            self.assertAlmostEqual(before.results[pipe.id].volume,after.results[pipe.id].volume,places=7)
            self.assertLess((before.results[pipe.id].center()-after.results[pipe.id].center()).length,2.e-7)
            old,=pipe_input_edges(pipe.parameters,before.results,before.body_names)
            new,=pipe_input_edges(pipe.parameters,after.results,after.body_names)
            for t in (0.,.19,.67,1.):
                self.assertLess((old.position_at(t)-new.position_at(t)).length,2.e-7)

    def test_both_groups_and_pipes_stay_fixed_on_patch_or_authored_solid_face(self):
        graph,receiver,patch,stock,anchor,outline,cylinder,sheet,original_plate,pad,first,second=combined()
        baseline=graph.to_data()
        index=top_face(graph,stock)
        self.assertIn(index,[choice.index for choice in compatible_redefine_face_supports(
            graph,receiver.id,allow_reorient=True)])
        self.assertIn(patch.id,[choice.source_id for choice in compatible_redefine_surface_supports(
            graph,receiver.id,visible_ids=(patch.id,),allow_reorient=True)])
        for label,plan in (
                ('грань',redefine_sketch_plane_from_face(graph,receiver.id,stock.id,index,allow_reorient=True)),
                ('поверхность',redefine_sketch_plane_from_surface(graph,receiver.id,patch.id,allow_reorient=True))):
            with self.subTest(support=label):
                self.assertEqual(plan.fixed_pipes,(first.name,second.name))
                self.assertEqual(plan.fixed_live_curves,tuple(name for name,_ in graph.results[receiver.id].linked_edges))
                changed=plan.graph
                self.assert_stationary(graph,changed,receiver,(first,second))
                for feature in (stock,anchor,outline,cylinder,sheet,original_plate):
                    self.assertEqual(changed.feature_step(feature.id),graph.feature_step(feature.id))
                self.assertAlmostEqual(changed.results[pad.id].volume,graph.results[pad.id].volume,places=7)
                self.assertGreater((changed.results[pad.id].center()-graph.results[pad.id].center()).length,10.)
                with TemporaryDirectory() as work:
                    snapshot=Path(work)/'Две независимые группы.fcad'
                    save_snapshot(snapshot,changed.latest_solid,[],[],feature_graph=changed)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                self.assert_stationary(graph,opened,receiver,(first,second))
        self.assertEqual(graph.to_data(),baseline)

    def test_one_lost_group_blocks_redefine_without_moving_first_pipe(self):
        graph,receiver,patch,stock,_,_,_,sheet,_,_,first,second=combined()
        original=deepcopy(sheet.parameters)
        graph.edit(sheet.id,parameters={'brep':encode_body(plate(((2.5,0.,.36,.36),
            (0.,-2.,.43,.30),ROUND_OPENINGS[2])).translate((35.,0.,0.)))})
        self.assertEqual(lost_projections(graph,receiver.id)[0].issue,GENERIC_TRIM_LOST)
        self.assertTrue(graph.results[first.id].is_valid)
        self.assertNotIn(second.id,graph.results)
        self.assertEqual(compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True),())
        self.assertEqual(compatible_redefine_surface_supports(graph,receiver.id,
                       visible_ids=(patch.id,),allow_reorient=True),())
        before=graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_face(graph,receiver.id,stock.id,top_face(graph,stock),allow_reorient=True)
        self.assertEqual(graph.to_data(),before)
        graph.edit(sheet.id,parameters=original)
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertTrue(graph.results[second.id].is_valid)
        self.assertTrue(compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True))

    def test_duplicate_group_is_not_reviewed_as_independent_even_with_new_name(self):
        graph,receiver,_,patch,_,_,_,_=initial()
        graph,stock,_,_=native_profile_stock(graph,receiver)
        step=graph.feature_step(receiver.id)
        first,=step.parameters['links']
        from test_tracked_generic_trim_review import inputs
        cylinder=graph.feature_step(first['source_face']['feature_id'])
        sheet=graph.feature_step(first['target_face']['feature_id'])
        second,_=make_face_pair_intersection(*inputs(graph,cylinder,sheet))
        self.assertNotEqual(first['id'],second['id'])
        graph.edit(receiver.id,parameters={**step.parameters,'links':[first,second]})
        self.assertEqual(len(graph.results[receiver.id].linked_edges),6)
        self.assertEqual(compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True),())
        self.assertEqual(compatible_redefine_surface_supports(graph,receiver.id,
                       visible_ids=(patch.id,),allow_reorient=True),())
