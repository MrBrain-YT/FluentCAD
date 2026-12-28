"""Three-way comparison finds scoped cross-version numeric influence without merging."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore

from UI.main.offline_revision_review_dialog import OfflineRevisionRows
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offline_numeric_influence import NumericInfluence
from UI.model.offline_revision_comparison import compare_revision_graphs
from test_offline_shared_revision import stock


def plane(name, height):
    return Feature.create(name, 'datum_plane', {'origin': [0., 0., height]})


class OfflineNumericInfluenceTest(TestCase):
    def setUp(self):
        self.root = stock('Project root')
        self.defaults = {'wall': '2 mm', 'profileHeight': '3 * wall', 'unused': '1 mm'}

    def graph(self, *features, **parameters):
        return FeatureGraph([self.root, *features], {**self.defaults, **parameters})

    def test_indirect_parameter_reaches_edited_child_without_an_authored_ancestor_diff(self):
        datum = plane('Parametric height', 'profileHeight')
        profile = Feature.create('Dependent rectangle', 'rectangle_sketch', {'width': 5., 'height': 4.}, datum.id)
        independent = plane('Independent', 'unused')
        base = self.graph(datum, profile, independent)
        offline = self.graph(datum, replace(profile, parameters={'width': 8., 'height': 4.}),
                             replace(independent, name='Local independent'))
        shared = self.graph(datum, profile, independent, wall='3 mm')
        snapshots = [graph.to_data() for graph in (base, offline, shared)]
        comparison = compare_revision_graphs(base, offline, shared)
        self.assertEqual(comparison.offline_numeric_influence, (NumericInfluence(profile.id, ('profileHeight',)),))
        self.assertFalse(comparison.shared_numeric_influence)
        self.assertFalse(comparison.offline_dependency_overlap)
        self.assertEqual([row.identity for row in comparison.parameters], ['wall'])
        self.assertEqual([graph.to_data() for graph in (base, offline, shared)], snapshots)
        self.assertEqual(compare_revision_graphs(base, shared, offline).shared_numeric_influence,
                         comparison.offline_numeric_influence)

    def test_numeric_change_that_cancels_in_expression_or_is_already_applied_is_not_reported(self):
        canceled = plane('Algebraic cancellation', 'profileHeight - 3 * wall')
        equivalent = plane('Same change already present', 'profileHeight')
        base = self.graph(canceled, equivalent)
        edited = [replace(canceled, name='Changed label'), replace(equivalent, name='Edited label')]
        self.assertFalse(compare_revision_graphs(base, self.graph(*edited, wall='3 mm'),
                                                 self.graph(canceled, equivalent, wall='3 mm')).offline_numeric_influence)
        result = compare_revision_graphs(base, self.graph(*edited), self.graph(canceled, equivalent, wall='3 mm'))
        self.assertEqual(result.offline_numeric_influence, (NumericInfluence(equivalent.id, ('profileHeight',)),))
        same_units = compare_revision_graphs(base, self.graph(*edited), self.graph(canceled, equivalent, wall='.2 cm'))
        self.assertFalse(same_units.offline_numeric_influence)

    def test_document_symbol_removal_is_flagged_but_label_and_text_parameter_are_not_numeric_fields(self):
        original = plane('Only local side references removed parameter', 6.)
        label = plane('profileHeight', 9.)
        base = self.graph(original, label, annotation={'text': 'profileHeight'})
        offline = self.graph(replace(original, parameters={'origin': [0., 0., 'profileHeight']}),
                             replace(label, name='wall'), annotation={'text': 'profileHeight'})
        remote_params = {name: expr for name, expr in self.defaults.items() if name != 'profileHeight'}
        shared = FeatureGraph([self.root, original, label], {**remote_params, 'annotation': {'text': 'wall'}})
        comparison = compare_revision_graphs(base, offline, shared)
        self.assertEqual(comparison.offline_numeric_influence, (NumericInfluence(original.id, ('profileHeight',), ('profileHeight',)),))
        self.assertFalse(comparison.shared_numeric_influence)

    def test_finding_and_attention_filter_explain_effective_referenced_names(self):
        first = plane('First', 'profileHeight')
        second = plane('Second', 'unused')
        base = self.graph(first, second)
        offline = self.graph(replace(first, name='Edited first'), replace(second, name='Edited second'))
        shared = self.graph(first, second, wall='4 mm')
        tr = SimpleNamespace(locale='Russian')
        rows = OfflineRevisionRows(compare_revision_graphs(base, offline, shared), lambda value: ShellLanguage.text(tr, value))
        self.assertEqual(rows.rowCount(), 3)
        rows.set_attention_only(True)
        self.assertEqual(rows.rowCount(), 1)
        cell = rows.index(0, 4)
        finding = 'Общие числовые параметры могут повлиять на локальную правку: profileHeight'
        self.assertEqual(rows.data(cell), finding)
        self.assertEqual(rows.data(cell, QtCore.Qt.ToolTipRole), finding)

    def test_simultaneous_document_changes_keep_independent_branch_sources_separate(self):
        left = plane('Left part', 'profileHeight')
        right = plane('Right part', 'unused')
        base = self.graph(left, right)
        offline = self.graph(replace(left, name='Offline edit'), right, unused='4 mm')
        shared = self.graph(left, replace(right, name='Shared edit'), wall='3 mm')
        result = compare_revision_graphs(base, offline, shared)
        self.assertEqual(result.offline_numeric_influence, (NumericInfluence(left.id, ('profileHeight',)),))
        self.assertEqual(result.shared_numeric_influence, (NumericInfluence(right.id, ('unused',)),))
        self.assertFalse(result.diverged)
