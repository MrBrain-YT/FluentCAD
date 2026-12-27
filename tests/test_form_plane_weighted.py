"""Fixed weighted UV proof for a regular open Form Plane cage."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

import test_native_sketch_dimension_edit as native_fixture
from test_form_plane_reduce_move import settings
from UI.main.form_plane_dialog import open_form_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FORM_PLANE_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_METRIC,
    FormPlaneProjectionError, _greville, _knots, build_form_plane, form_chart,
    insert_global_form_edge, verify_weighted_form_plane,
)
from UI.model.form_plane_repair import preview_weighted_form_movement
from UI.model.snapshot import load_snapshot, save_snapshot


def non_affine_fixture():
    origin, span = (3.,-4.,2.), (12.,8.)
    coords = [(u,v) for v in _greville(_knots(3)) for u in _greville(_knots(2))]
    return {'origin':list(origin),'span':list(span),'spans':[2,3],
            'offsets_uv':[[12.*(1.15*v+.07*u*v),8.*.16*u] for u,v in coords],
            'heights':[2.*u-v for u,v in coords]}


class WeightedFormPlaneTest(unittest.TestCase):
    def test_exact_native_nonlinear_cage_on_world_and_tilted_support_with_no_offset_loss(self):
        args = non_affine_fixture()
        with self.assertRaises(FormPlaneProjectionError) as failure:
            form_chart(args)
        self.assertGreater(failure.exception.witnesses[0].bound,1.28)
        proposal = verify_weighted_form_plane(args)
        w = proposal[FORM_PLANE_WEIGHTED_METRIC]
        self.assertEqual(min(w),1.)
        self.assertGreater(w[0],w[1])
        self.assertEqual(proposal['offsets_uv'],args['offsets_uv'])
        self.assertNotIn(FORM_PLANE_WEIGHTED_METRIC,args)
        expected = max(.07+1.22*w[1]/w[0],.16*w[0]/w[1])
        self.assertAlmostEqual(form_chart(proposal).projection_bound,expected,places=8)
        shaped = insert_global_form_edge(proposal,'v',.71)
        self.assertEqual(shaped[FORM_PLANE_WEIGHTED_METRIC],w)
        for draft in (proposal,shaped):
            for support in (None, cad.Plane(origin=(5.,6.,7.),x_dir=(1.,1.,0.),z_dir=(1.,-1.,2.))):
                surface = build_form_plane(draft,support).face
                self.assertTrue(surface.is_valid)
                self.assertEqual(len(surface.edges()),4)
                native = BRepAdaptor_Surface(surface.wrapped,True)
                for u,v in ((0.,0.),(.12,.25),(.71,.32),(.39,.91),(1.,1.)):
                    point = cad.Vector(3.+12.*(u+1.15*v+.07*u*v), -4.+8.*(v+.16*u), 2.+2.*u-v)
                    if support is not None:
                        point=support.from_local_coords(point)
                    self.assertLess((cad.Vector(native.Value(u,v).Coord())-point).length,1.e-7)

    def test_forged_invalid_and_unsupported_metrics_fail_closed(self):
        args = non_affine_fixture()
        for weights in ([1.,0.],[1.,17.],[.999,2.],[1.,True]):
            with self.subTest(weights=weights), self.assertRaisesRegex(ValueError,'positive normalized'):
                form_chart({**args,FORM_PLANE_WEIGHTED_METRIC:weights})
        with self.assertRaises(FormPlaneProjectionError):
            form_chart({**args,FORM_PLANE_WEIGHTED_METRIC:[1.,1.]})
        for key in ('crease','extension','interior_pair'):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError,'requires a regular or single-row Form Plane'):
                    verify_weighted_form_plane({**args,key:{}})
        bad = {**args,'offsets_uv':[[12.*1.1*v,8.*1.1*u]
               for v in _greville(_knots(3)) for u in _greville(_knots(2))]}
        with self.assertRaisesRegex(ValueError,'No positive weighted cage metric'):
            verify_weighted_form_plane(bad)

    def test_weighted_archive_round_trip_and_older_version_rejection(self):
        verified = verify_weighted_form_plane(non_affine_fixture())
        graph = FeatureGraph([Feature.create('Verified weighted UV shape',FORM_PLANE_KIND,verified)])
        with TemporaryDirectory() as folder:
            filename = Path(folder,'Weighted Form Plane.fcad')
            save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            with ZipFile(filename) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],FORM_PLANE_WEIGHTED_ARCHIVE)
            files['manifest.json']=json.dumps({**meta,'version':FORM_PLANE_WEIGHTED_ARCHIVE-1})
            stale=Path(folder,'Old weighted recipe.fcad')
            with ZipFile(stale,'w') as archive:
                for name,data in files.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported weighted Form Plane archive'):
                load_snapshot(stale,include_feature_graph=True)

    def test_native_russian_full_row_move_keeps_both_confirmation_gates(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        support = Feature.create('Tilted form datum', 'datum_plane', {
            'origin': [7., 4., -2.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        params = settings()
        sheet = Feature.create('Open sheet', FORM_PLANE_KIND, params, support.id)
        graph = FeatureGraph([support, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        options = dict(translation=[6., 0., 0.], rotation_axis='z', degrees=0., factor=1.)
        expected = preview_weighted_form_movement(params, 1, 1, 'u_row', plane=graph.results[support.id], **options)
        overlay = 'form-plane-reduced-preview'
        for accept in (False, True):
            errors = []

            def drive_outer():
                outer = owner.panel_inputs.active_dialog
                try:
                    mode = outer.findChild(QtWidgets.QComboBox, 'formPlaneSelectionMode')
                    mode.setCurrentIndex(mode.findData('u_row'))
                    outer.findChild(QtWidgets.QComboBox, 'formPlaneRow').setCurrentIndex(1)
                    outer.findChild(QtWidgets.QComboBox, 'formPlanePoint').setCurrentIndex(1)
                    outer_box = owner.operation_panel.hosted_buttons[2]
                    outer_finish = outer_box.button(QtWidgets.QDialogButtonBox.Ok)

                    def drive_inner():
                        edit = owner.panel_inputs.active_dialog
                        try:
                            inner_box = owner.operation_panel.hosted_buttons[2]
                            inner_ok = inner_box.button(QtWidgets.QDialogButtonBox.Ok)
                            repair = edit.findChild(QtWidgets.QPushButton, 'formControlVerifyWeighted')
                            x = edit.findChild(QtWidgets.QDoubleSpinBox, 'formTransformOffsetX')
                            status = edit.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                            self.assertFalse(repair.isEnabled())
                            x.setValue(6.)
                            inner_ok.click()
                            self.assertTrue(repair.isEnabled())
                            self.assertFalse(outer_finish.isEnabled())
                            self.assertIn('form-plane-projection-witness', viewport.actors)
                            repair.click()
                            self.assertIs(owner.panel_inputs.active_dialog, edit)
                            self.assertFalse(outer_finish.isEnabled())
                            self.assertNotIn('form-plane-projection-witness', viewport.actors)
                            actor = viewport.actors[overlay]
                            self.assertFalse(actor.GetPickable())
                            actual_bounds = actor.GetMapper().GetInput().GetBounds()
                            box = expected.surface.face.bounding_box()
                            for i, (low, high) in enumerate(zip(box.min, box.max, strict=True)):
                                self.assertLess(abs(actual_bounds[2*i]-low), .02)
                                self.assertLess(abs(actual_bounds[2*i+1]-high), .02)
                            self.assertIn('Взвешенная граница UV', status.text())
                            self.assertIn(f'{form_chart(expected.proposal).projection_bound:.3f}', status.text())
                            self.assertEqual(inner_ok.text(), 'Применить проверенное смещение')
                            self.assertEqual(manager.parametric_graph.to_data(), baseline)
                            if accept:
                                inner_ok.click()
                            else:
                                x.setValue(5.)
                                self.assertNotIn(overlay, viewport.actors)
                                self.assertFalse(repair.isEnabled())
                                inner_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        except BaseException as error:
                            errors.append(error)
                            edit.reject()

                    QtCore.QTimer.singleShot(0, drive_inner)
                    outer.findChild(QtWidgets.QPushButton, 'formPlaneTransform').click()
                    self.assertNotIn(overlay, viewport.actors)
                    self.assertTrue(outer_finish.isEnabled())
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    outer_box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    outer.reject()

            QtCore.QTimer.singleShot(100, drive_outer)
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, accept)
            self.assertNotIn(overlay, viewport.actors)
            self.assertEqual(len(manager.graph_undo), int(accept))
        committed = manager.parametric_graph
        self.assertEqual(committed.feature_step(sheet.id).parameters, expected.proposal)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Weighted movement.fcad')
            save_snapshot(filename, committed.latest_solid, [], [], feature_graph=committed)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), committed.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
