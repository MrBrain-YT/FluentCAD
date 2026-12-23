"""Multiple preview colors and stable inside bodies for one spline split."""

import unittest

from PySide6 import QtWidgets

from UI.main.split_projected_spline_dialog import ALL_PREVIEWS, ProjectedSplineSplitDialog
from UI.model.split_projected_spline import SPLIT_PROJECTED_SPLINE_INNER, SPLIT_REGION_REFERENCE
from test_concave_spline_trim_dialog import profile_feature
from test_split_multiple_projected_regions import model
import test_split_projected_spline_dialog as split_fixture
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area


class MultiProjectedSplineSplitViewportTest(unittest.TestCase):
    install = split_fixture.ProjectedSplineSplitDialogTest.install
    select = staticmethod(split_fixture.ProjectedSplineSplitDialogTest.select)

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_create_many_replace_one_in_place_and_clear_overlays_on_undo(self):
        graph, source, round_cut, rectangular = model()
        plane = graph.features[-3]
        alternate = profile_feature('Replacement rectangle', ((2.7, 2.1), (3.3, 2.1), (3.3, 3.0), (2.7, 3.0)), plane)
        graph = graph.inserting(len(graph.features), [alternate])
        owner = self.install(graph)
        manager = owner.action_manager
        scene = owner.surface_body_scene
        original = scene.actors[source.id]
        for sketch in (rectangular, round_cut):
            manager.show_browser_sketch(sketch.id)
            at = next(i for i, item in enumerate(manager.profiles) if item.get('sketch_id') == sketch.id)
            manager.select_scene_target(('profile', at), extend=True)
        names = tuple(name for name, _color in ALL_PREVIEWS[:3])

        def review(dialog, *, accept):
            self.assertIsInstance(dialog, ProjectedSplineSplitDialog)
            self.assertEqual(dialog.profile.currentText(), 'All selected profiles')
            labels = [item.text() for item in dialog.findChildren(QtWidgets.QLabel)]
            self.assertIn(f'{round_cut.name}\n{rectangular.name}', labels)
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertTrue(all(name in owner.plotter.actors for name in names))
            self.assertFalse(original.GetVisibility())
            dialog.source_visibility.setChecked(True)
            self.assertTrue(original.GetVisibility())
            dialog.source_visibility.setChecked(False)
            self.assertFalse(original.GetVisibility())
            self.assertEqual(len({tuple(owner.plotter.actors[name].GetProperty().GetColor()) for name in names}), 3)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = lambda dialog: review(dialog, accept=False)
        self.assertFalse(owner.open_projected_spline_split(surface_id=source.id))
        self.assertIs(manager.parametric_graph, graph)
        self.assertTrue(original.GetVisibility())
        self.assertTrue(all(name not in owner.plotter.actors for name in names))
        owner.exec_viewport_tool = lambda dialog: review(dialog, accept=True)
        self.assertTrue(owner.open_projected_spline_split(surface_id=source.id))
        prior = manager.parametric_graph
        outer, round_inside, rectangular_inside = prior.features[-3:]
        self.assertEqual(round_inside.kind, SPLIT_PROJECTED_SPLINE_INNER)
        self.assertEqual(rectangular_inside.kind, SPLIT_PROJECTED_SPLINE_INNER)
        self.assertEqual(rectangular_inside.parameters[SPLIT_REGION_REFERENCE], profile_reference(prior, rectangular))
        self.assertTrue(all(feature.id in scene.actors for feature in (outer, round_inside, rectangular_inside)))
        self.assertTrue(original.GetVisibility())
        self.assertTrue(all(name not in owner.plotter.actors for name in names))

        self.select(owner, alternate)
        def substitute(dialog):
            self.assertEqual(dialog.profile.count(), 2)
            dialog.profile.setCurrentIndex(1)
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertTrue(all(name in owner.plotter.actors for name in names))
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = substitute
        self.assertTrue(owner.edit_feature_settings(rectangular_inside))
        actual = manager.parametric_graph
        primary, first, second = actual.features[-3:]
        self.assertEqual((primary.id, first.id, second.id), (outer.id, round_inside.id, rectangular_inside.id))
        self.assertEqual(first, round_inside)
        self.assertEqual(second.parameters[SPLIT_REGION_REFERENCE], profile_reference(actual, alternate))
        self.assertAlmostEqual(integrated_area(actual.results[first.id].face),
                               integrated_area(prior.results[first.id].face), places=7)
        self.assertNotAlmostEqual(integrated_area(actual.results[second.id].face),
                                  integrated_area(prior.results[second.id].face), places=6)
        self.assertTrue(original.GetVisibility())
        self.assertTrue(all(name not in owner.plotter.actors for name in names))

        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1], rectangular_inside)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(all(step.id not in scene.actors for step in (outer, round_inside, rectangular_inside)))
        self.assertTrue(original.GetVisibility())
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertTrue(all(step.id in scene.actors for step in (outer, round_inside, rectangular_inside)))
        self.assertTrue(all(name not in owner.plotter.actors for name in names))
