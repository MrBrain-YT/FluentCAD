"""Blend follows the named end of projected curves, not reused OCC edge orientation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from test_sketch_curve_blend import derivative
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_curve_blend import add_curve_blend, inspect_blend_continuity, projected_blend_support
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def projected_scene():
    source_plane = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 6.]})
    target_plane = Feature.create('Target plane', 'datum_plane', {})
    source = Feature.create('Source', 'planar_sketch', {
        'points': {'A0': [-6., -2.], 'A1': [-2., -2.], 'B0': [2., 2.], 'B1': [6., 2.]},
        'entities': [{'type': 'line', 'points': ['A0', 'A1']}, {'type': 'line', 'points': ['B0', 'B1']}],
    }, source_plane.id)
    base = FeatureGraph([source_plane, target_plane, source])
    state = base.results[source.id]
    links = [make_sketch_link('project', 'sketch_curve', source.id, state, ordinal, None, cad.Plane.XY,
                              link_id=identifier)[0]
             for ordinal, identifier in enumerate(('left_provenance', 'right_provenance'))]
    target = Feature.create('Target', 'planar_sketch', {'links': links, 'entities': [], 'points': {}}, target_plane.id)
    return source, target, FeatureGraph([*base.features, target])


def refs():
    return [projected_blend_support('left_provenance:link', 1), projected_blend_support('right_provenance:link', 0)]


class ProjectedBlendTest(unittest.TestCase):
    def assertG2(self, sketch, start, end):
        _, edge = indexed_sketch_edges(sketch.tools[0], tuple(sketch.plane.z_dir))[0]
        np.testing.assert_allclose(derivative(edge, 0)[0], start, atol=1e-8)
        np.testing.assert_allclose(derivative(edge, 1)[0], end, atol=1e-8)
        for join in inspect_blend_continuity(sketch, 0)[1]:
            self.assertLess(join.gap_mm, 1e-8)
            self.assertLess(join.tangent_angle_deg, 1e-7)
            self.assertLess(join.curvature_error_per_mm, 1e-8)

    def test_exact_named_ends_follow_source_rotation_and_safe_restart(self):
        source, target, graph = projected_scene()
        self.assertEqual(graph.results[target.id].live_blend_projections, {item['edge'] for item in refs()})
        attached = add_curve_blend(graph, target.id, refs(), 'G2')
        state = attached.results[target.id]
        self.assertG2(state, [-2., -2., 0.], [2., 2., 0.])
        previous_key = state.projectable_curves[0][0]
        params = next(feature for feature in attached.features if feature.id == source.id).parameters
        # An endpoint must follow its authored name even after a half turn,
        # where matching the closest previous positions would reverse both.
        params['points'] = {name: [-p[0] + 15., -p[1] + 9.] for name, p in params['points'].items()}
        attached.edit(source.id, parameters=params)
        state = attached.results[target.id]
        self.assertG2(state, [17., 11., 0.], [13., 7., 0.])
        self.assertEqual(state.projectable_curves[0][0], previous_key)
        self.assertFalse(attached.link_issues)

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'projected.fcad'
            save_snapshot(path, None, [], [], feature_graph=attached)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertG2(reopened.results[target.id], [17., 11., 0.], [13., 7., 0.])
        lost = reopened.with_suppression([source.id], True)
        if target.id not in lost.results:
            # Timeline-level suppression can block the whole sketch. The
            # fallback path is independently covered by an unresolved curve.
            self.assertIn(target.id, lost.blocked)
        else:
            self.assertEqual(lost.results[target.id].live_blend_projections, frozenset())
            self.assertG2(lost.results[target.id], [17., 11., 0.], [13., 7., 0.])

    def test_missing_source_projection_retains_known_blend_and_refuses_new_attachment(self):
        source, target, graph = projected_scene()
        attached = add_curve_blend(graph, target.id, refs(), 'G2')
        params = next(feature for feature in attached.features if feature.id == source.id).parameters
        params['entities'].pop(0)
        attached.edit(source.id, parameters=params)
        self.assertIn('left_provenance', attached.link_issues[target.id])
        state = attached.results[target.id]
        self.assertG2(state, [-2., -2., 0.], [2., 2., 0.])
        self.assertEqual(state.live_blend_projections, {'right_provenance:link'})
        before = attached.to_data()
        with self.assertRaisesRegex(ValueError, 'live'):
            add_curve_blend(attached, target.id, refs(), 'G1')
        self.assertEqual(attached.to_data(), before)

    def test_actual_viewport_projects_distinct_curves_and_creates_native_connector(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, target, graph = projected_scene()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(target.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.parallel_scale = 13.
        plotter.render()
        manager.start_sketch_blend()
        session = manager.sketch_modifier
        session.set_continuity('G2')
        for cursor, expected in (((-2.7, -2., 0.), refs()[0]), ((2.65, 2., 0.), refs()[1])):
            plotter.renderer.SetWorldPoint(*cursor, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            self.assertIsNotNone(session.target)
            self.assertEqual(session.target[1], expected)
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            manager._on_click()
        self.assertG2(manager.history_edit_graph.results[target.id], [-2., -2., 0.], [2., 2., 0.])
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
