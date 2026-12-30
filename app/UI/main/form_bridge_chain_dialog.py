"""Finish an explicitly ordered run of editable Form Bridges in one operation."""

from PySide6 import QtCore, QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview, tolerance_caption, tolerance_row
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options
from UI.model.form_bridge_chain import (
    FORM_BRIDGE_CHAIN_KIND, MAX_CHAIN_BRIDGES, MIN_CHAIN_BRIDGES,
    authored_form_chain_members, reserved_form_chain_owners, sew_form_bridge_chain,
)
from UI.model.form_bridge_quilt import FormQuiltRejected


def _available_bridges(graph):
    from UI.model.form_plane_mosaic import reserved_mosaic_sources
    reserved = reserved_mosaic_sources(graph.features)
    for step in graph.features:
        if step.kind == FORM_BRIDGE_CHAIN_KIND and not step.suppressed:
            reserved.update(reserved_form_chain_owners(step.parameters['bridges'], graph.features))
    return {
        step.id: step for step in graph.features
        if step.kind == FORM_BRIDGE_KIND and not step.suppressed and step.id in graph.results
        and not {step.id, step.input_id, step.parameters.get('end')} & reserved
    }


def _next_bridges(graph, choices, prefix):
    if not prefix:
        return choices.values()
    return tuple(
        step for step in choices.values()
        if step.id not in prefix
        and step.input_id == choices[prefix[-1]].parameters['end']
        and _valid_prefix(graph, (*prefix, step.id))
    )


def _valid_prefix(graph, ids):
    try:
        authored_form_chain_members(ids, graph.features)
    except ValueError:
        return False
    return True


def _confirmed_rejection(selected, graph, blocked_reason):
    """Recover the measured witness only if it confirms the same refusal."""
    try:
        sew_form_bridge_chain(selected, graph.features, graph.results)
    except FormQuiltRejected as error:
        if str(error) == blocked_reason:
            return error
    except (ValueError, RuntimeError):
        pass
    return None


class _ChainPreview:
    name = 'form-bridge-chain-preview'

    def __init__(self, plotter, scene):
        self.plotter, self.scene = plotter, scene
        self.hidden = {}

    def reset(self):
        self.plotter.remove_actor(self.name, render=False)
        if self.scene is not None:
            shown = {identity for identity, _, visible in self.scene.visible_rows() if visible}
            for identity, actor in self.hidden.items():
                if identity in shown and self.scene.actors.get(identity) is actor:
                    actor.SetVisibility(True)
        self.hidden.clear()

    def show(self, shell, *, cover=()):
        mesh = b123d_to_pro_mesh(shell.shell)
        self.plotter.add_mesh(mesh, name=self.name, color='#f4a62a', opacity=.67,
                              show_edges=True, edge_color='#ffe0b0', pickable=False,
                              reset_camera=False, render=False)
        if self.scene is None:
            return
        members = set(shell.source_ids)
        aliases = {
            identity for identity, sources in self.scene.form_outputs.items()
            if len(sources) == 1 and sources[0] in members
        }
        covered = set(cover) | members | aliases | {
            identity for identity, sources in self.scene.form_outputs.items()
            if len(sources) >= 3 and set(sources) <= members | aliases
        }
        for identity in covered:
            actor = self.scene.actors.get(identity)
            if actor is not None and actor.GetVisibility():
                self.hidden[identity] = actor
                actor.SetVisibility(False)


