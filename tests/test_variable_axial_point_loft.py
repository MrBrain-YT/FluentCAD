"""Variable Point Tangent exact station laws, native graph, and actual Qt editor."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from scipy.integrate import quad

from UI.model.axial_point_loft import AXIAL_POINT_TIPS
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.variable_axial_point_loft import (
    VARIABLE_AXIAL_ARCHIVE, VARIABLE_AXIAL_TIPS, OFFSET_AXIAL_ARCHIVE, OFFSET_AXIAL_CENTERS,
    ROTATED_AXIAL_ARCHIVE, ROTATED_AXIAL_SECTIONS, variable_axial_point_loft,
)
from test_zz_loft_axial_point import stations, tips


def volume(solid):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-9)
    return props.Mass()


def test_graph(*, offset=False, rotated=False):
    features, sections = [], []
    for z, x, y in ((0., 'width', 2.), (6., 'width+1', 3.), (12., 1.5, 2.5)):
        plane_args = {'origin': [0., 0., z]}
        if rotated:
            plane_args['x_dir'] = [math.cos(z / 12.), math.sin(z / 12.), 0.]
        datum = Feature.create('Station', 'datum_plane', plane_args)
        center = [z / 3., -z / 4.] if offset else [0., 0.]
        sketch = Feature.create('Ellipse', 'planar_sketch',
                                {'points': {'o': center}, 'entities': [{'type': 'ellipse', 'center': 'o',
                                    'radius_x': x, 'radius_y': y}]}, datum.id)
        features.extend((datum, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
    datum = Feature.create('Tip plane', 'datum_plane', {'origin': [0., 0., 18.]})
    apex = Feature.create('Named point', 'planar_sketch', {'points': {'tip': [5., 7.] if offset else [0., 0.]}, 'entities': []}, datum.id)
    point = {'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip', 'mode': 'point_tangent', 'weight': 'w'}
    loft = Feature.create('Independent Point Loft', 'loft', {'sections': sections,
                          VARIABLE_AXIAL_TIPS: True, 'loft_point_tips': {'end': point}})
    if offset:
        loft = replace(loft, parameters={**loft.parameters, OFFSET_AXIAL_CENTERS: True})
    if rotated:
        loft = replace(loft, parameters={**loft.parameters, ROTATED_AXIAL_SECTIONS: True})
    return FeatureGraph([*features, datum, apex], {'width': '4', 'w': '1'}), loft, apex


class VariablePointGeometryTest(unittest.TestCase):
    def assert_rims(self, solid, profiles):
        for face in profiles:
            edge, = face.edges()
            for fraction in (0., .09, .27, .49, .81):
                vertex = cad.Vertex(*edge.position_at(fraction))
                self.assertLess(min(skin.distance_to(vertex) for skin in solid.faces()), 2.e-6)

    def test_exact_varying_axes_tilted_frame_and_two_smooth_tips(self):
        frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        dims = [(0., 3., 1.5), (6., 4., 3.), (12., 2., 1.1)]
        sections = list(stations(dims, frame=frame))
        terminal = tips(frame)
        solid = variable_axial_point_loft(sections, terminal)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 16)
        self.assertTrue(all(face.geom_type == cad.GeomType.BEZIER for face in solid.faces()))
        self.assert_rims(solid, sections)
        for side in ('start', 'end'):
            tip = terminal[side][1]
            self.assertLess(min(v.distance_to(cad.Vertex(*tip)) for v in solid.vertices()), 2.e-6)
            # Four incident quadrants have the same limiting tangent plane.
            near = []
            for face in solid.faces():
                p = min((face.position_at(.37, v) for v in (.00001, .99999)),
                        key=lambda candidate: (candidate - tip).length)
                if (p - tip).length < .005:
                    near.append(abs(face.normal_at(p).dot(frame.z_dir)))
            self.assertEqual(len(near), 4)
            self.assertGreater(min(near), .999)
        # Compare actual intermediate native sections against an independent
        # smoothstep law, not against the Bezier control-net implementation.
        for z, a, b in ((3., 3.5, 2.25), (9., 3., 2.05)):
            mid = list(stations([(z, a, b)], frame=frame))
            self.assert_rims(solid, mid)

        expected = 0.
        for (z0, a0, b0), (z1, a1, b1) in zip(dims, dims[1:]):
            def integrand(t):
                smooth = 6*t**5 - 15*t**4 + 10*t**3
                return math.pi * (a0+(a1-a0)*smooth) * (b0+(b1-b0)*smooth) * (z1-z0)
            expected += quad(integrand, 0., 1.)[0]
        # At weight one: r/initial_r = (1-t)^3 + 3t(1-t)^2 + 1.5t²(1-t);
        # h/end_distance = 1.5t(1-t)^2 + 3t²(1-t) + t³.
        def relative_radius(t):
            return 1. - 1.5*t*t + .5*t**3
        def relative_dz(t):
            return 1.5 - 1.5*t*t
        factor = quad(lambda t: relative_radius(t)**2 * relative_dz(t), 0., 1.)[0]
        expected += math.pi * (5. * 3. * 1.5 + 6. * 2. * 1.1) * factor
        self.assertAlmostEqual(volume(solid), expected, delta=2.e-5)

    def test_axes_can_swap_major_direction_and_leading_circle_is_not_a_reference(self):
        profiles = list(stations([(0., 3., 3.), (5., 4., 2.)]))
        profiles.append(next(stations([(10., 4.5, 2.5)], tilt=math.pi/2)))
        cap = variable_axial_point_loft(profiles, {'end': ('point_tangent', cad.Vector(0, 0, 15), 1.)})
        self.assertTrue(cap.is_valid)
        self.assertEqual(sum(f.geom_type == cad.GeomType.PLANE for f in cap.faces()), 1)
        self.assert_rims(cap, profiles)
        self.assert_rims(cap, [next(stations([(7.5, 3.25, 3.25)]))])
        changed = variable_axial_point_loft(profiles, {'end': ('point_tangent', cad.Vector(0, 0, 15), 2.)})
        self.assertGreater(volume(changed), volume(cap))

    def test_sharp_start_and_rounded_end_do_not_collapse_nonendpoint_station(self):
        sections = list(stations([(0., 3., 1.5), (6., 4., 3.), (12., 2., 1.1)]))
        result = variable_axial_point_loft(sections, tips(first_mode='sharp'))
        self.assertTrue(result.is_valid)
        self.assert_rims(result, sections)
        near = [(face, face.position_at(.5, .00001)) for face in result.faces()]
        sharp = [(face, point) for face, point in near if (point - cad.Vector(0,0,-5)).length < .01]
        self.assertEqual(len(sharp), 4)
        self.assertLess(max(abs(face.normal_at(point).Z) for face, point in sharp), .95)

    def test_offset_centers_preserve_parallel_sections_and_have_same_exact_volume(self):
        frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        dims = [(0., 3., 1.5), (6., 4., 3.), (12., 2., 1.1)]
        original = list(stations(dims, frame=frame))
        sections = [face.translate(frame.x_dir*x + frame.y_dir*y) for face, (x, y)
                    in zip(original, ((0., 0.), (5., -4.), (-2., 6.)), strict=True)]
        ends = tips(frame)
        ends['start'] = ('point_tangent', frame.from_local_coords((-5., -2., -5.)), 1.)
        ends['end'] = ('point_tangent', frame.from_local_coords((8., 4., 18.)), 1.)
        with self.assertRaisesRegex(ValueError, 'perpendicular axis'):
            variable_axial_point_loft(sections, ends)
        result = variable_axial_point_loft(sections, ends, allow_offset=True)
        self.assert_rims(result, sections)
        self.assertAlmostEqual(volume(result), volume(variable_axial_point_loft(original, tips(frame))), delta=2.e-5)
        for z, a, b, x, y in ((3., 3.5, 2.25, 2.5, -2.), (9., 3., 2.05, 1.5, 1.)):
            midpoint = next(stations([(z, a, b)], frame=frame)).translate(frame.x_dir*x + frame.y_dir*y)
            self.assert_rims(result, [midpoint])
        for _, tip, _ in ends.values():
            near = []
            for face in result.faces():
                p = min((face.position_at(.37, v) for v in (.00001, .99999)),
                        key=lambda candidate: (candidate - tip).length)
                if (p - tip).length < .005:
                    near.append(abs(face.normal_at(p).dot(frame.z_dir)))
            self.assertEqual(len(near), 4)
            self.assertGreater(min(near), .999)
        reversed_result = variable_axial_point_loft(list(reversed(sections)),
            {'start': ends['end'], 'end': ends['start']}, allow_offset=True)
        self.assertAlmostEqual(volume(reversed_result), volume(result), delta=2.e-5)
        self.assert_rims(reversed_result, sections)
        with self.assertRaisesRegex(ValueError, 'perpendicular axis'):
            tilted = cad.Plane((0, 0, 6), (1, 0, 0), (0, 1, 1))
            variable_axial_point_loft([original[0], next(stations([(0, 3, 2)], frame=tilted)),
                                       original[-1]], tips(frame), allow_offset=True)

    def test_rotated_sections_use_regular_matrix_interpolation_and_exact_intermediate_rims(self):
        frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        dims = ((0., 3., 1.5, 0.), (6., 4., 2., .7), (12., 3., 1.3, -.9))
        offsets = ((0., 0.), (4., -3.), (-3., 2.))
        profiles = [next(stations([(z, a, b)], frame=frame, tilt=angle)).translate(
                    frame.x_dir*x + frame.y_dir*y) for (z,a,b,angle),(x,y) in zip(dims,offsets,strict=True)]
        ends = tips(frame)
        ends['end'] = ('point_tangent', frame.from_local_coords((4., -4., 18.)), 1.)
        with self.assertRaisesRegex(ValueError, 'transverse directions'):
            variable_axial_point_loft(profiles, ends, allow_offset=True)
        result = variable_axial_point_loft(profiles, ends, allow_offset=True, allow_rotation=True)
        self.assert_rims(result, profiles)
        matrices = []
        for _, a, b, angle in dims:
            c, s = math.cos(angle), math.sin(angle)
            rotation = np.array([[c, -s], [s, c]])
            matrices.append(rotation @ np.diag([a,b]) @ rotation.T)
        for index, (left,right) in enumerate(zip(matrices, matrices[1:])):
            for t in (.2, .5, .8):
                f = 6*t**5 - 15*t**4 + 10*t**3
                matrix = left*(1-f) + right*f
                vals, axes = np.linalg.eigh(matrix)
                a, b = vals[::-1]
                angle = math.atan2(axes[1, 1], axes[0, 1])
                z = dims[index][0] + (dims[index+1][0]-dims[index][0])*t
                center = np.array(offsets[index])*(1-f) + np.array(offsets[index+1])*f
                section = next(stations([(z,a,b)], frame=frame, tilt=angle)).translate(
                    frame.x_dir*center[0] + frame.y_dir*center[1])
                self.assert_rims(result, [section])
        # Exact determinant law integrated independently, including point-tip
        # scalar contractions. This checks rotation changes the actual solid.
        expected = 0.
        for index, (a,b) in enumerate(zip(matrices, matrices[1:])):
            expected += math.pi*(dims[index+1][0]-dims[index][0])*quad(
                lambda t: np.linalg.det(a + (b-a)*(10*t**3-15*t**4+6*t**5)),0,1)[0]
        factor = quad(lambda t:(1-1.5*t*t+.5*t**3)**2*(1.5-1.5*t*t),0,1)[0]
        expected += math.pi*factor*(5*np.linalg.det(matrices[0])+6*np.linalg.det(matrices[-1]))
        self.assertAlmostEqual(volume(result), expected, delta=2.e-5)

    def test_refuses_unsafe_or_ambiguous_station_shapes(self):
        sections = list(stations([(0., 3., 1.5), (6., 4., 3.), (12., 2., 1.1)]))
        cases = [
            ([*sections[:2], next(stations([(12., 2., 1.1)], tilt=.1))], tips(), 'transverse directions'),
            ([sections[0], sections[1].translate((1., 0., 0.)), sections[2]], tips(), 'perpendicular axis'),
            ([sections[0], sections[2], sections[1]], tips(), 'axial order'),
            (sections, tips(last=8.), 'beyond'),
            (sections, {'end': ('point_tangent', cad.Vector(1., 0., 18.), 1.)}, 'common section axis'),
            ([sections[0]], tips(), 'between 2 and 24'),
        ]
        for shapes, ends, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                variable_axial_point_loft(shapes, ends)
        with self.assertRaisesRegex(ValueError, 'one Point Tangent'):
            build_sketch_loft(sections, point_tips=tips(), axial_point_tangent=True, variable_axial_tangent=True)


class VariablePointGraphTest(unittest.TestCase):
    def test_archive_gate_with_history_and_stable_geometry_after_parameter_edit(self):
        graph, loft, apex = test_graph()
        result = graph.inserting(len(graph.features), [loft])
        before = volume(result.latest_solid)
        self.assertIn(apex.id, feature_dependencies(loft))
        self.assertIn(loft.id, result.with_suppression([apex.id], True).blocked)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'point.fcad'
            for live, history in ((result, None), (graph, {'undo': [], 'redo': [result.to_data()]})):
                kwargs = {} if history is None else {'graph_history': history}
                save_snapshot(path, live.latest_solid, [], [], feature_graph=live, **kwargs)
                with ZipFile(path) as archive:
                    contents = {key: archive.read(key) for key in archive.namelist()}
                    manifest = json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'], VARIABLE_AXIAL_ARCHIVE)
                self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), live.to_data())
                manifest['version'] = 234
                contents['manifest.json'] = json.dumps(manifest)
                with ZipFile(path, 'w') as archive:
                    for key, value in contents.items():
                        archive.writestr(key, value)
                with self.assertRaisesRegex(ValueError, 'variable Point Tangent archive'):
                    load_snapshot(path, include_feature_graph=True)
        result.set_parameters({'width': '5', 'w': '2'})
        self.assertGreater(volume(result.latest_solid), before)
        self.assertEqual(result.features[-1], loft)
        with self.assertRaisesRegex(ValueError, 'same aspect ratio'):
            result.replacing(replace(loft, parameters={**loft.parameters, VARIABLE_AXIAL_TIPS: False,
                                                       AXIAL_POINT_TIPS: True}))


    def test_offset_mode_archive_and_expression_rebuild_without_reinterpreting_coaxial(self):
        graph, loft, apex = test_graph(offset=True)
        result = graph.inserting(len(graph.features), [loft])
        before = volume(result.latest_solid)
        with self.assertRaisesRegex(ValueError, 'perpendicular axis'):
            result.replacing(replace(loft, parameters={**loft.parameters, OFFSET_AXIAL_CENTERS: False}))
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'offset.fcad'
            save_snapshot(file, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), result.to_data())
            loaded.set_parameters({'width': '5', 'w': '2'})
            self.assertGreater(volume(loaded.latest_solid), before)
            with ZipFile(file) as archive:
                files = {key: archive.read(key) for key in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], OFFSET_AXIAL_ARCHIVE)
            manifest['version'] = VARIABLE_AXIAL_ARCHIVE
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(file, 'w') as archive:
                for key, value in files.items():
                    archive.writestr(key, value)
            with self.assertRaisesRegex(ValueError, 'offset Point Tangent'):
                load_snapshot(file, include_feature_graph=True)
        self.assertIn(loft.id, result.with_suppression([apex.id], True).blocked)


    def test_combined_rotated_offset_archives_and_rejects_legacy_recipe(self):
        graph, loft, apex = test_graph(offset=True, rotated=True)
        result = graph.inserting(len(graph.features), [loft])
        self.assertTrue(result.latest_solid.is_valid)
        with self.assertRaisesRegex(ValueError, 'transverse directions'):
            result.replacing(replace(loft, parameters={**loft.parameters, ROTATED_AXIAL_SECTIONS: False}))
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'rotated.fcad'
            save_snapshot(file, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), result.to_data())
            before = volume(loaded.latest_solid)
            loaded.set_parameters({'width': '5', 'w': '2'})
            self.assertGreater(volume(loaded.latest_solid), before)
            with ZipFile(file) as archive:
                files = {key: archive.read(key) for key in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], ROTATED_AXIAL_ARCHIVE)
            manifest['version'] = OFFSET_AXIAL_ARCHIVE
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(file, 'w') as archive:
                for key, value in files.items():
                    archive.writestr(key, value)
            with self.assertRaisesRegex(ValueError, 'rotated Point Tangent'):
                load_snapshot(file, include_feature_graph=True)
        self.assertIn(loft.id, result.with_suppression([apex.id], True).blocked)


class VariablePointDialogTest(unittest.TestCase):
    def test_explicit_mode_preview_clears_on_legacy_toggle_and_reopens_saved_mode(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, loft, apex = test_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.show(auto_close=False)
        selected = [(entry['sketch_id'], entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selected, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.tip_form.isRowVisible(dialog.variable_axial))
        picker, mode, weight = dialog.tip_widgets['end']
        record = {'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip'}
        picker.setCurrentIndex(picker.findData(record))
        mode.setCurrentIndex(mode.findData('point_tangent'))
        self.assertTrue(dialog.tip_form.isRowVisible(dialog.variable_axial))
        self.assertFalse(dialog.ok.isEnabled())  # Old constant-aspect law cannot use these profiles.
        self.assertIsNone(dialog.candidate)
        dialog.variable_axial.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        feature = dialog.candidate.features[-1]
        self.assertTrue(feature.parameters[VARIABLE_AXIAL_TIPS])
        self.assertNotIn(AXIAL_POINT_TIPS, feature.parameters)
        self.assertFalse(dialog.preview.GetPickable())
        self.assertIs(manager.parametric_graph, graph)
        before = volume(dialog.result_shape)
        weight.setValue(2.)
        self.assertGreater(volume(dialog.result_shape), before)
        dialog.variable_axial.setChecked(False)
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(dialog.preview)
        dialog.variable_axial.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        candidate = dialog.candidate
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNone(dialog.preview)
        manager.install_parametric_graph(candidate, record=False)
        saved = candidate.features[-1]
        edit = LoftDialog(manager, feature_id=saved.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.variable_axial.isChecked())
        self.assertTrue(edit.tip_form.isRowVisible(edit.variable_axial))
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id, saved.id)
        self.assertEqual(edit.candidate.features[-1].parameters['loft_point_tips'],
                         saved.parameters['loft_point_tips'])
        edit.reject()
        app.sendPostedEvents()


    def test_offset_and_rotated_sections_are_independent_review_and_edit_settings(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, loft, apex = test_graph(offset=True, rotated=True)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        plotter.show(auto_close=False)
        selected = [(entry['sketch_id'], entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(selected, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.tip_form.isRowVisible(dialog.offset_axial))
        self.assertFalse(dialog.tip_form.isRowVisible(dialog.rotated_axial))
        picker, mode, _ = dialog.tip_widgets['end']
        picker.setCurrentIndex(picker.findData({'kind': 'sketch_point', 'feature_id': apex.id, 'name': 'tip'}))
        mode.setCurrentIndex(mode.findData('point_tangent'))
        dialog.variable_axial.setChecked(True)
        self.assertTrue(dialog.tip_form.isRowVisible(dialog.offset_axial))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.offset_axial.setChecked(True)
        self.assertTrue(dialog.tip_form.isRowVisible(dialog.rotated_axial))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.rotated_axial.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertTrue(dialog.candidate.features[-1].parameters[OFFSET_AXIAL_CENTERS])
        self.assertTrue(dialog.candidate.features[-1].parameters[VARIABLE_AXIAL_TIPS])
        self.assertTrue(dialog.candidate.features[-1].parameters[ROTATED_AXIAL_SECTIONS])
        candidate = dialog.candidate
        dialog.variable_axial.setChecked(False)
        self.assertFalse(dialog.tip_form.isRowVisible(dialog.offset_axial))
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.variable_axial.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        manager.install_parametric_graph(candidate, record=False)
        saved = candidate.features[-1]
        edit = LoftDialog(manager, feature_id=saved.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.offset_axial.isChecked())
        self.assertTrue(edit.variable_axial.isChecked())
        self.assertTrue(edit.rotated_axial.isChecked())
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id, saved.id)
        edit.reject()
        app.sendPostedEvents()


if __name__ == '__main__':
    unittest.main()
