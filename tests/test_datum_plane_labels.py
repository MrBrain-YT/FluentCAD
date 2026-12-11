"""Plane labels follow only visible datums and do not become CAD targets."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtCore

from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class DatumPlaneLabelsTest(unittest.TestCase):
    def test_visible_plane_name_renames_hides_independently_and_cleans_up(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plane = Feature.create('Original', 'datum_plane', {'origin': [0, 0, 10]})
        manager.parametric_graph = FeatureGraph([plane])
        manager.set_datum_plane_visible(plane.id, True)
        renderer, label, source = manager.datum_plane_labels.entries[plane.id]
        self.assertEqual(label.GetInput(), 'Original')
        self.assertEqual(label.GetPosition()[2], 10.)
        self.assertFalse(label.GetPickable())
        self.assertFalse(label.GetUseBounds())
        self.assertTrue(renderer.HasViewProp(label))
        self.assertTrue(source.GetVisibility())
        self.assertTrue(label.GetVisibility())
        manager.rename_parametric_feature(plane.id, 'Moved stock')
        self.assertEqual(label.GetInput(), 'Moved stock')

        with TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            view = SimpleNamespace(owner=SimpleNamespace(action_manager=manager, plotter=plotter, settings=settings),
                                   _visibility_commands_allowed=lambda: True, sync_object_visibility=Mock())
            self.assertTrue(ViewControls.set_plane_labels_visible(view, False))
            self.assertTrue(source.GetVisibility())
            self.assertFalse(label.GetVisibility())
            self.assertFalse(settings.value('view/plane_names', True, type=bool))
            self.assertTrue(ViewControls.set_plane_labels_visible(view, True))
        self.assertTrue(label.GetVisibility())
        manager.set_hidden_object_categories({'construction'})
        self.assertFalse(source.GetVisibility())
        self.assertFalse(label.GetVisibility())
        manager.set_hidden_object_categories(set())
        self.assertTrue(label.GetVisibility())
        manager.set_datum_plane_visible(plane.id, False)
        self.assertNotIn(plane.id, manager.datum_plane_labels.entries)
        self.assertFalse(renderer.HasViewProp(label))
