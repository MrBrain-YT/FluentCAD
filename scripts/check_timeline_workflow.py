"""Exercise and capture a long Timeline using Qt gestures and real CAD history."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(args, scratch):
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    import vtk
    from UI.main.content import LayoutManager
    from UI.main.timeline_widget import FeatureIconDelegate
    from UI.model.feature_graph import Feature, FeatureGraph

    vtk.vtkObject.GlobalWarningDisplayOff()
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(scratch))
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    view = LayoutManager(window, central)
    window.setCentralWidget(central)
    view.set_theme('dark' if args.dark else 'light')
    view.recovery.directory = scratch / 'recovery'
    window.resize(args.width, 720)
    window.show()
    app.processEvents()
    if view.documents.start.isVisible():
        view.home_button.click()
    app.processEvents()
    destination = Path(args.captures)
    destination.mkdir(parents=True, exist_ok=True)

    def capture(name, widget):
        app.processEvents()
        assert widget.grab().save(str(destination / f'{name}.png'))

    def click(widget, point=None):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=point or widget.rect().center())
        app.processEvents()

    try:
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Circle', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 4}],
        }, plane.id)
        extrusion = Feature.create('Extrude base', 'extrude', {'distance': 5}, sketch.id)
        features = [plane, sketch, extrusion]
        for i in range(60):
            features.append(Feature.create(f'Move {i + 1}', 'move',
                                           {'translation': [0.25, 0, 0]}, features[-1].id))
        manager = view.action_manager
        manager.install_parametric_graph(FeatureGraph(features))
        before = manager.parametric_graph.to_data()
        timeline = view.timeline_widget
        strip = timeline.parentWidget()
        viewport = timeline.viewport()
        rail = view.timeline_scroll_rail
        last = timeline.count() - 1
        app.processEvents()
        assert rail.maximum() > 0
        capture('end', strip)
        click(view.timeline_controls[0])
        assert timeline.marker_row == 0 and view.timeline_preview.solid_id is None
        capture('start', strip)
        view.move_history_marker(last // 2)
        view.scroll_to_history_marker()
        capture('middle', strip)
        row, initial_scroll = timeline.marker_row, rail.value()

        style = QtWidgets.QStyleOptionSlider()
        rail.initStyleOption(style)
        thumb = rail.style().subControlRect(QtWidgets.QStyle.CC_ScrollBar, style,
                                           QtWidgets.QStyle.SC_ScrollBarSlider, rail).center()
        QtTest.QTest.mousePress(rail, QtCore.Qt.LeftButton, pos=thumb)
        QtTest.QTest.mouseMove(rail, thumb + QtCore.QPoint(-65, 0))
        QtTest.QTest.mouseRelease(rail, QtCore.Qt.LeftButton, pos=thumb + QtCore.QPoint(-65, 0))
        assert rail.value() < initial_scroll and timeline.marker_row == row

        click(view.timeline_controls[-1])
        assert view.timeline_preview is None and not manager.interaction_locked
        click(view.timeline_controls[0])
        target = QtCore.QPoint(timeline._marker_x(3) - 2, 11)
        handle = QtCore.QPoint(timeline._marker_x(0), 11)
        QtTest.QTest.mousePress(viewport, QtCore.Qt.LeftButton, pos=handle)
        QtTest.QTest.mouseMove(viewport, target)
        assert timeline.track_row() == 3 and timeline.marker_row == 0
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=target)
        assert timeline.marker_row == 3
        item_pos = timeline.visualItemRect(timeline.item(3)).center()
        click(viewport, item_pos)
        QtTest.QTest.mouseDClick(viewport, QtCore.Qt.LeftButton, pos=item_pos)
        app.processEvents()
        assert view.active_operation_dialog is not None and view.timeline_preview is None
        view.active_operation_dialog.reject()
        app.processEvents()
        assert view.timeline_preview is not None and timeline.marker_row == 3
        click(view.timeline_controls[-1])

        def snapshot_menu(menu, pos):
            menu.popup(viewport.mapToGlobal(pos))
            capture('feature-menu', menu)
            menu.close()

        def open_context(point):
            event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, point,
                                            viewport.mapToGlobal(point))
            app.sendEvent(viewport, event)

        timeline.scrollToItem(timeline.item(3))
        with patch.object(view, 'execute_timeline_menu', snapshot_menu):
            open_context(timeline.visualItemRect(timeline.item(3)).center())
        click(view.timeline_controls[0])
        view.history_speed.setCurrentIndex(3)
        click(view.history_play_button)
        for _ in range(80):
            QtTest.QTest.qWait(25)
            if timeline.marker_row >= 1:
                break
        assert view.history_playback_timer.isActive() and timeline.marker_row >= 1
        click(view.history_play_button)
        assert not view.history_playback_timer.isActive()
        click(view.timeline_controls[-1])
        assert timeline.marker_row == last and view.timeline_preview is None
        assert manager.parametric_graph.to_data() == before

        click(view.timeline_controls[0])
        click(view.timeline_controls[-1])
        timeline.scrollToItem(timeline.item(3))
        app.processEvents()
        header = timeline.item(3)
        click(viewport, timeline.visualItemRect(header).center())
        for i in (4, 5):
            QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, QtCore.Qt.ControlModifier,
                                    timeline.visualItemRect(timeline.item(i)).center())

        def create_group(menu, point):
            menu.popup(viewport.mapToGlobal(point))
            capture('group-menu', menu)
            action = next(action for action in menu.actions() if action.text() == 'Create Group')
            action.trigger()
            menu.close()
            return action

        with (patch.object(view, 'execute_timeline_menu', create_group),
              patch.object(view.panel_inputs, 'getText', return_value=('Stock and positioning', True))):
            open_context(timeline.visualItemRect(header).center())
        assert view.timeline_groups[0]['features'] == [feature.id for feature in features[2:5]]
        capture('group-expanded', strip)
        click(viewport, FeatureIconDelegate.group_toggle_rect(timeline.visualItemRect(header)).center())
        assert timeline.marker_row == last and timeline.item(4).isHidden()
        capture('group-collapsed', strip)
        def snapshot_group(menu, point):
            names = [action.text() for action in menu.actions()]
            assert 'Expand Group' in names and 'Edit Feature' not in names
            menu.popup(viewport.mapToGlobal(point))
            capture('group-collapsed-menu', menu)
            menu.close()

        with patch.object(view, 'execute_timeline_menu', snapshot_group):
            open_context(timeline.visualItemRect(header).center())
        path = scratch / 'Timeline.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD model')):
            assert view.documents.save()
        view.documents.close(view.documents.index)
        assert view.documents.current.path is None
        assert view.documents.open_file(path=str(path))
        app.processEvents()
        assert view.timeline_groups[0]['collapsed'] and timeline.item(4).isHidden()
        assert manager.parametric_graph.to_data() == before
        assert timeline.marker_row == last
        timeline.scrollToItem(timeline.item(3))
        app.processEvents()
        click(viewport, FeatureIconDelegate.group_toggle_rect(timeline.visualItemRect(timeline.item(3))).center())
        assert not timeline.item(4).isHidden() and timeline.marker_row == last
        if args.face_insertion:
            view.move_history_marker(3)
            view.set_standard_view('top')
            view.plotter.reset_camera()
            app.processEvents()
            action = next(a for a in view.history_insert_sketch_menu.actions()
                          if a.objectName() == 'timelineInsertSketchFace')
            assert action.isEnabled()
            action.trigger()
            assert view.timeline_preview.actor.GetPickable()
            view.cancel_selection()
            assert timeline.marker_row == 3 and not view.timeline_preview.actor.GetPickable()
            action.trigger()

            def scene_point(point):
                renderer = view.plotter.renderer
                renderer.SetWorldPoint(*point, 1)
                renderer.WorldToDisplay()
                x, y, _ = renderer.GetDisplayPoint()
                w, h = view.plotter.ren_win.GetSize()
                return QtCore.QPoint(round(x * view.plotter.width() / w),
                                     round((h - 1 - y) * view.plotter.height() / h))

            click(view.plotter, scene_point((0, 0, 5)))
            assert manager.sketch_editing and view.timeline_preview is None
            sketch_id = manager.history_edit_id
            working = manager.history_edit_graph
            support = working.features[3]
            assert support.input_id == extrusion.id
            assert working.results[sketch_id].plane.origin.Z == 5
            capture('historical-planar-face-sketch', central)
            view.sketch_actions['line'].trigger()
            click(view.plotter, scene_point((-1, 0, 5)))
            click(view.plotter, scene_point((1, 0, 5)))
            click(view.finish_sketch_button)
            assert not manager.sketch_editing and view.timeline_preview is None
            graph = manager.parametric_graph
            assert graph.features[4].id == sketch_id and graph.features[-1].id == features[-1].id
            assert graph.results[sketch_id].tools
            assert graph.latest_solid_id == features[-1].id
            assert abs(graph.latest_solid.volume - FeatureGraph.from_data(before).latest_solid.volume) < 1.e-7
            assert view.documents.save()
            view.documents.close(view.documents.index)
            assert view.documents.current.path is None
            assert view.documents.open_file(path=str(path))
            assert manager.parametric_graph.features[4].id == sketch_id
            assert manager.parametric_graph.results[sketch_id].plane.origin.Z == 5
            print('Timeline: historical face selection, sketch line, finish and project reopen passed')
        print(f'Timeline: {last} steps, {timeline.width()} px available, scale {timeline.devicePixelRatioF():g}; gestures passed')
    finally:
        view.recovery.timer.stop()
        window.close()
        view.plotter.close()
        app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--dark', action='store_true')
    parser.add_argument('--face-insertion', action='store_true', help='Pick a historical face and finish a real sketch')
    parser.add_argument('--captures', required=True)
    args = parser.parse_args()
    os.environ['QT_SCALE_FACTOR'] = str(args.scale)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-timeline-') as home:
        os.environ['XDG_DATA_HOME'] = home
        run(args, Path(home))


if __name__ == '__main__':
    main()
