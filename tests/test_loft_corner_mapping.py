"""Saved native corners control the actual Loft seam, not only its labels."""
import unittest
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.loft_corner_mapping import build_corner_matched_loft, corner_options


def polygon_model():
    features, sketches = [], []
    for z in (0., 5., 10.):
        plane = Feature.create(f'Plane {z}', 'datum_plane', {'origin': [0., 0., z]})
        sketch = Feature.create(f'Rectangle {z}', 'planar_sketch',
            {'points': {'a': [0., 0.], 'b': [6., 0.], 'c': [6., 4.], 'd': [0., 4.]},
             'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]}, plane.id)
        features.extend((plane, sketch))
        sketches.append(sketch)
    return FeatureGraph(features), sketches


def _selection(section, name):
    return {'kind': 'sketch_point', 'feature_id': section.id, 'name': name}


class LoftCornerMappingTest(unittest.TestCase):
    def test_graph_uses_authored_matching_and_changes_geometry_for_a_real_corner_twist(self):
        graph, sections = polygon_model()
        params = {'sections': [{'sketch_id': sketch.id, 'profile_index': 0} for sketch in sections],
                  'loft_corner_refs': [_selection(sketch, 'a') for sketch in sections]}
        step = Feature.create('Matched Loft', 'loft', params)
        straight = graph.inserting(len(graph.features), [step])
        self.assertAlmostEqual(straight.latest_solid.volume, 240., places=7)
        from dataclasses import replace
        altered = replace(step, parameters={**params, 'loft_corner_refs': [
            _selection(sections[0], 'a'), _selection(sections[1], 'a'), _selection(sections[2], 'b')]})
        turned = straight.replacing(altered)
        self.assertTrue(turned.latest_solid.is_valid)
        self.assertLess(turned.latest_solid.volume, 239.)
        seam = [edge for edge in turned.latest_solid.edges() if
                any((edge.position_at(0) - a).length + (edge.position_at(1) - b).length < 1.e-7
                    for a, b in ((cad.Vector(0, 0, 0), cad.Vector(6, 0, 10)),
                                 (cad.Vector(6, 0, 10), cad.Vector(0, 0, 0))))]
        self.assertEqual(len(seam), 1)
        self.assertLess(seam[0].distance_to(cad.Vertex(0, 0, 5)), 1.e-7)
        with self.assertRaisesRegex(ValueError, 'same source'):
            turned.replacing(replace(step, parameters={**params, 'loft_corner_refs': [
                _selection(sections[0], 'a'), _selection(sections[0], 'a'), _selection(sections[2], 'b')]}))

    def test_face_vertex_matching_references_the_actual_source_and_rejects_mismatched_corners(self):
        shape = cad.Box(6., 4., 10., align=(cad.Align.MIN, cad.Align.MIN, cad.Align.MIN))
        ends = [face for face in shape.faces() if abs(face.normal_at().Z) > .99]
        choices = [corner_options('native-solid', shape, face) for face in ends]
        self.assertEqual([len(group) for group in choices], [4, 4])
        self.assertTrue(all(ref['kind'] == 'vertex' for group in choices for _, ref, _ in group))
        with self.assertRaisesRegex(ValueError, 'side count'):
            build_corner_matched_loft(
                [ends[0], cad.Face(cad.Wire.make_polygon([(0., 0., 30.), (4., 0., 30.), (4., 4., 30.)]))],
                [ends[0].vertices()[0].center(), cad.Vector(0., 0., 30.)])

    def test_dialog_corner_picks_survive_order_changes_and_are_not_committed_by_preview(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sections = polygon_model()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(section.id, 0) for section in sections], [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        dialog.match_corners.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        for i, section in enumerate(sections):
            dialog.order.setCurrentRow(i)
            dialog.corner_choices.setCurrentIndex(dialog.corner_choices.findData(_selection(section, 'a')))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 240., places=7)
        self.assertIsNotNone(dialog.corner_actor)
        dialog.order.setCurrentRow(0)
        dialog.move_section(1)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.move_section(-1)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters['loft_corner_refs'],
                         [_selection(sketch, 'a') for sketch in sections])
        dialog.reject()
        self.assertIsNone(dialog.corner_actor)
        self.assertIs(manager.parametric_graph, graph)
        app.processEvents()
