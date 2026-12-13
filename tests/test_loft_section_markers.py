"""Sections can be inserted in authored order and located via clickable labels."""
import unittest
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.main.loft_section_markers import LoftSectionMarkers
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class LoftSectionMarkerTest(unittest.TestCase):
    def test_camera_tracked_marker_selects_its_section_and_disposes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.deleteLater)
        viewport.resize(620, 480)
        viewport.show()
        plotter = pv.Plotter(off_screen=True, window_size=(620, 480))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere(radius=.25), reset_camera=False)
        plotter.camera.position = (0., 0., 20.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.parallel_scale = 6.
        plotter.enable_parallel_projection()
        plotter.show(auto_close=False)
        activated = []
        markers = LoftSectionMarkers(plotter, activated.append, viewport=viewport)
        self.addCleanup(lambda: markers.dispose() if markers.viewport is not None else None)
        markers.set_sections([('lower', (-2., 0., 0.), 'Lower'), ('upper', (2., 0., 0.), 'Upper')], 'upper')
        app.processEvents()
        button = markers.buttons['upper']
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isChecked())
        button.click()
        self.assertEqual(activated, ['upper'])
        previous = button.pos()
        plotter.camera.SetParallelScale(9.)
        plotter.render()
        app.processEvents()
        self.assertNotEqual(button.pos(), previous)
        markers.dispose()
        self.assertFalse(button.isVisible())

    def test_add_inserts_after_active_row_and_preserves_existing_order(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        features, profiles = [], []
        for height in (0., 4., 10.):
            plane = Feature.create('Section plane', 'datum_plane', {'origin': [0., 0., height]})
            profile = Feature.create(f'Rim {height}', 'planar_sketch', {'points': {'o': [0., 0.]},
                'entities': [{'type': 'circle', 'center': 'o', 'radius': 2. + height * .1}]}, plane.id)
            features.extend((plane, profile))
            profiles.append(profile)
        graph = FeatureGraph(features)
        plotter = pv.Plotter(off_screen=True, window_size=(620, 500))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.camera.position = (20., -30., 18.)
        plotter.camera.focal_point = (0., 0., 5.)
        plotter.camera.parallel_scale = 8.
        plotter.enable_parallel_projection()
        plotter.show(auto_close=False)
        first, middle, last = [(feature.id, 0) for feature in profiles]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([first, last], [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.order.setCurrentRow(0)
        dialog.add_profile_button.click()
        native = graph.results[middle[0]].profiles[0].center()
        renderer = plotter.renderer
        renderer.SetWorldPoint(*native, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        dialog.scene_click()
        self.assertEqual(dialog.sections, [first, middle, last])
        self.assertEqual([row['sketch_id'] for row in dialog.candidate.features[-1].parameters['sections']],
                         [key[0] for key in (first, middle, last)])
        self.assertFalse(dialog.add_profile_button.isChecked())
        self.assertEqual(dialog.order.currentRow(), 1)
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        app.processEvents()
