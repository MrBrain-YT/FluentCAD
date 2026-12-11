"""Select solid bodies against a numerical world-space rectangular volume."""
from math import ceil, floor, inf, isfinite, nextafter

import build123d as cad
from PySide6 import QtWidgets

from UI.model.document_units import LENGTH_UNITS


_TOLERANCE = 1e-7


def match_solid_bounds(bodies, lower, upper, *, crossing, exact_bounds=None):
    """Use AABBs for early rejection, but an exact solid test for crossing."""
    if (len(lower) != 3 or len(upper) != 3 or not all(isfinite(value) for value in (*lower, *upper))
            or not all(high - low > _TOLERANCE for low, high in zip(lower, upper))):
        raise ValueError('Set an upper value greater than the lower value on all axes.')
    def classify(bounds):
        minimum, maximum = tuple(bounds.min), tuple(bounds.max)
        if any(maximum[i] < lower[i] - _TOLERANCE or minimum[i] > upper[i] + _TOLERANCE for i in range(3)):
            return -1
        if all(minimum[i] >= lower[i] - _TOLERANCE and maximum[i] <= upper[i] + _TOLERANCE for i in range(3)):
            return 1
        return 0

    region = center = None
    for index, body, bounds in bodies:
        state = classify(bounds)
        if not state and exact_bounds is not None:
            state = classify(exact_bounds(index))
        if state == 1:
            yield index
        elif state == 0 and crossing:
            if region is None:
                region = cad.Pos(*((high + low) / 2 for low, high in zip(lower, upper))) * cad.Box(
                    *(high - low for low, high in zip(lower, upper)))
                center = region.center()
            if body.is_inside(center, tolerance=_TOLERANCE) or body.distance_to(region) <= _TOLERANCE:
                yield index


def _outward_prefill(value, *, minimum, decimals):
    # A spin box rounds when setValue is called. Do not let that round the
    # starting box inward, even in large units (e.g. metres).
    factor = 10 ** decimals
    if minimum:
        return floor(nextafter(value * factor, -inf)) / factor
    return ceil(nextafter(value * factor, inf)) / factor


class BoundarySelectionDialog(QtWidgets.QDialog):
    def __init__(self, parent, units, bodies, translate=lambda text: text, *, exact_bounds=None):
        super().__init__(parent)
        self.text = translate
        self.setWindowTitle(translate('Select by Boundary'))
        self.bodies = bodies
        self.exact_bounds = exact_bounds
        self.scale = LENGTH_UNITS[units]
        self.matches = ()
        form = QtWidgets.QFormLayout(self)
        if exact_bounds is not None:
            note = QtWidgets.QLabel(translate('Starts with a conservative box around all visible bodies.'))
            note.setWordWrap(True)
            form.addRow(note)
        self.lower, self.upper = [], []
        for index, axis in enumerate('XYZ'):
            row = QtWidgets.QHBoxLayout()
            for fields, label, extent, amount in (
                    (self.lower, 'Minimum', 'min', min),
                    (self.upper, 'Maximum', 'max', max)):
                value = amount(tuple(getattr(bounds, extent))[index] for _, _, bounds in bodies)
                field = QtWidgets.QDoubleSpinBox()
                field.setAccessibleName(translate(label) + ' ' + axis)
                field.setDecimals(7)
                prefill = _outward_prefill(value / self.scale, minimum=extent == 'min', decimals=field.decimals())
                field.setRange(min(-1e9, prefill), max(1e9, prefill))
                field.setSuffix(f' {units}')
                field.setValue(prefill)
                field.setKeyboardTracking(False)
                row.addWidget(field)
                fields.append(field)
            form.addRow(axis, row)
        self.crossing = QtWidgets.QCheckBox(translate('Include intersecting or touching bodies'))
        self.crossing.setChecked(True)
        form.addRow(self.crossing)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)

    def accept(self):
        lower = [field.value() * self.scale for field in self.lower]
        upper = [field.value() * self.scale for field in self.upper]
        try:
            self.matches = tuple(match_solid_bounds(self.bodies, lower, upper, crossing=self.crossing.isChecked(),
                                                   exact_bounds=self.exact_bounds))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.text(str(exc)))
            return
        if not self.matches:
            self.message.setText(self.text('No visible solid bodies match this volume.'))
            return
        super().accept()


def select_boundary_command(owner):
    manager = owner.action_manager
    if manager.sketch_editing or not manager.scene_selection_enabled():
        return
    part = manager.current_part
    if part is None:
        owner.report_status('Show a solid body before selecting by boundary.')
        return
    cache = manager._volume_boundary_bounds
    hidden = frozenset(owner.model_browser.hidden_bodies)
    bodies = cache.visible(part, hidden)
    revision = cache.revision
    if not bodies:
        owner.report_status('Show a solid body before selecting by boundary.')
        return
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    dialog = BoundarySelectionDialog(owner.window, manager.document_units, bodies, translate,
                                     exact_bounds=lambda index: cache.exact(index, revision))
    try:
        if owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted and dialog.matches:
            if (manager.current_part is not part or cache.revision != revision
                    or frozenset(owner.model_browser.hidden_bodies) != hidden):
                owner.report_status(translate('The visible solids changed. Reopen Select by Boundary.'))
                return
            owner.select_project_objects([('body', index) for index in dialog.matches])
    finally:
        dialog.deleteLater()
