"""Author and edit actual finite T-mesh segments and original anchors."""
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore,QtWidgets
from UI.main.panel_inputs import run_viewport_tool
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_t_mesh_preview import TMeshPreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.form_plane import FORM_PLANE_KIND,form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH,create_t_mesh,move_t_mesh_anchors
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body

TITLE='Edit T-spline Mesh…'


def supports_t_mesh(args):
    try:
        if FORM_PLANE_T_MESH in args:return form_chart(args).t_mesh is not None
        return args.keys()<={'origin','span','spans','heights','offsets_uv'} and max(args['spans'])>=2 and form_chart(args) is not None
    except (ValueError,KeyError,TypeError):return False


def open_t_mesh(owner,*,edit_id):
    manager=owner.action_manager;graph=manager.parametric_graph
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:return False
    step=graph.feature_step(edit_id) if graph is not None else None
    if (step is None or step.kind!=FORM_PLANE_KIND or step.suppressed or edit_id not in graph.results
            or not supports_t_mesh(step.parameters)):
        owner.report_status(tr('Choose an editable regular Form Plane before creating a T-mesh.'));return False
    baseline=owner._model_edit_baseline(manager,graph);plotter=manager.plotter;scene=owner.surface_body_scene
    units=manager.document_units;scale=LENGTH_UNITS[units]
    frame=graph.results.get(step.input_id) if step.input_id is not None else None
    outputs={item.id for item in graph.features if item.kind==FORM_PLANE_OUTPUT_KIND and item.input_id==step.id}
    preview=TMeshPreview(plotter,uuid4().hex);hidden={}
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

    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formTMeshTool');dialog.setWindowTitle(tr(TITLE))
    layout=QtWidgets.QFormLayout(dialog);layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    note=QtWidgets.QLabel(tr('Create partial knot lines between actual mesh edges. Cyan points are T-junctions; edit original anchors, not derived tensor poles.'))
    note.setWordWrap(True);layout.addRow(note)
    display=QtWidgets.QComboBox();display.setObjectName('tMeshDisplay')
    for key,label in (('cage','Box Display'),('frame','Control Frame Display'),('smooth','Smooth Display')):
        display.addItem(tr(label),key)
    display.setCurrentIndex(1);layout.addRow(tr('Display Mode'),display)
    axis=QtWidgets.QComboBox();axis.setObjectName('tMeshAxis')
    for key in ('u','v'):axis.addItem(key.upper(),key)
    layout.addRow(tr('Partial knot line direction'),axis)
    station=QtWidgets.QDoubleSpinBox();station.setObjectName('tMeshStation')
    station.setRange(.01,99.99);station.setDecimals(5);station.setSuffix(' %');layout.addRow(tr('Perpendicular knot station'),station)
    endpoints=[]
    for label,key in (('First existing knot','From'),('Last existing knot','To')):
        combo=QtWidgets.QComboBox();combo.setObjectName('tMesh'+key);endpoints.append(combo);layout.addRow(tr(label),combo)
    insert=QtWidgets.QPushButton(tr('Insert partial T-mesh line'));insert.setObjectName('insertTMeshLine')
    insert.setAutoDefault(False);layout.addRow(insert)
    control=QtWidgets.QComboBox();control.setObjectName('tMeshAnchor');layout.addRow(tr('Original T-mesh anchor'),control)
    vectors=[]
    for name in 'XYZ':
        spin=QtWidgets.QDoubleSpinBox();spin.setObjectName('tMesh'+name+'Delta')
        spin.setRange(-100000./scale,100000./scale);spin.setDecimals(5);vectors.append(spin)
        layout.addRow(tr('Local offset {axis}').format(axis=name),spin)
    move=QtWidgets.QPushButton(tr('Move selected control'));move.setObjectName('moveTMeshAnchor');move.setAutoDefault(False)
    layout.addRow(move)
    detail=QtWidgets.QLabel();detail.setObjectName('tMeshDetail');detail.setWordWrap(True);layout.addRow(detail)
    status=QtWidgets.QLabel();status.setObjectName('tMeshStatus');status.setWordWrap(True);layout.addRow(status)
    keep=QtWidgets.QPushButton(tr('Keep last verified shape'));keep.setObjectName('keepTMeshShape')
    keep.setVisible(False);layout.addRow(keep)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);accept.setAutoDefault(False)
    finish=buttons.addButton(tr('Finish Form'),QtWidgets.QDialogButtonBox.ActionRole);finish.setVisible(not outputs)
    finish.setAutoDefault(False);layout.addRow(buttons)
    initial=deepcopy(step.parameters);args=deepcopy(initial);candidate=approved=None;failed=False;finished=False

    def reset_vectors():
        for spin in vectors:
            with QtCore.QSignalBlocker(spin):spin.setValue(0.)

    def sync(*_):
        verified=current() and candidate is not None and not failed
        local=args.get(FORM_PLANE_T_MESH)
        add_possible=not local or not local['offsets_xyz']
        for field in (axis,station,*endpoints):field.setEnabled(add_possible)
        a,b=(field.currentData() for field in endpoints)
        insert.setEnabled(verified and add_possible and a is not None and b is not None and a<b)
        control.setEnabled(local is not None)
        move.setEnabled(verified and local is not None and control.currentData() is not None and any(spin.value() for spin in vectors))
        accept.setEnabled(verified and args!=initial);finish.setEnabled(verified and local is not None and not outputs)
        keep.setVisible(failed)

    def mark_control(*_):
        reset_vectors();detail.clear();key=control.currentData()
        if key is not None:
            mesh=form_chart(args).t_mesh
            anchor=next((anchor for anchor in mesh.anchors if anchor.index==tuple(key)),None) if mesh else None
            if anchor:
                detail.setText(tr('Local knots U {u}; V {v}.').format(
                    u=', '.join(f'{k:.5g}' for k in anchor.u_knots),v=', '.join(f'{k:.5g}' for k in anchor.v_knots)))
                preview.mark(anchor.index)
        else:preview.mark(None)
        plotter.render();sync()

    def refresh_segments(*_):
        chart=form_chart(args);along,cross=(chart.u_knots,chart.v_knots) if axis.currentData()=='u' else (chart.v_knots,chart.u_knots)
        existing=tuple(sorted(set(along)))
        for combo in endpoints:
            with QtCore.QSignalBlocker(combo):
                combo.clear()
                for value in existing:combo.addItem(f'{value*100:.5g} %',value)
        a,b=(1,2) if len(existing)>=4 else (0,1)
        endpoints[0].setCurrentIndex(a);endpoints[1].setCurrentIndex(b)
        knots=tuple(sorted(set(cross)));lo,hi=max(zip(knots,knots[1:]),key=lambda pair:pair[1]-pair[0])
        with QtCore.QSignalBlocker(station):station.setValue((lo+hi)*50.)
        sync()

    def refresh_controls(selection=None):
        with QtCore.QSignalBlocker(control):
            control.clear()
            mesh=form_chart(args).t_mesh
            if mesh:
                for anchor in mesh.anchors:
                    i,j=anchor.index
                    label=tr('T-junction {u}, {v}' if anchor.index in mesh.junctions else 'Anchor {u}, {v}').format(u=i,v=j)
                    control.addItem(label,anchor.index)
                control.setCurrentIndex(next((i for i in range(control.count())
                                              if tuple(control.itemData(i))==tuple(selection)),-1)
                                        if selection is not None else -1)
        refresh_segments();mark_control()

    def verify(proposal,selection=None):
        nonlocal args,candidate,failed
        if not current():raise ValueError('The model changed while editing the surface.')
        checked=graph.replacing(replace(step,parameters=proposal)) if proposal!=initial else graph
        if (edit_id not in checked.results or checked.blocked.keys()-graph.blocked.keys()
                or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in checked.link_issues.items())
                or not inspect_form_body(checked,edit_id).passed
                or any(not inspect_form_body(checked,key).passed for key in outputs if key in graph.results)):
            raise ValueError('The linked surface could not be created.')
        preview.show(checked.results[edit_id].face,proposal,frame,display.currentData())
        if scene is not None:
            for identity in (edit_id,*outputs):
                actor=scene.actors.get(identity)
                if actor is not None and actor.GetVisibility():hidden[identity]=actor;actor.SetVisibility(False)
        args=deepcopy(proposal);candidate=checked;failed=False;refresh_controls(selection)
        chart=form_chart(args);mesh=chart.t_mesh
        if mesh:
            status.setText(tr('Verified {authored} anchors, {junctions} T-junctions and {native} native derived poles.').format(
                authored=mesh.authored_count,junctions=len(mesh.junctions),native=len(chart.native_rows)*len(chart.native_rows[0])))
        else:status.setText(tr('Choose a partial knot line to create an original T-mesh.'))
        manager.refresh_camera_clipping();plotter.render()

    def fail(error):
        nonlocal failed
        failed=True;status.setText(tr(str(error)));sync()

    def keep_verified():
        nonlocal failed
        failed=False;reset_vectors();status.setText(tr('Last verified shape retained.'));sync()

    def insert_line():
        if failed or not current():return
        local=args.get(FORM_PLANE_T_MESH)
        if local and local['offsets_xyz']:return
        try:
            # Preserve the exact float knot chosen from the mesh. The
            # prospective station is intentionally independent of old knots.
            segment={'axis':axis.currentData(),'at':station.value()/100.,
                     'from':endpoints[0].currentData(),'to':endpoints[1].currentData()}
            recipe=list(local['segments'] if local else ())+[segment]
            recipe.sort(key=lambda item:(item['axis'],item['at'],item['from'],item['to']))
            base={key:value for key,value in args.items() if key!=FORM_PLANE_T_MESH}
            verify(create_t_mesh(base,recipe))
        except (ValueError,RuntimeError) as error:fail(error)

    def move_selected():
        if failed or not current() or control.currentData() is None:return
        try:
            key=tuple(control.currentData());delta=[spin.value()*scale for spin in vectors]
            verify(move_t_mesh_anchors(args,[key],delta),key)
        except (ValueError,RuntimeError) as error:fail(error)

    def apply():
        nonlocal approved
        if candidate is not None and not failed and current() and args!=initial:
            approved=candidate;dialog.accept()

    def finish_form():
        nonlocal approved,finished
        if candidate is None or failed or not current() or outputs or FORM_PLANE_T_MESH not in args:return
        try:
            result=Feature.create(tr('Surface from {name}').format(name=step.name),FORM_PLANE_OUTPUT_KIND,{},edit_id)
            staged=candidate.inserting(len(candidate.features),[result])
            if (result.id not in staged.results or staged.blocked.keys()-graph.blocked.keys()
                    or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in staged.link_issues.items())
                    or not inspect_form_body(staged,result.id).passed):
                raise ValueError('The linked surface could not be created.')
            approved=staged;finished=True;dialog.accept()
        except (ValueError,RuntimeError) as error:fail(error)

    def change_display(*_):preview.set_mode(display.currentData());plotter.render()
    axis.currentIndexChanged.connect(refresh_segments)
    for combo in endpoints:combo.currentIndexChanged.connect(sync)
    control.currentIndexChanged.connect(mark_control);display.currentIndexChanged.connect(change_display)
    insert.clicked.connect(insert_line);move.clicked.connect(move_selected)
    for spin in vectors:spin.valueChanged.connect(sync)
    keep.clicked.connect(keep_verified);buttons.accepted.connect(apply);buttons.rejected.connect(dialog.reject)
    finish.clicked.connect(finish_form)
    keys=FormDisplayShortcuts(owner,dialog,display.setCurrentIndex)
    try:
        verify(initial);accepted=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    except (ValueError,RuntimeError) as error:owner.report_status(tr(str(error)));accepted=False
    finally:
        keys.close();restore();dialog.deleteLater()
    if not accepted or approved is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Linked surface created. The Form remains editable in history.' if finished else 'Original T-mesh saved.'))
    return True
