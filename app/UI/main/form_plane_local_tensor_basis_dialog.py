"""Edit exact independent local basis controls, not native-derived tensor poles."""
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore,QtWidgets
from UI.main.panel_inputs import run_viewport_tool
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_local_tensor_basis_preview import LocalTensorBasisPreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.form_plane import FORM_PLANE_KIND,form_chart
from UI.model.form_plane_local_tensor_basis import (FORM_PLANE_LOCAL_TENSOR_BASIS,supports_local_tensor_basis,
    eligible_local_tensor_parents,insert_local_tensor_basis,move_local_tensor_child,move_local_tensor_original)
from UI.model.form_plane_local_tensor_mesh import (FORM_PLANE_LOCAL_TENSOR_MESH,
    eligible_additional_local_tensor_parents,insert_additional_local_tensor_parent,move_local_tensor_mesh_child)
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body

TITLE='Independent Local Form Basis…'


def open_local_tensor_basis(owner,*,edit_id):
    manager=owner.action_manager;graph=manager.parametric_graph
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:return False
    step=graph.feature_step(edit_id) if graph is not None else None
    if (step is None or step.kind!=FORM_PLANE_KIND or step.suppressed or edit_id not in graph.results
            or not supports_local_tensor_basis(step.parameters)):
        owner.report_status(tr('Choose an editable regular Form Plane with independent two-axis local support.'));return False
    baseline=owner._model_edit_baseline(manager,graph);plotter=manager.plotter;scene=owner.surface_body_scene
    units=manager.document_units;scale=LENGTH_UNITS[units]
    frame=graph.results.get(step.input_id) if step.input_id is not None else None
    outputs={item.id for item in graph.features if item.kind==FORM_PLANE_OUTPUT_KIND and item.input_id==step.id}
    preview=LocalTensorBasisPreview(plotter,uuid4().hex);hidden={}
    def current():
        return (baseline() and manager.document_units==units and manager.active_component_occurrence is None
                and manager.plotter is plotter and owner.surface_body_scene is scene)
    def restore():
        preview.reset()
        if scene is not None:
            shown={key for key,_,visible in scene.visible_rows() if visible}
            for key,actor in hidden.items():
                if key in shown and scene.actors.get(key) is actor:actor.SetVisibility(True)
        hidden.clear();manager.refresh_camera_clipping();plotter.render()

    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formLocalTensorBasisTool');dialog.setWindowTitle(tr(TITLE))
    layout=QtWidgets.QFormLayout(dialog);layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    note=QtWidgets.QLabel(tr('Refine original local bases in both directions. Each parent has four independent child controls, initially coincident; choose their exact authored identities, not derived tensor poles.'))
    note.setWordWrap(True);layout.addRow(note)
    display=QtWidgets.QComboBox();display.setObjectName('localTensorDisplay')
    for key,label in (('cage','Box Display'),('frame','Control Frame Display'),('smooth','Smooth Display')):display.addItem(tr(label),key)
    display.setCurrentIndex(1);layout.addRow(tr('Display Mode'),display)
    parent=QtWidgets.QComboBox();parent.setObjectName('localTensorParent');layout.addRow(tr('Original parent basis'),parent)
    stations=[]
    for axis in 'UV':
        spin=QtWidgets.QDoubleSpinBox();spin.setObjectName(f'localTensor{axis}Knot')
        spin.setRange(.01,99.99);spin.setDecimals(4);spin.setSuffix(' %');stations.append(spin);layout.addRow(tr('Internal {axis} knot').format(axis=axis),spin)
    insert=QtWidgets.QPushButton(tr('Insert exact two-axis local basis'));insert.setObjectName('insertLocalTensorBasis');insert.setAutoDefault(False);layout.addRow(insert)
    control=QtWidgets.QComboBox();control.setObjectName('localTensorControl');layout.addRow(tr('Authored control point'),control)
    vectors=[]
    for axis in 'XYZ':
        spin=QtWidgets.QDoubleSpinBox();spin.setObjectName(f'localTensor{axis}Delta')
        spin.setRange(-100000./scale,100000./scale);spin.setDecimals(5);vectors.append(spin);layout.addRow(tr('Local offset {axis}').format(axis=axis),spin)
    move=QtWidgets.QPushButton(tr('Move selected control'));move.setObjectName('moveLocalTensorControl');move.setAutoDefault(False);layout.addRow(move)
    detail=QtWidgets.QLabel();detail.setObjectName('localTensorDetail');detail.setWordWrap(True);layout.addRow(detail)
    status=QtWidgets.QLabel();status.setObjectName('localTensorStatus');status.setWordWrap(True);layout.addRow(status)
    keep=QtWidgets.QPushButton(tr('Keep last verified shape'));keep.setObjectName('keepLocalTensorShape');keep.setVisible(False);layout.addRow(keep)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);accept.setAutoDefault(False)
    finish=buttons.addButton(tr('Finish Form'),QtWidgets.QDialogButtonBox.ActionRole);finish.setVisible(not outputs);finish.setAutoDefault(False)
    layout.addRow(buttons)
    initial=deepcopy(step.parameters);args=deepcopy(initial);candidate=approved=None;failed=False;finished=False

    def reset_vectors():
        for spin in vectors:
            with QtCore.QSignalBlocker(spin):spin.setValue(0.)

    def sync(*_):
        verified=current() and candidate is not None and not failed
        local=bool({FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH}&args.keys())
        available=parent.currentData() is not None
        parent.setEnabled(available)
        for spin in stations:spin.setEnabled(available)
        insert.setEnabled(verified and available)
        insert.setText(tr('Add another exact local basis parent' if local else 'Insert exact two-axis local basis'))
        control.setEnabled(local);move.setEnabled(verified and local and control.currentData() is not None and any(spin.value() for spin in vectors))
        accept.setEnabled(verified and args!=initial);finish.setEnabled(verified and local and not outputs)
        keep.setVisible(failed)

    def mark_control(*_):
        chart=form_chart(args);key=control.currentData();local=chart.local_tensor_basis;mesh=chart.local_tensor_mesh
        reset_vectors();detail.clear()
        if key is not None and (local is not None or mesh is not None):
            key=tuple(key)
            if key[0]=='child':
                split=local if mesh is None else next(split for split in mesh.splits if split.parent==key[1:3])
                child=split.children[key[-1]]
                detail.setText(tr('Child weight {weight:.6g}; U [{u0:.6g}, {u1:.6g}], V [{v0:.6g}, {v1:.6g}].').format(
                    weight=child.weight,u0=child.u_knots[0],u1=child.u_knots[-1],v0=child.v_knots[0],v1=child.v_knots[-1]))
            preview.mark(key)
        elif parent.currentData() is not None:
            preview.mark(('base',*parent.currentData()))
        else:preview.mark(None)
        plotter.render();sync()

    def suggest_stations():
        if parent.currentData() is None:return
        j,i=parent.currentData()
        original=form_chart({k:v for k,v in args.items() if k not in (FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH)})
        chart=form_chart(args)
        for spin,base_knots,common,index in ((stations[0],original.u_knots,chart.u_knots,i),
                                            (stations[1],original.v_knots,chart.v_knots,j)):
            lo,hi=base_knots[index],base_knots[index+4]
            values=tuple(sorted({lo,hi,*(k for k in common if lo<k<hi)}))
            a,b=max(zip(values,values[1:]),key=lambda pair:pair[1]-pair[0])
            with QtCore.QSignalBlocker(spin):spin.setValue((a+b)*50.)

    def update_parent(*_):
        suggest_stations()
        # A prospective original parent is not the previously selected
        # child. Require explicit selection before another displacement.
        with QtCore.QSignalBlocker(control):control.setCurrentIndex(-1)
        mark_control()

    def refresh_controls(selection=None):
        chart=form_chart(args);local=chart.local_tensor_basis;mesh=chart.local_tensor_mesh
        splits=mesh.splits if mesh is not None else (local,) if local is not None else ()
        replaced={split.parent for split in splits}
        with QtCore.QSignalBlocker(parent),QtCore.QSignalBlocker(control):
            parent.clear();control.clear()
            for j,i in (eligible_additional_local_tensor_parents(args) if splits else eligible_local_tensor_parents(args)):
                parent.addItem(f'{j+1}, {i+1}',(j,i))
            if splits:
                for split in splits:
                    for i,child in enumerate(split.children):
                        if mesh is None:control.addItem(tr('Local basis child {index}').format(index=i+1),('child',i))
                        else:control.addItem(tr('Parent {row}, {column} · child {index}').format(
                            row=split.parent[0]+1,column=split.parent[1]+1,index=i+1),('child',*split.parent,i))
                for j,row in enumerate(chart.control_rows):
                    for i,_ in enumerate(row):
                        if (j,i) not in replaced:control.addItem(tr('Original control {row}, {column}').format(row=j+1,column=i+1),('base',j,i))
                if selection is not None:
                    # QVariant returns array-like control keys on some Qt
                    # versions; compare exact identity, not QVariant type.
                    index=next((i for i in range(control.count()) if tuple(control.itemData(i))==tuple(selection)),-1)
                    control.setCurrentIndex(index)
        suggest_stations()
        mark_control();sync()

    def verify(proposal,selection=None):
        nonlocal args,candidate,failed
        if not current():raise ValueError('The Form Plane changed. Reopen the local basis editor.')
        checked=graph.replacing(replace(step,parameters=proposal)) if proposal!=initial else graph
        if (step.id not in checked.results or checked.blocked.keys()-graph.blocked.keys()
                or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in checked.link_issues.items())):
            raise ValueError('The independent local Form basis would leave a dependent feature unresolved.')
        inspection=inspect_form_body(checked,step.id)
        if not inspection.passed:raise ValueError(inspection.issue.message)
        preview.show(checked.results[step.id].face,proposal,frame,display.currentData())
        if scene is not None:
            for identity in (step.id,*outputs):
                actor=scene.actors.get(identity)
                if actor is not None and actor.GetVisibility():hidden[identity]=actor;actor.SetVisibility(False)
        args=deepcopy(proposal);candidate=checked;failed=False;refresh_controls(selection)
        chart=form_chart(args);local=chart.local_tensor_mesh or chart.local_tensor_basis
        if local:status.setText(tr('Verified {authored} independent controls; {native} native derived poles.').format(
            authored=local.authored_count,native=len(chart.native_rows)*len(chart.native_rows[0])))
        else:status.setText(tr('Select the original interior basis for exact no-op insertion.'))
        manager.refresh_camera_clipping();plotter.render()

    def fail(error):
        nonlocal failed
        failed=True;status.setText(tr(str(error)));sync()

    def keep_verified():
        nonlocal failed
        failed=False;reset_vectors();status.setText(tr('Last verified shape retained.'));sync()

    def insert_basis():
        if not current() or failed or parent.currentData() is None:return
        try:
            j,i=parent.currentData()
            u,v=(spin.value()/100. for spin in stations)
            if {FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH}&args.keys():
                verify(insert_additional_local_tensor_parent(args,j,i,u,v),('child',j,i,0))
            else:verify(insert_local_tensor_basis(args,j,i,u,v),('child',0))
        except (ValueError,RuntimeError) as error:fail(error)

    def move_selected():
        if not current() or failed or control.currentData() is None:return
        key=tuple(control.currentData());delta=[spin.value()*scale for spin in vectors]
        try:
            if key[0]=='child':
                proposal=move_local_tensor_mesh_child(args,key[1:3],key[3],delta) if len(key)==4 else move_local_tensor_child(args,key[1],delta)
            else:proposal=move_local_tensor_original(args,key[1],key[2],delta)
            verify(proposal,key)
        except (ValueError,RuntimeError) as error:fail(error)

    def apply():
        nonlocal approved
        if candidate is not None and not failed and current() and args!=initial:
            approved=candidate;dialog.accept()

    def finish_form():
        nonlocal approved,finished
        if candidate is None or failed or not current() or outputs or not ({FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH}&args.keys()):return
        try:
            result=Feature.create(tr('Surface from {name}').format(name=step.name),FORM_PLANE_OUTPUT_KIND,{},step.id)
            staged=candidate.inserting(len(candidate.features),[result])
            if (result.id not in staged.results or staged.blocked.keys()-graph.blocked.keys()
                    or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in staged.link_issues.items())
                    or not inspect_form_body(staged,result.id).passed):
                raise ValueError('The linked surface could not be created.')
            approved=staged;finished=True;dialog.accept()
        except (ValueError,RuntimeError) as error:fail(error)

    def change_display(*_):preview.set_mode(display.currentData());plotter.render()
    parent.currentIndexChanged.connect(update_parent);control.currentIndexChanged.connect(mark_control)
    display.currentIndexChanged.connect(change_display);insert.clicked.connect(insert_basis);move.clicked.connect(move_selected)
    for spin in vectors:spin.valueChanged.connect(sync)
    keep.clicked.connect(keep_verified);buttons.accepted.connect(apply);buttons.rejected.connect(dialog.reject);finish.clicked.connect(finish_form)
    keys=FormDisplayShortcuts(owner,dialog,display.setCurrentIndex)
    try:
        verify(initial);accepted=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    except (ValueError,RuntimeError) as error:owner.report_status(tr(str(error)));accepted=False
    finally:
        keys.close();restore();dialog.deleteLater()
    if not accepted or approved is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Linked surface created. The Form remains editable in history.' if finished else 'Independent local Form basis saved.'));return True
