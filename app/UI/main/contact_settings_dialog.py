"""Append a reviewed contact policy without changing earlier captured moves."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_contact import (
    AXIAL_CYLINDER_SOLVER, CONTACT_SETTINGS_KIND, MAX_ALL_MEMBERS, BOX_GROUP_SOLVER, PRIMITIVE_GROUP_SOLVER,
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
    part, tabs = manager.current_part, getattr(owner, 'documents', None)
    if graph.latest_solid is not part:
        return False
    document = getattr(tabs, 'current', None)
    try:
        _, initial = active_contact_settings(graph.features, graph.results)
    except ValueError as error:
        owner.report_status(tr(str(error)))
        return False
    settings = initial.data()
    choices_by_solver = {}

    def participants(solver):
        if solver not in choices_by_solver:
            choices_by_solver[solver] = eligible_for_contact(
                graph, include_spheres=solver == PRIMITIVE_GROUP_SOLVER,
                include_cylinders=solver == AXIAL_CYLINDER_SOLVER)
        return choices_by_solver[solver]

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('contactSettingsTool')
    dialog.setProperty('anchorUnderCube', True)
    dialog.setWindowTitle(tr(_TITLE))
    form = QtWidgets.QFormLayout(dialog)
    note = QtWidgets.QLabel(tr('A rigid group stops when any participating member touches an obstacle. Contacts also apply to straight moves and independent Contact Drive sliders.'))
    note.setWordWrap(True)
    form.addRow(note)
    mode = QtWidgets.QComboBox()
    mode.setObjectName('componentContactMode')
    for key, label in (('off', 'Disable Contacts'), ('sets', 'Enable Contact Sets'), ('all', 'Enable All Eligible Contacts')):
        mode.addItem(tr(label), key)
    mode.setCurrentIndex(mode.findData(initial.mode))
    form.addRow(tr('Contact mode'), mode)
    body_types = QtWidgets.QComboBox()
    body_types.setObjectName('componentContactBodyTypes')
    for solver, label in ((BOX_GROUP_SOLVER, 'Rectangular boxes'),
                          (PRIMITIVE_GROUP_SOLVER, 'Boxes and complete spheres'),
                          (AXIAL_CYLINDER_SOLVER, 'Boxes and full parallel cylinders')):
        body_types.addItem(tr(label), solver)
    index = body_types.findData(initial.solver)
    body_types.setCurrentIndex(max(0, index))
    form.addRow(tr('Contact body types'), body_types)
    eligible = participants(body_types.currentData())
    sets = QtWidgets.QListWidget()
    sets.setObjectName('componentContactSets')
    sets.setMaximumHeight(110)
    form.addRow(tr('Saved sets'), sets)
    name = QtWidgets.QLineEdit()
    name.setObjectName('componentContactName')
    name.setMaxLength(128)
    form.addRow(tr('Set name'), name)
    choices = QtWidgets.QListWidget()
    choices.setObjectName('componentContactMembers')
    choices.setMaximumHeight(140)
    form.addRow(tr('Eligible components'), choices)
    controls = QtWidgets.QHBoxLayout()
    add = QtWidgets.QPushButton(tr('New Contact Set'))
    add.setObjectName('componentContactAdd')
    remove = QtWidgets.QPushButton(tr('Remove Set'))
    remove.setObjectName('componentContactRemove')
    load = QtWidgets.QPushButton(tr('Load Selected Set'))
    load.setObjectName('componentContactLoad')
    update = QtWidgets.QPushButton(tr('Update Set'))
    update.setObjectName('componentContactUpdate')
    update.setEnabled(False)
    controls.addWidget(add)
    controls.addWidget(remove)
    form.addRow(controls)
    editing = QtWidgets.QHBoxLayout()
    editing.addWidget(load)
    editing.addWidget(update)
    form.addRow(editing)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    form.addRow(message)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    form.addRow(buttons)
    candidate = None
    editing_row = None

    def refresh():
        row = sets.currentRow()
        sets.clear()
        for item in settings['sets']:
            members = ', '.join(eligible[m].name if m in eligible else tr('Unavailable component')
                                for m in item['components'])
            sets.addItem(f'{item["name"]}: {members}')
        if sets.count():
            sets.setCurrentRow(max(0, min(row, sets.count() - 1)))
        enable_row_actions()
        add.setEnabled(len(eligible) >= 2)

    def sync_participants(*_):
        nonlocal eligible
        selected = {choices.item(i).data(QtCore.Qt.UserRole) for i in range(choices.count())
                    if choices.item(i).checkState() == QtCore.Qt.Checked}
        eligible = participants(body_types.currentData())
        choices.clear()
        for participant in eligible.values():
            item = QtWidgets.QListWidgetItem(participant.name)
            item.setData(QtCore.Qt.UserRole, participant.creation)
            item.setCheckState(QtCore.Qt.Checked if participant.creation in selected else QtCore.Qt.Unchecked)
            choices.addItem(item)
        refresh()

    def enable_row_actions(*_):
        valid = 0 <= sets.currentRow() < len(settings['sets'])
        remove.setEnabled(valid)
        load.setEnabled(valid)
        update.setEnabled(valid and editing_row is not None and editing_row == sets.currentRow())

    def load_set():
        nonlocal editing_row
        row_index = sets.currentRow()
        if not 0 <= row_index < len(settings['sets']):
            return
        editing_row = row_index
        row = settings['sets'][row_index]
        name.setText(row['name'])
        members = frozenset(row['components'])
        for i in range(choices.count()):
            item = choices.item(i)
            item.setCheckState(QtCore.Qt.Checked if item.data(QtCore.Qt.UserRole) in members else QtCore.Qt.Unchecked)
        if members - eligible.keys():
            message.setText(tr('Some saved members are unavailable. Updating replaces them with the checked components.'))
        else:
            message.clear()
        enable_row_actions()

    def save_set(*, editing_existing=False):
        nonlocal editing_row
        index = sets.currentRow() if editing_existing else len(settings['sets'])
        if editing_existing and (editing_row != index or not 0 <= index < len(settings['sets'])):
            return
        selected = [choices.item(i).data(QtCore.Qt.UserRole) for i in range(choices.count())
                    if choices.item(i).checkState() == QtCore.Qt.Checked]
        # Keep the existing order when re-saving an unchanged set.
        if editing_existing:
            original = settings['sets'][index]['components']
            selected = [key for key in original if key in selected] + [key for key in selected if key not in original]
        row = {'name': name.text().strip(), 'components': selected}
        proposal = list(settings['sets'])
        if editing_existing:
            proposal[index] = row
        else:
            proposal.append(row)
        try:
            contact_settings({'mode': mode.currentData(), 'sets': proposal})
        except ValueError as error:
            message.setText(tr(str(error)))
            return
        settings['sets'] = proposal
        editing_row = None
        name.clear()
        for i in range(choices.count()):
            choices.item(i).setCheckState(QtCore.Qt.Unchecked)
        if not editing_existing and mode.currentData() == 'off':
            mode.setCurrentIndex(mode.findData('sets'))
        message.clear()
        refresh()
        sets.setCurrentRow(index)
        enable_row_actions()

    def remove_set():
        nonlocal editing_row
        if 0 <= sets.currentRow() < len(settings['sets']):
            settings['sets'].pop(sets.currentRow())
            editing_row = None
            name.clear()
            for i in range(choices.count()):
                choices.item(i).setCheckState(QtCore.Qt.Unchecked)
            message.clear()
            refresh()

    def current(*, after_dialog=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                  and manager.active_component_occurrence is None and graph.to_data() == before
                  and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is document)
        return stable and (not after_dialog or owner._direct_model_allowed())

    def accept():
        nonlocal candidate
        try:
            if not current():
                raise ValueError('The assembly changed. Reopen Contact Settings.')
            data = {'mode': mode.currentData(), 'sets': settings['sets']}
            if data['mode'] != 'off':
                data['solver'] = body_types.currentData()
            elif initial.solver is not None:
                data['solver'] = initial.solver
            checked = contact_settings(data)
            if checked.mode == 'sets' and (not checked.sets or any(
                    key not in eligible for row in checked.sets for key in row.components)):
                raise ValueError('Create a contact set using only available components of the selected body types.')
            if checked.mode == 'all' and not 2 <= len(eligible) <= MAX_ALL_MEMBERS:
                raise ValueError('All Eligible Contacts needs 2 to 24 certified components.')
            if checked != initial:
                policy = Feature.create(tr('Contact Settings'), CONTACT_SETTINGS_KIND, checked.data())
                candidate = graph.inserting(len(graph.features), [policy])
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))

    add.clicked.connect(lambda: save_set())
    update.clicked.connect(lambda: save_set(editing_existing=True))
    load.clicked.connect(load_set)
    sets.currentRowChanged.connect(enable_row_actions)
    remove.clicked.connect(remove_set)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    body_types.currentIndexChanged.connect(sync_participants)
    sync_participants()
    try:
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()
    if not accepted or candidate is None or not current(after_dialog=True):
        return False
    manager.install_parametric_graph(candidate, preserve_camera=True)
    owner.report_status(tr('Contact settings saved for future moves.'))
    return True
