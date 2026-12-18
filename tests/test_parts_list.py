"""Local assembly BOM keeps independently named and owned parts distinct."""

import csv
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.parts_list import PartsListDialog, show_parts_list
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parts_list import assembly_parts_list
from test_component_placement import fixture


def host_viewport_forms(owner):
    """Use the real operation overlay in a minimal, OpenGL-independent Qt frame."""
    from UI.main.model_browser import ModelBrowser
    from UI.main.operation_panel import OperationPanel
    from UI.main.panel_inputs import PanelInputs

    frame = QtWidgets.QFrame(owner.window)
    owner.viewport = frame
    owner.window.setCentralWidget(frame)
    owner.window.resize(840, 470)
    owner.navigation_cube = QtWidgets.QFrame(frame)
    owner.navigation_cube.setGeometry(700, 12, 120, 118)
    owner.navigation_cube.set_rotatable = lambda _enabled: None
    panel = owner.operation_panel = OperationPanel(frame)
    panel.navigation_size = lambda: (owner.navigation_cube.width(), owner.navigation_cube.height())
    layout = QtWidgets.QVBoxLayout(panel)
    layout.setContentsMargins(1, 1, 1, 1)
    layout.setSpacing(0)
    owner.operation_title = panel.title = QtWidgets.QToolButton(panel)
    panel.title.setCheckable(True)
    panel.title.setChecked(True)
    panel.title.setText('Operation')
    layout.addWidget(panel.title)
    owner.operation_scroll = panel.scroll = QtWidgets.QScrollArea(panel)
    panel.scroll.setWidgetResizable(True)
    panel.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    panel.scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
    owner.operation_content = panel.content = QtWidgets.QWidget()
    body_layout = QtWidgets.QVBoxLayout(panel.content)
    body_layout.setContentsMargins(0, 0, 0, 0)
    panel.scroll.setWidget(panel.content)
    layout.addWidget(panel.scroll, 1)
    panel.footer = QtWidgets.QWidget(panel)
    QtWidgets.QVBoxLayout(panel.footer)
    layout.addWidget(panel.footer)
    panel.footer.hide()
    panel.title.toggled.connect(panel.scroll.setVisible)
    panel.title.toggled.connect(panel.queue_reposition)
    panel.content.installEventFilter(panel)
    panel.hide()
    owner.panel_inputs = PanelInputs(owner)
    owner.model_browser = ModelBrowser(frame)
    owner.model_browser.hide()
    owner.shortcuts = []
    owner.window.show()
    return frame


class PartsListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_confirmed_ownership_and_same_names_never_merge_definitions(self):
        graph, component, assignment = fixture()
        name = component.parameters['name']
        same_name = Feature.create('Independent fixture', 'component_create', new_component_parameters(name))
        graph = graph.inserting(len(graph.features), (same_name,))
        expected = graph.to_data()
        listing = assembly_parts_list(graph)
        self.assertEqual(len(listing.rows), 2)
        first = next(row for row in listing.rows if row.definition_id == component.parameters['definition_id'])
        second = next(row for row in listing.rows if row.definition_id == same_name.parameters['definition_id'])
        self.assertEqual((first.quantity, first.solid_bodies, first.unresolved), (1, 2, 0))
        self.assertEqual((second.quantity, second.solid_bodies, second.unresolved), (1, 0, 0))
        self.assertEqual((listing.root_bodies, listing.unidentified_bodies), (1, 0))
        self.assertEqual(graph.to_data(), expected)
        suppressed = graph.with_suppression([component.id, assignment.id], True)
        self.assertEqual(assembly_parts_list(suppressed).rows, (second,))
        self.assertEqual(assembly_parts_list(suppressed).root_bodies, 3)

    def test_dangling_and_ambiguous_names_never_inflate_counts(self):
        graph, component, assignment = fixture()
        current_name = graph.body_names[graph.latest_solid_id]
        other, _, owned = current_name
        inconsistent = SimpleNamespace(
            features=graph.features, results=graph.results, latest_solid=graph.latest_solid,
            latest_solid_id=graph.latest_solid_id,
            body_names={graph.latest_solid_id: (other, other, owned)},
        )
        listing = assembly_parts_list(inconsistent)
        self.assertEqual((listing.rows[0].solid_bodies, listing.rows[0].unresolved), (1, 1))
        self.assertEqual((listing.root_bodies, listing.unidentified_bodies), (0, 2))
        delete = Feature.create('Delete a component body', 'delete_body',
                                 {'body_id': assignment.parameters['body_ids'][0]}, graph.latest_solid_id)
        deleted = graph.inserting(len(graph.features), (delete,))
        listing = assembly_parts_list(deleted)
        self.assertEqual((listing.rows[0].solid_bodies, listing.rows[0].unresolved), (1, 1))
        self.assertEqual(listing.root_bodies, 1)
        self.assertEqual(assembly_parts_list(None, cad.Box(1, 1, 1)).root_bodies, 1)

    def test_ribbon_entry_modal_export_preserves_graph_and_defends_spreadsheets(self):
        first = Feature.create('New component', 'component_create', new_component_parameters('=SUM(10)'))
        second = Feature.create('Another component', 'component_create', new_component_parameters('Корпус'))
        graph = FeatureGraph([first, second])
        owner = SimpleNamespace(window=QtWidgets.QMainWindow(), timeline_preview=None,
                                action_manager=SimpleNamespace(parametric_graph=graph, current_part=None,
                                                               status_callback=Mock()))
        self.addCleanup(owner.window.close)
        expected = graph.to_data()
        errors = []
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder) / 'parts.csv')

            def inspect():
                dialog = self.app.activeModalWidget()
                try:
                    self.assertIsInstance(dialog, PartsListDialog)
                    self.assertEqual(dialog.table.rowCount(), 2)
                    self.assertEqual(dialog.table.item(0, 0).text(), '=SUM(10)')
                    self.assertEqual(dialog.table.item(0, 1).text(), '1')
                    with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(filename, 'CSV')):
                        dialog.export_button.click()
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, inspect)
            show_parts_list(owner)
            if errors:
                raise errors[0]
            with open(filename, encoding='utf-8-sig', newline='') as exported:
                data = list(csv.reader(exported))
        self.assertEqual(data[1], ["'=SUM(10)", first.parameters['definition_id'], '1', '0', '0'])
        self.assertEqual(data[2][0], 'Корпус')
        self.assertEqual(graph.to_data(), expected)
        owner.timeline_preview = object()
        show_parts_list(owner)
        owner.action_manager.status_callback.assert_called_once()
