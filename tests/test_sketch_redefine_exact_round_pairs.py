"""Exact face-pair sections remain independent when the receiving datum moves."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtWidgets

import build123d as cad
import test_exact_cylinder_rail_section as rail
import test_exact_coaxial_round_section as coaxial
import test_exact_toroidal_round_section as torus
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import FACE_PAIR_GROUP, make_face_pair_intersection
from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS

def make_pair(name):
    if name == 'rails':
        graph, first, second, receiver = rail.fixture()
        link, geometry = make_face_pair_intersection(*rail.selection(graph, first), *rail.selection(graph, second), exact_cylinder=True)
    elif name == 'coaxial':
        graph, first, second, receiver = coaxial.fixture()
        link, geometry = make_face_pair_intersection(*coaxial.selection(graph, first), *coaxial.second_selection(graph, second), exact_coaxial=True)
    else:
        graph, first, second, receiver = torus.fixture()
        link, geometry = make_face_pair_intersection(*torus.selection(graph, first, cad.GeomType.TORUS),
                                                      *torus.selection(graph, second, cad.GeomType.SPHERE), exact_toroidal=True)
    witness = geometry.edges[0][1]
    frame = ({'origin': [0., witness.center().Y, 0.], 'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.]}
             if name == 'rails' else {'origin': [0., 0., witness.arc_center.Z]})
    plane = Feature.create('Datum through first branch', 'datum_plane', frame)
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [plane])
    graph.edit(receiver.id, parameters={'points': {'p': [11., 0.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'links': [link]})
    return graph, first, second, receiver, plane, link, geometry

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_origin_supports, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


class RedefineExactRoundPairsTest(TestCase):
    def assert_same_directed_edges(self, old, new):
        self.assertEqual(len(old), len(new))
        for (old_name, before), (new_name, after) in zip(old, new, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(before.geom_type, after.geom_type)
            self.assertEqual(before.is_forward, after.is_forward)
            self.assertEqual(before.is_closed, after.is_closed)
            self.assertAlmostEqual(before.length, after.length, places=8)
            for t in (0., .17, .41, .66, .82, 1.):
                self.assertLess((before.position_at(t) - after.position_at(t)).length, 2.e-8)

    def test_native_rails_and_both_round_pair_modes_retain_names_roles_and_closed_seams(self):
        for kind in ('rails', 'coaxial', 'torus'):
            with self.subTest(kind=kind):
                graph, first, second, receiving, support, recipe, geometry = make_pair(kind)
                old = graph.results[receiving.id]
                baseline = graph.to_data()
                plan = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
                retained = plan.graph.results[receiving.id]
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertEqual(retained.reference_section_curves, set(names))
                self.assertNotIn(names[0], retained.off_plane_edge_names)
                self.assertIn(names[1], retained.off_plane_edge_names)
                self.assertFalse(retained.unresolved_section_curves)
                self.assertEqual(retained.profile_keys, old.profile_keys)
                self.assertAlmostEqual(retained.profiles[0].area, math.pi * 1.5**2, places=8)
                for source in (first, second):
                    self.assertEqual(plan.graph.feature_step(source.id), graph.feature_step(source.id))
                link, = plan.graph.feature_step(receiving.id).parameters['links']
                self.assertEqual({key: value for key, value in link.items() if key != 'fallback'}, recipe)
                self.assertEqual(link, graph.feature_step(receiving.id).parameters['links'][0])
                self.assert_same_directed_edges(old.linked_edges, retained.linked_edges)
                self.assertFalse(lost_projections(plan.graph, receiving.id))
                self.assertEqual(graph.to_data(), baseline)

    def test_round_pair_edit_after_reopen_follows_body_not_the_new_receiving_plane(self):
        for kind, update in (('rails', {'offset': '8 mm'}), ('coaxial', {'rise': '-2 mm'}), ('torus', {'rise': '1 mm'})):
            with self.subTest(kind=kind):
                graph, _, _, receiving, support, line, _ = make_pair(kind)
                plan = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Moved receiver with exact face-pair section.fcad')
                    save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                prior = opened.results[receiving.id]
                opened.set_parameters(update)
                current = opened.results[receiving.id]
                self.assertEqual(current.profile_keys, prior.profile_keys)
                self.assertEqual(opened.feature_step(receiving.id).input_id, support.id)
                self.assertEqual(current.reference_section_curves, set(plan.fixed_live_curves))
                self.assertFalse(current.unresolved_section_curves)
                for (prior_name, before), (current_name, after) in zip(prior.linked_edges, current.linked_edges, strict=True):
                    self.assertEqual(prior_name, current_name)
                    self.assertGreater((before.position_at(.5) - after.position_at(.5)).length, .1)
                    self.assertEqual(before.geom_type, after.geom_type)
                self.assertEqual(opened.feature_step(receiving.id).parameters['links'][0]['section_roles'],
                                 line['section_roles'])

    def test_redefine_admits_only_live_witnessed_rails_not_legacy_generic_pairs(self):
        graph, first, second, receiving, support, recipe, _ = make_pair('rails')
        graph.set_parameters({'offset': '12 mm'})
        names = {name for name, _ in graph.results[receiving.id].linked_edges}
        self.assertEqual(lost_projections(graph, receiving.id)[0].identifier, recipe['id'])
        visible = dict(named_surface_projection_curves(graph.results[receiving.id]))
        self.assertFalse({f'derived:{name}' for name in names} & visible.keys())
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        graph.set_parameters({'offset': '6 mm'})
        selected_faces = (*rail.selection(graph, first), *rail.selection(graph, second))
        tracked, geometry = make_face_pair_intersection(*selected_faces)
        self.assertEqual(tracked['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
        self.assertEqual(len(tracked['section_roles']), 2)
        step = graph.feature_step(receiving.id)
        graph.edit(receiving.id, parameters={**step.parameters, 'links': [tracked]})
        live = graph.results[receiving.id]
        self.assertFalse(lost_projections(graph, receiving.id))
        before = graph.to_data()
        plan = redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
        self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in geometry.edges))
        self.assert_same_directed_edges(live.linked_edges, plan.graph.results[receiving.id].linked_edges)
        self.assertEqual(graph.to_data(), before)

        # Reconstruct the untracked recipe of an existing generic link.
        # A fresh link from these same cylindrical faces is witnessed by B66.
        general, _ = make_face_pair_intersection(*selected_faces, link_id=recipe['id'])
        self.assertEqual(general['direction_mode'], FACE_PAIR_GROUP)
        step = graph.feature_step(receiving.id)
        graph.edit(receiving.id, parameters={**step.parameters, 'links': [general]})
        self.assertFalse(lost_projections(graph, receiving.id))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'included, or intersection'):
            redefine_sketch_plane(graph, receiving.id, support.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_real_browser_transaction_preserves_world_arcs_camera_and_has_one_global_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiving, support, _, geometry = make_pair('coaxial')
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        owner.report_status = lambda _message: None
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        baseline = graph.to_data()
        seen = []

        def choose(dialog):
            def inspect():
                dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
                if dialog.plan is not None:
                    seen.append((dialog.plan.fixed_live_curves, dialog.confirm.isEnabled(),
                                 manager.parametric_graph.to_data(), plotter.camera_position))
                    dialog.confirm.click()
                else:
                    seen.append(dialog.review_label.text())
                    dialog.reject()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(compatible_redefine_origin_supports(graph, receiving.id))
        self.assertTrue(owner.redefine_project_sketch_plane(receiving.id), seen)
        self.assertEqual(seen, [(tuple(name for name, _ in geometry.edges), True, baseline, camera)])
        result = manager.parametric_graph
        self.assertEqual(result.feature_step(receiving.id).input_id, support.id)
        self.assert_same_directed_edges(graph.results[receiving.id].linked_edges, result.results[receiving.id].linked_edges)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
