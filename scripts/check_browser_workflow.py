"""Capture the Design Browser and exercise its controls on a long CAD document."""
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
    window.resize(args.width, 690)
    window.show()
    app.processEvents()
    if view.documents.start.isVisible():
        view.home_button.click()
    panel, tree = view.browser_panel, view.model_browser
    port = tree.viewport()
    output = Path(args.captures)
    output.mkdir(parents=True, exist_ok=True)

    def capture(name, widget=panel):
        app.processEvents()
        assert widget.grab().save(str(output / f'{name}.png'))

    def click(widget, point, mods=QtCore.Qt.NoModifier):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, mods, point)
        app.processEvents()

    def ensure(row):
        tree.scrollToItem(row, QtWidgets.QAbstractItemView.EnsureVisible)
        app.processEvents()
        return tree.visualItemRect(row)

    def eye(row):
        ensure(row)
        index = tree.indexFromItem(row)
        option = QtWidgets.QStyleOptionViewItem()
        tree.initViewItemOption(option)
        option.widget = tree
        option.rect = tree.visualRect(index)
        tree.itemDelegate().initStyleOption(option, index)
        rect = tree.style().subElementRect(QtWidgets.QStyle.SE_ItemViewItemCheckIndicator, option, tree)
        return QtCore.QPoint(rect.center().x(), option.rect.center().y())

    try:
        datum = Feature.create('Stock datum', 'datum_plane', {'offset': 1})
        sketch = Feature.create('Reference circle', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [12, 7], 'radius': 4}],
        }, datum.id)
        features = [datum, sketch]
        for i in range(24):
            settings = {'type': 'box', 'dimensions': [3, 4, 5], 'position': [8 * (i % 8), 8 * (i // 8), 0]}
            features.append(Feature.create(f'Stock {i + 1}', 'primitive', settings,
                                           features[-1].id if i else None))
        manager = view.action_manager
        manager.install_parametric_graph(FeatureGraph(features))
        before = manager.parametric_graph.to_data()
        if args.width <= 850:
            start = panel.resize_grip.rect().center()
            QtTest.QTest.mousePress(panel.resize_grip, QtCore.Qt.LeftButton, pos=start)
            QtTest.QTest.mouseMove(panel.resize_grip, start - QtCore.QPoint(78, 0))
            QtTest.QTest.mouseRelease(panel.resize_grip, QtCore.Qt.LeftButton, pos=start)
            app.processEvents()
            assert 190 <= panel.width() <= 200
        tree.rename_display_object(('body', 0), 'Fixture bracket')
        tree.rename_display_object(('body', 18), 'Inspection support with a deliberately long name')
        body, second = tree.object_rows[('body', 0)], tree.object_rows[('body', 1)]
        origin = tree.groups['Origin']
        assert len(manager.current_part.solids()) == 24
        assert {'Origin', 'Bodies', 'Sketches', 'Construction planes'} <= set(tree.groups)
        tree.groups['Bodies'].setExpanded(False)
        tree.groups['Construction planes'].setExpanded(True)
        capture('initial')
        click(panel.title, panel.title.rect().center())
        assert tree.isHidden()
        click(panel.title, panel.title.rect().center())
        assert tree.isVisible() and not tree.groups['Bodies'].isExpanded()
        click(port, eye(origin))
        assert origin.checkState(0) == QtCore.Qt.Checked
        assert all(manager.plotter.actors[f'helper_{axis}'].GetVisibility() for axis in ('XY', 'XZ', 'YZ'))
        click(port, eye(origin))
        assert origin.checkState(0) == QtCore.Qt.Unchecked

        tree.groups['Bodies'].setExpanded(True)
        click(port, ensure(body).center())
        click(port, ensure(second).center(), QtCore.Qt.ControlModifier)
        assert set(tree.selected_object_keys()) == {('body', 0), ('body', 1)}
        click(port, eye(tree.object_rows[('body', 2)]))
        assert tree.hidden_bodies == {2}
        assert set(tree.selected_object_keys()) == {('body', 0), ('body', 1)}
        second_eye = eye(second)
        QtTest.QTest.mousePress(port, QtCore.Qt.LeftButton, pos=second_eye)
        outside = ensure(second).center()
        QtTest.QTest.mouseMove(port, outside)
        QtTest.QTest.mouseRelease(port, QtCore.Qt.LeftButton, pos=outside)
        assert tree.hidden_bodies == {2}
        QtTest.QTest.mouseMove(port, eye(tree.object_rows[('body', 2)]))
        assert tree.hover_eye_index == tree.indexFromItem(tree.object_rows[('body', 2)])
        capture('long-list')
        point = ensure(second).center()
        tree.setContextMenuPolicy(QtCore.Qt.PreventContextMenu)
        QtTest.QTest.mouseClick(port, QtCore.Qt.RightButton, pos=point)
        tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        assert set(tree.selected_object_keys()) == {('body', 0), ('body', 1)}

        menu = tree._object_menu(body)
        menu.popup(port.mapToGlobal(ensure(body).center()))
        capture('body-menu', menu)
        menu.close()
        marker = view.timeline_widget.marker_row
        next(action for action in menu.actions() if action.text() == 'Find in Timeline').trigger()
        assert view.timeline_widget.currentItem().data(QtCore.Qt.UserRole) == features[2].id
        assert view.timeline_widget.marker_row == marker
        datum_row = tree.object_rows[('datum', datum.id)]
        datum_menu = tree._object_menu(datum_row)
        next(action for action in datum_menu.actions() if action.text() == 'Find in Timeline').trigger()
        assert view.timeline_widget.currentItem().data(QtCore.Qt.UserRole) == datum.id
        assert view.timeline_widget.marker_row == marker
        next(action for action in menu.actions() if action.text() == 'Find in Window').trigger()
        assert before == manager.parametric_graph.to_data()
        view.browser_panel.open_search()
        QtTest.QTest.keyClicks(panel.search, 'inspection support')
        app.processEvents()
        assert tree.object_rows[('body', 0)].isHidden()
        assert not tree.object_rows[('body', 18)].isHidden()
        capture('filtered')
        QtTest.QTest.keyClick(panel.search, QtCore.Qt.Key_Escape)
        assert not panel.search.isVisible()
        assert not tree.object_rows[('body', 0)].isHidden()
        assert panel.reveal_object(('body', 18))
        assert tree.revealed_index == tree.indexFromItem(tree.object_rows[('body', 18)])
        capture('reveal')
        assert before == manager.parametric_graph.to_data()

        path = scratch / 'Browser.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD model')):
            assert view.documents.save()
        view.documents.close(view.documents.index)
        assert view.documents.current.path is None
        assert view.documents.open_file(path=str(path))
        app.processEvents()
        assert before == manager.parametric_graph.to_data()
        assert tree.hidden_bodies == {2}
        assert tree.object_rows[('body', 18)].text(0).startswith('Inspection support')
        print(f'Browser: {len(manager.current_part.solids())} bodies, {panel.width()} px, scale {panel.devicePixelRatioF():g}')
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
    parser.add_argument('--captures', required=True)
    args = parser.parse_args()
    os.environ['QT_SCALE_FACTOR'] = str(args.scale)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-browser-') as name:
        os.environ['XDG_DATA_HOME'] = name
        os.environ['XDG_CONFIG_HOME'] = name
        run(args, Path(name))


if __name__ == '__main__':
    main()
