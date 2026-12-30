"""Review a simultaneous height edit at a T vertex or exact local half seam."""
import build123d as cad
import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.form_bridge_chain_dialog import _ChainPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND
from UI.model.form_t_junction_joint_edit import (reviewed_t_junction,native_t_junction_vertex,
    joint_t_junction_candidate)
from UI.model.form_t_junction_half_edit import half_t_junction_candidate,native_t_half_midpoint

MARK='form-t-junction-edit-vertex'
PREVIEW='form-t-junction-edit-preview'


def open_form_t_junction_joint(owner,*,junction_id=None):
    if not owner._direct_model_allowed():return False
    manager=owner.action_manager;graph=manager.parametric_graph;plotter=manager.plotter;scene=owner.surface_body_scene
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    required=tr('Choose an active finished Form T junction for a coupled edit.')
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(required);return False
    choices={step.id:step for step in graph.features if step.kind==FORM_T_JUNCTION_KIND
             and not step.suppressed and step.id in graph.results}
    if not choices or junction_id is not None and junction_id not in choices:
        owner.report_status(required);return False
    baseline=owner._model_edit_baseline(manager,graph)
    def current():
        return (baseline() and manager.active_component_occurrence is None
                and manager.plotter is plotter and owner.surface_body_scene is scene)
    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formTJunctionJointTool')
    dialog.setWindowTitle(tr('Edit Form T Junction…'))
    layout=QtWidgets.QFormLayout(dialog);layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    note=QtWidgets.QLabel(tr('Move the unique three-chart T vertex normal to the original support. All three original cages change together; exterior boundaries stay fixed.'))
    note.setWordWrap(True);layout.addRow(note)
    source=QtWidgets.QComboBox();source.setObjectName('formTJunctionJointSource');source.addItem(tr('Choose a Form T junction'),None)
    for identity,step in choices.items():source.addItem(f'{step.name} · {identity[:6]}',identity)
    if junction_id is not None:source.setCurrentIndex(source.findData(junction_id))
    layout.addRow(tr('Form T junction'),source)
    mode=QtWidgets.QComboBox();mode.setObjectName('formTJunctionJointMode')
    mode.addItem(tr('Three-chart T vertex'),None)
    mode.addItem(tr('First original half seam'),0);mode.addItem(tr('Second original half seam'),1)
    layout.addRow(tr('Shared seam or junction'),mode)
    height=QtWidgets.QDoubleSpinBox();height.setObjectName('formTJunctionJointHeight')
    height.setRange(-10000.,10000.);height.setDecimals(4);height.setSuffix(' '+tr('mm'));layout.addRow(tr('Normal height change'),height)
    review=QtWidgets.QPushButton(tr('Review coupled height change'));review.setObjectName('reviewTJunctionJoint');review.setAutoDefault(False);layout.addRow(review)
    detail=QtWidgets.QLabel();detail.setObjectName('formTJunctionJointDetail');detail.setWordWrap(True);detail.setTextFormat(QtCore.Qt.PlainText);layout.addRow(detail)
    status=QtWidgets.QLabel();status.setObjectName('formTJunctionJointStatus');status.setWordWrap(True);status.setTextFormat(QtCore.Qt.PlainText);layout.addRow(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);accept.setText(tr('Apply coupled edit'));accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True);layout.addRow(buttons)
    preview=_ChainPreview(plotter,scene);preview.name=PREVIEW;draft=approved_draft=None

    def clear():
        nonlocal draft
        draft=None;accept.setEnabled(False);preview.reset();plotter.remove_actor(MARK,render=False)

    def mark(point):
        plotter.remove_actor(MARK,render=False)
        actor=plotter.add_mesh(pv.PolyData([tuple(point)]),name=MARK,color='#ffe16b',
              point_size=15.,render_points_as_spheres=True,lighting=False,pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()

    def invalidate(*_):
        clear();detail.clear();review.setEnabled(False)
        identity=source.currentData();half=mode.currentData()
        note.setText(tr('Move the unique three-chart T vertex normal to the original support. All three original cages change together; exterior boundaries stay fixed.' if half is None else
                        'Move the midpoint of one original half seam. The other half, T vertex and exterior boundaries stay fixed. Review any exact shape-preserving knot insertions before applying.'))
        if not current():status.setText(tr('The model changed while editing the surface.'))
        elif identity is None:status.setText(required)
        else:
            try:
                _,checked,vertex=reviewed_t_junction(graph,identity)
                owners=checked.owners if half is None else (checked.owners[0],checked.owners[half+1])
                point=vertex.center() if half is None else native_t_half_midpoint(graph.results[identity],checked,half)
                detail.setText('\n'.join(graph.feature_name(key) for key in owners))
                actor=scene.actors.get(identity)
                if actor is not None and actor.GetVisibility():mark(point)
                review.setEnabled(abs(height.value())>1.e-9)
                status.setText(tr('Review the exact height change before applying.'))
            except (ValueError,RuntimeError) as error:status.setText(tr(str(error)))
        manager.refresh_camera_clipping();plotter.render()

    def review_change():
        nonlocal draft
        clear();review.setEnabled(False)
        identity=source.currentData()
        if not current() or identity is None:invalidate();return
        try:
            half=mode.currentData()
            if half is None:
                candidate=joint_t_junction_candidate(graph,identity,height.value())
                point=native_t_junction_vertex(candidate.results[identity]).center()
                message=tr('Exact T vertex preserved. Three original cages will change together; seven exterior boundaries remain fixed.')
            else:
                result=half_t_junction_candidate(graph,identity,half,height.value())
                candidate=result.graph;point=cad.Vector(*result.moved_midpoint)
                records=[]
                for owner_key,axis,knots in result.inserted_knots:
                    record=tr('Added shape-preserving {axis} knots: {stations}').format(
                        axis=axis.upper(),stations=', '.join(f'{value:.12g}' for value in knots)) if knots else tr('No new knots')
                    records.append(f'{graph.feature_name(owner_key)} · {record}')
                detail.setText('\n'.join(records))
                message=tr('Exact half seam preserved. Two original cages will change together; the other half, T vertex and seven exterior boundaries remain fixed.')
            body=candidate.results[identity]
            preview.show(body,cover={identity})
            mark(point)
            status.setText(message)
            draft=candidate;accept.setEnabled(True);review.setEnabled(True)
        except (ValueError,RuntimeError) as error:
            clear();status.setText(tr(str(error)));review.setEnabled(True)
        finally:manager.refresh_camera_clipping();plotter.render()

    def finish():
        nonlocal approved_draft
        if draft is None or not current():invalidate();return
        # The source graph is immutable by routine editing, but a damaged
        # native shell might not increment its graph identity. Reprove it.
        try:reviewed_t_junction(graph,source.currentData())
        except (ValueError,RuntimeError) as error:clear();status.setText(tr(str(error)));return
        approved_draft=draft;dialog.accept()

    source.currentIndexChanged.connect(invalidate);mode.currentIndexChanged.connect(invalidate);height.valueChanged.connect(invalidate)
    review.clicked.connect(review_change);buttons.accepted.connect(finish);buttons.rejected.connect(dialog.reject)
    try:
        invalidate();approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        clear();manager.refresh_camera_clipping();plotter.render();dialog.deleteLater()
    if not approved or approved_draft is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved_draft,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Form T vertex updated. All three original cages remain editable.'));return True
