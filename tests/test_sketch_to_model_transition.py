"""Compatible 3D commands finish the active sketch and preserve precise path selections."""
import unittest
from unittest.mock import patch,Mock
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.main.sketch_to_model import can_finish_sketch_for,finish_for_model_command
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_fusion_fillet_flow as flow_fixture


class SketchToModelTransitionTest(unittest.TestCase):
    def setUp(self):
        host=flow_fixture.FusionModifyFlowTest()
        host.setUpClass()
        host.setUp()
        self.addCleanup(host.doCleanups)
        self.owner=host.owner
        self.manager=self.owner.action_manager

    def open(self,*,closed=False):
        graph=self.manager.parametric_graph
        plane=Feature.create('Support','datum_plane',{'origin':[12.,0.,0.]})
        points={'a':[0.,0.],'b':[4.,0.],'c':[4.,3.],'d':[0.,3.]}
        entity={'type':'line','points':['a','b','c','d','a'] if closed else ['a','b']}
        sketch=Feature.create('Draft','planar_sketch',{'points':points,'entities':[entity]},plane.id)
        built=graph.inserting(len(graph.features),[plane,sketch])
        self.manager.install_parametric_graph(built,reset_history=True)
        self.manager.start_history_sketch(sketch.id)
        self.owner.update_tool_state()
        return built,sketch

    def test_s_catalog_includes_only_compatible_model_commands_from_real_ribbon(self):
        self.open(closed=True)
        workspace,catalog=self.owner._active_command_catalog()
        self.assertEqual(workspace,'sketch')
        for key in ('extrude','revolve','box','pipe','patch_surface','extrude_surface','sheet_base_flange'):
            with self.subTest(key=key):
                self.assertIn(key,catalog)
                self.assertTrue(can_finish_sketch_for(catalog[key]))
        self.assertIn('line',catalog)
        self.assertTrue(catalog['fillet_all'].property('sketchRibbonCommand'))
        self.assertFalse(can_finish_sketch_for(catalog['fillet_all']))
        self.assertNotIn('mesh_plane_cut',catalog)

    def test_actual_surface_extrude_from_selected_sketch_edge_carries_exact_identity(self):
        graph,sketch=self.open()
        manager=self.manager
        owner=self.owner
        manager.set_history_selection([('entity',0)],segments=[(0,0)])
        key=sketch_curve_name(sketch.parameters['entities'][0],0)
        seen=[]
        def accept(dialog):
            self.assertFalse(manager.sketch_editing)
            self.assertEqual(manager.selected_sketch_operation_inputs(),([] ,[(sketch.id,key)]))
            self.assertEqual(manager.parametric_graph.features[-1].id,sketch.id)
            dialog.distance.setText('3')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            seen.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool=accept
        command=owner.command_actions['extrude_surface']
        self.assertTrue(can_finish_sketch_for(command))
        command.trigger()
        self.assertFalse(manager.sketch_editing)
        self.assertEqual(len(seen),1)
        result=manager.parametric_graph
        step=result.features[-1]
        self.assertEqual(step.kind,'extrude_surface')
        self.assertEqual(step.input_id,sketch.id)
        self.assertEqual(step.parameters['segment_key'],key)
        self.assertAlmostEqual(result.results[step.id].face.area,12.,places=6)

    def test_surface_extrude_accepts_the_preselected_native_spline_after_finish(self):
        from UI.model.surface_body import SPLINE_SURFACE_EXTRUDE
        from UI.model.split_face_review import native_face_area
        from UI.model.plane_along_path import native_path_length
        from UI.main.sketch_to_model import capture_curve_selection

        graph,sketch=self.open()
        manager,owner=self.manager,self.owner
        geometry={'type':'nurbs','degree':2,'points':['a','b','c'],'weights':[1.,.7,1.],
                  'knots':[0.,0.,0.,1.,1.,1.]}
        graph.edit(sketch.id,parameters={'points':{'a':[0.,0.],'b':[4.,2.],'c':[9.,0.]},'entities':[geometry]})
        manager.history_edit_graph=graph
        manager.render_history_sketch()
        manager.set_history_selection([('entity',0)],segments=[(0,0)])
        key=sketch_curve_name(geometry,0)
        source=graph.results[sketch.id]
        self.assertEqual(capture_curve_selection(manager),(sketch.id,(key,)))
        seen=[]
        statuses=[]
        owner.report_status=statuses.append
        def accept(dialog):
            self.assertFalse(manager.sketch_editing)
            dialog.distance.setText('-4')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            seen.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool=accept
        owner.command_actions['extrude_surface'].trigger()
        self.assertEqual(len(seen),1,statuses)
        step=manager.parametric_graph.features[-1]
        self.assertEqual(step.input_id,sketch.id)
        self.assertEqual(step.parameters['segment_key'],key)
        self.assertTrue(step.parameters[SPLINE_SURFACE_EXTRUDE])
        face=manager.parametric_graph.results[step.id].face
        self.assertAlmostEqual(native_face_area(face),native_path_length(dict(source.projectable_curves)[key])*4.,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)

    def test_actual_surface_extrude_accepts_multiple_named_edges_and_reopens_shell(self):
        from UI.model.surface_body import SewnSurfaceBody
        from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN

        graph,sketch=self.open()
        manager,owner=self.manager,self.owner
        geometry={'type':'line','points':['a','b','c']}
        graph.edit(sketch.id,parameters={'points':{'a':[0.,0.],'b':[4.,0.],'c':[4.,3.]},'entities':[geometry]})
        manager.history_edit_graph=graph
        manager.render_history_sketch()
        manager.set_history_selection([('entity',0)],segments=[(0,0),(0,1)])
        seen=[]
        def accept(dialog):
            self.assertFalse(manager.sketch_editing)
            dialog.distance.setText('7' if seen else '5')
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(),dialog.message.text())
            self.assertIsNotNone(dialog.preview.actor)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            seen.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool=accept
        owner.command_actions['extrude_surface'].trigger()
        self.assertEqual(len(seen),1)
        feature=manager.parametric_graph.features[-1]
        self.assertIn(SURFACE_EXTRUDE_CHAIN,feature.parameters)
        result=manager.parametric_graph.results[feature.id]
        self.assertIsInstance(result,SewnSurfaceBody)
        self.assertAlmostEqual(result.shell.area,35.,places=6)
        self.assertTrue(owner.open_extrude_surface(edit_id=feature.id))
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].shell.area,49.,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].shell.area,35.,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id,manager.parametric_graph.results)

    def test_actual_two_sided_surface_review_invalidates_on_each_dimension_and_restores_on_edit(self):
        from UI.model.surface_extrude_extent import SURFACE_EXTRUDE_EXTENT
        from test_surface_extrude_extent import end_stations

        graph, sketch = self.open()
        owner, manager = self.owner, self.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        reviewed = []
        def configure(dialog):
            baseline = manager.parametric_graph
            history = len(manager.graph_undo)
            symmetric = dialog.extent_mode.findData('symmetric')
            both = dialog.extent_mode.findData('two_sides')
            dialog.extent_mode.setCurrentIndex(symmetric)
            self.assertFalse(dialog.layout().isRowVisible(dialog.opposite_distance))
            dialog.distance.setText('10')
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            first = dialog.preview.actor
            self.assertIsNotNone(first)
            dialog.extent_mode.setCurrentIndex(both)
            self.assertIsNone(dialog.preview.actor)
            self.assertTrue(dialog.layout().isRowVisible(dialog.opposite_distance))
            dialog.distance.setText('8')
            dialog.opposite_distance.setText('-4')
            dialog.preview_button.click()
            self.assertIn('positive distances', dialog.message.text())
            self.assertIsNone(dialog.preview.actor)
            dialog.opposite_distance.setText('4')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.preview.actor)
            dialog.opposite_distance.setText('3')
            self.assertIsNone(dialog.candidate)
            self.assertIsNone(dialog.preview.actor)
            self.assertIs(manager.parametric_graph, baseline)
            self.assertEqual(len(manager.graph_undo), history)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            reviewed.append(dialog.candidate)
            return dialog.result()

        owner.exec_viewport_tool = configure
        owner.command_actions['extrude_surface'].trigger()
        self.assertEqual(len(reviewed), 1)
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters[SURFACE_EXTRUDE_EXTENT], {'mode': 'two_sides', 'opposite': '3'})
        current = manager.parametric_graph
        self.assertEqual(end_stations(current.results[step.id].face, current.results[sketch.id]), [-3., 8.])

        def edit(dialog):
            self.assertEqual(dialog.extent_mode.currentData(), 'two_sides')
            self.assertEqual(dialog.opposite_distance.text(), '3')
            dialog.extent_mode.setCurrentIndex(dialog.extent_mode.findData('symmetric'))
            dialog.distance.setText('6')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        owner.exec_viewport_tool = edit
        self.assertTrue(owner.open_extrude_surface(edit_id=step.id))
        updated = manager.parametric_graph
        self.assertEqual(end_stations(updated.results[step.id].face, updated.results[sketch.id]), [-3., 3.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), current.to_data())

        def edit_offset(dialog):
            dialog.extent_mode.setCurrentIndex(dialog.extent_mode.findData('offset_start'))
            self.assertTrue(dialog.layout().isRowVisible(dialog.start_offset))
            self.assertFalse(dialog.layout().isRowVisible(dialog.opposite_distance))
            dialog.distance.setText('-5')
            dialog.start_offset.setText('9')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.preview.actor, dialog.message.text())
            dialog.start_offset.setText('8')
            self.assertIsNone(dialog.preview.actor)
            self.assertIsNone(dialog.candidate)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        owner.exec_viewport_tool = edit_offset
        self.assertTrue(owner.open_extrude_surface(edit_id=step.id))
        updated = manager.parametric_graph
        self.assertEqual(end_stations(updated.results[step.id].face, updated.results[sketch.id]), [3., 8.])
        self.assertEqual(updated.feature_step(step.id).parameters[SURFACE_EXTRUDE_EXTENT],
                         {'mode': 'offset_start', 'offset': '8'})

    def test_actual_surface_extrude_explicit_named_target_retains_dependency_and_invalidates_preview(self):
        from UI.model.surface_extrude_extent import SURFACE_EXTRUDE_EXTENT
        from test_surface_extrude_extent import end_stations

        graph, sketch = self.open()
        owner, manager = self.owner, self.manager
        manager.finish_history_sketch()
        up = Feature.create('Ceiling', 'datum_plane', {'origin': [12., 0., 9.]})
        down = Feature.create('Floor', 'datum_plane', {'origin': [12., 0., -4.]})
        hidden = Feature.create('Hidden', 'datum_plane', {'origin': [12., 0., 12.]})
        tilted = Feature.create('Tilted', 'datum_plane', {'origin': [12., 0., 3.], 'normal': [.5, 0., 1.]})
        graph = graph.inserting(len(graph.features), [up, down, hidden, tilted])
        manager.install_parametric_graph(graph)
        for plane in (up, down, tilted):
            manager.set_datum_plane_visible(plane.id, True)
        manager.start_history_sketch(sketch.id)
        owner.update_tool_state()
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        reviewed = []

        def interact(dialog):
            dialog.extent_mode.setCurrentIndex(dialog.extent_mode.findData('to_object'))
            self.assertFalse(dialog.layout().isRowVisible(dialog.distance))
            self.assertTrue(dialog.layout().isRowVisible(dialog.target))
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('saved target plane', dialog.message.text())
            ids = {dialog.target.itemData(index)['feature_id']: index for index in range(1, dialog.target.count())}
            self.assertEqual(set(ids), {up.id, down.id, tilted.id})
            dialog.target.setCurrentIndex(ids[tilted.id])
            self.assertEqual(dialog.target.currentData()['kind'], 'angled_plane')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.preview.actor, dialog.message.text())
            angled_graph = dialog.candidate
            angled = angled_graph.features[-1]
            self.assertEqual(end_stations(angled_graph.results[angled.id].face, angled_graph.results[sketch.id]),
                             [0., 1., 3.])
            dialog.target.setCurrentIndex(ids[up.id])
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.preview.actor, dialog.message.text())
            dialog.target.setCurrentIndex(ids[down.id])
            self.assertIsNone(dialog.preview.actor)
            self.assertIsNone(dialog.candidate)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            reviewed.append(dialog.candidate)
            return dialog.result()

        owner.exec_viewport_tool = interact
        owner.command_actions['extrude_surface'].trigger()
        self.assertEqual(len(reviewed), 1)
        result = manager.parametric_graph
        step = result.features[-1]
        self.assertNotIn('distance', step.parameters)
        self.assertEqual(step.parameters[SURFACE_EXTRUDE_EXTENT]['target']['feature_id'], down.id)
        self.assertEqual(end_stations(result.results[step.id].face, result.results[sketch.id]), [-4., 0.])
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, manager.parametric_graph.results)

    def test_solid_face_picker_releases_interaction_and_persists_only_confirmed_face(self):
        from UI.model.surface_extrude_extent import SURFACE_EXTRUDE_EXTENT

        graph, sketch = self.open()
        owner, manager = self.owner, self.manager
        manager.finish_history_sketch()
        stock = graph.latest_solid
        bounds = stock.bounding_box()
        center = bounds.center()
        support = graph.feature_step(sketch.input_id)
        graph.edit(support.id, parameters={'origin': [center.X - 2., center.Y, bounds.min.Z - 2.]})
        manager.install_parametric_graph(graph)
        manager.start_history_sketch(sketch.id)
        owner.update_tool_state()
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        top = max(range(len(manager.current_part.faces())),
                  key=lambda i: manager.current_part.faces()[i].center().Z)
        reviewed = []

        def interact(dialog):
            baseline = manager.parametric_graph
            dialog.extent_mode.setCurrentIndex(dialog.extent_mode.findData('to_object'))
            self.assertTrue(dialog.layout().isRowVisible(dialog.pick_solid_face))
            dialog.pick_solid_face.click()
            self.assertTrue(manager.interaction_locked)
            with patch.object(manager, 'pick_extrusion_target', side_effect=ValueError('Click a face of the target object.')):
                manager._on_click()
            self.assertTrue(manager.interaction_locked)
            self.assertIsNone(dialog.target.currentData())
            with patch.object(manager, 'pick_extrusion_target', return_value=({}, top)):
                manager._on_click()
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)
            self.assertEqual(dialog.target.currentData()['kind'], 'solid_face')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.preview.actor, dialog.message.text())
            self.assertIs(manager.parametric_graph, baseline)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            reviewed.append(dialog.candidate)
            return dialog.result()

        owner.exec_viewport_tool = interact
        owner.command_actions['extrude_surface'].trigger()
        self.assertEqual(len(reviewed), 1)
        final = manager.parametric_graph
        step = final.features[-1]
        target = step.parameters[SURFACE_EXTRUDE_EXTENT]['target']
        self.assertEqual(target['feature_id'], final.latest_solid_id)
        self.assertTrue(target['face']['body_frame'])
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, manager.parametric_graph.results)

    def test_primitive_ribbon_command_finishes_sketch_but_cancel_keeps_saved_sketch(self):
        graph,sketch=self.open(closed=True)
        owner,manager=self.owner,self.manager
        manager.move_history_point('b',[5.,0.])
        owner.command_actions['box'].trigger()
        self.assertFalse(manager.sketch_editing)
        dialog=owner.active_operation_dialog
        self.assertIsNotNone(dialog)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.kind,'box')
        saved=manager.parametric_graph
        self.assertNotEqual(saved.to_data(),graph.to_data())
        self.assertEqual(saved.feature_step(sketch.id).id,sketch.id)
        dialog.reject()
        self.assertIs(manager.parametric_graph,saved)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_unfinished_geometry_refuses_transition_without_losing_draft(self):
        graph,sketch=self.open()
        owner,manager=self.owner,self.manager
        manager.activate_slot()
        tool=manager.active_tool
        self.assertTrue(tool.place_sketch_point((12.,0.,0.)))
        baseline=manager.history_edit_graph.to_data()
        owner.command_actions['box'].trigger()
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.active_tool,tool)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIn('Finish placing',owner.report_status.call_args.args[0])
        owner.disable_active_tool()
        manager.cancel_history_sketch()

    def test_incompatible_or_failed_sketch_rebuild_does_not_run_callback(self):
        graph,sketch=self.open()
        owner,manager=self.owner,self.manager
        incompatible=owner.command_actions['fillet_all']
        self.assertFalse(can_finish_sketch_for(incompatible))
        self.assertTrue(finish_for_model_command(owner,incompatible))
        self.assertTrue(manager.sketch_editing)
        owner.offer_reference_repair=Mock(return_value=False)
        callback=Mock()
        action=owner.command_actions['extrude']
        before=manager.history_edit_graph.to_data()
        with patch.object(manager,'exit_sketch_mode',side_effect=ValueError('broken downstream sketch')):
            owner.run_ribbon_command(action,callback,False)
        callback.assert_not_called()
        self.assertTrue(manager.sketch_editing)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertIn('broken downstream sketch',owner.report_status.call_args.args[0])
        manager.cancel_history_sketch()
