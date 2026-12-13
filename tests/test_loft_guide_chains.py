"""One reviewed rail can traverse several tangent native sketch segments."""
import math
import unittest
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.loft_guide_chains import composite_guide_edge, reviewed_loft_guide_chain
from UI.model.sketch_sweep import sweep_curves
from UI.model.ActionManager import ActionManager


def chain_graph():
    features, sections = [], []
    for z in (0., 4., 10.):
        plane = Feature.create(f'Plane {z}', 'datum_plane', {'origin': [0., 0., z]})
        sketch = Feature.create(f'Rim {z}', 'planar_sketch', {'points': {'o': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2.}]}, plane.id)
        features.extend((plane, sketch))
        sections.append(sketch)
    plane = Feature.create('Guide plane', 'datum_plane', {'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.]})
    guide = Feature.create('Tangent rail', 'planar_sketch', {'points': {
        'p': [2., 0.], 'm': ['mid_x', 4.], 'q': [2., 10.]},
        'entities': [{'type': 'line', 'points': ['p', 'm', 'q']}]}, plane.id)
    features.extend((plane, guide))
    graph = FeatureGraph(features, {'mid_x': '2'})
    refs = [ref for ref, _ in sweep_curves({guide.id: graph.results[guide.id]})]
    return graph, sections, guide, refs


class LoftGuideChainTest(unittest.TestCase):
    def test_exact_native_line_arc_composite_in_both_orientations(self):
        arc = cad.Edge.make_circle(10., cad.Plane((0, 10, 0)), -90., 0.)
        line = cad.Edge.make_line((-10., 0., 0.), (0., 0., 0.))
        for edges in ((line, arc), (arc.reversed(), line.reversed())):
            merged = composite_guide_edge(edges)
            self.assertAlmostEqual(merged.length, 10. + 5. * math.pi, places=8)
            self.assertLess((merged.position_at(0) - edges[0].position_at(0)).length, 1.e-8)
            self.assertLess((merged.position_at(1) - edges[-1].position_at(1)).length, 1.e-8)
            self.assertTrue(merged.is_valid)
        with self.assertRaisesRegex(ValueError, 'tangentially'):
            composite_guide_edge((line, cad.Edge.make_line((0., 0., 0.), (0., 10., 0.))))

    def test_saved_chain_intersects_all_sections_and_rejects_later_a_kink(self):
        graph, sections, guide, refs = chain_graph()
        chain = reviewed_loft_guide_chain(refs[-1], graph.results)
        self.assertEqual({tuple(row[:2]) for row in chain}, set(refs))
        step = Feature.create('Grouped rail Loft', 'loft', {
            'sections': [{'sketch_id': section.id, 'profile_index': 0} for section in sections],
            'loft_guide_chains': [chain],
        })
        result = graph.inserting(len(graph.features), [step])
        self.assertIn(guide.id, feature_dependencies(step))
        self.assertAlmostEqual(result.latest_solid.volume, 40 * math.pi, delta=1.e-5)
        with self.assertRaisesRegex(ValueError, 'tangentially'):
            result.set_parameters({'mid_x': '3'})
        self.assertAlmostEqual(result.latest_solid.volume, 40 * math.pi, delta=1.e-5)

    def test_extend_a_selected_segment_changes_failed_preview_into_one_valid_rail(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sections, _guide, refs = chain_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.show(auto_close=False)
        with patch.object(manager, 'selected_sketch_operation_inputs',
                          return_value=([(section.id, 0) for section in sections], [refs[0]])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.choose_guides.setChecked(True)
        self.assertTrue(dialog.grow_guide.isEnabled())
        dialog.grow_guide.click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(len(dialog.guide_chains), 1)
        self.assertEqual(dialog.guides, [])
        self.assertAlmostEqual(dialog.result_shape.volume, 40 * math.pi, delta=1.e-5)
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        app.processEvents()
