"""Visible occurrence-scoped preview targets stay separate from physical material."""

from dataclasses import replace
from unittest import TestCase

from test_body_appearance import model
from UI.model.body_appearance import edit_body_appearances, resolve_body_appearances
from UI.model.component_appearance import visible_appearance_at_body, visible_component_appearance
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.component_material import visible_component_target
from UI.model.feature_graph import Feature
from UI.model.linked_occurrence import edit_linked_offset, member_name, prepare_linked_instance


def paired_occurrences():
    graph, _ = model()
    names = graph.body_names[graph.latest_solid_id]
    source = Feature.create('Fixture', 'component_create', new_component_parameters('Fixture'))
    assign = Feature.create('Assign paired bodies', 'component_assign', {
        'body_ids': list(names), 'destination': source.id,
    }, graph.latest_solid_id)
    root = Feature.create('Untouched center', 'primitive', {
        'type': 'box', 'dimensions': [2., 2., 3.], 'position': [4., 4., 0.],
    }, graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), [source, assign, root])
    original = component_occurrence_projection(graph)[0][source.id].occurrence.identity
    graph, instance = prepare_linked_instance(graph, original, (0., -6., 0.))
    linked = component_occurrence_projection(graph)[0][instance].occurrence.identity
    return graph, source.id, instance, original, linked


class ComponentAppearanceScopeTest(TestCase):
    def test_exact_source_and_link_have_same_definition_but_distinct_complete_body_groups(self):
        graph, source, instance, original, linked = paired_occurrences()
        a = visible_component_appearance(graph, original)
        b = visible_component_appearance(graph, linked)
        self.assertEqual((a.source_feature, b.source_feature), (source, instance))
        self.assertEqual(a.definition, b.definition)
        self.assertEqual((a.indices, b.indices), ((0, 1), (3, 4)))
        self.assertFalse(set(a.body_ids).intersection(b.body_ids))
        for body in a.indices:
            self.assertEqual(visible_appearance_at_body(graph, body), (original, a))
        for body in b.indices:
            self.assertEqual(visible_appearance_at_body(graph, body), (linked, b))
        self.assertIsNone(visible_component_target(graph, original))
        self.assertIsNone(visible_component_target(graph, linked))

    def test_refuses_visible_sibling_when_a_member_of_the_same_link_is_hidden(self):
        graph, _, _, original, linked = paired_occurrences()
        self.assertIsNotNone(visible_component_appearance(graph, original, {3}))
        self.assertIsNone(visible_component_appearance(graph, linked, {3}))
        self.assertIsNone(visible_appearance_at_body(graph, 4, {3}))
        for index in (2, -1, 5, None, True):
            with self.subTest(index=index):
                self.assertIsNone(visible_appearance_at_body(graph, index))

    def test_distinct_body_appearance_survives_link_reposition_and_source_resize(self):
        graph, _, instance, original, linked = paired_occurrences()
        a, b = (visible_component_appearance(graph, occurrence) for occurrence in (original, linked))
        part = graph.latest_solid
        names = graph.body_names[graph.latest_solid_id]
        red, blue = '#a03040', '#1063fe'
        saved = edit_body_appearances([], part.solids(), names, a.indices, red)
        saved = edit_body_appearances(saved, part.solids(), names, b.indices, blue)
        metal = {'name': 'Steel', 'density_kg_m3': 7850.}
        graph = graph.edit_body_material([0], metal)
        moved = edit_linked_offset(graph, instance, (0., -9., 0.))
        first = moved.features[0]
        sized = moved.replacing(replace(first, parameters={**first.parameters, 'dimensions': [2., 4., 5.]}))
        self.assertEqual(sized.body_names[sized.latest_solid_id], names)
        self.assertEqual(visible_component_appearance(sized, original), a)
        self.assertEqual(visible_component_appearance(sized, linked), b)
        self.assertEqual(resolve_body_appearances(saved, sized.latest_solid.solids(), names),
                         {0: red, 1: red, 3: blue, 4: blue})
        linked_metal_index = names.index(member_name(instance, names[0]))
        linked_untouched_index = names.index(member_name(instance, names[1]))
        self.assertEqual([sized.body_material(i) for i in (0, 1, 2, linked_metal_index, linked_untouched_index)],
                         [metal, None, None, metal, None])

    def test_suppression_clears_the_instance_target_and_never_uses_its_source(self):
        graph, _, instance, original, linked = paired_occurrences()
        suppressed = graph.with_suppression([instance], True)
        self.assertIsNone(visible_component_appearance(suppressed, linked))
        self.assertIsNone(visible_appearance_at_body(suppressed, 3))
        self.assertIsNotNone(visible_component_appearance(suppressed, original))
        restored = suppressed.with_suppression([instance], False)
        self.assertEqual(visible_component_appearance(restored, linked), visible_component_appearance(graph, linked))
