"""Append a reviewed contact policy without changing earlier captured moves."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_contact import (
    CONTACT_SETTINGS_KIND, MAX_ALL_MEMBERS, BOX_GROUP_SOLVER, PRIMITIVE_GROUP_SOLVER,
    active_contact_settings, contact_settings,
    eligible_for_contact,
)
from UI.model.feature_graph import Feature

_TITLE = 'Contact Settings…'


def open_contact_settings(owner):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if graph is None or manager.active_component_occurrence is not None or manager.current_part is None:
        owner.report_status(tr('Open a root assembly with independent components.'))
        return False
    before = graph.to_data()
    part = manager.current_part
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    try:
        _, initial = active_contact_settings(graph.features, graph.results)
        box_eligible = eligible_for_contact(graph)
        sphere_eligible = eligible_for_contact(graph, include_spheres=True)
    except ValueError as error:
        owner.report_status(tr(str(error)))
        return False
    settings = initial.data()
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('contactSettingsTool')
    dialog.setWindowTitle(tr(_TITLE))
    form = QtWidgets.QFormLayout(dialog)
    note = QtWidgets.QLabel(tr('Contact stops apply to straight translations of independent components with one to four rectangular box bodies. Saving does not change positions already captured.'))
    note.setWordWrap(True)
    form.addRow(note)
    mode = QtWidgets.QComboBox()
    mode.setObjectName('componentContactMode')
    for key, label in (('off', 'Disable Contacts'), ('sets', 'Enable Contact Sets'), ('all', 'Enable All Eligible Contacts')):
        mode.addItem(tr(label), key)
    mode.setCurrentIndex(mode.findData(initial.mode))
    form.addRow(tr('Contact mode'), mode)
    include_spheres = QtWidgets.QCheckBox(tr('Include complete spheres'))
    include_spheres.setObjectName('componentContactIncludeSpheres')
    include_spheres.setChecked(initial.solver == PRIMITIVE_GROUP_SOLVER)
    form.addRow(include_spheres)
    eligible = sphere_eligible if include_spheres.isChecked() else box_eligible
    sets = QtWidgets.QListWidget()
    sets.setObjectName('componentContactSets')
    sets.setMaximumHeight(110)
    form.addRow(tr('Saved sets'), sets)
    name = QtWidgets.QLineEdit()
    name.setObjectName('componentContactName')
    name.setMaxLength(128)
    form.addRow(tr('New set name'), name)
    choices = QtWidgets.QListWidget()
    choices.setObjectName('componentContactMembers')
    choices.setMaximumHeight(140)
    form.addRow(tr('Eligible components'), choices)
    controls = QtWidgets.QHBoxLayout()
    add = QtWidgets.QPushButton(tr('New Contact Set'))
    add.setObjectName('componentContactAdd')
    remove = QtWidgets.QPushButton(tr('Remove Set'))
    remove.setObjectName('componentContactRemove')
    controls.addWidget(add)
    controls.addWidget(remove)
    form.addRow(controls)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    form.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    form.addRow(buttons)
    candidate = None

    def refresh():
        row = sets.currentRow()
        sets.clear()
        for item in settings['sets']:
            members = ', '.join(eligible[m].name if m in eligible else tr('Unavailable component')
                                for m in item['components'])
            sets.addItem(f'{item["name"]}: {members}')
        if sets.count():
            sets.setCurrentRow(max(0, min(row, sets.count() - 1)))
        remove.setEnabled(bool(sets.count()))
        add.setEnabled(len(eligible) >= 2)

    def sync_participants(*_):
        nonlocal eligible
        selected = {choices.item(i).data(QtCore.Qt.UserRole) for i in range(choices.count())
                    if choices.item(i).checkState() == QtCore.Qt.Checked}
        eligible = sphere_eligible if include_spheres.isChecked() else box_eligible
        choices.clear()
        for participant in eligible.values():
            item = QtWidgets.QListWidgetItem(participant.name)
            item.setData(QtCore.Qt.UserRole, participant.creation)
            item.setCheckState(QtCore.Qt.Checked if participant.creation in selected else QtCore.Qt.Unchecked)
            choices.addItem(item)
        refresh()

    def add_set():
        selected = [choices.item(i).data(QtCore.Qt.UserRole) for i in range(choices.count())
                    if choices.item(i).checkState() == QtCore.Qt.Checked]
        row = {'name': name.text().strip(), 'components': selected}
        proposal = [*settings['sets'], row]
        try:
            contact_settings({'mode': mode.currentData(), 'sets': proposal})
        except ValueError as error:
            message.setText(tr(str(error)))
            return
        settings['sets'] = proposal
        name.clear()
        for i in range(choices.count()):
            choices.item(i).setCheckState(QtCore.Qt.Unchecked)
        if mode.currentData() == 'off':
            mode.setCurrentIndex(mode.findData('sets'))
        message.clear()
        refresh()
        sets.setCurrentRow(sets.count() - 1)

    def remove_set():
        if 0 <= sets.currentRow() < len(settings['sets']):
            settings['sets'].pop(sets.currentRow())
            message.clear()
            refresh()

    def current(*, after_dialog=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                  and manager.active_component_occurrence is None and graph.to_data() == before
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document)
        return stable and (not after_dialog or owner._direct_model_allowed())

    def accept():
        nonlocal candidate
        try:
            if not current():
                raise ValueError('The assembly changed. Reopen Contact Settings.')
            data = {'mode': mode.currentData(), 'sets': settings['sets']}
            if data['mode'] != 'off':
                data['solver'] = (PRIMITIVE_GROUP_SOLVER if include_spheres.isChecked() else BOX_GROUP_SOLVER)
            elif initial.solver is not None:
                data['solver'] = initial.solver
            checked = contact_settings(data)
            if checked.mode == 'sets' and (not checked.sets or any(
                    key not in eligible for row in checked.sets for key in row.components)):
                raise ValueError('Create a contact set using only available box or sphere components.'
                                 if include_spheres.isChecked()
                                 else 'Create a contact set using only available box components.')
            if checked.mode == 'all' and not 2 <= len(eligible) <= MAX_ALL_MEMBERS:
                raise ValueError('All Eligible Contacts needs 2 to 24 certified components.'
                                 if include_spheres.isChecked()
                                 else 'All Eligible Contacts needs 2 to 24 certified box components.')
            if checked != initial:
                policy = Feature.create(tr('Contact Settings'), CONTACT_SETTINGS_KIND, checked.data())
                candidate = graph.inserting(len(graph.features), [policy])
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))

    add.clicked.connect(add_set)
    remove.clicked.connect(remove_set)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    include_spheres.toggled.connect(sync_participants)
    sync_participants()
    try:
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()
    if not accepted or candidate is None or not current(after_dialog=True):
        return False
    manager.install_parametric_graph(candidate, preserve_camera=True)
    owner.report_status(tr('Contact settings saved for future translations.'))
    return True
