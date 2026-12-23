"""Explicit reassignment of a tracked material to a changed, unnamed solid."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.material_body_identity import plan_material_identity_repair


_REVIEW_ACTOR='material-identity-repair-preview'


class MaterialIdentityRepairDialog(QtWidgets.QDialog):
    def __init__(self,plan,parent=None,*,translate=str,highlight=None,is_current=None,labels=None):
        super().__init__(parent)
        self.plan=plan
        self.text=translate
        self.highlight=highlight or (lambda index:None)
        self.is_current=is_current or (lambda:True)
        self.candidate=None
        self.pickers={}
        self.setWindowTitle(translate('Repair Material Assignments'))
        self.setProperty('anchorUnderCube',True)
        self.setObjectName('materialIdentityRepairDialog')
        root=QtWidgets.QVBoxLayout(self)
        root.addWidget(self._label(translate(
            'Choose which current body keeps each saved material. Unchanged matches stay locked. '
            'Applying may rebuild later Timeline operations.')))
        scroll=QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(140)
        container=QtWidgets.QWidget()
        rows=QtWidgets.QFormLayout(container)
        rows.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        scroll.setWidget(container)
        root.addWidget(scroll)
        labels=labels or {}
        for row in plan.rows:
            name=row.material or translate('No material assigned')
            group=self._label(translate('Assignment {slot}: {material}').format(slot=row.slot,material=name))
            rows.addRow(group)
            rows.addRow(translate('Previous solid'),self._label(self._description(row.original)))
            if row.retained_index is not None:
                rows.addRow(translate('Current solid'),self._label(translate('Body {number} (unchanged)')
                                              .format(number=row.retained_index+1)))
                continue
            picker=QtWidgets.QComboBox()
            picker.setObjectName(f'materialRepairBody_{row.slot}')
            picker.setAccessibleName(translate('Replacement for material assignment {slot}').format(slot=row.slot))
            picker.addItem(translate('Select an unnamed body'),None)
            for entry in plan.candidates:
                label=labels.get(entry.index) or translate('Body {number}').format(number=entry.index+1)
                picker.addItem(f'{label} · {self._description(entry.reference)}',entry.index)
            picker.currentIndexChanged.connect(lambda *_args,pick=picker:self._changed(pick))
            self.pickers[row.slot]=picker
            rows.addRow(translate('Current solid'),picker)
        self.error=self._label('',role='error')
        root.addWidget(self.error)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.ok=buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setText(translate('Apply reassignment'))
        self._changed(None)
        self.resize(520,440)

    def _label(self,text,*,role=None):
        label=QtWidgets.QLabel(text)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        if role:
            label.setProperty('role',role)
        return label

    def _description(self,reference):
        locale=self.locale()
        point='; '.join(locale.toString(x,'f',2) for x in reference['center'])
        volume=locale.toString(reference['volume'],'f',2)
        return self.text('Center ({point}) mm · volume {volume} mm³').format(point=point,volume=volume)

    def selections(self):
        return {slot:picker.currentData() for slot,picker in self.pickers.items()}

    def _changed(self,picker):
        self.candidate=None
        current=self.is_current()
        self.highlight(picker.currentData() if current and picker is not None else None)
        try:
            if not current:
                raise ValueError('The model changed while repairing material assignments.')
            self.plan.validate_choices(self.selections())
        except ValueError as exc:
            self.ok.setEnabled(False)
            self.error.setText(self.text(str(exc)))
        else:
            self.ok.setEnabled(True)
            self.error.clear()

    def accept(self):
        try:
            if not self.is_current():
                raise ValueError('The model changed while repairing material assignments.')
            candidate=self.plan.candidate_graph(self.selections())
        except (ValueError,RuntimeError) as exc:
            self.candidate=None
            self.error.setText(self.text(str(exc)))
            return
        self.candidate=candidate
        super().accept()


def repair_material_body_identities(owner,feature_id):
    manager=owner.action_manager
    translate=getattr(getattr(owner,'shell_language',None),'text',str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    graph=manager.parametric_graph
    documents=getattr(owner,'documents',None)
    document=getattr(documents,'current',None)
    try:
        plan=plan_material_identity_repair(graph,feature_id)
    except (ValueError,RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False

    def current():
        return (owner.action_manager is manager and manager.parametric_graph is graph
                and manager.current_part is plan.source and manager.active_component_occurrence is None
                and getattr(owner,'documents',None) is documents
                and getattr(documents,'current',None) is document and graph.to_data()==plan.revision)

    labels={}
    body_rows=getattr(getattr(owner,'model_browser',None),'object_rows',{})
    for entry in plan.candidates:
        if (row:=body_rows.get(('body',entry.index))) is not None:
            labels[entry.index]=row.text(0)

    previewed=None
    def highlight(index):
        nonlocal previewed
        if index==previewed:
            return
        plotter=manager.plotter
        if previewed is not None:
            plotter.remove_actor(_REVIEW_ACTOR,render=False)
        previewed=None
        if index is not None and current():
            try:
                mesh=b123d_to_pro_mesh(tuple(plan.source.solids())[index])
                actor=plotter.add_mesh(mesh,name=_REVIEW_ACTOR,color='#ecab47',opacity=.5,
                                       pickable=False,reset_camera=False,render=False)
                actor.UseBoundsOff()
                previewed=index
            except (ValueError,RuntimeError):
                plotter.remove_actor(_REVIEW_ACTOR,render=False)
        plotter.render()

    dialog=MaterialIdentityRepairDialog(plan,owner.window,translate=translate,
                                        highlight=highlight,is_current=current,labels=labels)
    try:
        if run_viewport_tool(owner,dialog)!=QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            raise ValueError('The model changed while repairing material assignments.')
        highlight(None)
        if manager.install_parametric_graph(dialog.candidate,preserve_camera=True) is False:
            return False
        owner.report_status(translate('Material assignments repaired.'))
        return True
    except (ValueError,RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False
    finally:
        highlight(None)
        dialog.deleteLater()
