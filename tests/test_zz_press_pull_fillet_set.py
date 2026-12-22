"""Press Pull edits the native generator set, not a numerically similar round."""
from copy import deepcopy
from unittest.mock import Mock, patch
import unittest

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

from UI.main.press_pull_radius_dialog import PressPullRadiusDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fillet_face_edit import editable_fillet_face, editable_group_law, grouped_fillet_face
from UI.model.geometry_references import make_reference

import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def group_model(*, second_chord=False, second_variable=False, radius_points=False, with_sibling=False, separate_bodies=False):
    first = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [12, 10, 8]})
    prefix = FeatureGraph([first], {'r': .7})
    source = first
    if separate_bodies:
        source = Feature.create('Second', 'primitive', {'type': 'box', 'dimensions': [12., 10., 8.],
                                                        'position': [40., 0, 0]}, first.id)
        prefix = prefix.inserting(1, [source])
        bodies = list(prefix.latest_solid.solids())
        targets = [i for i, edge in enumerate(prefix.latest_solid.edges())
                   if any(edge.is_same(candidate) for candidate in bodies[0].edges())][:1]
        targets += [i for i, edge in enumerate(prefix.latest_solid.edges())
                    if any(edge.is_same(candidate) for candidate in bodies[1].edges())][:1]
    else:
        targets = [0, 6]
    shape = prefix.latest_solid
    refs = [make_reference(source.id, shape, 'edge', i, prefix.body_names[source.id], body_frame=True)
            for i in targets]
    groups = [{'edges': [ref], 'radius': 'r'} for ref in refs]
    if second_chord:
        groups[1].pop('radius')
        groups[1]['chord_length'] = .7 * 2.**.5
    if second_variable:
        groups[1].update(radius=.5, end_radius=1.1)
        if radius_points:
            groups[1]['radius_points']=[{'position_percent':45.,'radius':.8}]
    round_feature = Feature.create('Grouped Fillets', 'fillet', {'edge_groups': groups}, source.id)
    graph = prefix.inserting(len(prefix.features), [round_feature])
    if with_sibling:
        sibling = Feature.create('Later solid', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.],
                                                             'position': [65., 0., 0.]}, round_feature.id)
        graph = graph.inserting(len(graph.features), [sibling])
    return graph, round_feature


def indexed_rounds(graph, feature):
    shape = graph.latest_solid
    result = {}
    for i, face in enumerate(shape.faces()):
        target = grouped_fillet_face(graph, shape, i)
        if target is not None and target[0].id == feature.id:
            result[i] = target[1]
    return result


