"""Temporary assembly colors do not overwrite saved physical/visual properties."""

from types import SimpleNamespace
import unittest

import numpy as np
from PySide6 import QtCore

from UI.main.body_coloring import COLOR_ARRAY
from UI.model.component_display_colors import component_display_colors
from UI.model.component_graph import component_occurrence_projection, create_components_from_bodies
from UI.model.timeline_component_scope import component_color
from UI.model.body_appearance import edit_body_appearances
from test_body_appearance import BLUE, RED


def _rgb(value):
    return tuple(bytes.fromhex(value[1:]))


class ComponentDisplayColorTest(unittest.TestCase):
    def setUp(self):
        from test_body_appearance import AppearancePanelTest as _Fixture

        _Fixture.setUpClass()
        fixture = self.fixture = _Fixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        first = self.first = fixture.graph
        graph, (creation,) = create_components_from_bodies(first, [(0, 'Painted bracket')])
        self.graph = graph
        self.bracket = component_occurrence_projection(graph)[0][creation].occurrence.identity
        self.color = component_color(self.bracket)
        self.browser, self.actor = fixture.browser, fixture.actor
        fixture.manager.parametric_graph = graph
        self.browser.refresh(fixture.manager)
        self.names = self.browser._current_body_ids()

    def test_ownership_unique_and_stable_independent_of_body_order(self):
        self.assertEqual(component_display_colors(self.graph, self.names, 2), {0: self.color})
        self.assertEqual(component_display_colors(self.graph, self.names[::-1], 2), {1: self.color})
        self.assertEqual(component_display_colors(self.graph, [self.names[0]] * 2, 2), {})
        self.assertEqual(component_display_colors(self.graph, self.names, 3), {})
        self.assertEqual(component_display_colors(self.first, self.names, 2), {})

    def test_temporary_tint_does_not_change_appearance_opacity_visibility_or_model(self):
        bodies = self.fixture.part.solids()
        styles = edit_body_appearances([], bodies, self.names, {0}, RED, opacity=65)
        styles = edit_body_appearances(styles, bodies, self.names, {1}, BLUE)
        self.browser.set_body_appearances(styles)
        exact_appearance = self.browser.body_appearance_snapshot()
        visibility = self.browser.export_visibility()
        graph_data = self.graph.to_data()
        mesh = self.actor.GetMapper().GetInput()
        cell_ids = np.asarray(self.actor.mapper.dataset.cell_data['face_id'])
        owners = self.browser.body_topology().owners[cell_ids]
        baseline = self.actor.mapper.dataset.cell_data[COLOR_ARRAY].copy()
        self.assertTrue(self.browser.set_component_color_cycling(True))
        changed = self.actor.mapper.dataset.cell_data[COLOR_ARRAY]
        self.assertTrue(np.all(changed[owners == 0, :3] == _rgb(self.color)))
        self.assertTrue(np.all(changed[owners == 1, :3] == _rgb(BLUE)))
        np.testing.assert_array_equal(changed[:, 3], baseline[:, 3])
        self.assertEqual(self.browser.body_appearance_snapshot(), exact_appearance)
        self.assertEqual(self.browser.export_visibility(), visibility)
        self.assertEqual(self.graph.to_data(), graph_data)
        row = next(self.browser.component_rows())
        self.assertEqual(row.data(0, self.browser.COMPONENT_SWATCH_ROLE), self.color)
        self.browser.prefer_appearance_preview(True)
        np.testing.assert_array_equal(self.actor.mapper.dataset.cell_data[COLOR_ARRAY], baseline)
        self.browser.prefer_appearance_preview(False)
        self.assertTrue(np.all(self.actor.mapper.dataset.cell_data[COLOR_ARRAY][owners == 0, :3] == _rgb(self.color)))
        self.assertTrue(self.browser.set_component_color_cycling(False))
        np.testing.assert_array_equal(self.actor.mapper.dataset.cell_data[COLOR_ARRAY], baseline)
        self.assertIsNone(row.data(0, self.browser.COMPONENT_SWATCH_ROLE))
        self.assertEqual(self.actor.GetMapper().GetInput(), mesh)

    def test_document_approvals_do_not_affect_temporary_visual_state(self):
        self.fixture.owner.documents = SimpleNamespace(current=object())
        command = self.fixture.open([('body', 0)])
        self.fixture.owner.documents.current = object()
        self.assertFalse(command._paint({0}, RED))
        command.finish_preview(0)
        self.assertEqual(self.browser.body_appearance_snapshot(), [])
