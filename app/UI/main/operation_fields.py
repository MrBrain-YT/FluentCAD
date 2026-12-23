"""Compact, keyboard-accessible fields shared by viewport operation panels."""

from PySide6 import QtCore, QtWidgets


def compact_form():
    form = QtWidgets.QFormLayout()
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    form.setHorizontalSpacing(9)
    form.setVerticalSpacing(3)
    return form


def operation_heading(text):
    label = QtWidgets.QLabel(text)
    label.setObjectName('operationSideHeading')
    return label


def preview_checkbox(parent, translate, callback):
    """A dialog-local surface/solid overlay toggle, not an authoring setting."""
    box = QtWidgets.QCheckBox(translate('Preview'), parent)
    box.setObjectName('operationPreview')
    box.setToolTip(translate('Show the operation result before applying.'))
    box.setChecked(True)
    box.toggled.connect(lambda _checked: callback())
    return box


def clear_selection_button(parent, translate, field, callback):
    caption = translate('Clear {field}').format(field=translate(field))
    button = QtWidgets.QToolButton(parent)
    button.setObjectName('operationPickerClear')
    button.setAccessibleName(caption)
    button.setToolTip(caption)
    button.setText('×')
    button.setFocusPolicy(QtCore.Qt.StrongFocus)
    button.clicked.connect(lambda _checked: callback())
    return button


class SelectionInput(QtWidgets.QWidget):
    """A scene-pick button with a separately focusable clear target."""

    def __init__(self, name, pick, clear, button=None):
        super().__init__()
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.button = button if button is not None else QtWidgets.QPushButton()
        self.button.setAutoDefault(False)
        self.button.setObjectName('operationPicker')
        self.button.setAccessibleName(f'Select {name}')
        self.button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.button.clicked.connect(pick)
        layout.addWidget(self.button, 1)
        self.clear_button = QtWidgets.QToolButton()
        self.clear_button.setObjectName('operationPickerClear')
        self.clear_button.setAccessibleName(f'Clear {name}')
        self.clear_button.setToolTip(f'Clear {name}')
        self.clear_button.setText('×')
        self.clear_button.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.clear_button.clicked.connect(clear)
        layout.addWidget(self.clear_button)
        self.setFocusProxy(self.button)

    def set_selection(self, label, has_selection, *, picking=False):
        self.button.setText(label)
        self.clear_button.setEnabled(has_selection)
        if self.button.property('operationPicking') != picking:
            self.button.setProperty('operationPicking', picking)
            style = self.button.style()
            style.unpolish(self.button)
            style.polish(self.button)


class ClearableChoiceInput(QtWidgets.QWidget):
    """Pair a single choice with its explicit no-selection sentinel."""

    def __init__(self, parent, translate, field, choice, *, empty_index=0):
        super().__init__(parent)
        self.choice = choice
        self.empty_index = empty_index
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(choice, 1)
        self.clear_button = clear_selection_button(self, translate, field, self.clear)
        layout.addWidget(self.clear_button)
        self.setFocusProxy(choice)
        choice.currentIndexChanged.connect(self.sync)
        self.sync()

    def sync(self, *_):
        index = self.choice.currentIndex()
        self.clear_button.setEnabled(index >= 0 and index != self.empty_index)

    def clear(self):
        self.choice.setCurrentIndex(self.empty_index)


class CheckedSelectionInput(QtWidgets.QWidget):
    """Keep checked model references separate from the list's current row."""

    def __init__(self, parent, translate, field, choices, changed):
        super().__init__(parent)
        self.choices = choices
        self.changed = changed
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(choices, 1)
        self.clear_button = clear_selection_button(self, translate, field, self.clear)
        layout.addWidget(self.clear_button, 0, QtCore.Qt.AlignTop)
        self.setFocusProxy(choices)
        choices.itemChanged.connect(self.sync)
        self.sync()

    def checked_items(self):
        for index in range(self.choices.count()):
            item = self.choices.item(index)
            if item.checkState() != QtCore.Qt.Unchecked:
                yield item

    def sync(self, *_):
        self.clear_button.setEnabled(next(self.checked_items(), None) is not None)

    def clear(self):
        checked = tuple(self.checked_items())
        if not checked:
            return
        with QtCore.QSignalBlocker(self.choices):
            for item in checked:
                item.setCheckState(QtCore.Qt.Unchecked)
        self.sync()
        self.changed()


class OperationType(QtWidgets.QWidget):
    """Two exclusive tool buttons, with one value synchronized by the owner."""

    changed = QtCore.Signal(bool)

    def __init__(self, first, second, *, value=False):
        super().__init__()
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.group = QtWidgets.QButtonGroup(self)
        for identifier, (text, icon) in enumerate((first, second)):
            button = QtWidgets.QToolButton()
            button.setObjectName('operationTypeChoice')
            button.setText(text)
            button.setAccessibleName(text)
            button.setToolTip(text)
            button.setIcon(icon)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            button.setCheckable(True)
            self.group.addButton(button, identifier)
            layout.addWidget(button)
        self.group.idClicked.connect(lambda identifier: self.changed.emit(bool(identifier)))
        self.set_value(value)
        self.setFocusProxy(self.group.button(0))

    def set_value(self, value):
        self.group.button(int(bool(value))).setChecked(True)
