"""Proof and explicit acceptance of shorter lattice motion in the Qt panel."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.form_plane_lattice_dialog import FormPlaneLatticeDialog
from UI.model.form_plane import form_chart
from UI.model.form_plane_local_lattice import FORM_PLANE_LOCAL_LATTICE
from test_form_plane_local_lattice import moved_lattice


class FormLatticeShorterDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.base = moved_lattice()
        self.original = deepcopy(self.base)
        self.live = True
        self.preview = None
        self.reviews = []
        self.parent = QtWidgets.QWidget()
        self.addCleanup(self.parent.deleteLater)
        owner = SimpleNamespace(window=self.parent, action_manager=SimpleNamespace(document_units='mm'))
        self.dialog = FormPlaneLatticeDialog(owner, self.base, lambda: self.live, self.review,
                                             self.clear, lambda _: None)
        self.dialog.verify()
        self.dialog.poles['first_row'].setCurrentIndex(self.dialog.poles['first_row'].findData(2))
        self.dialog.poles['column'].setCurrentIndex(self.dialog.poles['column'].findData(3))
        self.dialog.vectors['first_row'][0].setValue(35.)
        self.dialog.vectors['column'][1].setValue(-40.)

    def review(self, args, mode):
        form_chart(args)
        self.preview = deepcopy(args)
        self.reviews.append((self.preview, mode))
        return self.preview

    def clear(self):
        self.preview = None

    def request_shorter(self):
        self.dialog.verify_movement()
        self.assertIsNone(self.preview)
        self.assertFalse(self.dialog.reduce_button.isHidden())
        self.assertTrue(self.dialog.use_shorter_button.isHidden())
        self.assertFalse(self.dialog.accept_button.isEnabled())
        self.dialog.review_shorter()
        self.assertIsNotNone(self.preview)
        self.assertFalse(self.dialog.use_shorter_button.isHidden())
        self.assertFalse(self.dialog.accept_button.isEnabled())

    def test_preview_requires_separate_adoption_then_save_and_preserves_input(self):
        self.request_shorter()
        proposal = deepcopy(self.preview)
        status = self.dialog.status.text()
        for text in ('of each requested displacement', 'First original U row, Pole 3', 'Original V column, Pole 4',
                     'X 0.00000, Y -'):
            self.assertIn(text, status)
        self.dialog.confirm()
        self.assertIsNone(self.dialog.approved)
        self.request_shorter()
        self.assertEqual(self.preview, proposal)
        self.assertEqual(self.dialog.vectors['first_row'][0].value(), 35.)
        self.assertEqual(self.dialog.vectors['column'][1].value(), -40.)
        actual = proposal[FORM_PLANE_LOCAL_LATTICE]
        before = self.base[FORM_PLANE_LOCAL_LATTICE]
        fraction_u = (actual['rows'][0]['offsets_xyz'][2][0] - before['rows'][0]['offsets_xyz'][2][0]) / 35.
        fraction_v = (actual['column']['offsets_xyz'][3][1] - before['column']['offsets_xyz'][3][1]) / -40.
        self.assertGreater(fraction_u, 0.)
        self.assertLess(fraction_u, 1.)
        self.assertAlmostEqual(fraction_u, fraction_v)
        self.assertEqual(self.base, self.original)
        result = self.preview
        self.dialog.use_shorter()
        self.assertTrue(self.dialog.accept_button.isEnabled())
        self.assertIsNone(self.dialog.approved)
        checks = len(self.reviews)
        self.dialog.confirm()
        self.assertIs(self.dialog.approved, result)
        self.assertEqual(len(self.reviews), checks)

    def test_typing_and_display_change_discard_pending_or_adopted_preview(self):
        self.request_shorter()
        self.dialog.vectors['first_row'][0].lineEdit().textEdited.emit('34')
        self.assertIsNone(self.preview)
        self.dialog.use_shorter()
        self.assertFalse(self.dialog.accept_button.isEnabled())
        self.request_shorter()
        self.dialog.use_shorter()
        self.dialog.display.setCurrentIndex(0)
        self.assertIsNone(self.preview)
        self.assertFalse(self.dialog.accept_button.isEnabled())
        self.dialog.confirm()
        self.assertIsNone(self.dialog.approved)

    def test_graph_change_before_adoption_or_save_refuses_the_exact_old_preview(self):
        self.request_shorter()
        self.live = False
        self.dialog.use_shorter()
        self.assertIsNone(self.preview)
        self.assertFalse(self.dialog.accept_button.isEnabled())
        self.assertIsNone(self.dialog.approved)
        self.live = True
        self.dialog.verify()
        self.dialog.poles['first_row'].setCurrentIndex(self.dialog.poles['first_row'].findData(2))
        self.dialog.vectors['first_row'][0].setValue(35.)
        self.request_shorter()
        self.dialog.use_shorter()
        self.live = False
        self.dialog.confirm()
        self.assertIsNone(self.preview)
        self.assertIsNone(self.dialog.approved)
        self.assertEqual(self.base, self.original)
