"""Planar spring geometry, stable coiled attachments and operation state."""

from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.coil_dialog import CoilDialog
from UI.model.ActionManager import ActionManager
from UI.model.coil import COIL_SECTIONS, build_coil, coil_dimensions, coil_parameters, coil_path
from UI.model.coil_reference import (COIL_PHASE, COIL_REFERENCE_DIAMETER, MODEL_COIL_AXIS,
                                     reference_frame, resolve_model_coil_axis, serialize_coil_axis)
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.flat_spiral import SPIRAL_MODE
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot


def basic_stock():
    stock = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': ['r', 'h']})
    return stock, FeatureGraph([stock], {'r': 8., 'h': 12., 'angle': 90., 'pitch': 4.})


def find(shape, kind, geometry):
    items = shape.faces() if kind == 'face' else shape.edges()
    return next(i for i, element in enumerate(items) if element.geom_type == geometry)


def bind(stock, graph, *, kind='face', end='start'):
    idx = find(graph.latest_solid, kind, cad.GeomType.CYLINDER if kind == 'face' else cad.GeomType.CIRCLE)
    return serialize_coil_axis(stock.id, graph.latest_solid, graph.body_names[stock.id], kind, idx, end=end)


def spiral_args(**extra):
    return {'coil_mode': SPIRAL_MODE, 'coil_axis': {'kind': 'world', 'plane': 'XY'}, 'turns': 1.25,
            'radial_pitch': 4., 'diameter': 20., 'section_size': 1., **extra}


class FlatSpiralGeometryTests(unittest.TestCase):
    def test_exact_endpoints_in_an_oblique_frame_both_directions(self):
        frame = cad.Plane((7, -5, 6), x_dir=(1, 0, 0), z_dir=(0, 1, 1))
        dims = coil_dimensions(SPIRAL_MODE, turns=1.25, radial_pitch=4.)
        for left in (True, False):
            with self.subTest(left=left):
                path, profile, start, end = coil_path(frame, dims, 20., 2., 'round', 'center', left=left)
                tail = (0., -15. if left else 15., 0.)
                self.assertAlmostEqual(path.distance_to(cad.Vertex(*frame.from_local_coords(tail))), 0., places=6)
                self.assertLess((path.position_at(0.) - frame.from_local_coords((10., 0., 0.))).length, 1.e-6)
                self.assertLess((path.position_at(1.) - frame.from_local_coords(tail)).length, 1.e-6)
                self.assertEqual((start, end), (10., 15.))
                self.assertAlmostEqual(profile.area, math.pi)
                for i in range(25):
                    self.assertAlmostEqual(frame.to_local_coords(path.position_at(i / 24)).Z, 0., places=6)

    def test_constant_swept_section_and_inside_outside_order(self):
        dims = coil_dimensions(SPIRAL_MODE, turns=1.5, radial_pitch=4.)
        for section in COIL_SECTIONS:
            with self.subTest(section=section):
                results = [coil_path(cad.Plane.XY, dims, 20., 2., section, placement)
                           for placement in ('inside', 'center', 'outside')]
                self.assertLess(results[0][2], results[1][2])
                self.assertLess(results[1][2], results[2][2])
                native, face, _, _ = results[1]
                solid = build_coil(cad.Plane.XY, dims, 20., 2., section)
                self.assertTrue(solid.is_valid)
                self.assertAlmostEqual(solid.volume / (native.length * face.area), 1., places=4)
                self.assertAlmostEqual(solid.bounding_box().max.Z, -solid.bounding_box().min.Z,
                                       delta=.9 if 'triangle' in section else 1.e-5)

    def test_short_open_spiral_and_geometry_rejections(self):
        open_arc = coil_dimensions(SPIRAL_MODE, turns=.1, radial_pitch=1.)
        self.assertTrue(build_coil(cad.Plane.XY, open_arc, 12., 1.).is_valid)
        for kwargs in ({'turns': 9., 'radial_pitch': 3.}, {'turns': True, 'radial_pitch': 3.},
                       {'turns': 1., 'radial_pitch': float('nan')}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                coil_dimensions(SPIRAL_MODE, **kwargs)
        for dims, diameter, size, taper, reason in (
                (coil_dimensions(SPIRAL_MODE, turns=2., radial_pitch=1.), 12., 1., 0., 'exceed'),
                (coil_dimensions(SPIRAL_MODE, turns=.99, radial_pitch=.1), 12., 1., 0., 'too close'),
                (coil_dimensions(SPIRAL_MODE, turns=.2, radial_pitch=8.), 1., 1., 0., 'initial spiral radius'),
                (open_arc, 12., 1., 4., 'does not use a taper')):
            with self.subTest(dims=dims, diameter=diameter, taper=taper), self.assertRaisesRegex(ValueError, reason):
                build_coil(cad.Plane.XY, dims, diameter, size, taper=taper)

    def test_reviewed_flat_spiral_cut_does_not_change_second_body(self):
        primary = cad.Box(50, 50, 5)
        secondary = primary.translate((65, 0, 0))
        blank = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([primary, secondary]))})
        prefix = FeatureGraph([blank])
        names = prefix.body_names[blank.id]
        args = spiral_args(base_id=blank.id, operation='cut', coil_targets=[names[0]])
        feature = Feature.create('Spiral', 'coil', args, blank.id)
        graph = prefix.inserting(1, [feature])
        self.assertEqual(graph.reviewed_touched[feature.id], (names[0],))
        a, b = graph.latest_solid.solids()
        self.assertLess(a.volume, primary.volume)
        self.assertTrue(b.is_same(prefix.latest_solid.solids()[1]))


