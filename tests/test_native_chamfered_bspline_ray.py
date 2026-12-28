"""Actual viewport selection and direction changes on one finite chamfer."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_chamfered_bspline_point_projection import CHAMFERED_BSPLINE_POINT_TRIM
from UI.model.sketch_chamfered_bspline_ray import CHAMFERED_BSPLINE_RAY_AXIS_DATUM, CHAMFERED_BSPLINE_RAY_DATUM
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_projection_direction import make_projection_direction, resolve_projection_direction
from test_chamfered_bspline_ray_links import project
from test_chamfered_rational_bspline_point_links import fixture
import test_native_chamfered_rational_bspline_point_pick as native
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_sketch_rational_bspline_point_projection import chart


class NativeChamferedBSplineRayTest(TestCase):
    setUp = native.NativeChamferedRationalBSplinePointPickTest.setUp
    cleanup_sketch = native.NativeChamferedRationalBSplinePointPickTest.cleanup_sketch
    click_world = native.NativeChamferedRationalBSplinePointPickTest.click_world
    install = native.NativeChamferedRationalBSplinePointPickTest.install
    open_tool = native.NativeChamferedRationalBSplinePointPickTest.open_tool
    pick_uv = native.NativeChamferedRationalBSplinePointPickTest.pick_uv
    verify_selected_face = native.NativeChamferedRationalBSplinePointPickTest.verify_selected_face

    def assert_no_hit(self,panel,session,baseline):
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        self.assertIsNone(session.review)
        self.assertIn('Луч не пересекает',panel.message.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def set_vector(self,panel,vector):
        for field,value in zip(panel.direction.components.values(),vector,strict=True):
            field.setText(str(value))

    def test_literal_ray_miss_clears_valid_preview_without_changing_picked_support(self):
        full,(target,_,_,_,_),(datum,_,plane,receiver),(edge,_,source) = fixture()
        keep={target.id,datum.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        baseline=self.install(graph,receiver)
        panel,session=self.open_tool(datum,target)
        self.verify_selected_face(graph,target,panel,session,edge)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.set_vector(panel,edge-source)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        uv=(5.4,2.1)
        deleted=cad.Vector(chart().Value(*uv).Coord())
        self.set_vector(panel,deleted-source)
        self.assert_no_hit(panel,session,baseline)
        self.assertEqual(panel.face.currentData(),top(graph,target))
        self.set_vector(panel,source-edge)
        self.assert_no_hit(panel,session,baseline)
        self.set_vector(panel,edge-source)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Точка вдоль вектора',panel.message.text())
        exact,_=project(graph,datum,target,edge-source)
        self.assertEqual(session.review[1][CHAMFERED_BSPLINE_POINT_TRIM],exact[CHAMFERED_BSPLINE_POINT_TRIM])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        link,=applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'],CHAMFERED_BSPLINE_RAY_DATUM)
        self.assertLess((applied.results[receiver.id].linked_points[0]-edge).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_axis_and_locked_literal_ray_repair_keep_exact_direction(self):
        full,(target,changed,_,_,moving),(datum,_,plane,receiver),(edge,_,source) = fixture()
        keep={target.id,changed.id,moving.id,datum.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        axis=Feature.create('Ось вдоль скошенного края','datum_axis',axis_definition(*(edge-source)))
        graph=graph.inserting(len(graph.features)-1,[axis])
        literal,_=project(graph,datum,moving,edge-source)
        graph.edit(receiver.id,parameters={'entities':[],'links':[literal]})
        graph.edit(moving.id,input_id=changed.id)
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        baseline=self.install(graph,receiver)
        panel,session=self.open_tool(datum,target,repair_id=literal['id'])
        self.assertIsNone(panel.direction)
        self.assertFalse(panel.source.isEnabled())
        self.assertEqual(panel.target.findData(changed.id),-1)
        preview=self.verify_selected_face(graph,target,panel,session,edge)
        self.assertIn('Новая точка',panel.message.text())
        self.assertEqual(preview['id'],literal['id'])
        self.assertEqual(preview['vector'],literal['vector'])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(self.manager.history_edit_graph,receiver.id))
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

        panel,session=self.open_tool(datum,target)
        self.verify_selected_face(graph,target,panel,session,edge)
        widget=panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('axis'))
        reference=make_projection_direction(axis.id,'axis')
        choice=widget.axis_choice.findData(reference)
        self.assertGreater(choice,0)
        widget.axis_choice.setCurrentIndex(choice)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        widget.axis_reverse.setChecked(True)
        self.assert_no_hit(panel,session,baseline)
        widget.axis_reverse.setChecked(False)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Точка вдоль конструкционного направления',panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        link=next(row for row in applied.feature_step(receiver.id).parameters['links'] if row['id']!=literal['id'])
        self.assertEqual(link['direction_mode'],CHAMFERED_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(link['direction_reference'],reference)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def test_native_model_face_guide_drives_chamfer_ray_in_its_actual_normal_direction(self):
        full,(target,_,_,_,_),(datum,_,plane,receiver),(edge,_,_) = fixture()
        keep={target.id,datum.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        guide=Feature.create('Направляющая грань','primitive',{
            'type':'box','dimensions':[1.,1.,1.],'position':[5.1,2.3,1.],
        })
        graph=graph.inserting(len(graph.features)-1,[guide])
        graph.edit(datum.id,parameters=point_params(*(edge+cad.Vector(0,0,2.))))
        baseline=self.install(graph,receiver)
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('guide'))
        selector=panel.direction.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i))[0]=='model_face'))
        selector.pick.click()
        self.assertTrue(selector.pick_active)
        slot,=((i,face) for i,face in enumerate(graph.results[guide.id].faces()) if face.normal_at().Z>.99)
        slot,face=slot
        self.click_world(face.center())
        self.assertFalse(selector.pick_active)
        self.assertEqual(tuple(selector.axis.currentData()),('model_face',slot))
        selector.reverse.setChecked(True)
        ref=selector.reference()
        self.assertEqual(tuple(resolve_projection_direction(ref,graph.results,graph.body_names)),(0.,0.,-1.))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.verify_selected_face(graph,target,panel,session,edge)
        self.assertEqual(session.review[1]['direction_reference'],ref)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        after=self.manager.history_edit_graph
        saved,=after.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],CHAMFERED_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(saved['direction_reference'],ref)
        self.assertLess((after.results[receiver.id].linked_points[0]-edge).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
