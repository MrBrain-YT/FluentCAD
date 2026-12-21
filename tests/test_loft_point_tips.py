"""Sharp and smooth native Loft ends from persistent sketch/construction points."""
import math
import unittest
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies


def apex_graph():
    base = Feature.create('Rim plane', 'datum_plane', {})
    rim = Feature.create('Rim', 'planar_sketch', {'points': {'o': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 'radius'}]}, base.id)
    top = Feature.create('Apex plane', 'datum_plane', {'origin': [0., 0., 10.]})
    apex = Feature.create('Apex sketch', 'planar_sketch', {'points': {'tip': ['offset', 0.]},
        'entities': []}, top.id)
    graph = FeatureGraph([base, rim, top, apex], {'radius': '3', 'offset': '0', 'w': '1'})
    return graph, rim, apex


def tip_step(rim, apex, mode):
    choice = {'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip', 'mode': mode}
    if mode == 'point_tangent':
        choice['weight'] = 'w'
    return Feature.create('Point Loft', 'loft', {
        'sections': [{'sketch_id': rim.id, 'profile_index': 0}],
        'loft_point_tips': {'end': choice},
    })


class LoftPointTipsTest(unittest.TestCase):
    def test_exact_native_cone_and_axis_tangent_dome(self):
        graph, rim, apex = apex_graph()
        sharp = tip_step(rim, apex, 'sharp')
        conical = graph.inserting(4, [sharp])
        self.assertAlmostEqual(conical.latest_solid.volume, 30 * math.pi, places=7)
        self.assertTrue(any(face.geom_type == cad.GeomType.CONE for face in conical.latest_solid.faces()))
        self.assertEqual(feature_dependencies(sharp), {rim.id, apex.id})
        smooth = tip_step(rim, apex, 'point_tangent')
        domed = graph.inserting(4, [smooth])
        surface = next(face for face in domed.latest_solid.faces() if face.geom_type == cad.GeomType.REVOLUTION)
        self.assertGreater(domed.latest_solid.volume, conical.latest_solid.volume)
        self.assertEqual(sum(f.geom_type == cad.GeomType.PLANE for f in domed.latest_solid.faces()), 1)
        near = max((surface.position_at(u, v) for u, v in ((.33, .0001), (.33, .9999))), key=lambda p: p.Z)
        self.assertAlmostEqual(near.Z, 10., places=4)
        self.assertGreater(abs(surface.normal_at(near).Z), .999)
        first_volume = domed.latest_solid.volume
        domed.set_parameters({'radius': '3', 'offset': '0', 'w': '2'})
        self.assertGreater(domed.latest_solid.volume, first_volume)
        with self.assertRaisesRegex(ValueError, 'circular section axis'):
            domed.set_parameters({'radius': '3', 'offset': '2', 'w': '2'})
        self.assertIn(smooth.id, domed.with_suppression([apex.id], True).blocked)

    def test_named_point_reselection_and_loft_dialog_does_not_commit_preview(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, rim, apex = apex_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(rim.id, 0)], [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.ok.isEnabled())
        picker, mode, weight = dialog.tip_widgets['end']
        plotter.camera.position = (20., -26., 18.)
        plotter.camera.focal_point = (0., 0., 5.)
        plotter.camera.SetViewUp(0., 0., 1.)
        plotter.camera.parallel_scale = 8.
        plotter.enable_parallel_projection()
        dialog.tip_pick_buttons['end'].click()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNotNone(dialog.tip_cloud)
        plotter.renderer.SetWorldPoint(0., 0., 10., 1.)
        plotter.renderer.WorldToDisplay()
        x, y = plotter.renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        dialog.scene_click()
        self.assertEqual(picker.currentData(), {'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip'})
        self.assertIsNone(dialog.tip_cloud)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 30 * math.pi, places=7)
        mode.setCurrentIndex(mode.findData('point_tangent'))
        volume = dialog.result_shape.volume
        weight.setValue(2.)
        self.assertGreater(dialog.result_shape.volume, volume)
        step = dialog.candidate.features[-1]
        self.assertEqual(step.parameters['loft_point_tips']['end']['mode'], 'point_tangent')
        saved_pick = picker.currentData()
        dialog.tip_clear_buttons['end'].click()
        self.assertIsNone(picker.currentData())
        self.assertFalse(dialog.tip_clear_buttons['end'].isEnabled())
        self.assertEqual(dialog.sections, [(rim.id, 0)])
        self.assertIsNone(dialog.candidate)
        self.assertFalse(dialog.ok.isEnabled())
        picker.setCurrentIndex(picker.findData(saved_pick))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters['loft_point_tips']['end'],
                         step.parameters['loft_point_tips']['end'])
        self.assertIs(manager.parametric_graph, graph)
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        app.processEvents()
