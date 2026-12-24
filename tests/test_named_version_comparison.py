"""Read-only comparison pins local revisions and uses Timeline identities."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from UI.main.named_project_versions_dialog import open_named_versions
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.named_project_versions import list_named_versions, project_revision, save_named_version
from UI.model.named_version_comparison import compare_named_version
from UI.model.snapshot import save_snapshot
import test_named_version_dialog as version_fixture


def box(size, x=0.):
    return Feature.create('Same name', 'primitive', {
        'type': 'box', 'dimensions': [size, 10., 12.], 'position': [x, 0., 0.],
    })


class VersionComparisonModelTest(unittest.TestCase):
    def write(self, path, features, **kwargs):
        graph = FeatureGraph(features, kwargs.pop('parameters', {}))
        save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, **kwargs)

    def test_exact_identity_changed_parameter_order_and_byte_comparison(self):
        with TemporaryDirectory() as work:
            path = Path(work).resolve()/'Design.fcad'
            a, b, c = box(2.), box(4., 25.), box(8., 50.)
            self.write(path, [a,b,c], parameters={'width': 6.})
            first = save_named_version(path, 'Source 1', project_revision(path))
            row, = list_named_versions(path)
            same = compare_named_version(path, row, project_revision(path))
            self.assertEqual(same.steps, ())
            self.assertFalse(same.order_changed)
            self.assertEqual(same.shape, 'same')
            edited = replace(a, parameters={**a.parameters, 'dimensions':[3.,10.,12.]})
            extra = box(1., 75.)
            self.write(path, [b,edited,extra], parameters={'width': 7.}, units='cm')
            old_bytes, new_bytes = first.read_bytes(), path.read_bytes()
            compared = compare_named_version(path, row, project_revision(path))
            self.assertEqual([x.state for x in compared.steps], ['edited','removed','added'])
            self.assertEqual(compared.steps[0].old.identity, a.id)
            self.assertEqual(compared.steps[0].current.identity, a.id)
            self.assertEqual(compared.steps[0].current.position, 2)
            self.assertEqual(compared.steps[1].old.identity, c.id)
            self.assertEqual(compared.steps[2].current.identity, extra.id)
            self.assertTrue(compared.order_changed)
            self.assertTrue(compared.display_changed)
            self.assertEqual(compared.parameter_count, 1)
            self.assertEqual(compared.shape, 'different')
            self.assertEqual(first.read_bytes(), old_bytes)
            self.assertEqual(path.read_bytes(), new_bytes)

    def test_missing_graph_and_bounded_shape_read_do_not_claim_identical_geometry(self):
        with TemporaryDirectory() as work:
            path = Path(work).resolve()/'Legacy.fcad'
            graph = FeatureGraph([box(4.)])
            save_snapshot(path, graph.latest_solid, [], [])
            save_named_version(path, 'Legacy', project_revision(path))
            row, = list_named_versions(path)
            with patch('UI.model.named_version_comparison._SHAPE_LIMIT', 8):
                result = compare_named_version(path, row, project_revision(path))
            self.assertEqual(result.shape, 'not_compared')
            self.assertIsNone(result.steps)
            self.assertIsNone(result.order_changed)
            self.assertIsNone(result.parameter_count)

    def test_stale_review_on_either_side_fails_without_reading_different_version(self):
        with TemporaryDirectory() as work:
            path = Path(work).resolve()/'Design.fcad'
            self.write(path, [box(2.)])
            history_path = save_named_version(path, 'Original', project_revision(path))
            row, = list_named_versions(path)
            stale = project_revision(path)
            self.write(path, [box(5.)])
            with self.assertRaisesRegex(ValueError, 'project or version changed'):
                compare_named_version(path, row, stale)
            self.write(history_path, [box(9.)])
            with self.assertRaisesRegex(ValueError, 'reviewed file changed'):
                compare_named_version(path, row, project_revision(path))


class VersionComparisonPanelTest(unittest.TestCase):
    def setUp(self):
        self.fixture = version_fixture.NamedVersionDialogTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_compare_button_is_read_only_filters_and_checks_current_snapshot(self):
        fixture = self.fixture
        fixture.save_named_and_change_current()
        current = fixture.path.read_bytes()

        def review(_owner, picker):
            self.assertIsNotNone(picker.compare_button)
            self.assertFalse(picker.compare_button.isEnabled())
            fixture.choose(_owner, picker)
            self.assertTrue(picker.compare_button.isEnabled())
            picker.compare_button.click()
            self.assertIn('1 added, 1 removed, 0 edited', picker.comparison_summary.text())
            self.assertIn('not unsaved edits', picker.comparison_summary.text())
            self.assertEqual(picker.comparison_rows.count(), 2)
            picker.search.setText('unmatched')
            self.assertEqual(picker.comparison_summary.text(), '')
            self.assertFalse(picker.compare_button.isEnabled())
            fixture.choose(_owner, picker)
            version_fixture.save_box(fixture.path, 7.)
            picker.compare_button.click()
            self.assertIn('project or version changed', picker.comparison_summary.text())
            self.assertEqual(picker.comparison_rows.count(), 0)
            return QtWidgets.QDialog.Rejected

        with patch('UI.main.named_project_versions_dialog.run_viewport_tool', side_effect=review):
            self.assertFalse(open_named_versions(fixture.owner))
        fixture.docs.add.assert_not_called()
        fixture.docs.reload_promoted_current.assert_not_called()
        row, = list_named_versions(fixture.path)
        self.assertEqual(row.path.read_bytes(), fixture.first_bytes)
        self.assertNotEqual(fixture.path.read_bytes(), current)  # Only the explicit test-side disk edit changed it.


    def test_hosted_compare_works_while_the_picker_blocks_document_switches(self):
        from UI.main.content import LayoutManager

        if self.app.platformName() == 'offscreen':
            self.skipTest('Hosted CAD viewport needs a native platform window.')

        path = self.fixture.path
        self.fixture.save_named_and_change_current()
        saved_bytes = path.read_bytes()
        prefs = QtCore.QSettings(str(path.parent/'preferences.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        window.setCentralWidget(pane)
        window.show()
        errors = []
        try:
            self.assertTrue(owner.documents.open_file(path=path))
            original = owner.documents.current
            def drive():
                picker = owner.panel_inputs.active_dialog
                try:
                    self.assertFalse(owner.documents.can_switch())
                    picker.rows.setCurrentRow(0)
                    picker.compare_button.click()
                    self.assertIn('Since this version:', picker.comparison_summary.text())
                    self.assertEqual(picker.comparison_rows.count(), 2)
                    self.assertIs(owner.documents.current, original)
                    self.assertFalse(original.dirty)
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    picker.reject()
            QtCore.QTimer.singleShot(100, drive)
            self.assertFalse(open_named_versions(owner))
            if errors:
                raise errors[0]
            self.assertIs(owner.documents.current, original)
            self.assertEqual(path.read_bytes(), saved_bytes)
        finally:
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            owner.plotter.close()
            window.close()
