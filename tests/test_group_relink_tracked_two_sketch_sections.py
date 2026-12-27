"""Staged repair keeps tracked author boundaries even when the geometry is coincident."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_group_relink_session import SketchGroupRelinkSession
from UI.model.sketch_lost_projections import check_lost_relink_pick, lost_projections
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
import test_group_relink_projections as group
import test_sketch_scene_constraints as viewport
from test_tracked_two_sketch_links import design, link_pair


def model():
    graph, old_first, old_second, receiver = design()
    face_plane = graph.feature_step(old_first.input_id)
    first = Feature.create('Новая дуга', 'planar_sketch', graph.feature_step(old_first.id).parameters, old_first.input_id)
    right = Feature.create('Та же направленная прямая', 'planar_sketch', old_second.parameters, old_second.input_id)
    reverse = {'points':old_second.parameters['points'], 'entities':[{'type':'line','points':['b','a']}]}
    wrong = Feature.create('Та же прямая с обратным направлением', 'planar_sketch', reverse, old_second.input_id)
    old_line = group.lines(face_plane, 'Потерянная линия', (8.,))
    new_line = group.lines(face_plane, 'Новая линия', (9.,))
    graph = graph.inserting(len(graph.features)-1,[first,right,wrong,old_line,new_line])
    pair,_ = link_pair(graph,old_first,old_second,tracked_boundaries=True)
    line = group.pick(graph,old_line,0,'ordinary-line')[1]
    graph.edit(receiver.id,parameters={'entities':[],'links':[pair,line]})
    graph = graph.without_features([old_first,old_second,old_line])
    return graph,receiver,first,right,wrong,new_line,pair['id']


class TrackedTwoSketchGroupRelinkTest(TestCase):
    def test_direct_repair_rejects_same_geometry_with_swapped_authored_boundary(self):
        graph,receiver,first,right,wrong,_,key = model()
        proper,_ = link_pair(graph,first,right,tracked_boundaries=True)
        reversed_recipe,_ = link_pair(graph,first,wrong,tracked_boundaries=True)
        self.assertEqual(proper['section_topology'],reversed_recipe['section_topology'])
        self.assertNotEqual(proper['section_roles'],reversed_recipe['section_roles'])
        a,b = (graph.results[step.id] for step in (first,wrong))
        from UI.model.project_to_surface import make_sketch_curve_intersection
        replacement,geometry = make_sketch_curve_intersection(
            first.id,a,named_surface_projection_curves(a)[0][0],
            wrong.id,b,named_surface_projection_curves(b)[0][0],
            all_pieces=True,tracked_boundaries=True,link_id=key)
        before=graph.to_data()
        with self.assertRaisesRegex(ValueError,'same authored sketch boundaries'):
            check_lost_relink_pick(graph,receiver.id,key,replacement,geometry)
        self.assertEqual(graph.to_data(),before)

    def test_staged_picker_refuses_wrong_pair_then_repairs_two_links_atomically(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,receiver,first,right,wrong,new_line,key=model()
        manager,_=viewport.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        session=SketchGroupRelinkSession(manager,(key,'ordinary-line'))
        manager.sketch_modifier=session
        self.addCleanup(manager.stop_sketch_modifier)
        baseline=graph.to_data()

        def pick(target):
            self.assertTrue(session.pick(key,first.id,target.id))
            picker=session.picker
            self.assertTrue(picker.sketch_pair)
            self.assertEqual(picker.settings()[0],'intersection_tracked_sketch')
            a,b=(named_surface_projection_curves(graph.results[step.id])[0][0] for step in (first,target))
            with patch.object(picker,'_picked_source',return_value=a):
                session.apply()
            with patch.object(picker,'_picked_target',return_value=b):
                session.apply()

        pick(wrong)
        self.assertNotIn(key,session.pending)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        pick(right)
        self.assertIn(key,session.pending)
        self.assertEqual(session.pending[key].replacement['direction_mode'],TRACKED_TWO_SKETCH_SECTION)
        self.assertFalse(session.confirm())
        self.assertTrue(session.pick('ordinary-line',new_line.id))
        with patch.object(session.picker,'_selection_at_cursor',return_value=0):
            session.apply()
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(session.confirm())
        self.assertFalse(lost_projections(manager.history_edit_graph,receiver.id))
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(manager.undo_solid())
