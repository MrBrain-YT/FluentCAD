"""Review a coupled original-cage height edit on an exact saved Form mosaic."""
import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.form_bridge_chain_dialog import _ChainPreview
from UI.main.form_mosaic_joint_picker import MosaicJointCanvasPicker
from UI.main.panel_inputs import run_viewport_tool
from UI.model.form_mosaic_joint_edit import mosaic_joints,joint_mosaic_candidate,native_mosaic_joint
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND


MARK='form-mosaic-joint-witness'
PREVIEW='form-mosaic-joint-preview'


def open_form_mosaic_joint(owner,*,mosaic_id=None):
    if not owner._direct_model_allowed(): return False
    manager=owner.action_manager;graph=manager.parametric_graph;plotter=manager.plotter
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Choose an active finished Form mosaic for a coupled edit.'));return False
    choices={step.id:step for step in graph.features if step.kind==FORM_MOSAIC_KIND and not step.suppressed and step.id in graph.results}
    if not choices or mosaic_id is not None and mosaic_id not in choices:
        owner.report_status(tr('Choose an active finished Form mosaic for a coupled edit.'));return False
    baseline=owner._model_edit_baseline(manager,graph);scene=owner.surface_body_scene
    def current():return baseline() and manager.active_component_occurrence is None
    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formMosaicJointTool');dialog.setWindowTitle(tr('Edit Shared Form Joint…'))
    layout=QtWidgets.QFormLayout(dialog)
    instructions=QtWidgets.QLabel(tr('Move a reviewed shared seam or junction normal to its support. All incident original cages change together.'))
    instructions.setWordWrap(True);layout.addRow(instructions)
    source=QtWidgets.QComboBox();source.setObjectName('formMosaicJointSource');source.addItem(tr('Choose a Form mosaic'),None)
    for key,step in choices.items():source.addItem(f'{step.name} · {key[:6]}',key)
    if mosaic_id is not None:source.setCurrentIndex(source.findData(mosaic_id))
    layout.addRow(tr('Form mosaic'),source)
    joints=QtWidgets.QComboBox();joints.setObjectName('formMosaicJointChoice');layout.addRow(tr('Shared seam or junction'),joints)
    pick=QtWidgets.QPushButton(tr('Pick shared joint in canvas'));pick.setObjectName('pickMosaicJoint');pick.setCheckable(True);pick.setAutoDefault(False);layout.addRow(pick)
    change=QtWidgets.QDoubleSpinBox();change.setObjectName('formMosaicJointHeight');change.setRange(-10000.,10000.);change.setDecimals(4);change.setSuffix(' '+tr('mm'));change.setValue(0.)
    layout.addRow(tr('Normal height change'),change)
    review_button=QtWidgets.QPushButton(tr('Review coupled height change'));review_button.setObjectName('reviewMosaicJoint');review_button.setAutoDefault(False);layout.addRow(review_button)
    detail=QtWidgets.QLabel();detail.setTextFormat(QtCore.Qt.PlainText);detail.setWordWrap(True);detail.setObjectName('formMosaicJointDetail');layout.addRow(detail)
    status=QtWidgets.QLabel();status.setTextFormat(QtCore.Qt.PlainText);status.setWordWrap(True);status.setObjectName('formMosaicJointStatus');layout.addRow(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);accept.setText(tr('Apply coupled edit'));accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True);layout.addRow(buttons)
    preview=_ChainPreview(plotter,scene);preview.name=PREVIEW
    selected_joints={};draft=approved_draft=None
    def reset():
        nonlocal draft
        draft=None;accept.setEnabled(False);preview.reset();plotter.remove_actor(MARK,render=False)
    def selected():return selected_joints.get(joints.currentData())
    def show_joint(body,joint):
        shape=native_mosaic_joint(body,joint)
        plotter.remove_actor(MARK,render=False)
        if joint.kind=='seam':
            actor=plotter.add_mesh(manager.sketch_edge_mesh(shape),name=MARK,color='#ffe16b',line_width=5.,lighting=False,pickable=False,reset_camera=False,render=False)
        else:
            actor=plotter.add_mesh(pv.PolyData([tuple(shape.center())]),name=MARK,color='#ffe16b',point_size=15.,render_points_as_spheres=True,lighting=False,pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()
    def invalidate(*_):
        reset();detail.clear();joint=selected();identity=source.currentData()
        review_button.setEnabled(current() and joint is not None and abs(change.value())>1.e-9)
        if not current():status.setText(tr('The model changed while editing the surface.'));plotter.render();return
        if joint is None:status.setText(tr('Choose a reviewed original mosaic seam or junction.'));plotter.render();return
        detail.setText('\n'.join(f'{graph.feature_name(key)} · '+', '.join(side.upper() for side in sides) for key,sides in joint.owners))
        try:
            actor=scene.actors.get(identity)
            if actor is not None and actor.GetVisibility():show_joint(graph.results[identity],joint)
            status.setText(tr('Review the exact height change before applying.'))
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)));review_button.setEnabled(False)
        plotter.render()
    canvas=MosaicJointCanvasPicker(owner,dialog,graph,source,joints,pick,status,selected_joints,current,tr,invalidate)
    def change_source(*_):
        canvas.cancel()
        selected_joints.clear();identity=source.currentData()
        with QtCore.QSignalBlocker(joints):
            joints.clear();joints.addItem(tr('Choose a reviewed original mosaic seam or junction.'),None)
            if identity is not None and current():
                try:
                    for i,joint in enumerate(mosaic_joints(graph,identity)):
                        owners=' / '.join(graph.feature_name(key) for key,_ in joint.owners)
                        sides=' / '.join(','.join(side.upper() for side in sides) for _,sides in joint.owners)
                        label=tr('Seam' if joint.kind=='seam' else 'Junction')
                        joints.addItem(f'{label} · {owners} · {sides}',i);selected_joints[i]=joint
                except (ValueError,RuntimeError) as error:
                    invalidate();canvas.refresh();status.setText(tr(str(error)));return
        invalidate();canvas.refresh()
        if identity is not None and not selected_joints:
            status.setText(tr('No supported original mosaic joints are available.'))
    def review():
        nonlocal draft
        canvas.cancel();reset();joint=selected();identity=source.currentData()
        if not current() or joint is None:invalidate();return
        try:
            candidate=joint_mosaic_candidate(graph,identity,joint.key,change.value())
            body=candidate.results[identity];preview.show(body,cover={identity})
            show_joint(body,joint)
            status.setText(tr('Exact shared joint preserved. {count} original cages will change together.').format(count=len(joint.owners)))
            draft=candidate;accept.setEnabled(True)
        except (ValueError,RuntimeError) as error:
            reset();status.setText(tr(str(error)))
        finally:manager.refresh_camera_clipping();plotter.render()
    def finish():
        nonlocal approved_draft
        if draft is None or not current():invalidate();return
        approved_draft=draft;dialog.accept()
    source.currentIndexChanged.connect(change_source);joints.currentIndexChanged.connect(invalidate);change.valueChanged.connect(invalidate)
    review_button.clicked.connect(review);buttons.accepted.connect(finish);buttons.rejected.connect(dialog.reject)
    try:
        change_source();approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:canvas.cancel();canvas.release();reset();manager.refresh_camera_clipping();plotter.render();dialog.deleteLater()
    if not approved or approved_draft is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved_draft,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Shared Form joint updated. Original cages remain editable.'));return True
