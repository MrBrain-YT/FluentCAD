"""Keep preselection and hover usable through the transition into Sketch."""
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class FusionSketchEntryTest(unittest.TestCase):
    def setUp(self):
        self.plotter = plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        self.manager = manager = ActionManager(plotter)
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Outline', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0, 0], 'radius': 5},
        ]}, plane.id)
        self.solid = Feature.create('Cylinder', 'extrude', {'distance': 4.}, sketch.id)
        manager.install_parametric_graph(FeatureGraph([plane, sketch, self.solid]))
        manager.scene_filters = {'face', 'point', 'curve', 'plane'}
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8
        plotter.show(auto_close=False)
        faces = list(manager.current_part.faces())
        self.top = next(i for i, face in enumerate(faces)
                        if face.geom_type == cad.GeomType.PLANE and face.center().Z > 3.9)
        self.curve = next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CYLINDER)

    def move(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        self.plotter.iren.interactor.SetEventPosition(round(x), round(y))
        self.manager._on_hover()

    def create(self):
        # The same command is bound to the Solid ribbon and marking menu.
        layout = LayoutManager.__new__(LayoutManager)
        layout.action_manager = self.manager
        layout.open_sketch_command()

    def test_create_sketch_on_preselected_face_keeps_associative_support_and_model_hover(self):
        m = self.manager
        m.select_scene_target(('face', self.top))
        self.create()
        self.assertTrue(m.sketch_editing)
        self.assertFalse(m.selecting_sketch_plane)
        self.assertEqual(m.sketch_plane_support[0], self.solid.id)
        self.assertEqual(m.preselected_sketch_link_source('face'), self.solid.id)
        np.testing.assert_allclose(m.active_center, (0, 0, 4), atol=1e-8)
        m.promote_current_sketch(allow_empty=True)
        self.assertTrue(self.plotter.actors['main_part'].GetVisibility())
        self.move((2, 1, 4))
        self.assertEqual(m.hover_target, ('face', self.top))
        self.assertIsNotNone(m.hover_actor)

        m.history_edit_graph.edit(m.history_edit_id, parameters={
            'points': {'p': [-1, 0], 'q': [1, 0]},
            'entities': [{'type': 'line', 'points': ['p', 'q']}],
        })
        m.render_history_sketch()
        self.move((0, 0, 4))
        self.assertEqual(m.hover_target[0], 'segment')
        self.assertIsNotNone(m.hover_actor)
        self.move(tuple(m.get_global_pos_in_sketch((-1, 0))))
        self.assertEqual(m.hover_target, ('point', 'p'))
        self.assertIsNotNone(m.hover_actor)
        self.move((30, 30, 4))
        self.assertIsNone(m.hover_actor)

    def test_no_preselection_highlights_planar_support_before_click(self):
        m = self.manager
        self.create()
        self.assertTrue(m.selecting_sketch_plane)
        self.move((2, 1, 4))
        self.assertEqual(m.hover_target, ('face', self.top))
        self.assertIsNotNone(m.hover_actor)
        m._on_click()
        self.assertTrue(m.sketch_editing)
        self.assertIsNone(m.hover_actor)

    def test_preselected_construction_plane_starts_without_second_click(self):
        m = self.manager
        plane = m.create_offset_plane('XY', 7.)
        m.select_scene_target(('actor', self.plotter.actors[plane['name']]))
        self.create()
        self.assertTrue(m.sketch_editing)
        self.assertFalse(m.selecting_sketch_plane)
        np.testing.assert_allclose(m.active_center, (0, 0, 7))

    def test_curved_or_multiple_faces_keep_interactive_plane_picker(self):
        m = self.manager
        for indices in [(self.curve,), (self.curve, self.top)]:
            for index in indices:
                m.select_scene_target(('face', index), extend=True)
            self.create()
            self.assertFalse(m.sketch_editing)
            self.assertTrue(m.selecting_sketch_plane)
            m.cancel_pending_selection()

    def test_cancel_does_not_reveal_a_hidden_body(self):
        m = self.manager
        body = self.plotter.actors['main_part']
        body.SetVisibility(False)
        m.project_selection.select([('origin', 'XY')])
        self.create()
        self.assertTrue(m.sketch_editing)
        m.cancel_history_sketch()
        self.assertFalse(body.GetVisibility())
