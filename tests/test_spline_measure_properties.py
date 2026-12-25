"""Equivalent native spline trims must not change read-only physical readouts."""
import math
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import build123d as cad
import numpy as np
from OCP.BRepGProp import BRepGProp
from PySide6 import QtWidgets

from test_sketch_break_closed_ellipse import design
from UI.main.content import LayoutManager
from UI.main.measure_dialog import MeasureDialog
from UI.main.shell_language import ShellLanguage
from UI.model.mass_analysis import MassAnalysis, MassCache, MassTarget
from UI.model.mass_properties import MassInput, combined_mass, reported_solid_volume, solid_integrals
from UI.model.measure_geometry import geometry_quantities
from UI.model.measure_selection import MeasureTarget
from UI.model.measurement import measure_model
from UI.model.sketch_break import break_sketch_at_points


_VOLUME = 2 * math.pi * (3. * 7. - .6**2)


def equivalent_solids():
    analytic, sketch, cuts = design(tilted=True, hole=True)
    split, _ = break_sketch_at_points(analytic, sketch.id, 0, [(0, point) for point in cuts])
    return analytic, split


def sole_body(graph):
    body, = graph.latest_solid.solids()
    return body


class ReportedSplineMassTest(TestCase):
    def assert_same_central_integrals(self, before, after):
        self.assertAlmostEqual(after.volume_mm3, before.volume_mm3, places=7)
        np.testing.assert_allclose(after.center_mm, before.center_mm, atol=1.e-8)
        np.testing.assert_allclose(after.inertia_mm5, before.inertia_mm5, atol=1.e-7)

    def test_exact_ellipse_split_preserves_volume_center_inertia_and_weight(self):
        analytic, split = equivalent_solids()
        old_data, new_data = (solid_integrals(sole_body(graph)) for graph in (analytic, split))
        self.assertAlmostEqual(old_data.volume_mm3, _VOLUME, places=7)
        self.assert_same_central_integrals(old_data, new_data)
        self.assertEqual(analytic.body_names, split.body_names)
        for graph in (analytic, split):
            before = graph.to_data()
            measured = measure_model(graph.latest_solid)
            volume, = [item for item in geometry_quantities(graph.latest_solid) if item.key == 'volume']
            self.assertAlmostEqual(measured['volume'], _VOLUME, places=7)
            self.assertAlmostEqual(volume.value, _VOLUME, places=7)
            self.assertEqual(measured['bodies'], 1)
            self.assertEqual(graph.to_data(), before)
        one, two = (combined_mass([MassInput(v, 7850.)]) for v in (old_data, new_data))
        self.assertAlmostEqual(two.mass_kg, _VOLUME * 7850.e-9, places=12)
        np.testing.assert_allclose(two.inertia, one.inertia, atol=1.e-12)

    def test_far_from_origin_uses_local_numerical_frame_without_moving_original(self):
        _, split = equivalent_solids()
        original = sole_body(split)
        shift = np.array([1.e6, -2.e6, 3.e6])
        placed = original.translate(tuple(shift))
        unchanged = tuple(placed.bounding_box().center())
        data = solid_integrals(placed)
        reference = solid_integrals(original)
        self.assertAlmostEqual(data.volume_mm3, reference.volume_mm3, places=7)
        np.testing.assert_allclose(np.array(data.center_mm) - shift, reference.center_mm, atol=2.e-8, rtol=0.)
        np.testing.assert_allclose(data.inertia_mm5, reference.inertia_mm5, atol=3.e-7, rtol=0.)
        self.assertEqual(tuple(placed.bounding_box().center()), unchanged)
        self.assertAlmostEqual(reported_solid_volume(placed), _VOLUME, places=7)

    def test_multibody_report_sums_each_solid_and_center_cache_keeps_original_lineage(self):
        old, revised = equivalent_solids()
        body, changed = sole_body(old), sole_body(revised)
        cube = cad.Box(10., 3., 2.).translate((40., 5., 6.)).solids()[0]
        compound = cad.Part([changed, cube])
        self.assertAlmostEqual(measure_model(compound)['volume'], _VOLUME + 60., places=7)
        self.assertAlmostEqual(geometry_quantities(compound)[0].value, _VOLUME + 60., places=7)
        names = ('measured-ellipse', 'neighbor')
        record = MassAnalysis('id', 'Stable physical properties', (
            MassTarget.from_body((body, cube), names, 0, 1000.),
            MassTarget.from_body((body, cube), names, 1, 2000.),
        ))
        cache = MassCache()
        initial = cache.evaluate(record, (body, cube), names)
        neighbors_before = cache.integrals(cube)
        cache.transition((changed, cube))
        self.assertIs(cache.integrals(cube), neighbors_before)
        after = cache.evaluate(record, (changed, cube), names)
        self.assertAlmostEqual(after.mass_kg, initial.mass_kg, places=12)
        np.testing.assert_allclose(after.center_mm, initial.center_mm, atol=1.e-8)
        np.testing.assert_allclose(after.inertia, initial.inertia, atol=1.e-10)

    def test_analytic_fast_path_and_unreliable_spline_integrals_never_return_old_numbers(self):
        _, split = equivalent_solids()
        body = sole_body(split)
        cube = cad.Box(2., 4., 6.).solids()[0]
        with patch('UI.model.mass_properties.BRepGProp', wraps=BRepGProp) as api:
            api.VolumePropertiesGK_s.return_value = .02
            self.assertAlmostEqual(solid_integrals(cube).volume_mm3, 48.)
            api.VolumePropertiesGK_s.assert_not_called()
            for report in (reported_solid_volume, solid_integrals, measure_model, geometry_quantities):
                with self.subTest(report=report.__name__), self.assertRaisesRegex(ValueError, 'required accuracy'):
                    report(body)
            api.VolumeProperties_s.assert_called_once()
            self.assertEqual(api.VolumePropertiesGK_s.call_count, 4)