def open_form_bridge_chain(owner):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Open a root design with two available neighboring Form Bridges.'))
        return False
    choices = _available_bridges(graph)
    if len(choices) < MIN_CHAIN_BRIDGES:
        owner.report_status(tr('Open a root design with two available neighboring Form Bridges.'))
        return False

    current_model = owner._model_edit_baseline(manager, graph)

    def current():
        return current_model() and manager.active_component_occurrence is None

    title = tr('Finish Form Bridge Chain…')
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formBridgeChainTool')
    dialog.setWindowTitle(title)
    layout = QtWidgets.QFormLayout(dialog)
    instructions = QtWidgets.QLabel(tr(
        'Choose the bridges in their original direction. Each next bridge must start on the previous end Form Plane.'))
    instructions.setWordWrap(True)
    layout.addRow(instructions)
    count = QtWidgets.QSpinBox()
    count.setObjectName('formBridgeChainCount')
    count.setRange(MIN_CHAIN_BRIDGES, MAX_CHAIN_BRIDGES)
    layout.addRow(tr('Number of bridges'), count)
    pickers, labels = [], []
    for index in range(MAX_CHAIN_BRIDGES):
        picker = QtWidgets.QComboBox()
        picker.setObjectName(f'formBridgeChainPick{index + 1}')
        label = QtWidgets.QLabel(tr('Bridge {number}').format(number=index + 1))
        label.setBuddy(picker)
        layout.addRow(label, picker)
        pickers.append(picker)
        labels.append(label)
    route = QtWidgets.QLabel()
    route.setTextFormat(QtCore.Qt.PlainText)
    route.setObjectName('formBridgeChainRoute')
    route.setWordWrap(True)
    layout.addRow(route)
    status = QtWidgets.QLabel()
    status.setTextFormat(QtCore.Qt.PlainText)
    status.setObjectName('formBridgeChainStatus')
    status.setWordWrap(True)
    layout.addRow(status)
    findings = QtWidgets.QComboBox()
    findings.setObjectName('formBridgeChainFindings')
    findings_label = QtWidgets.QLabel(tr('Measured problem'))
    findings_label.setBuddy(findings)
    layout.addRow(findings_label, findings)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    accept.setText(tr('Finish as Open Form Chain'))
    accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    layout.addRow(buttons)

    preview = _ChainPreview(manager.plotter, getattr(owner, 'surface_body_scene', None))
    draft = approved_draft = None
    diagnostic = FormBridgeQuiltRejectionPreview(manager.plotter)
    rejection = None
    operands = {}

    def reset_findings():
        nonlocal rejection, operands
        rejection, operands = None, {}
        diagnostic.clear()
        with QtCore.QSignalBlocker(findings):
            findings.clear()
        findings.hide()
        findings_label.hide()

    def focus_problem(*_):
        if not current() or rejection is None:
            diagnostic.clear()
            if rejection is not None:
                reset_findings()
                status.setText(tr('The model changed while editing the surface.'))
        else:
            index = findings.currentIndex() - 1
            if 0 <= index < len(rejection.findings):
                finding = rejection.findings[index]
                issue = finding.issue(tolerance_caption(finding, tr))
            else:
                issue = rejection.issue
            status.setText(diagnostic.show(issue, operands, tr))
        manager.plotter.render()

    def show_rejection(error, members):
        nonlocal rejection, operands
        rejection = error
        operands = {member.id: (member.name, graph.results[member.id].face)
                    for member in members if member.id in graph.results}
        with QtCore.QSignalBlocker(findings):
            if error.findings:
                findings.addItem(tr('All measured problems'))
                for finding in error.findings:
                    findings.addItem(tolerance_row(finding, operands, tr))
        findings.setVisible(bool(error.findings))
        findings_label.setVisible(bool(error.findings))
        focus_problem()

    def choice_text(step):
        end, axis, *_ = bridge_options(step.parameters)
        start_name, end_name = (graph.feature_step(key).name for key in (step.input_id, end))
        return f'{step.name} · +{axis.upper()} · {start_name} → {end_name} · {step.id[:6]}'

    def refresh(*_):
        nonlocal draft
        draft = None
        accept.setEnabled(False)
        preview.reset()
        reset_findings()
        route.clear()
        if not current():
            status.setText(tr('The model changed while editing the surface.'))
            manager.plotter.render()
            return
        selected = []
        wanted = count.value()
        for index, (label, picker) in enumerate(zip(labels, pickers, strict=True)):
            visible = index < wanted
            label.setVisible(visible)
            picker.setVisible(visible)
            old = picker.currentData()
            available = _next_bridges(graph, choices, tuple(selected)) if visible and len(selected) == index else ()
            with QtCore.QSignalBlocker(picker):
                picker.clear()
                picker.addItem(tr('Choose an original bridge'), None)
                for bridge in available:
                    picker.addItem(choice_text(bridge), bridge.id)
                picker.setCurrentIndex(max(0, picker.findData(old)) if old is not None else 0)
                picker.setEnabled(picker.count() > 1)
            key = picker.currentData()
            if key is not None:
                selected.append(key)
        try:
            if len(selected) < wanted:
                missing = pickers[len(selected)]
                status.setText(tr('Choose the next original bridge.' if missing.isEnabled() else
                                  'No available bridge starts on the last chosen Form Plane.'))
                return
            axis, members, _ = authored_form_chain_members(selected, graph.features)
            name = tr('Open Form Chain')
            feature = Feature.create(name, FORM_BRIDGE_CHAIN_KIND, {'bridges': selected})
            candidate = graph.inserting(len(graph.features), [feature])
            route.setText(f'+{axis.upper()} · ' + ' → '.join(step.name for step in members))
            if reason := candidate.blocked.get(feature.id):
                if (error := _confirmed_rejection(selected, graph, reason)) is not None and current():
                    show_rejection(error, members)
                else:
                    status.setText(tr(reason))
                return
            if feature.id not in candidate.results or candidate.blocked.keys() - graph.blocked.keys():
                raise ValueError('A dependent feature would be unavailable.')
            shell = candidate.results[feature.id]
            preview.show(shell)
            status.setText(tr('Exact open shell: {faces} original faces, {seams} full seams.').format(
                faces=len(members), seams=len(members) - 1))
            draft = candidate
            accept.setEnabled(True)
        except (ValueError, RuntimeError) as error:
            preview.reset()
            status.setText(tr(str(error)))
        finally:
            manager.refresh_camera_clipping()
            manager.plotter.render()

    def finish():
        nonlocal approved_draft
        if draft is None or not current():
            refresh()
            return
        approved_draft = draft
        dialog.accept()

    findings.currentIndexChanged.connect(focus_problem)
    count.valueChanged.connect(refresh)
    for picker in pickers:
        picker.currentIndexChanged.connect(refresh)
    buttons.accepted.connect(finish)
    buttons.rejected.connect(dialog.reject)
    try:
        refresh()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        preview.reset()
        reset_findings()
        manager.refresh_camera_clipping()
        manager.plotter.render()
        dialog.deleteLater()
    if not approved or approved_draft is None or not current() or not owner._direct_model_allowed():
        return False
    if manager.install_parametric_graph(approved_draft, allow_empty=True, preserve_camera=True) is False:
        return False
    owner.report_status(tr('Open Form Chain created. All original Form features remain editable.'))
    return True
