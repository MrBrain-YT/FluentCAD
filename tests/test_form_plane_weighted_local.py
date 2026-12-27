"""Stationary local insertion and bounded local edits with one fixed metric."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FORM_PLANE_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE,
    FORM_PLANE_WEIGHTED_METRIC, FormPlaneProjectionError, bake_form_refinement,
    build_form_plane, form_chart, form_pick_sites, insert_form_local_edge,
    insert_local_knot, slide_local_knot, verify_weighted_form_plane,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_plane_weighted import non_affine_fixture


def edited_row():
    coarse=verify_weighted_form_plane(non_affine_fixture())
    exact=insert_local_knot(coarse,1,.37)
    changed=deepcopy(exact)
    row=changed['local_row']
    row['offsets'][2]=.2
    row['offsets_uv']=[[0.,0.] for _ in row['offsets']]
    row['offsets_uv'][2]=[.12,-.04]
    return coarse,exact,changed


def native(args,frame):
    return BRepAdaptor_Surface(build_form_plane(args,frame).face.wrapped,True)


def point(surface,u,v):
    return cad.Vector(surface.Value(u,v).Coord())


class WeightedLocalFormPlaneTest(unittest.TestCase):
    def test_fixed_metric_preserves_exact_local_insertion_and_limits_authored_displacement(self):
        old,exact,changed=edited_row()
        frame=cad.Plane(origin=(5.,6.,7.),x_dir=(1.,1.,0.),z_dir=(1.,-1.,2.))
        source,inserted,edited=(native(args,frame) for args in (old,exact,changed))
        chart=form_chart(changed)
        self.assertEqual(chart.local_support_v,(0.,2./3.))
        self.assertEqual(changed[FORM_PLANE_WEIGHTED_METRIC],old[FORM_PLANE_WEIGHTED_METRIC])
        self.assertLess(chart.projection_bound,.85)
        self.assertEqual(old['offsets_uv'],changed['offsets_uv'])
        for u,v in ((0.,0.),(.08,.14),(.37,.23),(.31,.44),(.51,.68),(.42,.85),(1.,1.)):
            original=point(source,u,v)
            self.assertLess((point(inserted,u,v)-original).length,1.e-7)
            motion=(point(edited,u,v)-original).length
            if .08<=u<=.37:
                self.assertGreater(motion,1.e-5)
            elif v>=2./3.:
                self.assertLess(motion,1.e-7)
        bad=deepcopy(changed)
        bad['local_row']['offsets_uv'][2]=[9.,-4.]
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            form_chart(bad)
        self.assertEqual(rejected.exception.metric,tuple(old[FORM_PLANE_WEIGHTED_METRIC]))
        self.assertTrue(rejected.exception.witnesses)
        self.assertEqual(changed['local_row']['offsets_uv'][2],[.12,-.04])
        for shape in (changed,slide_local_knot(changed,.41)):
            baked=bake_form_refinement(shape)
            self.assertNotIn('local_row',baked)
            self.assertIn('global_knots',baked)
            self.assertEqual(baked[FORM_PLANE_WEIGHTED_METRIC],old[FORM_PLANE_WEIGHTED_METRIC])
            before,after=native(shape,frame),native(baked,frame)
            for u,v in ((0.,0.),(.18,.24),(.37,.61),(.89,.73),(1.,1.)):
                self.assertLess((point(before,u,v)-point(after,u,v)).length,1.e-7)

    def test_local_scope_archive_rejects_regular_version_and_invalid_advanced_combinations(self):
        _,_,changed=edited_row()
        for key in ('global_knots','interior_point','crease','extension'):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError,'regular or single-row'):
                    form_chart({**changed,key:{}})
        graph=FeatureGraph([Feature.create('Weighted local cage',FORM_PLANE_KIND,changed)])
        baked=FeatureGraph([Feature.create('Baked cage',FORM_PLANE_KIND,bake_form_refinement(changed))])
        with TemporaryDirectory() as work:
            for draft,version in ((graph,FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE),(baked,FORM_PLANE_WEIGHTED_ARCHIVE)):
                file=Path(work,f'cage-{version}.fcad')
                save_snapshot(file,None,[],[],feature_graph=draft)
                self.assertEqual(load_snapshot(file,include_feature_graph=True)[-1].to_data(),draft.to_data())
                with ZipFile(file) as archive:
                    contents={name:archive.read(name) for name in archive.namelist()}
                manifest=json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'],version)
                if version==FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE:
                    contents['manifest.json']=json.dumps({**manifest,'version':FORM_PLANE_WEIGHTED_ARCHIVE})
                    previous=Path(work,'old local cage.fcad')
                    with ZipFile(previous,'w') as archive:
                        for name,data in contents.items():
                            archive.writestr(name,data)
                    with self.assertRaisesRegex(ValueError,'Unsupported weighted Form Plane archive'):
                        load_snapshot(previous,include_feature_graph=True)

    def test_actual_clicked_weighted_U_edge_preserves_preview_and_undo(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_plane_dialog import open_form_plane

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName()!='xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with TemporaryDirectory() as work:
            prefs=QtCore.QSettings(str(Path(work)/'settings.ini'),QtCore.QSettings.IniFormat)
            window=QtWidgets.QMainWindow()
            central=QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings',return_value=prefs):
                owner=LayoutManager(window,central)
            owner.shell_language.locale = "Russian"
            window.setCentralWidget(central)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            self.addCleanup(owner.plotter.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            manager=owner.action_manager
            viewport=owner.plotter
            params=verify_weighted_form_plane(non_affine_fixture())
            frame=Feature.create('Non-XY support','datum_plane',
                                 {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
            sheet=Feature.create('Original cubic surface',FORM_PLANE_KIND,params,frame.id)
            baseline=FeatureGraph([frame,sheet])
            manager.install_parametric_graph(baseline,allow_empty=True,record=False)
            plane=baseline.results[frame.id]
            source=form_chart(params)
            edge=(1,1)
            position=tuple(plane.from_local_coords(dict(form_pick_sites(source,'u_edge'))[edge]))
            graph_before=baseline.to_data()
            errors=[]
            for commit in (False,True):
                def drive():
                    dialog=owner.panel_inputs.active_dialog
                    try:
                        mode=dialog.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
                        mode.setCurrentIndex(mode.findData('u_edge'))
                        center=np.asarray(tuple(plane.from_local_coords((14.,1.,3.))))
                        normal=np.asarray(tuple(plane.z_dir))
                        viewport.camera_position=[tuple(center+70.*normal),tuple(center),tuple(plane.y_dir)]
                        viewport.camera.parallel_projection=True
                        viewport.camera.parallel_scale=27.
                        viewport.reset_camera_clipping_range()
                        viewport.render()
                        QtTest.QTest.qWait(120)
                        x,y,_=project(viewport,position)
                        QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))
                        row=dialog.findChild(QtWidgets.QComboBox,'formPlaneRow')
                        col=dialog.findChild(QtWidgets.QComboBox,'formPlanePoint')
                        self.assertEqual((row.currentIndex(),col.currentIndex()),edge)
                        command=dialog.findChild(QtWidgets.QPushButton,'formPlaneInsertSelectedEdge')
                        self.assertTrue(command.isEnabled())
                        percent=dialog.findChild(QtWidgets.QDoubleSpinBox,'formPlaneRelativeInsertLocation')
                        style=dialog.findChild(QtWidgets.QComboBox,'formPlaneRelativeInsertMode')
                        percent.setValue(30.)
                        style.setCurrentIndex(style.findData('simple'))
                        style.setCurrentIndex(style.findData('exact'))
                        self.assertEqual((row.currentIndex(),col.currentIndex()),edge)
                        self.assertEqual(mode.currentData(),'u_edge')
                        target,anchor=insert_form_local_edge(params,*edge,'u_edge',.3)
                        expected=form_chart(target).control_rows[anchor[0]][anchor[1]]
                        actor=viewport.actors['form-plane-insertion-preview']
                        self.assertFalse(actor.GetPickable())
                        np.testing.assert_allclose(actor.GetMapper().GetInput().GetPoint(1),
                                                   tuple(plane.from_local_coords(expected)),atol=1.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                        command.click()
                        self.assertEqual(mode.currentData(),'vertex')
                        status=dialog.findChild(QtWidgets.QLabel,'formPlaneStatus')
                        self.assertIn('Взвешенная граница UV локального ряда',status.text())
                        self.assertFalse(dialog.findChild(QtWidgets.QPushButton,'formPlaneInsertPoint').isEnabled())
                        self.assertEqual((row.currentIndex(),col.currentIndex()),anchor)
                        self.assertNotIn('form-plane-insertion-preview',viewport.actors)
                        self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                        variant=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                        owner.operation_panel.hosted_buttons[2].button(variant).click()
                    except BaseException as error:
                        errors.append(error)
                        if dialog is not None:
                            dialog.reject()
                QtCore.QTimer.singleShot(100,drive)
                try:
                    accepted=open_form_plane(owner,edit_id=sheet.id)
                    if errors:
                        raise errors[0]
                    self.assertEqual(accepted,commit)
                    self.assertNotIn('form-plane-insertion-preview',viewport.actors)
                    if not commit:
                        self.assertIs(manager.parametric_graph,baseline)
                        self.assertFalse(manager.graph_undo)
                finally:
                    if commit:
                        window.removeEventFilter(owner.recovery)
            final=manager.parametric_graph
            step=final.feature_step(sheet.id)
            expected,_=insert_form_local_edge(params,*edge,'u_edge',.3)
            self.assertEqual(step.parameters['local_row'],expected['local_row'])
            self.assertEqual(step.parameters[FORM_PLANE_WEIGHTED_METRIC],params[FORM_PLANE_WEIGHTED_METRIC])
            self.assertEqual(step.input_id,frame.id)
            save=Path(work)/'Local edited U edge.fcad'
            save_snapshot(save,None,[],[],feature_graph=final)
            reopened=load_snapshot(save,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),final.to_data())
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.parametric_graph.to_data(),graph_before)
