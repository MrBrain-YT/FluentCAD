"""End-to-end Solid Design verification with Qt input and actual CAD documents.

Run from source with a working desktop OpenGL context. On a headless test
runner --interaction-only exercises the same input/document/geometry paths
without treating the embedded render window as visual evidence.
"""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(args, scratch):
    from PySide6 import QtCore, QtTest, QtWidgets
    import vtk
    from UI.main.content import LayoutManager

    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(scratch / 'settings'))
    if args.interaction_only:
        vtk.vtkObject.GlobalWarningDisplayOff()
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    output = Path(args.output).resolve() if args.output else scratch / 'models'
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in ('Audit-Bracket.fcad', 'Audit-Second.fcad')):
        raise RuntimeError('Choose an output directory without the two audit projects.')
    window=QtWidgets.QMainWindow()
    central=QtWidgets.QWidget()
    l=LayoutManager(window,central); window.setCentralWidget(central)
    l.recovery.directory = scratch / "recovery"
    window.resize(args.width, args.height)
    window.show()
    app.processEvents()
    m=l.action_manager
    def info(*x): print(*x,flush=True)
    def process(): app.processEvents()
    def pos(world):
        ren=l.plotter.renderer
        ren.SetWorldPoint(*world,1.)
        ren.WorldToDisplay()
        x,y=ren.GetDisplayPoint()[:2]
        width,height=l.plotter.ren_win.GetSize()
        return QtCore.QPoint(round(x*l.plotter.width()/width),round((height-1-y)*l.plotter.height()/height))
    def click(world):
        target=pos(world)
        QtTest.QTest.mouseMove(l.plotter,target)
        QtTest.QTest.mouseClick(l.plotter,QtCore.Qt.LeftButton,QtCore.Qt.NoModifier,target)
        process()
    def key(k, mods=QtCore.Qt.NoModifier):
        window.activateWindow()
        l.plotter.setFocus()
        process()
        QtTest.QTest.keyClick(l.plotter,k, mods)
        process()
    def latest():
        return [(e.kind,e.name) for e in m.parametric_graph.features] if m.parametric_graph else None
    try:
        info('startup',window.size(),l.plotter.size(),l.plotter.devicePixelRatioF())
        l.command_actions['sketch'].trigger()
        process()
        l.set_standard_view('top')
        l.plotter.camera.parallel_projection=True
        l.plotter.camera.parallel_scale=14.
        l.plotter.reset_camera_clipping_range()
        assert m.selecting_sketch_plane
        click((.35,.35,0.))
        assert m.sketch_editing
        l.plotter.camera.parallel_scale=14.
        l.plotter.reset_camera_clipping_range()
        key(QtCore.Qt.Key_R)
        assert m.active_tool is not None
        click((-9.,-6.,0.))
        click((9.,6.,0.))
        key(QtCore.Qt.Key_C)
        click((0.,0.,0.))
        click((3.,0.,0.))
        key(QtCore.Qt.Key_D)
        modifier = m.sketch_modifier
        assert modifier is not None
        if modifier.pending is None:
            click((2.12,2.12,0.))
        assert modifier.pending is not None
        def accept_dimension(value):
            d=l.panel_inputs.active_dialog
            if d is None:
                QtCore.QTimer.singleShot(30,lambda:accept_dimension(value))
                return
            field=d.findChildren(QtWidgets.QLineEdit)[0]
            field.setText(str(value))
            QtTest.QTest.keyClick(field,QtCore.Qt.Key_Return)
        QtCore.QTimer.singleShot(80,lambda:accept_dimension(6))
        click((5.,4.,0.))
        assert next(f for f in m.history_edit_graph.features if f.id == m.history_edit_id).parameters.get('constraints')
        key(QtCore.Qt.Key_Escape)
        key(QtCore.Qt.Key_E)
        d=l.active_operation_dialog
        info('extrude',type(d).__name__,m.sketch_editing,latest())
        assert d is not None and not m.sketch_editing
        if not d.indices:
            click((-5.,-4.,0.))
        info('profiles',d.indices)
        assert len(d.indices)==1
        d.distance.setValue(8.)
        d.flush_preview()
        assert d.result_shape is not None
        d.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        process()
        prism=m.current_part.volume
        assert abs(prism - (18.*12.-3.141592653589793*9.)*8.) < 20.0
        info('extruded volume',prism,latest())
        l.set_standard_view('top')
        key(QtCore.Qt.Key_F)
        f=l.active_operation_dialog
        assert f is not None
        edges=m.current_part.edges()
        top=max(m.current_part.bounding_box().max.Z,0.)
        straight=[e for e in edges if e.geom_type.name=='LINE' and abs(e.center().Z-top)<.002]
        edge=max(straight,key=lambda e:e.length)
        click(tuple(edge.center()))
        assert len(f.edge_indices) == 1
        f.controls['value'].setValue(.6)
        if hasattr(f, 'flush_preview'):
            f.flush_preview()
        process()
        ok=f.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        assert ok.isEnabled()
        ok.click();process()
        finished=m.current_part.volume
        assert finished<prism
        key(QtCore.Qt.Key_Z,QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume-prism)<1.e-6
        key(QtCore.Qt.Key_Y,QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume-finished)<1.e-6
        info('fillet undo/redo',finished,latest())
        folder = output
        file=folder/'Audit-Bracket.fcad'
        second=folder/'Audit-Second.fcad'
        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(file),'FluentCAD')):
            assert l.documents.save()
        l.documents.new();process()
        assert m.current_part is None and l.document_tabs.count()==2
        from UI.model.feature_graph import Feature,FeatureGraph
        feature=Feature.create('Audit second test block','primitive',{'type':'box','dimensions':[5,6,7]})
        m.install_parametric_graph(FeatureGraph([feature]),reset_history=True)
        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(second),'FluentCAD')):
            assert l.documents.save()
        assert second.is_file() and file.is_file()
        l.document_tabs.setCurrentIndex(0);process()
        assert abs(m.current_part.volume-finished)<1.e-6
        l.documents.close(0);process()
        assert l.documents.open_file(path=file);process()
        assert abs(m.current_part.volume-finished)<1.e-6
        assert l.document_tabs.count()==2
        info('save/switch/reopen',file.name,second.name,latest())
        graph_before=m.parametric_graph
        extrude_row=next(i+1 for i, step in enumerate(graph_before.features) if step.kind=='extrude')
        l.move_history_marker(extrude_row);process()
        assert l.timeline_preview is not None
        l.inspect_timeline_entry(l.timeline_widget.item(extrude_row));process()
        assert l.active_operation_dialog is not None
        key(QtCore.Qt.Key_Escape)
        assert l.timeline_preview is not None and l.timeline_widget.marker_row==extrude_row
        l.history_preview_action.setChecked(False);process()
        assert m.parametric_graph is graph_before and abs(m.current_part.volume-finished)<1.e-6
        info('rollback edit canceled',extrude_row)
        sketch_row=next(i+1 for i, step in enumerate(m.parametric_graph.features) if step.kind=='planar_sketch')
        timeline=l.timeline_widget
        item=timeline.item(sketch_row)
        timeline.scrollToItem(item)
        process()
        QtTest.QTest.mouseDClick(timeline.viewport(),QtCore.Qt.LeftButton,QtCore.Qt.NoModifier,timeline.visualItemRect(item).center())
        process()
        if not m.sketch_editing:
            l.inspect_timeline_entry(item)
        assert m.sketch_editing
        key(QtCore.Qt.Key_D)
        labels=list(m.history_dimension_labels.values())
        assert len(labels)==1
        QtCore.QTimer.singleShot(80,lambda:accept_dimension(7))
        click(labels[0][0])
        key(QtCore.Qt.Key_Escape)
        l.finish_current_sketch(); process()
        edited=m.current_part.volume
        assert edited<finished-5.
        info('earlier dimension rebuilt',edited,latest())
        row=l.model_browser.object_rows[('body',0)]
        l.model_browser.setCurrentItem(row);row.setSelected(True);process()
        assert ('body',0) in m.project_selection.keys()
        l.model_browser.setFocus();process()
        QtTest.QTest.keyClick(l.model_browser,QtCore.Qt.Key_V);process()
        assert 0 in l.model_browser.hidden_bodies
        l.model_browser.setCurrentItem(row);row.setSelected(True);process()
        l.model_browser.setFocus()
        QtTest.QTest.keyClick(l.model_browser,QtCore.Qt.Key_V);process()
        assert 0 not in l.model_browser.hidden_bodies
        assert l.view_controls.set_viewport_layout('quad');process()
        scene=l.view_controls.viewport_scene
        assert len(scene.secondary)==3
        assert scene.activate('right')
        key(QtCore.Qt.Key_I)
        assert l.active_operation_dialog is not None
        key(QtCore.Qt.Key_Escape)
        assert l.active_operation_dialog is None
        info('browser↔viewport and quad Inspect',scene.active)
        palette_seen = []
        def inspect_palette_query():
            from UI.main.command_palette import CommandPalette
            popup=next((x for x in app.topLevelWidgets() if isinstance(x,CommandPalette) and x.isVisible()),None)
            if popup is None:
                QtCore.QTimer.singleShot(30,inspect_palette_query)
                return
            popup.query.setText('карта кривизны')
            match = popup.results.currentItem()
            palette_seen.append(match is not None and match.data(QtCore.Qt.UserRole) == 'curvature_analysis')
            popup.reject()
        QtCore.QTimer.singleShot(80,inspect_palette_query)
        key(QtCore.Qt.Key_S)
        assert palette_seen == [True], 'The palette did not open or find the Russian query.'
        info('palette and ribbon',l.tool_tabs.currentIndex(),l.timeline_widget.viewport().width())
        assert l.documents.save()
        if not args.interaction_only:
            frame = l.plotter.screenshot()
            assert int(frame.max()) - int(frame.min()) > 35, 'No usable rendered viewport image'
        info('PASS', 'interaction only' if args.interaction_only else 'interaction and rendered frame')

    finally:
        window.close()
        l.plotter.close()
        process()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--interaction-only', action='store_true')
    parser.add_argument('--output', help='Optional directory for two sandbox audit documents')
    args = parser.parse_args()
    if not .75 <= args.scale <= 2. or args.width < 600 or args.height < 500:
        parser.error('Choose a window of at least 600×500 and a scale between 0.75 and 2.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-audit-') as name:
        scratch = Path(name)
        os.environ['XDG_DATA_HOME'] = str(scratch / 'data')
        os.environ['QT_SCALE_FACTOR'] = str(args.scale)
        run(args, scratch)


if __name__ == '__main__':
    main()
