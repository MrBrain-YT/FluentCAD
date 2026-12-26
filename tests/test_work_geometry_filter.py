"""Work geometry selection is independent of sketch picks and saved preferences."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.scene_selection_filters import (
    DEFAULT_SCENE_FILTERS, WORK_GEOMETRY_TYPES, load_scene_filter_state, save_scene_filter_state,
)


class WorkGeometryFilterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def preferences(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return QtCore.QSettings(str(Path(directory.name) / "filters.ini"), QtCore.QSettings.IniFormat)

    def test_unset_empty_and_mixed_legacy_settings_are_distinct_on_reopen(self):
        settings = self.preferences()
        self.assertEqual(load_scene_filter_state(settings), (set(DEFAULT_SCENE_FILTERS), WORK_GEOMETRY_TYPES))
        settings.setValue("selection/types", ["curve", "face"])
        filters, work = load_scene_filter_state(settings)
        self.assertEqual(filters, {"curve", "face", "constraint", "text", "work_geometry"})
        self.assertEqual(work, {"axis"})
        save_scene_filter_state(settings, filters, work)
        settings.sync()
        reopened = QtCore.QSettings(settings.fileName(), QtCore.QSettings.IniFormat)
        self.assertEqual(load_scene_filter_state(reopened), (filters, work))
        save_scene_filter_state(reopened, set(), ())
        reopened.sync()
        reopened = QtCore.QSettings(settings.fileName(), QtCore.QSettings.IniFormat)
        self.assertEqual(load_scene_filter_state(reopened), (set(), frozenset()))

    def test_mixed_and_unknown_saved_values_do_not_enable_work_geometry_unintentionally(self):
        settings = self.preferences()
        settings.setValue("selection/types", ["body", "unrecognized"])
        settings.setValue("selection/constraint_filter", False)
        self.assertEqual(load_scene_filter_state(settings), ({"body"}, frozenset()))
        settings.setValue("selection/types", ["work_geometry", "body"])
        settings.setValue("selection/work_geometry_mask", "axis,unknown")
        self.assertEqual(load_scene_filter_state(settings), ({"work_geometry", "body"}, {"axis"}))
        settings.setValue("selection/work_geometry_mask", "unknown")
        self.assertEqual(load_scene_filter_state(settings), ({"body"}, frozenset()))

    def test_native_russian_dialog_cancel_apply_and_reopen_from_legacy_mixed_filters(self):
        settings = self.preferences()
        settings.setValue("selection/types", ["curve", "face"])
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = "Russian"
        owner.settings = settings
        owner.preferences = {}
        owner.action_manager = manager = ActionManager(None)
        manager.scene_filters, manager.scene_work_geometry_types = load_scene_filter_state(settings)

        def open_dialog(before, clicks, accept):
            seen, errors = [], []

            def execute(dialog):
                watchdog = QtCore.QTimer(dialog)
                watchdog.setSingleShot(True)
                watchdog.timeout.connect(dialog.reject)
                watchdog.start(4000)

                def drive():
                    buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                    try:
                        work = dialog.findChild(QtWidgets.QCheckBox, "selectionFilter_work_geometry")
                        self.assertEqual(work.text(), "Вспомогательная геометрия")
                        self.assertEqual(work.checkState(), before)
                        curves = dialog.findChild(QtWidgets.QCheckBox, "selectionFilter_curve")
                        self.assertEqual(curves.text(), "Кривые эскизов")
                        self.assertTrue(curves.isChecked())
                        states = ([QtCore.Qt.Unchecked, QtCore.Qt.Checked] if before == QtCore.Qt.Checked
                                  else [QtCore.Qt.Checked, QtCore.Qt.Unchecked])
                        for index in range(clicks):
                            QtTest.QTest.mouseClick(work, QtCore.Qt.LeftButton, pos=QtCore.QPoint(8, work.height()//2))
                            self.assertEqual(work.checkState(), states[index])
                        target = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                        seen.append(work.checkState())
                        buttons.button(target).click()
                    except Exception as exc:
                        errors.append(exc)
                        dialog.reject()
                QtCore.QTimer.singleShot(0, drive)
                return dialog.exec()

            owner.panel_inputs = SimpleNamespace(exec_dialog=execute)
            owner.edit_selection_filters()
            if errors:
                raise errors[0]
            self.assertEqual(len(seen), 1)

        open_dialog(QtCore.Qt.PartiallyChecked, 0, True)
        self.assertEqual(manager.scene_work_geometry_types, {"axis"})
        self.assertEqual(load_scene_filter_state(settings)[1], {"axis"})
        open_dialog(QtCore.Qt.PartiallyChecked, 1, False)
        self.assertEqual(manager.scene_work_geometry_types, {"axis"})
        open_dialog(QtCore.Qt.PartiallyChecked, 1, True)
        self.assertEqual(manager.scene_work_geometry_types, WORK_GEOMETRY_TYPES)
        open_dialog(QtCore.Qt.Checked, 0, True)
        self.assertEqual(load_scene_filter_state(settings)[1], WORK_GEOMETRY_TYPES)
        # With deliberate enable applied, a future toggle can disable the group
        # while the sketch curve preference remains enabled.
        open_dialog(QtCore.Qt.Checked, 1, True)
        self.assertEqual(manager.scene_work_geometry_types, frozenset())
        settings.sync()
        reopened = QtCore.QSettings(settings.fileName(), QtCore.QSettings.IniFormat)
        self.assertNotIn("work_geometry", load_scene_filter_state(reopened)[0])
        self.assertIn("curve", load_scene_filter_state(reopened)[0])

    def scene(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        box = Feature.create("Unrelated solid", "primitive", {"type": "box", "dimensions": [5., 4., 3.]})
        plane = Feature.create("Work plane", "datum_plane", {"origin": [14., 11., 6.]})
        axis = Feature.create("Work axis", "datum_axis", {"method": "two_points", "references": [
            {"kind": "coordinates", "point": [-18., -13., 7.]},
            {"kind": "coordinates", "point": [-12., -13., 7.]},
        ]})
        point = Feature.create("Work point", "datum_point", {"method": "point", "references": [
            {"kind": "coordinates", "point": [-15., 11., 7.]},
        ]})
        graph = FeatureGraph([box, plane, axis, point])
        manager.install_parametric_graph(graph, reset_history=True)
        for step in (plane, axis, point):
            manager.set_datum_plane_visible(step.id, True)
        datums = tuple(plotter.actors[manager.datum_actor_name(step.id)] for step in (plane, axis, point))
        line = plotter.add_mesh(pv.Line((8., -9., 7.), (15., -9., 7.)), name="spatial sketch line", render=False)
        dot = plotter.add_mesh(pv.PolyData([[16., -14., 7.]]), name="spatial sketch point", point_size=10, render=False)
        manager.sketch_spatial_actors.extend([line, dot])
        manager.sketch_point_actors.append(dot)
        plotter.camera.position = (0., 0., 80.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 26.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        return plotter, manager, graph, datums, line, dot

    def test_rendered_click_and_hover_pick_work_geometry_without_sketch_points_or_curves(self):
        plotter, manager, graph, datums, line, dot = self.scene()
        manager.scene_filters = {"work_geometry"}
        for actor, location in zip(datums, [(14., 11., 6.), (-15., -13., 7.), (-15., 11., 7.)], strict=True):
            with self.subTest(location=location):
                renderer = plotter.renderer
                renderer.SetWorldPoint(*location, 1.)
                renderer.WorldToDisplay()
                plotter.iren.interactor.SetEventPosition(*map(round, renderer.GetDisplayPoint()[:2]))
                self.assertEqual(manager._pick_scene_target(hover=True), ("actor", actor))
                target = manager._pick_scene_target()
                self.assertEqual(target, ("actor", actor))
                manager.select_scene_target(target)
                self.assertEqual(set(manager.selected_scene_actors), {actor})
        for actor, location, kind in [(line, (11., -9., 7.), "curve"), (dot, (16., -14., 7.), "point")]:
            renderer.SetWorldPoint(*location, 1.)
            renderer.WorldToDisplay()
            plotter.iren.interactor.SetEventPosition(*map(round, renderer.GetDisplayPoint()[:2]))
            self.assertIsNone(manager._pick_scene_target())
            manager.scene_filters = {kind}
            self.assertEqual(manager._pick_scene_target(), ("actor", actor))
            manager.scene_filters = {"work_geometry"}
        self.assertIs(manager.parametric_graph, graph)

    def test_region_invert_excludes_hidden_work_geometry_and_respects_the_legacy_type_mask(self):
        plotter, manager, graph, (plane, axis, point), line, dot = self.scene()
        width, height = plotter.ren_win.GetSize()
        start, end = (0, 0), (width-1, height-1)
        manager.selection_through = True
        manager.scene_filters = {"work_geometry"}
        axis.SetVisibility(False)
        manager.select_scene_rectangle(start, end, crossing=True)
        self.assertEqual(set(manager.selected_scene_actors), {plane, point})
        manager.select_scene_rectangle(start, end, crossing=True, toggle=True)
        self.assertFalse(manager.selected_scene_actors)
        manager.scene_filters = {"curve", "point"}
        manager.select_scene_rectangle(start, end, crossing=True,
                                       polygon=[(0, 0), (width-1, 0), end, (0, height-1)])
        self.assertEqual(set(manager.selected_scene_actors), {line, dot})
        manager.scene_filters = {"work_geometry"}
        manager.scene_work_geometry_types = frozenset({"axis"})
        axis.SetVisibility(True)
        manager.select_scene_rectangle(start, end, crossing=True)
        self.assertEqual(set(manager.selected_scene_actors), {axis})
        self.assertIs(manager.parametric_graph, graph)

    def test_origin_planes_and_named_coordinate_frames_stay_out_of_work_geometry_selection(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        frame = Feature.create("Fixture frame", "datum_plane", {
            "method": "user_coordinate_system", "offsets": [0., 0., 4.],
            "references": [{"kind": "coordinates", "point": [0., 0., 0.]}],
        })
        named = Feature.create("Work support", "datum_plane", {"origin": [1., 4., 7.]})
        graph = FeatureGraph([frame, named])
        manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        for step in (frame, named):
            manager.set_datum_plane_visible(step.id, True)
        manager.show_origin_planes(render=False)
        old_group = {plotter.actors[name] for name in manager.start_helper_planes}
        self.assertEqual(len(old_group), 3)
        frame_actor = plotter.actors[manager.datum_actor_name(frame.id)]
        proper = plotter.actors[manager.datum_actor_name(named.id)]
        manager.scene_filters = {"work_geometry"}
        self.assertEqual(set(manager._scene_actors()[1]), {proper})
        manager.scene_filters = {"plane"}
        self.assertEqual(set(manager._scene_actors()[1]), old_group | {frame_actor})
        manager._clear_origin_planes()
        self.assertEqual(manager._scene_actors()[1], [frame_actor])
        self.assertFalse(manager.origin_plane_outlines)
