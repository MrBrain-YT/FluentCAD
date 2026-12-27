"""Keep two exact, independent world poses of the same stationary stocked Pipe."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_stocked_pipe_move import fixture_with_move
from UI.model.feature_graph import Feature
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import can_review_redefine_placements,redefine_sketch_plane
from UI.model.snapshot import load_snapshot,save_snapshot


def design(*, conic=False):
    graph,sketch,datum,root,stock,pipe,first=fixture_with_move(conic=conic,rotation=(10.,-18.,27.))
    body=graph.results[first.id].solids()[-1]
    second=Feature.create('Terminal pose of same tube','move',{
        'body_targets':[f'body:{pipe.id}'],'copy':False,
        'translation':[18.,12.,-7.],'rotation':[-8.,11.,4.],'pivot':list(body.bounding_box().center())
    },first.id)
    return graph.inserting(len(graph.features),[second]),sketch,datum,root,stock,pipe,first,second


def transform(args):
    center=cad.Vector(*args.get('pivot',(0.,0.,0.)))
    translation=cad.Vector(*args.get('translation',(0.,0.,0.)))
    return cad.Pos(*(center+translation))*cad.Rot(*args.get('rotation',(0.,0.,0.)))*cad.Pos(*(-center))


class RedefineStockedPipeChainTest(TestCase):
    def assert_chain_pose(self, graph, pipe, first, second):
        self.assertEqual(graph.feature_step(first.id),first)
        self.assertEqual(graph.feature_step(second.id),second)
        self.assertEqual(graph.body_names[first.id],graph.body_names[pipe.id])
        self.assertEqual(graph.body_names[second.id],graph.body_names[pipe.id])
        seed=tuple(graph.results[pipe.id].solids())
        intermediate=tuple(graph.results[first.id].solids())
        final=tuple(graph.results[second.id].solids())
        for source,a,b in zip(seed[:-1],intermediate[:-1],final[:-1],strict=True):
            self.assertTrue(source.is_same(a) and source.is_same(b))
        initial,total=transform(first.parameters),transform(second.parameters)*transform(first.parameters)
        for actual,location in ((intermediate[-1],initial),(final[-1],total)):
            expected=seed[-1].moved(location)
            self.assertLess((expected.center()-actual.center()).length,1.e-7)
            self.assertAlmostEqual(expected.intersect(actual).volume,expected.volume,places=7)
            self.assertTrue(actual.is_valid)

    def test_two_exact_placements_keep_native_stock_and_reopen_live_conic_source(self):
        graph,sketch,datum,_,_,pipe,first,second=design(conic=True)
        before=graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph,sketch.id))
        with self.assertRaisesRegex(ValueError,'isolated circular Pipe'):
            redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True)
        plan=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True,allow_placements=True)
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(plan.fixed_pipes,(pipe.name,))
        self.assertEqual(plan.fixed_pipe_move_ids,(first.id,second.id))
        self.assertEqual(tuple(move.identifier for move in plan.retained_moves),(first.id,second.id))
        self.assertEqual(tuple(move.input_id for move in plan.retained_moves),(pipe.id,first.id))
        for model in (graph,plan.graph):
            self.assert_chain_pose(model,pipe,first,second)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Same tube with two rigid poses.fcad')
            save_snapshot(snapshot,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),plan.graph.to_data())
        self.assert_chain_pose(opened,pipe,first,second)
        initial=opened.results[second.id].solids()[-1].volume
        opened.set_parameters({'radius_control':'4 mm'})
        self.assertGreater(opened.results[second.id].solids()[-1].volume,initial*1.3)
        self.assert_chain_pose(opened,pipe,first,second)

    def test_second_pose_rejects_retargeting_copies_and_branches(self):
        graph,sketch,datum,root,_,pipe,first,second=design()
        cases=(
            replace(second,parameters={**second.parameters,'body_targets':[f'body:{root.id}']}),
            replace(second,parameters={**second.parameters,'copy':True}),
            replace(second,parameters={key:value for key,value in second.parameters.items() if key!='pivot'}),
        )
        candidates=[graph.replacing(stage) for stage in cases]
        extra=Feature.create('Branch off first pose','move',{
            'body_targets':[f'body:{pipe.id}'],'copy':False,'translation':[1.,2.,3.],
        },first.id)
        candidates.append(graph.inserting(len(graph.features),[extra]))
        tail = second
        too_long = []
        for index in range(3, 6):
            tail = Feature.create(f'Pose {index}', 'move', {
                'body_targets':[f'body:{pipe.id}'],'copy':False,'translation':[2.,1.,0.],
            }, tail.id)
            too_long.append(tail)
        candidates.append(graph.inserting(len(graph.features), too_long))
        for candidate in candidates:
            self.assertIn(second.id,candidate.results)
            baseline=candidate.to_data()
            self.assertFalse(can_review_redefine_placements(candidate,sketch.id))
            with self.assertRaisesRegex(ValueError,'isolated circular Pipe'):
                redefine_sketch_plane(candidate,sketch.id,datum.id,allow_reorient=True,allow_placements=True)
            self.assertEqual(candidate.to_data(),baseline)

    def test_native_russian_review_draws_only_the_terminal_tube_and_commits_one_undo(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph,sketch,datum,_,_,pipe,first,second=design()
        manager,view=fixture.manager,fixture.view
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        original=graph.to_data()
        for accept in (False,True):
            errors=[]

            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.allow_placements.isVisible())
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(datum.id))
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.allow_placements.setChecked(True)
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertIn(first.name,dialog.review_label.text())
                    self.assertIn(second.name,dialog.review_label.text())
                    self.assertIn('только конечное положение',dialog.review_label.text())
                    wire=_terminal_placement_geometry(dialog.plan)
                    self.assertGreater(wire.n_points,2)
                    final=graph.results[second.id].solids()[-1].bounding_box()
                    middle=graph.results[first.id].solids()[-1].bounding_box()
                    self.assertGreater(final.min.X,middle.max.X+1.)
                    for point in wire.points:
                        for value,lower,upper in zip(point,final.min,final.max,strict=True):
                            self.assertLessEqual(lower-1.e-6,value)
                            self.assertLessEqual(value,upper+1.e-6)
                    self.assertEqual(manager.parametric_graph.to_data(),original)
                    dialog.confirm.click() if accept else dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0,drive)
            self.assertEqual(view.redefine_project_sketch_plane(sketch.id),accept)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo),int(accept))
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id,datum.id)
        self.assert_chain_pose(manager.parametric_graph,pipe,first,second)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original)