class ReportedSplineMeasureDialogTest(TestCase):
    def test_measure_and_body_properties_agree_in_cubic_centimeters_and_errors_clear_stale_rows(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, graph = equivalent_solids()
        body = sole_body(graph)
        manager = SimpleNamespace(current_part=graph.latest_solid, document_units='cm', parametric_graph=graph,
                                  selected_face_id=-1, selected_face_ids=set(), selected_edge_indices=set(),
                                  selected_vertices={}, project_selection=Mock(keys=Mock(return_value=set())),
                                  plotter=SimpleNamespace(actors={}))
        owner = SimpleNamespace(window=QtWidgets.QWidget(), action_manager=manager,
                                _direct_model_allowed=lambda: True, report_status=Mock(), _show_properties=Mock())
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        dialog = MeasureDialog(manager, owner.window)
        self.addCleanup(dialog.close)
        dialog.targets = [MeasureTarget('body', 0, body), None]
        dialog.recompute()
        dialog.precision.setValue(6)
        self.assertIn('0.129685 cm³', dialog._copy_text)
        self.assertNotIn('0.129896', dialog._copy_text)
        LayoutManager.show_body_properties(owner, index=0)
        _, fields = owner._show_properties.call_args.args
        self.assertIn('Объём: 0.1297 cm³', fields)
        with patch('UI.model.mass_properties.BRepGProp', wraps=BRepGProp) as api:
            api.VolumePropertiesGK_s.return_value = -1.
            dialog.recompute()
            self.assertEqual(dialog._copy_text, '')
            self.assertIn('required accuracy', dialog.message.text())
            self.assertFalse(LayoutManager.show_body_properties(owner, index=0))
            self.assertIn('с требуемой точностью', owner.report_status.call_args.args[0])
            owner._show_properties.assert_called_once()
