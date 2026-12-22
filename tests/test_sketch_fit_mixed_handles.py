"""Simultaneous native endpoint, interior tangent and curvature handles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np
from OCP.gp import gp_Pnt, gp_Vec
import pyvista as pv
from PySide6 import QtWidgets

from test_sketch_fit_curvature import scene
from test_sketch_fit_workflows import fit
from UI.main.content import LayoutManager
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_curvature import current_fit_curvature, fit_curvature_graph
from UI.model.sketch_fit_geometry import MIXED_FIT_HANDLES_ARCHIVE, has_mixed_fit_handles
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_tangent import remove_tangent_handle, tangent_graph
from UI.model.sketch_fit_tangent_session import HANDLE_SCALE, SketchFitTangentSession
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.sketch_move import transform_sketch_selection
from UI.model.sketch_scale import scale_sketch_selection
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_tangent_basis import signed_curvature


class ActorFixture:
    """Create real VTK mappers but never open a display or render a window."""
    def __init__(self):
        self.actors = []

    def add_mesh(self, mesh, **_):
        actor = pv.Actor(mapper=pv.DataSetMapper(dataset=mesh))
        self.actors.append(actor)
        return actor

    def add_points(self, points, **kw):
        return self.add_mesh(pv.PolyData(points), **kw)

    def remove_actor(self, actor, **_):
        self.actors.remove(actor)

    def render(self):
        pass


class MixedFitHandlesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.sketch, self.graph = scene()
        self.key = self.sketch.id
        self.samples = np.linspace(0., 4., 257)

    def curve(self, graph):
        return fit(graph.results[self.key])

    def mixed(self):
        result = tangent_graph(self.graph, self.key, 0, 0, [3.2, 1.4])
        result = tangent_graph(result, self.key, 0, 1, [4.1, 2.2])
        result = interior_tangent_graph(result, self.key, 0, 1, [3.4, .7])
        result = interior_tangent_graph(result, self.key, 0, 2, [4.1, -.4])
        return fit_curvature_graph(result, self.key, 0, 2, -.12)

    def test_native_mixed_derivatives_and_c2_continuity_on_rotated_plane(self):
        mixed = self.mixed()
        result = mixed.results[self.key]
        curve = self.curve(mixed)
        positions = self.curve(self.graph)(np.arange(5))
        np.testing.assert_allclose(curve(np.arange(5)), positions, atol=1e-10)
        derivatives = {0: [3.2, 1.4], 1: [3.4, .7], 2: [4.1, -.4], 4: [4.1, 2.2]}
        for station, derivative in derivatives.items():
            np.testing.assert_allclose(curve(station, 1), derivative, atol=1e-9)
        self.assertAlmostEqual(current_fit_curvature(mixed, self.key, 0, 2), -.12, places=9)

        normal = np.asarray(tuple(result.plane.z_dir))
        x, y = map(lambda value: np.asarray(tuple(value)), (result.plane.x_dir, result.plane.y_dir))
        native = indexed_sketch_edges(result.tools[0], normal)
        self.assertEqual([index for index, _ in native], list(range(4)))
        adjacent = {}
        for index, edge in native:
            adaptor = edge.geom_adaptor()
            width = adaptor.LastParameter() - adaptor.FirstParameter()
            self.assertTrue(edge.is_valid)
            for station, frac in ((index, 0.), (index + 1, 1.)):
                p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
                adaptor.D2(adaptor.FirstParameter() + frac * width, p, d1, d2)
                expected = result.plane.from_local_coords((*curve(station), 0.))
                np.testing.assert_allclose(p.Coord(), tuple(expected), atol=1e-9)
                local_d = curve(station, 1)
                np.testing.assert_allclose(np.asarray(d1.Coord()) * width,
                                           local_d[0] * x + local_d[1] * y, atol=1e-8)
                world_k = signed_curvature(np.asarray(d1.Coord()), np.asarray(d2.Coord()), normal)[0]
                self.assertAlmostEqual(world_k, signed_curvature(curve(station, 1), curve(station, 2))[0], places=7)
                derivative2 = np.asarray(d2.Coord()) * width**2
                if station in adjacent:
                    np.testing.assert_allclose(derivative2, adjacent[station], atol=1e-7)
                adjacent[station] = derivative2

    def test_activation_and_removal_preserve_other_authored_handles(self):
        original = interior_tangent_graph(self.graph, self.key, 0, 2, [4.1, -.4])
        original = fit_curvature_graph(original, self.key, 0, 2, -.12)
        before = original.to_data()
        active = tangent_graph(original, self.key, 0, 0)
        np.testing.assert_allclose(self.curve(active)(self.samples), self.curve(original)(self.samples), atol=1e-9)
        changed = tangent_graph(active, self.key, 0, 0, [3.2, 1.4])
        np.testing.assert_allclose(self.curve(changed)(2., 1), [4.1, -.4], atol=1e-9)
        self.assertAlmostEqual(current_fit_curvature(changed, self.key, 0, 2), -.12, places=9)
        self.assertGreater(np.linalg.norm(self.curve(changed)(.25) - self.curve(original)(.25)), 1e-3)
        new_inner = interior_tangent_graph(changed, self.key, 0, 1)
        np.testing.assert_allclose(self.curve(new_inner)(self.samples), self.curve(changed)(self.samples), atol=1e-9)
        removed_inner = interior_tangent_graph(new_inner, self.key, 0, 1, remove=True)
        self.assertEqual(removed_inner.to_data(), changed.to_data())
        reset = remove_tangent_handle(changed, self.key, 0, 0)
        self.assertEqual(reset.to_data(), before)
        self.assertEqual(original.to_data(), before)
        for edit in (lambda: insert_fit_point(changed, self.key, 0, 1, .5),
                     lambda: toggle_fit_spline_closed(changed, self.key, 0),
                     lambda: tangent_graph(changed, self.key, 0, 0, [0., 0.])):
            with self.assertRaises(ValueError):
                edit()

    def test_archive_version_requires_coexistence_and_protects_history_and_draft(self):
        mixed = self.mixed()
        data = mixed.to_data()
        with TemporaryDirectory() as root:
            path, wrong = (Path(root) / name for name in ('mixed.fcad', 'mislabeled.fcad'))
            for slot in ('plain', 'live', 'undo', 'redo', 'draft'):
                with self.subTest(slot=slot):
                    graph = mixed if slot == 'live' else self.graph
                    history = {key: [data] if key == slot else [] for key in ('undo', 'redo')}
                    draft = {'graph': data, 'sketch_id': self.key, 'is_new': False} if slot == 'draft' else None
                    save_snapshot(path, None, [], [], feature_graph=graph, graph_history=history, sketch_draft=draft)
                    load_snapshot(path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                    with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                        for name in reader.namelist():
                            contents = reader.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(contents)
                                self.assertEqual(manifest['version'], 1 if slot == 'plain' else MIXED_FIT_HANDLES_ARCHIVE)
                                manifest['version'] = MIXED_FIT_HANDLES_ARCHIVE if slot == 'plain' else 38
                                contents = json.dumps(manifest)
                            writer.writestr(name, contents)
                    with self.assertRaisesRegex(ValueError, 'mixed endpoint/interior'):
                        load_snapshot(wrong)
            # Distinct legacy endpoint/interior-only entities do not require a new version.
            raw = self.graph.to_data()
            params = raw['features'][-1]['parameters']
            params['entities'] = [{'type': 'fit_spline', 'fit_end_tangents': [[3., 1.], None]},
                                  {'type': 'fit_spline', 'fit_curvatures': [None, .1, None]}]
            self.assertFalse(has_mixed_fit_handles([raw]))

    def test_similarities_transform_both_derivative_types_and_curvature(self):
        mixed = self.mixed()
        original = self.curve(mixed)(self.samples)
        rotated = transform_sketch_selection(mixed, self.key, [('entity', 0)], (17., -6.), 90., False)
        result = rotated.results[self.key].entities[0]
        np.testing.assert_allclose(result['fit_end_tangents'][0], [-1.4, 3.2], atol=1e-9)
        np.testing.assert_allclose(result['fit_interior_tangents'][1], [.4, 4.1], atol=1e-9)
        expected = np.c_[-original[:, 1], original[:, 0]] + [17., -6.]
        np.testing.assert_allclose(self.curve(rotated)(self.samples), expected, atol=1e-8)
        resized = scale_sketch_selection(rotated, self.key, [('entity', 0)], [17., -6.], .8)
        np.testing.assert_allclose(self.curve(resized)(self.samples), .8*expected + .2*np.array([17., -6.]), atol=1e-8)
        self.assertAlmostEqual(current_fit_curvature(resized, self.key, 0, 2), -.15, places=8)

    def test_mixed_handles_survive_copy_to_another_plane_and_dxf_export(self):
        import ezdxf
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_clipboard import capture_sketch_selection
        from UI.model.sketch_dxf import export_sketch_dxf

        mixed = self.mixed()
        clipboard = capture_sketch_selection(mixed, self.key, [('entity', 0)])
        plane = Feature.create('Other plane', 'datum_plane', {'origin': [2., -4., 8.], 'normal': [1., 0., 0.]})
        sketch = Feature.create('Target sketch', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        transferred, _ = clipboard.paste(FeatureGraph([plane, sketch]), sketch.id, [24., 3.])
        result = transferred.results[sketch.id]
        local_delta = fit(result)(self.samples) - self.curve(mixed)(self.samples)
        np.testing.assert_allclose(local_delta, np.broadcast_to(local_delta[0], local_delta.shape), atol=1e-8)
        entry = result.entities[0]
        self.assertEqual(entry['fit_end_tangents'], [[3.2, 1.4], [4.1, 2.2]])
        self.assertEqual(entry['fit_interior_tangents'][1], [4.1, -.4])
        self.assertEqual(entry['fit_curvatures'][1], -.12)

        with TemporaryDirectory() as root:
            snapshot, dxf = (Path(root) / name for name in ('transfer.fcad', 'exact.dxf'))
            save_snapshot(snapshot, None, [], [], feature_graph=transferred)
            reloaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reloaded.to_data(), transferred.to_data())
            export_sketch_dxf(reloaded.results[sketch.id], dxf)
            drawing = ezdxf.readfile(dxf)
            self.assertFalse(drawing.audit().has_errors)
            native = indexed_sketch_edges(result.tools[0], tuple(result.plane.z_dir))
            exported = list(drawing.modelspace().query('SPLINE'))
            self.assertEqual(len(native), len(exported))
            for (_, edge), exported_edge in zip(native, exported, strict=True):
                adaptor = result.plane.to_local_coords(edge).geom_adaptor()
                curve = exported_edge.construction_tool()
                for fraction in np.linspace(0., 1., 33):
                    u = adaptor.FirstParameter() + fraction * (adaptor.LastParameter() - adaptor.FirstParameter())
                    np.testing.assert_allclose(tuple(curve.point(fraction)), adaptor.Value(u).Coord(), atol=1e-8)

    def test_endpoint_drag_preview_uses_same_curve_as_committed_native_graph(self):
        graph = self.mixed()
        plotter = ActorFixture()
        base_actor = plotter.add_mesh(pv.Line((0., 0., 0.), (1., 1., 0.)))
        manager = SimpleNamespace(history_edit_graph=graph, history_edit_id=self.key,
                                  plotter=plotter, active_center=np.array([0., 0., 0.]),
                                  u_axis=np.array([1., 0., 0.]), v_axis=np.array([0., 1., 0.]),
                                  get_global_pos_in_sketch=lambda p: np.r_[p, 0.],
                                  history_segment_actors={base_actor: (0, 0, None, None)},
                                  status_callback=Mock())
        session = SketchFitTangentSession(manager, 0, 0)
        before = graph.to_data()
        try:
            expected = tangent_graph(graph, self.key, 0, 0, [3.8, 1.2])
            session._draw(np.array([3.8, 1.2]), changed=True)
            actual = session.curve_actor.mapper.dataset.points
            np.testing.assert_allclose(actual[:, :2], self.curve(expected)(session.samples), atol=2e-6)
            self.assertFalse(base_actor.GetVisibility())
            preview_actor = session.curve_actor
            session._draw(np.array([3.7, 1.1]), changed=True)
            self.assertIs(session.curve_actor, preview_actor)
            session.dragging = True
            session.clear_preview()
            self.assertTrue(base_actor.GetVisibility())
            self.assertIsNone(session.curve_actor)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
        finally:
            session.close()
        self.assertEqual(plotter.actors, [base_actor])

    def test_context_menu_offers_interior_controls_after_endpoint_handles(self):
        graph = self.mixed()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = SimpleNamespace(history_selection=('point', 'C'),
                                               history_selection_items=[('point', 'C')],
                                               history_edit_graph=graph, history_edit_id=self.key,
                                               selected_sketch_links=lambda: (),
                                               history_point_coincidences=lambda name: ())
        owner.start_sketch_move_command = Mock()
        owner.edit_fit_tangent = Mock()
        owner.edit_fit_curvature = Mock()
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertIn('Deactivate Tangent Handle', actions)
        self.assertIn('Remove Curvature Target…', actions)
        actions['Edit Tangent Handle'].trigger()
        owner.edit_fit_tangent.assert_called_once_with(0, 2, interior=True)
        actions['Edit Curvature Handle'].trigger()
        owner.edit_fit_curvature.assert_called_once_with(0, 2, 'C', drag=True)

        # A point that is simultaneously an endpoint of another authored
        # spline must not silently choose one of the two handles.
        from UI.model.feature_graph import FeatureGraph
        raw = graph.to_data()
        params = raw['features'][-1]['parameters']
        params['points'].update({'F': [7., 8.], 'G': [9., 12.]})
        params['entities'].append({'type': 'fit_spline', 'points': ['C', 'F', 'G']})
        owner.action_manager.history_edit_graph = FeatureGraph.from_data(raw)
        ambiguous = QtWidgets.QMenu()
        owner.add_sketch_context_items(ambiguous)
        labels = [action.text() for action in ambiguous.actions()]
        self.assertNotIn('Edit Tangent Handle', labels)
        self.assertNotIn('Activate Tangent Handle', labels)
        self.assertNotIn('Set Tangent Direction and Length…', labels)

    def test_precise_interior_edit_uses_actual_handle_with_endpoint_curvature_active(self):
        graph = self.mixed()
        owner = LayoutManager.__new__(LayoutManager)
        manager = SimpleNamespace(history_edit_graph=graph, history_edit_id=self.key,
                                  document_units='mm', _prepare_named_sketch=Mock(),
                                  record_sketch_constraint_change=Mock(), render_history_sketch=Mock(),
                                  sketch_activity_callback=Mock(), status_callback=Mock())
        owner.action_manager, owner.report_status = manager, self.fail
        def enter(panel):
            angle = panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentDirection')
            length = panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentLength')
            derivative = self.curve(graph)(2., 1)
            self.assertAlmostEqual(angle.value(), np.degrees(np.arctan2(derivative[1], derivative[0])), places=7)
            self.assertAlmostEqual(length.value(), np.linalg.norm(derivative)*HANDLE_SCALE, places=7)
            angle.setValue(12.)
            length.setValue(1.3)
            return QtWidgets.QDialog.Accepted
        owner.panel_inputs = SimpleNamespace(exec_dialog=enter)
        self.assertTrue(owner.edit_fit_tangent(0, 2, precise=True, interior=True))
        result = manager.history_edit_graph
        np.testing.assert_allclose(self.curve(result)(2., 1),
                                   1.3/HANDLE_SCALE*np.array([np.cos(np.radians(12.)), np.sin(np.radians(12.))]), atol=1e-9)
        np.testing.assert_allclose(self.curve(result)(0., 1), [3.2, 1.4], atol=1e-9)
        self.assertAlmostEqual(current_fit_curvature(result, self.key, 0, 2), -.12, places=8)
        manager.record_sketch_constraint_change.assert_called_once_with(result)


if __name__ == '__main__':
    unittest.main()
