"""Placement and reviewed Objects to Cut controls for the Hole command."""
from PySide6 import QtCore, QtWidgets

from UI.model.hole_operation import hole_target_indices


def plane_choices(manager):
    axes = {'XY': (0, 0, 1), 'XZ': (0, 1, 0), 'YZ': (1, 0, 0)}
    return [*((label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
              for label, normal in axes.items()), *manager.extrusion_planes()]


class HoleCutControls:
    def __init__(self, dialog, form):
        self.dialog = dialog
        self.hidden = frozenset()
        self.reviewed = ()
        self.origins = ()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem('Placement body', 'placement')
        self.mode.addItem('Auto-select visible', 'auto')
        self.mode.addItem('Select bodies', 'manual')
        form.addRow('Objects to Cut', self.mode)
        self.manual = QtWidgets.QToolButton()
        self.manual.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.menu = QtWidgets.QMenu(self.manual)
        self.manual.setMenu(self.menu)
        form.addRow('Bodies', self.manual)
        self.summary = QtWidgets.QLabel()
        self.summary.setProperty('role', 'muted')
        form.addRow('', self.summary)
        self.named = {}
        graph = dialog.manager.parametric_graph
        source = dialog.manager.current_part
        self.names = tuple(graph.body_names.get(graph.latest_solid_id, ())) if graph is not None else ()
        self.available = (graph is not None and graph.latest_solid is source
                          and len(self.names) == len(source.solids()) and any(self.names))
        if self.available:
            for index, name in enumerate(self.names, 1):
                if not name or self.names.count(name) != 1:
                    continue
                action = self.menu.addAction(f'Body {index}')
                action.setData(name)
                action.setCheckable(True)
                action.toggled.connect(dialog.request_preview)
                self.named[name] = action
        self.mode.currentIndexChanged.connect(dialog.request_preview)

    def set_hidden(self, ids):
        hidden = frozenset(ids or ())
        if hidden == self.hidden:
            return False
        self.hidden = hidden
        for name, action in self.named.items():
            action.setVisible(name not in self.hidden)
        return True

    def sync(self, form, *, independent, placement_only=False):
        model = self.mode.model()
        model.item(0).setEnabled(not independent)
        with QtCore.QSignalBlocker(self.mode):
            if independent and self.mode.currentData() == 'placement':
                self.mode.setCurrentIndex(self.mode.findData('auto'))
        expose = not placement_only and self.available and (len(self.names) > 1 or independent)
        manual = self.mode.currentData() == 'manual'
        form.setRowVisible(self.mode, expose)
        form.setRowVisible(self.manual, expose and manual)
        form.setRowVisible(self.summary, expose and self.mode.currentData() != 'placement')
        count = sum(action.isChecked() and action.isVisible() for action in self.named.values())
        self.manual.setText(f'{count} selected' if count else 'Select bodies')

    def indices(self, shape, *, independent):
        self.reviewed = ()
        self.summary.clear()
        if self.mode.currentData() == 'placement' and not independent:
            return None
        if not self.available:
            raise ValueError('The selected Hole requires a model with stable body identities.')
        if self.mode.currentData() == 'manual':
            ids = [name for name, action in self.named.items() if action.isChecked() and action.isVisible()]
        else:
            ids = [name for name in self.named if name not in self.hidden]
        if not ids:
            raise ValueError('Show and select at least one body to cut.')
        return hole_target_indices(ids, self.names, shape)

    def capture(self, result):
        self.origins = result.source_indices
        self.reviewed = tuple(self.names[index] for index in result.touched)
        labels = ', '.join(self.named[name].text() for name in self.reviewed[:4])
        extra = len(self.reviewed) - 4
        if extra > 0:
            labels += f' +{extra}'
        self.summary.setText(labels)
        self.summary.setToolTip(', '.join(self.named[name].text() for name in self.reviewed))


    def visible_output(self, shape):
        """Only hide preview parts, never remove stock from the saved model."""
        import build123d as cad

        if not self.hidden or not self.origins:
            return shape
        solids = list(shape.solids())
        if len(solids) != len(self.origins):
            raise ValueError('The Hole preview could not identify the visible bodies.')
        visible = [solid for solid, origin in zip(solids, self.origins, strict=True)
                   if self.names[origin] not in self.hidden]
        if not visible:
            raise ValueError('The selected Hole would remove all visible bodies.')
        return cad.Part(visible) if len(visible) != len(solids) else shape
