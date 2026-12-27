"""Direction-only repair for a point keeps both source point and verified support."""
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_projection_direction_repair import SketchProjectionDirectionRepair
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_lost_projections import can_repair_projection_directions,lost_projections,repair_projection_directions
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import BSPLINE_RAY_RECIPE
import test_cylindrical_point_projection_panel as controls
from test_rational_bspline_ray_axis_links import design,project
from test_sketch_planar_point_axis_direction import axis_definition


def broken():
    graph,surface,datum,receiver,target,old,origin,point=design()
    vector=tuple(point-origin)
    candidate=Feature.create('Замена исходной оси','datum_axis',axis_definition(*vector))
    graph=graph.inserting(len(graph.features)-1,[candidate])
    link,expected=project(graph,datum,target,make_projection_direction(old.id,'axis'))
    graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
    data=graph.to_data()
    data['features']=[entry for entry in data['features'] if entry['id']!=old.id]
    return FeatureGraph.from_data(data),receiver,link,candidate,expected.points[0]


class DirectedPointAxisRepairTest(TestCase):
    def test_explicit_fixed_last_vector_and_live_replacement_are_distinct(self):
        graph,receiver,link,axis,last=broken()
        self.assertTrue(can_repair_projection_directions(lost_projections(graph,receiver.id)))
        before=graph.to_data()
        fixed,_=repair_projection_directions(graph,receiver.id,(link['id'],),None)
        live_ref=make_projection_direction(axis.id,'axis')
        live,_=repair_projection_directions(graph,receiver.id,(link['id'],),live_ref)
        for candidate,ref in ((fixed,None),(live,live_ref)):
            self.assertFalse(lost_projections(candidate,receiver.id))
            saved,=candidate.feature_step(receiver.id).parameters['links']
            self.assertEqual((saved['source_id'],saved['target_face'],saved['id']),
                             (link['source_id'],link['target_face'],link['id']))
            self.assertEqual(saved.get('direction_reference'),ref)
            self.assertEqual(saved['direction_mode'],
                             BSPLINE_RAY_RECIPE.mode(trimmed=True,named=False,axis=ref is not None))
            self.assertLess((candidate.results[receiver.id].linked_points[0]-last).length,2.e-8)
        self.assertEqual(graph.to_data(),before)

    def test_russian_direction_repair_shows_both_distinct_point_markers_and_does_not_commit(self):
        graph,receiver,link,_,_=broken()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        dialog=SketchProjectionDirectionRepair(
            manager,manager.history_edit_graph,receiver.id,(link['id'],),owner.window,owner.shell_language.text)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.clear_preview)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(len(dialog.initial),1)
        dialog.fixed_vector.setChecked(True)
        self.assertTrue(dialog.apply_button.isEnabled(),dialog.note.text())
        self.assertEqual(len(dialog.initial),1)
        self.assertEqual(len(dialog.actors),1)
        self.assertIn('бирюзовым',dialog.note.text())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        dialog.apply_button.click()
        self.assertEqual(dialog.result(),QtWidgets.QDialog.DialogCode.Accepted)
        record,=dialog.candidate.feature_step(receiver.id).parameters['links']
        self.assertNotIn('direction_reference',record)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
