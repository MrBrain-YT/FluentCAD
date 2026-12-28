"""Independent document formula edits are analyzed without constructing a mixed CAD graph."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore

from UI.main.offline_revision_review_dialog import OfflineRevisionRows
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import FeatureGraph
from UI.model.offline_numeric_influence import NumericInfluence
from UI.model.offline_revision_comparison import compare_revision_graphs
from test_offline_numeric_influence import plane
from test_offline_shared_revision import stock


class OfflineFormulaPreviewTest(TestCase):
    def setUp(self):
        self.root = stock('First body')
        self.affected = plane('Height from formula', 'height')
        self.unrelated = plane('Independent value', 'spare')

    def graph(self, params, *, offline_edit=False):
        steps = [self.root, self.affected, self.unrelated]
        if offline_edit:
            steps[1] = replace(steps[1], name='Changed first plane')
            steps[2] = replace(steps[2], name='Changed second plane')
        return FeatureGraph(steps, params)

    def test_other_value_flows_through_local_definition_even_if_saved_final_values_match(self):
        base = self.graph({'width': '2 mm', 'height': 'width * 2', 'spare': '3 mm'})
        local = self.graph({'width': '2 mm', 'height': 'width + 4 mm', 'spare': '3 mm'}, offline_edit=True)
        remote = self.graph({'width': '3 mm', 'height': 'width * 2', 'spare': '3 mm'})
        self.assertEqual(local.results[self.affected.id].origin.Z, remote.results[self.affected.id].origin.Z)
        records = [graph.to_data() for graph in (base,local,remote)]
        findings = compare_revision_graphs(base, local, remote)
        self.assertEqual(findings.offline_numeric_influence, (NumericInfluence(self.affected.id, ('height',)),))
        self.assertEqual([graph.to_data() for graph in (base,local,remote)], records)

    def test_competing_authored_values_are_not_substituted_or_reported_as_calculated_outcomes(self):
        base = self.graph({'width': '2 mm', 'height': 'width * 2', 'spare': '3 mm'})
        local = self.graph({'width': '5 mm', 'height': 'width * 2', 'spare': '3 mm'}, offline_edit=True)
        remote = self.graph({'width': '3 mm', 'height': 'width * 2', 'spare': '4 mm'})
        findings = compare_revision_graphs(base, local, remote)
        self.assertEqual(findings.offline_numeric_influence, (NumericInfluence(self.unrelated.id, ('spare',)),))
        self.assertEqual([row.identity for row in findings.diverged], ['width'])

    def test_cycle_in_combined_formula_view_does_not_hide_known_independent_warnings(self):
        base = self.graph({'width':'2 mm','height':'4 mm','spare':'3 mm'})
        local = self.graph({'width':'2 mm','height':'width + 4 mm','spare':'3 mm'}, offline_edit=True)
        remote = self.graph({'width':'height + 1 mm','height':'4 mm','spare':'8 mm'})
        finding = compare_revision_graphs(base, local, remote)
        self.assertEqual(finding.offline_numeric_influence, (
            NumericInfluence(self.affected.id, ('height',), ('height',)),
            NumericInfluence(self.unrelated.id, ('spare',)),
        ))
        tr = SimpleNamespace(locale='Russian')
        rows = OfflineRevisionRows(finding, lambda value: ShellLanguage.text(tr, value))
        rows.set_attention_only(True)
        self.assertEqual(rows.rowCount(), 2)
        self.assertIn('могут перестать вычисляться: height', rows.data(rows.index(0,4), QtCore.Qt.ToolTipRole))
        self.assertIn('могут повлиять на локальную правку: spare', rows.data(rows.index(1,4)))

    def test_losing_a_numeric_dependency_propagates_through_kept_local_formula_only(self):
        base = self.graph({'width':'2 mm','height':'4 mm','spare':'3 mm'})
        local = self.graph({'width':'2 mm','height':'width * 2','spare':'3 mm'}, offline_edit=True)
        remote = self.graph({'height':'4 mm','spare':'3 mm'})
        finding = compare_revision_graphs(base, local, remote)
        self.assertEqual(finding.offline_numeric_influence,
                         (NumericInfluence(self.affected.id, ('height',), ('height',)),))
        self.assertEqual(local.results[self.affected.id].origin.Z, 4.)
        self.assertEqual(remote.results[self.affected.id].origin.Z, 4.)