class LinkedCoilGeometryTests(unittest.TestCase):
    def test_radius_length_and_phase_updates_are_associative(self):
        stock, source = basic_stock()
        reference = bind(stock, source, end='end')
        args = spiral_args(base_id=stock.id, coil_axis=reference, radial_pitch='pitch',
                           reference_diameter=2., start_angle='angle')
        feature = Feature.create('Coil', 'coil', args, stock.id)
        graph = source.inserting(1, [feature])
        self.assertEqual(feature_dependencies(feature), {stock.id})
        frame, dims, diameter, size, section, position, taper, left = coil_parameters(
            args, graph.results, lambda v: graph.parameters[v] if isinstance(v, str) else v,
            body_names=graph.body_names)
        edge, _, _, _ = coil_path(frame, dims, diameter, size, section, position, taper, left)
        self.assertAlmostEqual(edge.position_at(0.).Y, 9.)
        self.assertAlmostEqual(edge.position_at(0.).Z, 6.)
        self.assertAlmostEqual(edge.position_at(0.).X, 0.)
        before = graph.latest_solid.solids()[-1].volume
        graph.set_parameters({'r': 10., 'h': 16., 'angle': 0., 'pitch': 5.})
        self.assertGreater(graph.latest_solid.solids()[-1].volume, before)
        frame2, d2 = resolve_model_coil_axis(reference, graph.results, graph.body_names)
        self.assertAlmostEqual(d2, 20.)
        self.assertAlmostEqual(frame2.origin.Z, 8.)
        # A reference to a later/deleted source or an unavailable body fails closed.
        hidden = graph.replacing(replace(stock, suppressed=True))
        self.assertIn(feature.id, hidden.blocked)
        for settings in ({'coil_axis': {**reference, 'end': 'ambiguous'}},
                         {'coil_axis': {**reference, 'geometry': {**reference['geometry'], 'body_id': 'wrong'}}},
                         {COIL_PHASE: 361.}):
            with self.subTest(settings=settings), self.assertRaises(RebuildError):
                graph.replacing(replace(feature, parameters={**args, **settings}))

    def test_round_rim_captures_native_circle_plane_and_no_arc_substitution(self):
        stock, source = basic_stock()
        reference = bind(stock, source, kind='edge')
        frame, d = resolve_model_coil_axis(reference, source.results, source.body_names)
        self.assertAlmostEqual(d, 16.)
        self.assertAlmostEqual(abs(frame.z_dir.Z), 1.)
        rim_height = frame.origin.Z
        self.assertTrue(abs(abs(rim_height) - 6.) < 1e-6)
        with self.assertRaisesRegex(ValueError, 'complete round face'):
            reference_frame(cad.Edge.make_circle(3., end_angle=120.))

    def test_truncated_cone_support_frames_and_apex_guard(self):
        cup = cad.Solid.make_cone(10., 6., 12.)
        face = next(f for f in cup.faces() if f.geom_type == cad.GeomType.CONE)
        lo_frame, lo = reference_frame(face)
        hi_frame, hi = reference_frame(face, 'end')
        self.assertEqual({round(lo), round(hi)}, {12, 20})
        self.assertAlmostEqual((hi_frame.origin - lo_frame.origin).length, 12.)
        exact_cone = cad.Solid.make_cone(9., 0., 7.)
        lateral = next(f for f in exact_cone.faces() if f.geom_type == cad.GeomType.CONE)
        with self.assertRaises(ValueError):
            reference_frame(lateral, 'end')

    def test_archive_version_gates_world_spiral_and_linked_geometry(self):
        stock, prefix = basic_stock()
        for version, overrides in ((231, {}), (232, {'coil_axis': bind(stock, prefix),
                                                       COIL_REFERENCE_DIAMETER: 2., COIL_PHASE: 'angle'})):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                feature = Feature.create('Coil', 'coil', spiral_args(base_id=stock.id, **overrides), stock.id)
                graph = prefix.inserting(1, [feature])
                path = Path(folder) / 'coil.fcad'
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                              graph_history={'undo': [prefix.to_data()], 'redo': []})
                with zipfile.ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], version)
                _, _, _, recovered = load_snapshot(path, include_feature_graph=True)
                self.assertEqual(recovered.features[-1], graph.features[-1])
                self.assertAlmostEqual(recovered.latest_solid.volume, graph.latest_solid.volume)


class LinkedCoilDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.stock, self.graph = basic_stock()
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, record=False)
        self.window = QtWidgets.QMainWindow()

        def delete_window():
            self.window.close()
            self.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(delete_window)

    def test_preselection_can_link_diameter_and_flat_mode_cancel_is_transactional(self):
        self.manager.selected_edge_indices = {find(self.graph.latest_solid, 'edge', cad.GeomType.CIRCLE)}
        dialog = CoilDialog(self.manager, self.window)
        self.assertEqual(dialog.controls['coil_axis'].currentData(), MODEL_COIL_AXIS)
        self.assertEqual(dialog.axis_spec()['geometry']['kind'], 'edge')
        dialog.controls['coil_mode'].setCurrentIndex(dialog.controls['coil_mode'].findData(SPIRAL_MODE))
        dialog.controls['use_reference_diameter'].setChecked(True)
        dialog.controls[COIL_REFERENCE_DIAMETER].setValue(2.)
        dialog.refresh()
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        self.assertIn('Ø18', dialog.dimensions.text())
        spec = dialog.candidate.features[-1].parameters
        self.assertEqual(spec['coil_mode'], SPIRAL_MODE)
        self.assertNotIn('taper', spec)
        self.assertEqual(spec[COIL_REFERENCE_DIAMETER], 2.)
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertNotIn('coil_preview', self.plotter.actors)
        self.assertFalse(self.manager.graph_undo)

    def test_spiral_overlay_can_be_hidden_without_freezing_parameters(self):
        dialog = CoilDialog(self.manager, self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        mode = dialog.controls['coil_mode']
        mode.setCurrentIndex(mode.findData(SPIRAL_MODE))
        dialog.controls['turns'].setValue(1.)
        dialog.controls['radial_pitch'].setValue(4.)
        dialog.refresh()
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        original = dialog.preview
        prior_volume = dialog.result_shape.solids()[-1].volume
        dialog.show_preview.click()
        self.assertNotIn(original, self.plotter.actors.values())
        self.assertIsNone(dialog.preview)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.controls['turns'].setValue(1.5)
        dialog.refresh()
        self.assertGreater(dialog.result_shape.solids()[-1].volume, prior_volume)
        self.assertIsNone(dialog.preview)
        self.assertEqual(dialog.candidate.features[-1].parameters['turns'], 1.5)
        dialog.show_preview.click()
        self.assertIsNotNone(dialog.preview)
        self.assertFalse(dialog.preview.GetPickable())
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_pick_restores_actor_and_edit_between_dimension_modes_preserves_turn_formula(self):
        dialog = CoilDialog(self.manager, self.window)
        dialog.controls['coil_axis'].setCurrentIndex(dialog.controls['coil_axis'].findData(MODEL_COIL_AXIS))
        dialog.toggle_axis_pick()
        dialog.refresh()
        self.assertIsNone(dialog.candidate)
        index = find(self.graph.latest_solid, 'face', cad.GeomType.CYLINDER)
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(index, None)):
            dialog.scene_click()
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        self.assertFalse(dialog.picking_axis)
        self.assertEqual(dialog.axis_spec()['geometry']['kind'], 'face')
        turns = dialog.controls['turns']
        turns.load_parameter('pitch / 2', self.graph.values_for())
        for mode in (SPIRAL_MODE, 'turns_pitch', 'turns_height'):
            dialog.controls['coil_mode'].setCurrentIndex(dialog.controls['coil_mode'].findData(mode))
            self.assertEqual(turns.stored_expression(), 'pitch / 2')
        dialog.reject()
        self.assertTrue(self.plotter.actors['main_part'].GetVisibility())
