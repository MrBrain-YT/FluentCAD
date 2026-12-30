"""Fixed weighted contraction proof with native volume and review gates."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np

from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE, SHARED_WEIGHTED_CAGE, SHARED_WEIGHTED_ARCHIVE,
    SharedCageFoldError, build_shared_form_box, insert_shared_volume_knot,
    shared_box_arguments, shared_box_chart, shared_box_review, shared_box_volume,
    verify_weighted_shared_cage,
)
from UI.model.form_plane import _greville, _knots
from UI.model.shared_box_repair import repair_shared_movement


def authored_box(*, coupled=False, determinant_negative=False):
    args = shared_box_arguments(origin=(7., 13., -11.), size=(25., 20., 15.), spans=(2, 3, 2))
    stations = [_greville(_knots(count)) for count in args['spans']]
    if determinant_negative:
        offset = lambda x, y, z: (27.5*y, 22.*x, 0.)
    elif coupled:
        offset = lambda x, y, z: (25.*(1.2*y+.2*z+.08*x*y), 3.4*x, 0.)
    else:
        offset = lambda x, y, z: (25.*(1.2*y+.2*z), 0., 0.)
    args[SHARED_VOLUME_CAGE] = [list(offset(x,y,z)) for z in stations[2] for y in stations[1] for x in stations[0]]
    return args


class WeightedSharedCageTest(unittest.TestCase):
    def test_exact_positive_volume_for_affine_and_non_affine_cages_without_reducing_move(self):
        for coupled, volume in ((False, 7500.), (True, 6219.)):
            with self.subTest(coupled=coupled):
                args = authored_box(coupled=coupled)
                original = deepcopy(args)
                with self.assertRaises(SharedCageFoldError) as rejected:
                    shared_box_chart(args)
                self.assertGreater(rejected.exception.review.component_bounds[0], 1.3)
                proposal = verify_weighted_shared_cage(args)
                self.assertEqual(args, original)
                self.assertEqual({key:value for key,value in proposal.items() if key != SHARED_WEIGHTED_CAGE}, original)
                chart = shared_box_chart(proposal)
                w = chart.metric
                self.assertEqual(min(w), 1.)
                self.assertLessEqual(max(w), 16.)
                # Exact independent derivative extrema of the multi-affine fixture.
                xrow = (.08*w[0]+1.28*w[1]+.2*w[2])/w[0] if coupled else (1.2*w[1]+.2*w[2])/w[0]
                self.assertAlmostEqual(chart.contraction[0], xrow, places=8)
                self.assertAlmostEqual(chart.contraction[1], .17*w[0]/w[1] if coupled else 0., places=8)
                self.assertTrue(shared_box_review(proposal).certified)
                self.assertAlmostEqual(shared_box_volume(chart), volume, places=7)
                body = build_shared_form_box(proposal)
                self.assertTrue(body.is_valid)
                self.assertEqual(len(body.faces()), 6)
                self.assertEqual(len(body.solids()), 1)
                self.assertAlmostEqual(body.volume, volume, places=6)
                refined = insert_shared_volume_knot(proposal, 1, .41)
                self.assertEqual(refined[SHARED_WEIGHTED_CAGE], list(w))
                self.assertAlmostEqual(build_shared_form_box(refined).volume, volume, places=6)

    def test_nonpositive_or_forged_metrics_cannot_override_the_derivative_bound(self):
        failing = authored_box(determinant_negative=True)
        with self.assertRaisesRegex(ValueError, 'No positive weighted cage metric'):
            verify_weighted_shared_cage(failing)
        for weights in ([1., 1., 1.], [1., 16., 1.], [16., 1., 1.]):
            with self.subTest(weights=weights):
                with self.assertRaises(SharedCageFoldError):
                    shared_box_chart({**failing, SHARED_WEIGHTED_CAGE: weights})
        for weights in ([1., -1., 1.], [1.01, 2., 2.], [1., 1., 17.], [1., True, 2.], [1., float('nan'), 2.]):
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                shared_box_chart({**authored_box(), SHARED_WEIGHTED_CAGE: weights})

    def test_movement_repair_keeps_one_metric_from_original_to_rejected_offsets(self):
        accepted = verify_weighted_shared_cage(authored_box(coupled=True))
        rejected = deepcopy(accepted)
        rejected[SHARED_VOLUME_CAGE] = [[2.3*x, 2.3*y, 2.3*z] for x,y,z in rejected[SHARED_VOLUME_CAGE]]
        with self.assertRaises(SharedCageFoldError):
            shared_box_chart(rejected)
        alternative = {**rejected, SHARED_WEIGHTED_CAGE:[2., 1., 1.]}
        with self.assertRaisesRegex(ValueError, 'same fixed cage verification metric'):
            repair_shared_movement(accepted, alternative)
        recovered, fraction = repair_shared_movement(accepted, rejected)
        self.assertTrue(0. < fraction < 1.)
        self.assertEqual(recovered[SHARED_WEIGHTED_CAGE], accepted[SHARED_WEIGHTED_CAGE])
        np.testing.assert_allclose(recovered[SHARED_VOLUME_CAGE],
                                   np.asarray(accepted[SHARED_VOLUME_CAGE])*(1.+1.3*fraction))
        self.assertTrue(build_shared_form_box(recovered).is_valid)

    def test_saved_metric_reopens_and_cannot_be_used_in_the_previous_archive(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        proposal = verify_weighted_shared_cage(authored_box(coupled=True))
        step = Feature.create('Verified weighted Form Box', 'form_box', proposal)
        graph = FeatureGraph([step])
        with TemporaryDirectory() as work:
            file = Path(work, 'Weighted Form.fcad')
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(opened.features[-1].parameters[SHARED_WEIGHTED_CAGE], proposal[SHARED_WEIGHTED_CAGE])
            self.assertAlmostEqual(opened.latest_solid.volume, 6219., places=6)
            with ZipFile(file) as z:
                entries = {name:z.read(name) for name in z.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SHARED_WEIGHTED_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta,'version':SHARED_WEIGHTED_ARCHIVE-1})
            stale = Path(work, 'No weighted Form support.fcad')
            with ZipFile(stale,'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'Unsupported weighted shared cage Form archive'):
                load_snapshot(stale,include_feature_graph=True)

    def test_native_russian_review_is_explicit_and_commits_one_undo_without_changing_offsets(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager = ActionManager(plotter)
        initial = authored_box(coupled=True)
        initial['size'][0] = 50.

        def drive(_, dialog, accept):
            size = dialog.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormSizeX')
            verify = dialog.findChild(QtWidgets.QPushButton, 'sharedFormVerifyWeighted')
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            finish = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(verify.isEnabled())
            size.setValue(25.)
            self.assertTrue(verify.isEnabled())
            self.assertFalse(finish.isEnabled())
            self.assertIn('shared-form-box-diagnostic-links', plotter.actors)
            self.assertIsNone(manager.parametric_graph)
            self.assertIn('с весами', verify.text())
            QtTest.QTest.mouseClick(verify, QtCore.Qt.LeftButton)
            self.assertIn('shared-form-box-preview', plotter.actors)
            self.assertNotIn('shared-form-box-diagnostic-links', plotter.actors)
            self.assertTrue(finish.isEnabled())
            self.assertIsNone(manager.parametric_graph)
            self.assertTrue(any('сохранены все заданные смещения' in label.text()
                                for label in dialog.findChildren(QtWidgets.QLabel)))
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        for accept in (False, True):
            with patch('UI.main.form_shared_box_dialog.run_viewport_tool', side_effect=lambda o,d:drive(o,d,accept)):
                self.assertEqual(open_shared_form_box(owner, initial_args=initial), accept)
            app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertFalse(any(name.startswith('shared-form-box-') for name in plotter.actors))
            if not accept:
                self.assertIsNone(manager.parametric_graph)
        from test_shared_form_atomic_finish import assert_finished_form
        form = assert_finished_form(self, manager.parametric_graph)
        self.assertIn(SHARED_WEIGHTED_CAGE,form.parameters)
        self.assertEqual(form.parameters[SHARED_VOLUME_CAGE],initial[SHARED_VOLUME_CAGE])
        self.assertAlmostEqual(manager.current_part.volume,6219.,places=6)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(assert_finished_form(self, manager.parametric_graph),form)