class PressPullFilletOwnershipTest(unittest.TestCase):
    def test_equal_constant_radii_resolve_by_generated_face_not_radius(self):
        graph, feature = group_model()
        rounds = indexed_rounds(graph, feature)
        self.assertEqual(set(rounds.values()), {0, 1})
        values = [graph.latest_solid.faces()[i].radius for i in rounds]
        self.assertEqual(len(values), 2)
        for radius in values:
            self.assertAlmostEqual(radius, .7, places=7)
        self.assertFalse(any(editable_fillet_face(graph, graph.latest_solid, index) for index in rounds))

    def test_reopened_graph_recreates_native_associations_without_serialized_ids(self):
        graph, feature = group_model(with_sibling=True)
        data = graph.to_data()
        self.assertNotIn('fillet_patch_groups', str(data))
        reopened = FeatureGraph.from_data(data)
        original = indexed_rounds(graph, feature)
        self.assertEqual(set(original.values()), {0, 1})
        self.assertEqual(original, indexed_rounds(reopened, feature))
        self.assertAlmostEqual(graph.latest_solid.volume, reopened.latest_solid.volume, places=8)
        previous = FeatureGraph.from_data(data, previous=graph)
        self.assertIs(previous.latest_solid, graph.latest_solid)
        self.assertEqual(original, indexed_rounds(previous, feature))

    def test_if_faces_survive_a_later_unrelated_body_each_set_still_edits_only_its_radius(self):
        graph, feature = group_model(with_sibling=True)
        source = graph.latest_solid
        params = deepcopy(feature.parameters)
        params['edge_groups'][1]['radius'] = 1.3
        edited = graph.replacing(type(feature)(feature.id, feature.name, feature.kind, params, feature.input_id))
        self.assertNotEqual(graph.latest_solid_id, feature.id)
        self.assertEqual(edited.latest_solid_id, graph.latest_solid_id)
        old_body, new_body = source.solids()[-1], edited.latest_solid.solids()[-1]
        self.assertAlmostEqual(new_body.volume, old_body.volume)
        self.assertEqual(tuple(new_body.bounding_box().min), tuple(old_body.bounding_box().min))
        self.assertEqual(tuple(new_body.bounding_box().max), tuple(old_body.bounding_box().max))
        self.assertEqual(edited.body_names[edited.latest_solid_id], graph.body_names[graph.latest_solid_id])
        identified = indexed_rounds(edited, feature)
        self.assertEqual(set(identified.values()), {0, 1})
        for i, group in identified.items():
            self.assertAlmostEqual(edited.latest_solid.faces()[i].radius, .7 if group == 0 else 1.3, places=7)
        self.assertEqual(feature.parameters['edge_groups'][1]['radius'], 'r')

    def test_multibody_offsets_do_not_renumber_group_when_other_bodies_omit_it(self):
        graph, feature = group_model(separate_bodies=True)
        found = indexed_rounds(graph, feature)
        self.assertEqual(set(found.values()), {0, 1})
        for i, group in found.items():
            center = graph.latest_solid.faces()[i].center()
            self.assertEqual(group, 0 if center.X < 20. else 1)

    def test_chord_set_refuses_radius_edit_even_when_its_round_matches_constant_set(self):
        graph, feature = group_model(second_chord=True)
        found = indexed_rounds(graph, feature)
        self.assertEqual(set(found.values()), {0, None})
        for i in found:
            self.assertAlmostEqual(graph.latest_solid.faces()[i].radius, .7, places=7)

    def test_unrelated_cylinder_and_unavailable_group_do_not_get_reassigned(self):
        graph, feature = group_model()
        group_index = next(iter(indexed_rounds(graph, feature)))
        entries = graph.fillet_patch_groups.pop(feature.id)
        self.assertEqual(grouped_fillet_face(graph, graph.latest_solid, group_index), (feature, None))
        graph.fillet_patch_groups[feature.id] = entries
        shape = cad.Cylinder(.7, 5.)
        i = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        self.assertIsNone(grouped_fillet_face(graph, shape, i))


class PressPullFilletSetViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_and_dispose(self, panel):
        if isValid(panel) and self.owner.active_operation_dialog is panel:
            panel.reject()
        dispose_viewport_test_widget(panel)


    def _open(self, graph, feature, group):
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        index = next(i for i, owner_index in indexed_rounds(graph, feature).items() if owner_index == group)
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        owner.open_press_pull()
        panel = owner.active_operation_dialog
        self.assertIsInstance(panel, PressPullRadiusDialog)
        self.addCleanup(self.close_and_dispose, panel)
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertEqual(panel.group, group)
        return panel

    def test_press_pull_cancel_then_apply_reviewed_second_set_one_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        graph, feature = group_model(with_sibling=True)
        prior = graph.to_data()
        panel = self._open(graph, feature, 1)
        self.assertTrue(panel.radius.apply_input('r + 0.6 mm'))
        panel.review()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIsNotNone(panel.preview_actor)
        self.assertFalse(panel.preview_actor.GetPickable())
        self.assertEqual(manager.parametric_graph.to_data(), prior)
        panel.reject()
        self.assertEqual(manager.parametric_graph.to_data(), prior)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn(panel._preview_key, manager.plotter.actors)
        panel = self._open(graph, feature, 1)
        self.assertTrue(panel.radius.apply_input('r + 0.6 mm'))
        panel.review()
        self.assertLess(panel.candidate.latest_solid.volume, graph.latest_solid.volume)
        panel.ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        updated = manager.parametric_graph
        self.assertEqual(len(updated.features), len(graph.features))
        step = next(f for f in updated.features if f.id == feature.id)
        self.assertEqual(step.parameters['edge_groups'][0], feature.parameters['edge_groups'][0])
        self.assertEqual(step.parameters['edge_groups'][1]['radius'], 'r + 0.6 mm')
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), prior)

    def test_noop_does_not_add_undo_and_invalid_radius_cannot_apply(self):
        manager = self.owner.action_manager
        graph, feature = group_model()
        active = self._open(graph, feature, 0)
        active.accept()
        self.assertFalse(manager.graph_undo)
        self.assertIs(manager.parametric_graph, graph)
        active = self._open(graph, feature, 0)
        active.radius.setValue(28.)
        active.review()
        self.assertFalse(active.ok.isEnabled())
        self.assertIsNone(active.candidate)
        active.accept()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        active.reject()

    def test_clip_plane_and_invalid_cells_do_not_route_press_pull(self):
        manager = self.owner.action_manager
        body = manager.plotter.actors['main_part']
        picker = Mock()
        picker.GetActor.return_value = body
        picker.GetCellId.return_value = -1
        picker.GetPickPosition.return_value = (0., 0., 0.)
        with patch.object(manager, '_pick_actor', return_value=picker):
            self.assertIsNone(manager.press_pull_target())
            picker.GetCellId.return_value = 0
            manager.section_obscures_pick = Mock(return_value=True)
            self.assertIsNone(manager.press_pull_target())
            manager.section_obscures_pick.assert_called_once()

    def test_selected_variable_patch_edits_only_law_with_preview_off_and_single_undo(self):
        graph,feature=group_model(second_variable=True,radius_points=True,with_sibling=True)
        manager=self.owner.action_manager
        panel=self._open(graph,feature,1)
        self.assertTrue(panel.variable)
        self.assertEqual(tuple(panel.radius_fields),editable_group_law(feature.parameters['edge_groups'][1]))
        self.assertTrue(panel.radius_fields[('end_radius',)].apply_input('r + 0.6 mm'))
        self.assertTrue(panel.radius_fields[('radius_points',0,'radius')].apply_input('r + 0.4 mm'))
        panel.review()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIsNotNone(panel.preview_actor)
        candidate=panel.candidate
        panel.preview.setChecked(False)
        self.assertIsNone(panel.preview_actor)
        self.assertIs(panel.candidate,candidate)
        self.assertTrue(panel.ok.isEnabled())
        panel.preview.setChecked(True)
        self.assertIsNotNone(panel.preview_actor)
        self.assertIs(panel.candidate,candidate)
        self.assertIs(manager.parametric_graph,graph)
        panel.preview.setChecked(False)
        panel.ok.click()
        self.assertIsNone(self.owner.active_operation_dialog)
        updated=manager.parametric_graph
        step=next(f for f in updated.features if f.id==feature.id)
        first,second=step.parameters['edge_groups']
        self.assertEqual(first,feature.parameters['edge_groups'][0])
        self.assertEqual(second['end_radius'],'r + 0.6 mm')
        self.assertEqual(second['radius_points'],[{'position_percent':45.,'radius':'r + 0.4 mm'}])
        self.assertEqual(second['edges'],feature.parameters['edge_groups'][1]['edges'])
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_invalid_variable_field_clears_candidate_even_without_rendering_and_cancel_is_noop(self):
        graph,feature=group_model(second_variable=True,radius_points=True)
        panel=self._open(graph,feature,1)
        manager=self.owner.action_manager
        panel.preview.setChecked(False)
        panel.radius_fields[('radius_points',0,'radius')].setValue(80.)
        panel.review()
        self.assertFalse(panel.ok.isEnabled())
        self.assertIsNone(panel.candidate)
        self.assertIsNone(panel.preview_actor)
        panel.accept()
        self.assertIs(manager.parametric_graph,graph)
        self.assertFalse(manager.graph_undo)
        panel.reject()
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
