"""Repair Body is a separate root-scoped Timeline action, including blocked forms."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.form_body_preflight import FORM_BODY_PREFLIGHT_KINDS
from test_form_body_preflight import finished
from test_form_body_chain_preflight import finished_chain
from test_form_bridge_repair import repair_fixture


class FormRepairTimelineTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_action_includes_supported_blocked_forms_but_not_suppressed_or_foreign_items(self):
        graph,first,last,bridge,quilt=finished()
        _,risk_start,risk_end,risky=repair_fixture()
        graph=graph.inserting(len(graph.features),[risk_start,risk_end,risky])
        self.assertIn(risky.id,graph.blocked)
        joined=LayoutManager.__new__(LayoutManager)
        joined.action_manager=SimpleNamespace(parametric_graph=graph,active_component_occurrence=None)
        joined._direct_model_allowed=Mock(return_value=True)
        joined.shell_language=SimpleNamespace(text=lambda label:'Исправление тела…' if label=='Repair Body…' else label)
        menu=QtWidgets.QMenu()
        for feature in (first,bridge,quilt,risky):
            with self.subTest(kind=feature.kind,blocked=feature.id in graph.blocked):
                self.assertIn(feature.kind,FORM_BODY_PREFLIGHT_KINDS)
                action=joined.timeline_form_preflight_action(menu,feature,graph)
                self.assertTrue(action.isEnabled())
                self.assertEqual(action.text(),'Исправление тела…')
                self.assertEqual(action.objectName(),'timelineRepairFormBody')
        self.assertIsNone(joined.timeline_form_preflight_action(menu,replace(last,suppressed=True),graph))
        self.assertIsNone(joined.timeline_form_preflight_action(menu,replace(last,kind='planar_sketch'),graph))
        joined.action_manager.active_component_occurrence='active-linked-component'
        self.assertFalse(joined.timeline_form_preflight_action(menu,quilt,graph).isEnabled())
        joined.action_manager.active_component_occurrence=None
        joined._direct_model_allowed.return_value=False
        self.assertFalse(joined.timeline_form_preflight_action(menu,quilt,graph).isEnabled())
        joined._direct_model_allowed.return_value=True
        joined.action_manager.parametric_graph=graph.before(quilt.id)
        self.assertFalse(joined.timeline_form_preflight_action(menu,quilt,graph).isEnabled())


    def test_blocked_chain_can_be_inspected_only_in_its_active_root_graph(self):
        graph, planes, _, chain = finished_chain()
        graph.edit(planes[1].id, suppressed=True)
        self.assertIn(chain.id, graph.blocked)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = SimpleNamespace(parametric_graph=graph, active_component_occurrence=None)
        owner._direct_model_allowed = Mock(return_value=True)
        menu = QtWidgets.QMenu()
        action = owner.timeline_form_preflight_action(menu, chain, graph)
        self.assertTrue(action.isEnabled())
        self.assertEqual(action.objectName(), 'timelineRepairFormBody')
        owner.action_manager.active_component_occurrence = 'child'
        self.assertFalse(owner.timeline_form_preflight_action(menu, chain, graph).isEnabled())
        self.assertIsNone(owner.timeline_form_preflight_action(menu, replace(chain, suppressed=True), graph))
