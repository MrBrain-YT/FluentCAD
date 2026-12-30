"""Transactional native shared-volume Form Box cage editor."""
from copy import deepcopy
from dataclasses import replace
import math
from typing import NamedTuple

import numpy as np
from pyvista import PolyData
from PySide6 import QtCore,QtWidgets

from UI.main.bezier_control_pick import BezierControlPick,visible_control_pole
from UI.main.bezier_z_drag import BezierZDrag,project,viewport_ray
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_plane_dialog import _cage_geometry,_edit_selection
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.direct_document_mode import direct_document_root
from UI.model.form_box_solid_output import editable_form_box_stock_slot, finish_new_shared_form
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import FORM_BOX_KIND,FACE_LABELS,FORM_BOX_AXIS_KNOTS,FACE_AXES
from UI.model.form_plane import MAX_SPANS,cage_selection,form_pick_sites
from UI.model.shared_box_topology import (simple_shared_station,remove_shared_station_exact,
                                          slide_shared_volume_slice,refine_shared_face_cell,extend_shared_box_face,
                                          plan_shared_loop_insertion,shared_loop_insertion_station,
                                          shared_loop_slide_target,slide_shared_edge_loop,
                                          shared_single_edge_slide_target,slide_shared_single_edge,
                                          shared_loop_crease_location,crease_shared_loop,shared_crease_anchor,
                                          uncrease_shared_loop,uncreased_loop_anchor,shared_crease_anchor_for_record)
from UI.model.shared_box_local_crease import (
    crease_shared_local_loop,crossed_local_carrier_candidates,local_carrier_knots,native_shared_local_crease_edges,retune_shared_local_crease,shared_local_carrier_candidates,uncrease_shared_local_loop,
)
from UI.model.form_shared_box import (
    SHARED_EDGE_LOOP_MODES,SHARED_FACE_STRIP_MODES,SHARED_VOLUME_CAGE,SharedCageFoldError,
    SHARED_CREASE_CAGE,SHARED_PARALLEL_CREASES,SHARED_CROSSED_CREASES,SHARED_LOCAL_CREASE,SHARED_PAIRED_LOCAL_CREASES,
    SHARED_EXTENDED_CAGE,SHARED_WEIGHTED_CAGE,
    verify_weighted_shared_cage,
    shared_crease_records,native_shared_crease_edges,shared_local_crease_records,
    shared_box_review,build_shared_form_box,convert_box_to_shared,insert_shared_volume_knot,shared_box_arguments,
    shared_adjacent_face_strip,shared_box_chart,shared_box_edge_loop,shared_box_face_strip,
    shared_face_chart,transform_shared_box_cage,
)


from UI.model.shared_box_repair import repair_shared_movement,relax_shared_cage
from UI.model.shared_cage_pick import SharedCageFacePicker

_PREFIX='shared-form-box-'
_LOOP_ACTOR=_PREFIX+'selected-loop'
_LOOP_INSERT_PREVIEW=_PREFIX+'loop-insertion'
_SINGLE_EDGE_ACTOR=_PREFIX+'selected-edge'
_STRIP_ACTOR=_PREFIX+'selected-strip'
_CREASE_TARGET=_PREFIX+'crease-removal-target'
_LOCAL_CARRIER_PREVIEW=_PREFIX+'local-crease-carrier'
_ACTORS=(_PREFIX+'preview',_PREFIX+'selected',_PREFIX+'sites',_LOOP_ACTOR,_STRIP_ACTOR,_LOOP_INSERT_PREVIEW,_SINGLE_EDGE_ACTOR,_CREASE_TARGET,_LOCAL_CARRIER_PREVIEW,
         *(_PREFIX+str(i) for i in range(6)))
_DIAGNOSTICS=(_PREFIX+'diagnostic-poles',_PREFIX+'diagnostic-links')
_NORMALS=((-1.,0.,0.),(1.,0.,0.),(0.,-1.,0.),(0.,1.,0.),(0.,0.,-1.),(0.,0.,1.))


class _SharedDrag(NamedTuple):
    drag: BezierZDrag
    source: dict
    side: int
    anchor: tuple
    mode: str
    extension: bool = False



def open_shared_form_box(owner,*,edit_id=None,initial_args=None):
    if not owner._direct_model_allowed():
        return False
    manager=owner.action_manager
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    original,part=manager.parametric_graph,manager.current_part
    if manager.active_component_occurrence is not None:
        owner.report_status(tr('Activate Root to use this command.'))
        return False
    if original is None and (part is not None or manager.undo_stack or manager.redo_stack or manager.sketchs_data):
        owner.report_status(tr('Convert the current model to parametric history first.'))
        return False
    graph=original if original is not None else FeatureGraph()
    if direct_document_root(graph) is not None:
        owner.report_status(tr('Finish Form requires parametric modeling for the shared cage.'))
        return False
    editing=graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind!=FORM_BOX_KIND or editing.suppressed):
        return False
    source=graph.latest_solid_id if editing is None else editing.input_id
    before=None if original is None else original.to_data()
    document=getattr(getattr(owner,'documents',None),'current',None)
    scale=LENGTH_UNITS[manager.document_units]
    unit=manager.document_units
    try:
        if initial_args is not None:
            args=deepcopy(initial_args)
        elif editing is None:
            args=shared_box_arguments()
        elif SHARED_VOLUME_CAGE in editing.parameters:
            args=deepcopy(editing.parameters)
        else:
            args=convert_box_to_shared(editing.parameters)
        shared_box_chart(args)
    except (ValueError,RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    old_body=MoveDisplayPreview(manager,actor_prefix=_PREFIX+'before-') if editing is not None else None
    target_index=None
    if editing is not None:
        try:
            target_index=editable_form_box_stock_slot(graph,editing.id,part)
        except (ValueError,RuntimeError) as error:
            owner.report_status(tr(str(error)))
            return False
    plotter=manager.plotter
    dialog=QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sharedFormBoxTool')
    dialog.setWindowTitle(tr('Shared Cage Form Box…'))
    form=QtWidgets.QFormLayout(dialog)
    instructions=QtWidgets.QLabel(tr(
        'One shared 3D cage connects all six faces. Moving an edge or corner changes every incident face. '
        'The exact solid is checked for fold-free volume before Finish Form.'))
    if editing is None:
        instructions.setText(instructions.text()+'\n'+tr(
            'Finish Form creates the ordinary body and keeps the editable cage in one Timeline change.'))
    instructions.setWordWrap(True)
    form.addRow(instructions)

    def spin(label,key,value,minimum,maximum):
        item=QtWidgets.QDoubleSpinBox()
        item.setObjectName(key)
        item.setDecimals(6)
        item.setKeyboardTracking(False)
        item.setRange(minimum/scale,maximum/scale)
        item.setSuffix(' '+unit)
        item.setValue(value/scale)
        form.addRow(tr(label),item)
        return item

    origin=[spin(f'Origin {axis}','sharedFormOrigin'+axis,value,-100000.,100000.)
            for axis,value in zip('XYZ',args['origin'],strict=True)]
    size=[spin(f'{axis} Size','sharedFormSize'+axis,value,.01,10000.)
          for axis,value in zip('XYZ',args['size'],strict=True)]
    spans=[]
    for axis,value in zip('XYZ',args['spans'],strict=True):
        field=QtWidgets.QSpinBox()
        field.setObjectName('sharedFormSpans'+axis)
        field.setRange(1,MAX_SPANS)
        field.setValue(value)
        field.setEnabled(editing is None and initial_args is None and
                         not any(component for row in args[SHARED_VOLUME_CAGE] for component in row))
        field.setKeyboardTracking(False)
        form.addRow(tr(f'{axis} spans'),field)
        spans.append(field)

    face=QtWidgets.QComboBox()
    face.setObjectName('sharedFormFace')
    face.addItems(FACE_LABELS)
    face.setCurrentIndex(5)
    form.addRow(tr('Face'),face)
    auto_face=QtWidgets.QCheckBox(tr('Pick visible cage faces'))
    auto_face.setObjectName('sharedFormAutoFace')
    auto_face.setToolTip(tr('A click in a visible cage cell selects its side. Click away from the seams.'))
    form.addRow(auto_face)
    row=QtWidgets.QComboBox()
    row.setObjectName('sharedFormRow')
    point=QtWidgets.QComboBox()
    point.setObjectName('sharedFormPoint')
    form.addRow(tr('Control row'),row)
    form.addRow(tr('Control point'),point)
    mode=QtWidgets.QComboBox()
    mode.setObjectName('sharedFormSelection')
    for key,label in (('vertex','Vertex'),('u_edge','U edge'),('v_edge','V edge'),('face','Control face'),
                      ('u_row','U Edge Row'),('v_col','V Edge Row'),('faces_u','U Face Strip'),
                      ('faces_v','V Face Strip'),('u_loop','Closed U Cage Loop'),('v_loop','Closed V Cage Loop'),
                      ('faces_u_loop','Closed U Face Strip'),('faces_v_loop','Closed V Face Strip')):
        mode.addItem(tr(label),key)
    mode.setToolTip(tr('Double-click a control edge to follow its closed loop across the shared cage.'))
    form.addRow(tr('Selection'),mode)
    gesture_hint=QtWidgets.QLabel(tr('Hold Shift and drag a selected cage element along the active face normal.'))
    gesture_hint.setWordWrap(True)
    form.addRow(gesture_hint)
    transform=QtWidgets.QPushButton(tr('Edit Form Selection…'))
    transform.setObjectName('sharedFormTransform')
    form.addRow(transform)
    move=QtWidgets.QPushButton(tr('Move selected shared points'))
    move.setObjectName('sharedFormMove')
    offsets=[spin(f'{axis} Offset','sharedFormOffset'+axis,0.,-100000.,100000.)
             for axis in 'XYZ']
    form.addRow(move)
    axis=QtWidgets.QComboBox()
    axis.setObjectName('sharedFormAxis')
    for i,label in enumerate('XYZ'):
        axis.addItem(label,i)
    station=QtWidgets.QDoubleSpinBox()
    station.setObjectName('sharedFormStation')
    station.setDecimals(6)
    station.setRange(.00001,.99999)
    station.setValue(.5)
    station.setKeyboardTracking(False)
    insert=QtWidgets.QPushButton(tr('Insert shared cage station'))
    insert.setObjectName('sharedFormInsert')
    station_row=QtWidgets.QHBoxLayout()
    for widget in (axis,station,insert):
        station_row.addWidget(widget)
    insertion_mode=QtWidgets.QComboBox()
    insertion_mode.setObjectName('sharedFormInsertionMode')
    insertion_mode.addItem(tr('Exact'),'exact')
    insertion_mode.addItem(tr('Simple'),'simple')
    form.addRow(tr('Insertion Mode'),insertion_mode)
    form.addRow(tr('Shared station'),station_row)
    loop_direction=QtWidgets.QComboBox()
    loop_direction.setObjectName('sharedFormLoopDirection')
    loop_direction.addItem(tr('Toward higher axis parameter'),1)
    loop_direction.addItem(tr('Toward lower axis parameter'),-1)
    loop_direction.addItem(tr('Both sides of the selected loop'),0)
    loop_custom=QtWidgets.QCheckBox(tr('Set relative loop location'))
    loop_custom.setObjectName('sharedFormLoopCustom')
    loop_location=QtWidgets.QDoubleSpinBox()
    loop_location.setObjectName('sharedFormLoopLocation')
    loop_location.setDecimals(3);loop_location.setRange(.001,99.999)
    loop_location.setValue(50.);loop_location.setSuffix(' %')
    loop_location.setKeyboardTracking(False);loop_location.setEnabled(False)
    form.addRow(loop_custom,loop_location)
    loop_insert=QtWidgets.QPushButton(tr('Insert next to selected loop'))
    loop_insert.setObjectName('sharedFormInsertByLoop')
    loop_row=QtWidgets.QHBoxLayout()
    loop_row.addWidget(loop_direction);loop_row.addWidget(loop_insert)
    form.addRow(tr('Relative loop insertion'),loop_row)
    remove=QtWidgets.QPushButton(tr('Remove shared station exactly'))
    remove.setObjectName('sharedFormRemove')
    remove_choice=QtWidgets.QComboBox()
    remove_choice.setObjectName('sharedFormRemoveStation')
    remove_row=QtWidgets.QHBoxLayout()
    remove_row.addWidget(remove_choice);remove_row.addWidget(remove)
    form.addRow(tr('Existing shared station'),remove_row)
    cell=QtWidgets.QPushButton(tr('Insert Point in shared cage cell'))
    cell.setObjectName('sharedFormCell')
    form.addRow(cell)
    section=QtWidgets.QSpinBox()
    section.setObjectName('sharedFormSlice')
    section.setMinimum(1)
    slide_fraction=QtWidgets.QDoubleSpinBox()
    slide_fraction.setObjectName('sharedFormSlideFraction')
    slide_fraction.setRange(-45.,45.)
    slide_fraction.setSuffix(' %')
    slide_fraction.setValue(5.)
    slide=QtWidgets.QPushButton(tr('Slide shared control section'))
    slide.setObjectName('sharedFormSlide')
    slide_row=QtWidgets.QHBoxLayout()
    for widget in (section,slide_fraction,slide):slide_row.addWidget(widget)
    form.addRow(tr('Internal control section'),slide_row)
    slide_loop=QtWidgets.QPushButton(tr('Slide selected cage loop'))
    slide_loop.setObjectName('sharedFormSlideLoop')
    form.addRow(slide_loop)
    crease_strength=QtWidgets.QDoubleSpinBox()
    crease_strength.setObjectName('sharedFormCreaseStrength')
    crease_strength.setDecimals(2);crease_strength.setRange(-35.,35.)
    crease_strength.setValue(12.);crease_strength.setSuffix(' %')
    crease_strength.setKeyboardTracking(False)
    crease=QtWidgets.QPushButton(tr('Crease selected cage loop'))
    crease.setObjectName('sharedFormCrease')
    crease_row=QtWidgets.QHBoxLayout()
    crease_row.addWidget(crease_strength);crease_row.addWidget(crease)
    uncrease=QtWidgets.QPushButton(tr('Remove shared loop crease'))
    uncrease.setObjectName('sharedFormUncrease')
    crease_row.addWidget(uncrease)
    form.addRow(tr('Shared loop crease'),crease_row)
    local_crease_choice=QtWidgets.QComboBox()
    local_crease_choice.setObjectName('sharedFormLocalCreaseCarrier')
    local_crease=QtWidgets.QPushButton(tr('Crease only this strip'))
    local_crease.setObjectName('sharedFormLocalCrease')
    local_row=QtWidgets.QHBoxLayout()
    local_row.addWidget(local_crease_choice)
    local_row.addWidget(local_crease)
    form.addRow(tr('Local crease strip'),local_row)

    crease_choice=QtWidgets.QComboBox()
    crease_choice.setObjectName('sharedFormCreaseChoice')
    form.addRow(tr('Recorded crease'),crease_choice)
    form.labelForField(crease_choice).setVisible(False)
    crease_choice.setVisible(False)
    local_strength=QtWidgets.QDoubleSpinBox()
    local_strength.setObjectName('sharedFormRecordedCreaseStrength')
    local_strength.setDecimals(2);local_strength.setRange(-35.,35.)
    local_strength.setSuffix(' %');local_strength.setKeyboardTracking(False)
    retune=QtWidgets.QPushButton(tr('Change selected local crease strength'))
    retune.setObjectName('sharedFormRetuneLocalCrease')
    retune.setToolTip(tr('Change only the selected strip. Confirm the Form to keep this change.'))
    retune_row=QtWidgets.QHBoxLayout()
    retune_row.addWidget(local_strength);retune_row.addWidget(retune)
    form.addRow(retune_row)
    strength_target=None
    extension=spin('Outward distance','sharedFormExtensionDistance',1.,.01,10000.)
    extend=QtWidgets.QPushButton(tr('Extend entire shared face'))
    extend.setObjectName('sharedFormExtend')
    extend.setToolTip(tr('Continue the whole face tangentially. Alt-drag a control face to preview the extension.'))
    form.addRow(extend)
    display=QtWidgets.QComboBox()
    display.setObjectName('sharedFormDisplay')
    for key,label in (('cage','Box Display'),('frame','Control Frame Display'),('smooth','Smooth Display')):
        display.addItem(tr(label),key)
    display.setCurrentIndex(1)
    form.addRow(tr('Form display'),display)
    status=QtWidgets.QLabel()
    status.setWordWrap(True)
    form.addRow(status)
    diagnose=QtWidgets.QPushButton(tr('Repair Body…'))
    diagnose.setObjectName('sharedFormRepair')
    diagnose.setToolTip(tr('Locate exact derivative-bound warnings without changing the model.'))
    repair=QtWidgets.QPushButton(tr('Reduce rejected movement'))
    repair.setObjectName('sharedFormRepairMove')
    repair.setToolTip(tr('Find the largest certified part of the rejected move without changing untouched points.'))
    repair.setEnabled(False)
    weighted=QtWidgets.QPushButton(tr('Verify rejected move with weighted bounds'))
    weighted.setObjectName('sharedFormVerifyWeighted')
    weighted.setToolTip(tr('Try a weighted fold check without reducing or changing any control-point offsets.'))
    weighted.setEnabled(False)
    relax=QtWidgets.QPushButton(tr('Relax shared cage offsets…'))
    relax.setObjectName('sharedFormRelax')
    relax.setToolTip(tr('Explicitly reduce all offsets toward the reference box while retaining its topology.'))
    form.addRow(diagnose)
    form.addRow(repair)
    form.addRow(weighted)
    form.addRow(relax)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    finish=buttons.button(QtWidgets.QDialogButtonBox.Ok)
    finish.setText(tr('Finish Form'))
    finish.setAutoDefault(False)
    form.addRow(buttons)
    candidate=None
    preview=None
    pick_keys=pick_points=()
    face_picker=None
    prior_face=latest_face=None
    pointer=None
    last_valid=None
    rejected=None

    def intact(after=False):
        return (owner.action_manager is manager and manager.parametric_graph is original and manager.current_part is part
                and manager.active_component_occurrence is None and manager.document_units==unit
                and (original is None or original.to_data()==before)
                and getattr(getattr(owner,'documents',None),'current',None) is document
                and (not after or owner._direct_model_allowed()))

    def arguments():
        value=deepcopy(args)
        value['origin']=[field.value()*scale for field in origin]
        value['size']=[field.value()*scale for field in size]
        return value

    def clear():
        for name in (*_ACTORS,*_DIAGNOSTICS):
            plotter.remove_actor(name,render=False)

    def populate(keep=False):
        chart=shared_box_chart(args)
        face_chart=shared_face_chart(chart,face.currentIndex())
        j,i=(row.currentIndex(),point.currentIndex()) if keep else (0,0)
        with QtCore.QSignalBlocker(row),QtCore.QSignalBlocker(point):
            row.clear()
            row.addItems([str(k+1) for k in range(len(face_chart.control_rows))])
            row.setCurrentIndex(max(0,min(j,row.count()-1)))
            point.clear()
            point.addItems([str(k+1) for k in range(len(face_chart.control_rows[0]))])
            point.setCurrentIndex(max(0,min(i,point.count()-1)))

    def draw_review(review,*,failed):
        for name in _DIAGNOSTICS:
            plotter.remove_actor(name,render=False)
        if review.witnesses:
            vertices=np.asarray([point for edge in review.witnesses
                                 for point in (edge.first_point,edge.second_point)],dtype=float)
            links=np.asarray([(2,2*i,2*i+1) for i in range(len(review.witnesses))],dtype=np.int64).ravel()
            style=dict(color='#f26355' if failed else '#e8b44e',lighting=False,pickable=False,
                       reset_camera=False,render=False)
            plotter.add_mesh(PolyData(vertices),name=_DIAGNOSTICS[0],point_size=13.,**style)
            plotter.add_mesh(PolyData(vertices,lines=links),name=_DIAGNOSTICS[1],line_width=4.,**style)
        x,y,z=review.component_bounds
        message=('Weighted cage derivative bounds: X {x:.3f}, Y {y:.3f}, Z {z:.3f}; limit 0.850. {state}'
                 if review.metric is not None else
                 'Shared cage derivative bounds: X {x:.3f}, Y {y:.3f}, Z {z:.3f}; limit 0.850. {state}')
        status.setText(tr(message).format(
            x=x,y=y,z=z,state=tr('Rejected proposal shown in red.' if failed else 'Current certified cage.')))
        manager.refresh_camera_clipping()
        plotter.render()

    def report_error(error):
        nonlocal rejected
        if isinstance(error,SharedCageFoldError):
            rejected=error
            repair.setEnabled(last_valid is not None)
            weighted.setEnabled(not any(key in error.proposal for key in (SHARED_CREASE_CAGE,SHARED_PARALLEL_CREASES,SHARED_CROSSED_CREASES,SHARED_LOCAL_CREASE,SHARED_PAIRED_LOCAL_CREASES,SHARED_EXTENDED_CAGE)))
            relax.setEnabled(True)
            draw_review(error.review,failed=True)
        else:
            rejected=None
            repair.setEnabled(False)
            weighted.setEnabled(False)
            for name in _DIAGNOSTICS:plotter.remove_actor(name,render=False)
            status.setText(tr(str(error)))

    def loop_insertion_options():
        direction=loop_direction.currentData()
        return dict(directions=(direction,) if direction else (-1,1),
                    exact=insertion_mode.currentData()=='exact',
                    fraction=loop_location.value()/100. if loop_custom.isChecked() else None)

    def crease_choice_index(key):
        return next((index for index in range(crease_choice.count()) if crease_choice.itemData(index)==key),-1)

    def draw_crease_traces(edges,name,color):
        points,lines=[],[]
        for edge in edges:
            begin=len(points)
            points.extend(tuple(edge.position_at(i/24.)) for i in range(25))
            lines.extend((25,*range(begin,begin+25)))
        plotter.add_mesh(PolyData(np.asarray(points),lines=np.asarray(lines,dtype=np.int64)),
                         name=name,color=color,line_width=4.,lighting=False,pickable=False,
                         reset_camera=False,render=False)

    def draw_local_carrier(*_,chart=None,render=True):
        plotter.remove_actor(_LOCAL_CARRIER_PREVIEW,render=False)
        choice=local_crease_choice.currentData()
        if choice is not None and local_crease.isEnabled() and intact():
            try:
                current=chart if chart is not None else shared_box_chart(arguments())
                axis,at=shared_loop_crease_location(current,face.currentIndex(),row.currentIndex(),
                                                     point.currentIndex(),mode.currentData())
                carrier,basis=choice
                existing=shared_local_crease_records(arguments())
                knots=local_carrier_knots(current,existing[0] if existing else None,axis,carrier)
                region={'hinge':{'axis':axis,'at':at},'carrier_axis':carrier,'carrier_knots':knots,'basis':basis}
                traces=native_shared_local_crease_edges(current,region)
            except (ValueError,RuntimeError) as error:
                local_crease.setEnabled(False)
                local_crease.setToolTip(tr(str(error)))
            else:
                draw_crease_traces(traces,_LOCAL_CARRIER_PREVIEW,'#53d5de')
        if render:
            plotter.render()

    def update_uncrease(*_, chart=None, render=True):
        nonlocal strength_target
        data=crease_choice.currentData()
        plotter.remove_actor(_CREASE_TARGET,render=False)
        current=arguments()
        locals_=shared_local_crease_records(current)
        local=next((record for record in locals_
                    if (record['hinge']['axis'],record['hinge']['at'])==data),None)
        local_strength.setVisible(bool(locals_));retune.setVisible(bool(locals_))
        can_retune=intact() and local is not None
        local_strength.setEnabled(can_retune);retune.setEnabled(can_retune)
        target=data if can_retune else None
        if strength_target!=target and target is not None:
            local_strength.setValue(local['hinge']['strength']*100.)
        strength_target=target
        uncrease.setText(tr('Remove local crease' if locals_ else 'Remove shared loop crease'))
        uncrease.setEnabled(intact() and data is not None)
        if local is not None:
            uncrease.setToolTip(tr('Remove only the bounded local crease.'))
        elif data is not None:
            axis,station=data
            uncrease.setToolTip(tr('Remove the recorded crease on {axis} at {station}.').format(
                axis='XYZ'[axis],station=f'{station:.6g}'))
        elif crease_choice.count()>1:
            uncrease.setToolTip(tr('Select one recorded crease loop to remove.'))
        else:
            uncrease.setToolTip(tr('No shared crease to remove.'))
        if uncrease.isEnabled() and (local is not None or not crease_choice.isHidden()):
            try:
                faces=chart if chart is not None else shared_box_chart(current)
                edges=(native_shared_local_crease_edges(faces,local) if local is not None
                       else native_shared_crease_edges(faces,*data))
            except (ValueError,RuntimeError) as error:
                uncrease.setEnabled(False)
                local_strength.setEnabled(False);retune.setEnabled(False)
                uncrease.setToolTip(tr(str(error)))
            else:
                draw_crease_traces(edges,_CREASE_TARGET,'#ffe882')
        if render:
            plotter.render()

    def set_local_crease_choices(items,previous):
        with QtCore.QSignalBlocker(local_crease_choice):
            local_crease_choice.clear()
            for axis,index,(low,high) in items:
                label=tr('{axis} strip: {low}% to {high}%').format(
                    axis='XYZ'[axis],low=f'{low*100.:.1f}',high=f'{high*100.:.1f}')
                local_crease_choice.addItem(label,(axis,index))
            selected=next((i for i in range(local_crease_choice.count())
                           if local_crease_choice.itemData(i)==previous),-1)
            if items:
                local_crease_choice.setCurrentIndex(max(0,selected))
        local_crease_choice.setEnabled(bool(items))
        local_crease.setEnabled(bool(items))
        local_crease.setToolTip(tr('The sharp line stops at both strip boundaries.' if items else
                                   'Choose an interior loop and refine the transverse cage to make a bounded strip.'))

    def refresh(*_):
        nonlocal preview,pick_keys,pick_points,face_picker,last_valid,rejected
        clear()
        rejected=None
        repair.setEnabled(False)
        weighted.setEnabled(False)
        relax.setEnabled(False)
        pick_keys=pick_points=()
        face_picker=None
        preview=None
        finish.setEnabled(False);transform.setEnabled(False);move.setEnabled(False);insert.setEnabled(False)
        remove.setEnabled(False);cell.setEnabled(False);slide.setEnabled(False);extend.setEnabled(False)
        loop_insert.setEnabled(False);slide_loop.setEnabled(False);crease.setEnabled(False);uncrease.setEnabled(False)
        local_strength.setEnabled(False);retune.setEnabled(False)
        previous_local=local_crease_choice.currentData()
        set_local_crease_choices((),previous_local)
        select_loop=tr('Double-click a cage edge to choose its closed loop.')
        loop_insert.setToolTip(select_loop);crease.setToolTip(select_loop)
        slide_loop.setToolTip(tr('Choose one cage edge or double-click it to select a loop.'))
        try:
            if not intact():
                raise ValueError('The model changed while editing the surface.')
            proposal=arguments()
            chart=shared_box_chart(proposal)
            preview=build_shared_form_box(proposal)
            last_valid=deepcopy(proposal)
            creases=shared_crease_records(proposal)
            locals_=shared_local_crease_records(proposal)
            choices=creases or tuple(record['hinge'] for record in locals_)
            previous_crease=crease_choice.currentData()
            with QtCore.QSignalBlocker(crease_choice):
                crease_choice.clear()
                crease_choice.addItem(tr('Choose a crease loop'),None)
                for record in choices:
                    key=(record['axis'],record['at'])
                    crease_choice.addItem(tr('{axis} at {station}').format(
                        axis='XYZ'[key[0]],station=f'{key[1]:.6g}'),key)
                i=crease_choice_index(previous_crease)
                crease_choice.setCurrentIndex(1 if len(choices)==1 else max(0,i))
            form.labelForField(crease_choice).setVisible(len(choices)>1)
            crease_choice.setVisible(len(choices)>1)
            update_uncrease(chart=chart,render=False)
            relax.setEnabled(any(abs(component)>1.e-12 for values in proposal[SHARED_VOLUME_CAGE] for component in values))
            active=face.currentIndex()
            face_chart=shared_face_chart(chart,active)
            warning=None
            loop=()
            strip=()
            selected_mode=mode.currentData()
            anchor_mode='face' if selected_mode in SHARED_FACE_STRIP_MODES else SHARED_EDGE_LOOP_MODES.get(
                selected_mode,selected_mode)
            try:
                if selected_mode in SHARED_FACE_STRIP_MODES:
                    strip=shared_box_face_strip(chart,active,row.currentIndex(),point.currentIndex(),selected_mode)
                    selection=()
                elif selected_mode in SHARED_EDGE_LOOP_MODES:
                    loop=shared_box_edge_loop(chart,active,row.currentIndex(),point.currentIndex(),selected_mode)
                    selection=()
                else:
                    selection=cage_selection(face_chart,row.currentIndex(),point.currentIndex(),selected_mode)
                transform.setEnabled(True);move.setEnabled(True)
            except ValueError as error:
                selection=((max(row.currentIndex(),0),max(point.currentIndex(),0)),)
                warning=tr(str(error))
            view=display.currentData()
            single_edge=()
            single_mode=selected_mode in ('u_edge','v_edge')
            slide_loop.setText(tr('Slide selected cage edge' if single_mode else 'Slide selected cage loop'))
            if single_mode and len(selection)==2:
                first,last=selection
                single_edge=(face_chart.control_rows[first[0]][first[1]],face_chart.control_rows[last[0]][last[1]])
                try:
                    slide_axis,_,_=shared_single_edge_slide_target(
                        chart,active,row.currentIndex(),point.currentIndex(),selected_mode)
                except ValueError as error:
                    slide_loop.setToolTip(tr(str(error)))
                else:
                    slide_loop.setEnabled(True)
                    slide_loop.setToolTip(tr('Slide only this edge toward the adjacent row on {axis}. Use a signed percentage above.').format(
                        axis='XYZ'[slide_axis]))
            auto_ready=view!='smooth' and (selected_mode=='face' or selected_mode in SHARED_FACE_STRIP_MODES)
            auto_face.setEnabled(auto_ready)
            if auto_ready and auto_face.isChecked():
                face_picker=SharedCageFacePicker(chart)
            if view!='cage':
                plotter.add_mesh(b123d_to_pro_mesh(preview),name=_ACTORS[0],color='#eaae73',opacity=.62,
                                 pickable=False,reset_camera=False,render=False)
            if view!='smooth':
                for side in range(6):
                    selected=side==active
                    chart2=face_chart if selected else shared_face_chart(chart,side)
                    cage,points=_cage_geometry(chart2,None,selection if selected else ())
                    plotter.add_mesh(cage,name=_PREFIX+str(side),color='#57dfea' if selected else '#a87758',
                                     line_width=2. if selected else 1.,lighting=False,
                                     pickable=False,reset_camera=False,render=False)
                    if selected:
                        sites=form_pick_sites(chart2,anchor_mode)
                        if sites:
                            pick_keys,pick_points=zip(*sites,strict=True)
                            plotter.add_mesh(PolyData(np.asarray(pick_points)),name=_ACTORS[2],color='#57dfea',
                                             point_size=8.,lighting=False,pickable=False,reset_camera=False,render=False)
                        if points:
                            plotter.add_mesh(PolyData(np.asarray(points)),name=_ACTORS[1],color='#e8f879',
                                             point_size=11.,lighting=False,pickable=False,reset_camera=False,render=False)
                if single_edge:
                    plotter.add_mesh(PolyData(np.asarray(single_edge),lines=np.asarray((2,0,1),dtype=np.int64)),
                                     name=_SINGLE_EDGE_ACTOR,color='#e8f879',line_width=4.,lighting=False,
                                     pickable=False,reset_camera=False,render=False)
                if loop:
                    size_mm,origin_mm=np.asarray(chart.size),np.asarray(chart.origin)
                    points=np.asarray([chart.points[key]*size_mm+origin_mm for key in loop])
                    links=np.asarray([len(points)+1,*range(len(points)),0],dtype=np.int64)
                    plotter.add_mesh(PolyData(points,lines=links),name=_LOOP_ACTOR,color='#e8f879',
                                     line_width=4.,lighting=False,pickable=False,reset_camera=False,render=False)
                if strip:
                    first, second = strip
                    size_mm,origin_mm=np.asarray(chart.size),np.asarray(chart.origin)
                    points=np.asarray([chart.points[key]*size_mm+origin_mm for key in (*first,*second)])
                    n=len(first)
                    quads=np.asarray([(4,i,(i+1)%n,n+(i+1)%n,n+i) for i in range(n)],dtype=np.int64).ravel()
                    plotter.add_mesh(PolyData(points,faces=quads),name=_STRIP_ACTOR,color='#e8f879',
                                     show_edges=True,edge_color='#e2f28b',line_width=2.,opacity=.55,
                                     lighting=False,pickable=False,reset_camera=False,render=False)
            finish.setEnabled(True)
            chosen_axis=axis.currentData()
            insert.setEnabled(args['spans'][chosen_axis]<MAX_SPANS)
            previous_station=remove_choice.currentData()
            with QtCore.QSignalBlocker(remove_choice):
                remove_choice.clear()
                stations=chart.knots[chosen_axis][4:-4]
                for value in sorted(set(stations)):
                    if stations.count(value)==1:
                        remove_choice.addItem(f'{value:.9g}',value)
                index=remove_choice.findData(previous_station)
                remove_choice.setCurrentIndex(max(0,index))
            remove.setEnabled(remove_choice.count()>0)
            section.setMaximum(args['spans'][chosen_axis]+1)
            slide.setEnabled(True)
            extend.setEnabled(not choices and SHARED_WEIGHTED_CAGE not in args
                              and args['spans'][active//2]+3<=MAX_SPANS
                              and args['size'][active//2]<9999.99)
            face_axes=FACE_AXES[active]
            cell.setEnabled(mode.currentData()=='face' and row.currentIndex()<row.count()-1
                            and point.currentIndex()<point.count()-1
                            and all(args['spans'][a]<MAX_SPANS for a in face_axes))
            message=tr('Six connected faces; the shared 3D cage and enclosed volume are verified.')
            if loop:
                message=tr('Closed cage loop: {count} shared control edges.').format(count=len(loop))
                try:
                    if SHARED_WEIGHTED_CAGE in proposal:
                        raise ValueError('Crease is not available with the weighted cage metric.')
                    if len(choices)>=2 or SHARED_EXTENDED_CAGE in proposal:
                        raise ValueError('A shared Form Box can have at most two creases and no extension.')
                    crease_axis,crease_at=shared_loop_crease_location(
                        chart,active,row.currentIndex(),point.currentIndex(),selected_mode)
                except ValueError as error:
                    crease.setToolTip(tr(str(error)))
                    local_crease.setToolTip(tr(str(error)))
                else:
                    if not locals_:
                        crease.setEnabled(True)
                        crease.setToolTip(tr('Create a sharp closed section on {axis} at {station}.').format(
                            axis='XYZ'[crease_axis],station=f'{crease_at:.6g}'))
                    if not creases:
                        crossing=locals_ and locals_[0]['hinge']['axis']!=crease_axis
                        candidates=(crossed_local_carrier_candidates(chart,locals_[0],crease_axis,crease_at)
                                    if crossing else shared_local_carrier_candidates(chart,crease_axis))
                        if crossing and not candidates:
                            local_crease.setToolTip(tr('Choose an interior crossing of independently supported local creases.'))
                        else:
                            set_local_crease_choices(candidates,previous_local)
                            draw_local_carrier(chart=chart,render=False)
                try:
                    slide_axis,_=shared_loop_slide_target(chart,loop)
                except ValueError as error:
                    slide_loop.setToolTip(tr(str(error)))
                else:
                    slide_loop.setEnabled(True)
                    slide_loop.setToolTip(tr('Slide only the perimeter toward the adjacent loop on {axis}. Use a signed percentage above.').format(
                        axis='XYZ'[slide_axis]))
                try:
                    options=loop_insertion_options()
                    witness=(active,row.currentIndex(),point.currentIndex(),selected_mode)
                    if loop_custom.isChecked() or len(options['directions'])>1:
                        loop_plan=plan_shared_loop_insertion(proposal,*witness,**options)
                        insertion_axis,stations=loop_plan.axis,loop_plan.stations
                    else:
                        loop_plan=None
                        insertion_axis,value,_,_=shared_loop_insertion_station(
                            chart,*witness,options['directions'][0])
                        stations=(value,)
                except (ValueError,RuntimeError) as error:
                    loop_insert.setToolTip(tr(str(error)))
                    if loop_custom.isChecked() or len(options['directions'])>1:
                        message=tr(str(error))
                else:
                    loop_insert.setEnabled(True)
                    locations=', '.join(f'{value:.6g}' for value in stations)
                    loop_tip=tr('Insert shared knots on {axis}: {stations}.').format(
                        axis='XYZ'[insertion_axis],stations=locations)
                    loop_insert.setToolTip(loop_tip)
                    if loop_plan is not None and display.currentData()!='smooth':
                        message=loop_tip
                        points,links=[],[]
                        for ring in loop_plan.preview_rings:
                            start=len(points)
                            points.extend(ring)
                            links.extend((len(ring)+1,*range(start,start+len(ring)),start))
                        plotter.add_mesh(PolyData(np.asarray(points),lines=np.asarray(links,dtype=np.int64)),
                                         name=_LOOP_INSERT_PREVIEW,color='#53d5de',line_width=3.,lighting=False,
                                         pickable=False,reset_camera=False,render=False)
            if strip:
                message=tr('Closed face strip: {count} shared control faces.').format(count=len(strip[0]))
            status.setText(warning or message)
        except (ValueError,RuntimeError) as error:
            preview=None
            clear()
            report_error(error)
        manager.refresh_camera_clipping()
        plotter.render()

    def install_draft(value,*,repopulate=False):
        nonlocal args
        args=value
        for fields,values in ((origin,args['origin']),(size,args['size'])):
            for field,value in zip(fields,values,strict=True):
                with QtCore.QSignalBlocker(field):field.setValue(value/scale)
        for field in spans:
            field.setEnabled(False)
        if repopulate:
            for field,n in zip(spans,args['spans'],strict=True):
                with QtCore.QSignalBlocker(field):
                    field.setValue(n)
            populate(keep=True)
        refresh()

    def transform_request(**options):
        return transform_shared_box_cage(arguments(),face.currentIndex(),row.currentIndex(),point.currentIndex(),
                                          mode.currentData(),**options)

    def edit_selection():
        if not intact() or not transform.isEnabled():
            return
        proposal=_edit_selection(owner,dialog,tr,unit,scale,transform_request)
        if proposal is not None and intact():
            install_draft(proposal)

    def move_selected():
        if not intact() or not move.isEnabled() or not all(item.hasAcceptableInput() for item in offsets):
            return
        for item in offsets:item.interpretText()
        try:
            proposal=transform_request(translation=[item.value()*scale for item in offsets],
                                       rotation_axis='z',degrees=0.,factor=1.)
            install_draft(proposal)
            for item in offsets:item.setValue(0.)
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def insert_station():
        if not intact() or not station.hasAcceptableInput():
            return
        station.interpretText()
        try:
            exact=insertion_mode.currentData()=='exact'
            builder=insert_shared_volume_knot if exact else simple_shared_station
            proposal=builder(arguments(),axis.currentData(),station.value())
            install_draft(proposal,repopulate=True)
            status.setText(tr('Shared cage station inserted. Exact solid preserved.' if exact else
                              'Simple station inserted. The shape may have changed.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def insert_next_to_loop():
        if not intact() or not loop_insert.isEnabled() or (loop_custom.isChecked() and not loop_location.hasAcceptableInput()):
            return
        if loop_custom.isChecked():
            loop_location.interpretText()
        try:
            loop_mode=mode.currentData()
            options=loop_insertion_options()
            chosen=plan_shared_loop_insertion(
                arguments(),face.currentIndex(),row.currentIndex(),point.currentIndex(),loop_mode,**options)
            exact=options['exact']
            install_draft(chosen.parameters,repopulate=True)
            choose_anchor(chosen.anchor,loop_mode)
            status.setText(tr('Shared cage station inserted. Exact solid preserved.' if exact else
                              'Simple station inserted. The shape may have changed.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def remove_station():
        if not intact() or remove_choice.currentData() is None:return
        try:
            proposal=remove_shared_station_exact(arguments(),axis.currentData(),remove_choice.currentData())
            install_draft(proposal,repopulate=True)
            status.setText(tr('Shared cage station removed. Exact solid preserved.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def insert_cell():
        if not intact() or not cell.isEnabled():return
        try:
            proposal,anchor=refine_shared_face_cell(arguments(),face.currentIndex(),row.currentIndex(),point.currentIndex())
            install_draft(proposal,repopulate=True)
            choose_anchor(anchor,'vertex')
            status.setText(tr('Shared cage cell refined. Exact solid preserved.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def slide_slice():
        if not intact() or not slide_fraction.hasAcceptableInput():return
        slide_fraction.interpretText()
        try:
            proposal=slide_shared_volume_slice(arguments(),axis.currentData(),section.value(),slide_fraction.value()/100.)
            install_draft(proposal)
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def slide_selected_cage_edge():
        if not intact() or not slide_loop.isEnabled() or not slide_fraction.hasAcceptableInput():
            return
        slide_fraction.interpretText()
        try:
            selected_mode=mode.currentData()
            single=selected_mode in ('u_edge','v_edge')
            builder=slide_shared_single_edge if single else slide_shared_edge_loop
            proposal=builder(arguments(),face.currentIndex(),row.currentIndex(),point.currentIndex(),
                             selected_mode,slide_fraction.value()/100.)
            install_draft(proposal)
            status.setText(tr('Selected cage edge slid along adjacent topology.' if single else
                              'Selected cage loop slid along adjacent topology.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def crease_loop():
        if not intact() or not crease.isEnabled() or not crease_strength.hasAcceptableInput():
            return
        crease_strength.interpretText()
        try:
            original=arguments()
            side,at_row,at_col,kind=face.currentIndex(),row.currentIndex(),point.currentIndex(),mode.currentData()
            proposal=crease_shared_loop(original,side,at_row,at_col,kind,crease_strength.value()/100.)
            anchor=shared_crease_anchor(original,proposal,side,at_row,at_col,kind)
            install_draft(proposal,repopulate=True)
            choose_anchor(anchor,kind)
            added=next(record for record in shared_crease_records(proposal) if record not in shared_crease_records(original))
            index=crease_choice_index((added['axis'],added['at']))
            if index>=0:
                crease_choice.setCurrentIndex(index)
            status.setText(tr('Sharp shared crease created on four faces.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def crease_local_strip():
        if not intact() or not local_crease.isEnabled() or not crease_strength.hasAcceptableInput():
            return
        crease_strength.interpretText()
        try:
            original=arguments()
            side,at_row,at_col,kind=face.currentIndex(),row.currentIndex(),point.currentIndex(),mode.currentData()
            axis,basis=local_crease_choice.currentData()
            proposal=crease_shared_local_loop(original,side,at_row,at_col,kind,axis,basis,crease_strength.value()/100.)
            records=shared_local_crease_records(proposal)
            record=next(item for item in records if item not in shared_local_crease_records(original))
            hinge=record['hinge']
            anchor=shared_crease_anchor_for_record(original,proposal,side,at_row,at_col,kind,hinge)
            install_draft(proposal,repopulate=True)
            choose_anchor(anchor,kind)
            index=crease_choice_index((hinge['axis'],hinge['at']))
            if index>=0:
                crease_choice.setCurrentIndex(index)
            status.setText(tr('Local crease created. Geometry outside the strip is unchanged.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def retune_local_strip():
        if not intact() or not retune.isEnabled() or not local_strength.hasAcceptableInput():
            return
        local_strength.interpretText()
        chosen=crease_choice.currentData()
        if chosen is None:
            return
        try:
            original=arguments()
            proposal=retune_shared_local_crease(original,local_strength.value()/100.,axis=chosen[0],at=chosen[1])
            if proposal is original:
                return
            install_draft(proposal)
            status.setText(tr('Local crease strength changed. The other geometry is retained outside this strip.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def remove_crease_loop():
        if not intact() or not uncrease.isEnabled():
            return
        try:
            original=arguments()
            chosen=crease_choice.currentData()
            if chosen is None:
                return
            if shared_local_crease_records(original):
                proposal=uncrease_shared_local_loop(original,axis=chosen[0],at=chosen[1])
                install_draft(proposal,repopulate=True)
                status.setText(tr('Local crease removed without changing the surrounding cage.'))
                return
            proposal=uncrease_shared_loop(original,axis=chosen[0],at=chosen[1])
            side,at_row,at_col,kind=face.currentIndex(),row.currentIndex(),point.currentIndex(),mode.currentData()
            anchor=uncreased_loop_anchor(original,proposal,side,at_row,at_col,kind)
            install_draft(proposal,repopulate=True)
            if anchor is not None:
                choose_anchor(anchor,kind)
            status.setText(tr('Selected crease removed; the other crease is unchanged.' if shared_crease_records(proposal)
                              else 'Shared crease removed. Smooth cage geometry recovered.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def extend_face():
        if not intact() or not extend.isEnabled() or not extension.hasAcceptableInput():return
        extension.interpretText()
        try:
            proposal=extend_shared_box_face(arguments(),face.currentIndex(),extension.value()*scale)
            install_draft(proposal,repopulate=True)
            status.setText(tr('Shared face extended tangentially. The original volume is preserved.'))
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def diagnose_cage():
        if not intact():return
        if rejected is not None:
            draw_review(rejected.review,failed=True)
            return
        try:
            draw_review(shared_box_review(arguments()),failed=False)
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def reduce_movement():
        if not intact() or rejected is None or last_valid is None:return
        try:
            proposal,fraction=repair_shared_movement(last_valid,rejected.proposal)
            install_draft(proposal,repopulate=True)
            status.setText(tr('Repaired movement: retained {percent:.1f}% of the requested move.').format(
                percent=100.*fraction))
        except (ValueError,RuntimeError) as error:
            # Keep the diagnostic evidence and available alternate repair.
            status.setText(tr(str(error)))

    def verify_weighted():
        if not intact() or rejected is None:
            return
        try:
            proposal=verify_weighted_shared_cage(rejected.proposal)
            build_shared_form_box(proposal)
            install_draft(proposal,repopulate=True)
            if preview is not None:
                status.setText(tr('Weighted cage verified. All requested offsets retained in preview.'))
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)))

    def relax_cage():
        if not intact():return
        try:
            source=rejected.proposal if rejected is not None else arguments()
            proposal,fraction=relax_shared_cage(source)
            install_draft(proposal,repopulate=True)
            status.setText(tr('Relaxed cage: retained {percent:.1f}% of the offsets.').format(percent=100.*fraction))
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)))

    def reset_counts(*_):
        nonlocal args
        args=shared_box_arguments(spans=[item.value() for item in spans])
        populate(keep=True)
        refresh()

    def interrupt_pointer():
        if pointer is not None:
            pointer.interrupt()

    def change_face(*_):
        nonlocal prior_face,latest_face
        interrupt_pointer()
        prior_face=latest_face=None
        populate()
        refresh()

    def change_pick_mode(*_):
        nonlocal prior_face,latest_face
        interrupt_pointer()
        prior_face=latest_face=None
        refresh()

    def change_display(*_):
        interrupt_pointer()
        refresh()

    def choose_anchor(anchor,selected_mode=None):
        if selected_mode is not None:
            with QtCore.QSignalBlocker(mode):mode.setCurrentIndex(mode.findData(selected_mode))
        with QtCore.QSignalBlocker(row),QtCore.QSignalBlocker(point):
            row.setCurrentIndex(anchor[0]);point.setCurrentIndex(anchor[1])
        refresh()

    def picked(position):
        panel=getattr(owner,'panel_inputs',None)
        if not pick_points or not intact() or getattr(panel,'active_dialog',None) is not dialog:
            return None
        index=visible_control_pole(plotter,position,pick_points,_NORMALS[face.currentIndex()])
        return None if index is None else pick_keys[index]

    def ray_cell(position):
        if (face_picker is None or not intact() or getattr(owner.panel_inputs,'active_dialog',None) is not dialog
                or not plotter.rect().contains(position.toPoint())):
            return None
        ray=viewport_ray(plotter,(position.x(),position.y()))
        hit=face_picker.pick(*ray) if ray is not None else None
        return hit if hit is not None and project(plotter,hit.position) is not None else None

    def activate_side(side, *, keep_pair=False):
        nonlocal prior_face,latest_face
        if face.currentIndex()!=side:
            if not keep_pair:
                prior_face=latest_face=None
            with QtCore.QSignalBlocker(face):
                face.setCurrentIndex(side)
            populate()

    def picked_cell(position):
        if face_picker is None:
            anchor=picked(position)
            return None if anchor is None else (face.currentIndex(),*anchor)
        hit=ray_cell(position)
        return None if hit is None else (hit.side,hit.row,hit.col)

    def click(position):
        nonlocal prior_face,latest_face
        hit=picked_cell(position)
        if hit is None:
            prior_face=latest_face=None
            return
        selected_mode=mode.currentData()
        activate_side(hit[0],keep_pair=selected_mode=='face')
        if selected_mode=='face' and latest_face!=hit:
            prior_face,latest_face=latest_face,hit
        choose_anchor(hit[1:])

    def double_click(position):
        nonlocal prior_face,latest_face
        hit=picked_cell(position)
        if hit is None:
            return False
        if mode.currentData() in ('u_edge','v_edge'):
            choose_anchor(hit[1:],'u_loop' if mode.currentData()=='u_edge' else 'v_loop')
            return True
        if mode.currentData()=='face':
            first=prior_face if latest_face==hit else latest_face
            strip=shared_adjacent_face_strip(shared_box_chart(arguments()),first,hit)
            if strip is not None:
                prior_face=latest_face=None
                activate_side(hit[0])
                choose_anchor(hit[1:],strip)
                return True
        return False

    def _begin_pointer(position, *, extension=False):
        selected_mode=mode.currentData()
        if extension:
            if selected_mode!='face':
                return None
        elif selected_mode not in ('vertex','u_edge','v_edge','face','u_row','v_col',
                                   'faces_u','faces_v',*SHARED_EDGE_LOOP_MODES,*SHARED_FACE_STRIP_MODES):
            return None
        if face_picker is not None:
            hit=ray_cell(position)
            if hit is None:
                return None
            side,anchor,world=hit.side,(hit.row,hit.col),hit.position
        else:
            anchor=picked(position)
            if anchor is None:
                return None
            side=face.currentIndex()
            world=pick_points[pick_keys.index(anchor)]
        source=arguments()
        if extension and (source['spans'][side//2]+3>MAX_SPANS or source['size'][side//2]>=9999.99):
            status.setText(tr('Choose a positive extension within the shared cage span and size limits.'))
            return None
        try:
            drag=BezierZDrag(plotter,position,world,min(source['size'])/4.,_NORMALS[side])
        except ValueError as error:
            status.setText(tr(str(error)))
            return None
        activate_side(side)
        choose_anchor(anchor)
        if extension:
            status.setText(tr('Drag outward to preview a tangent continuation. Esc cancels the gesture.'))
        return _SharedDrag(drag,source,side,anchor,selected_mode,extension)

    def begin_drag(position):
        return _begin_pointer(position)

    def begin_extension_drag(position):
        return _begin_pointer(position,extension=True)

    def drag_move(state,position):
        delta=state.drag.delta(position)
        if (delta is None or not intact() or face.currentIndex()!=state.side or mode.currentData()!=state.mode):
            return
        try:
            if state.extension:
                distance=round(delta/scale,6)*scale
                proposal=state.source if distance<.01 else extend_shared_box_face(state.source,state.side,distance)
                if proposal!=arguments():
                    install_draft(proposal,repopulate=True)
                if distance>=.01 and preview is not None:
                    status.setText(tr('Continuation preview: {distance} {unit}.').format(
                        distance=f'{distance/scale:.6g}',unit=tr(unit)))
            else:
                proposal=(state.source if abs(delta)<1.e-9 else transform_shared_box_cage(
                    state.source,state.side,*state.anchor,state.mode,
                    translation=tuple(delta*x for x in _NORMALS[state.side]),rotation_axis='z',degrees=0.,factor=1.))
                if proposal!=arguments():
                    install_draft(proposal)
        except (ValueError,RuntimeError) as error:
            # Preview is recalculated from the press snapshot, never from an
            # earlier mouse frame. An invalid final position must not apply
            # the last valid fraction without the user's approval.
            if arguments()!=state.source:
                install_draft(state.source,repopulate=state.extension)
            report_error(error)

    def undo_drag(state):
        if intact() and arguments()!=state.source:
            install_draft(state.source,repopulate=state.extension)

    def accept():
        nonlocal candidate
        if not intact() or (pointer is not None and pointer.drag is not None):return
        for field in (*origin,*size,*spans):
            if not field.hasAcceptableInput():
                status.setText(tr('Enter valid control coordinates.'))
                return
            field.interpretText()
        refresh()
        if preview is None:return
        proposal=arguments()
        step=(Feature.create(tr('Shared Cage Form Box'),FORM_BOX_KIND,proposal,source) if editing is None
              else replace(editing,parameters=proposal))
        try:
            next_graph=(finish_new_shared_form(graph,step,result_name=tr('Finished Form Box Solid'))
                        if editing is None else graph.replacing(step))
            if step.id not in next_graph.results or next_graph.blocked.keys()-graph.blocked.keys():
                raise ValueError('A dependent feature would be unavailable.')
            candidate=next_graph
            dialog.accept()
        except (ValueError,RuntimeError) as error:
            report_error(error)

    for item in (*origin,*size):item.valueChanged.connect(refresh)
    for item in spans:item.valueChanged.connect(reset_counts)
    face.currentIndexChanged.connect(change_face)
    row.currentIndexChanged.connect(refresh);point.currentIndexChanged.connect(refresh)
    mode.currentIndexChanged.connect(change_pick_mode);display.currentIndexChanged.connect(change_display)
    auto_face.toggled.connect(change_pick_mode)
    axis.currentIndexChanged.connect(refresh)
    loop_direction.currentIndexChanged.connect(refresh);loop_insert.clicked.connect(insert_next_to_loop)
    loop_custom.toggled.connect(loop_location.setEnabled);loop_custom.toggled.connect(refresh)
    loop_location.valueChanged.connect(refresh);insertion_mode.currentIndexChanged.connect(refresh)
    transform.clicked.connect(edit_selection);move.clicked.connect(move_selected);insert.clicked.connect(insert_station)
    remove.clicked.connect(remove_station);cell.clicked.connect(insert_cell);slide.clicked.connect(slide_slice)
    slide_loop.clicked.connect(slide_selected_cage_edge);crease.clicked.connect(crease_loop)
    local_crease.clicked.connect(crease_local_strip)
    local_crease_choice.currentIndexChanged.connect(draw_local_carrier)
    uncrease.clicked.connect(remove_crease_loop)
    retune.clicked.connect(retune_local_strip)
    crease_choice.currentIndexChanged.connect(update_uncrease)
    extend.clicked.connect(extend_face)
    diagnose.clicked.connect(diagnose_cage)
    repair.clicked.connect(reduce_movement)
    weighted.clicked.connect(verify_weighted)
    relax.clicked.connect(relax_cage)
    buttons.accepted.connect(accept);buttons.rejected.connect(dialog.reject)
    populate()
    keys=FormDisplayShortcuts(owner,dialog,display.setCurrentIndex)
    try:
        if isinstance(plotter,QtWidgets.QWidget) and getattr(owner,'panel_inputs',None) is not None:
            pointer=BezierControlPick(plotter,getattr(owner,'mouse_navigation',None),click,begin_drag,drag_move,
                                      undo_drag,on_double_click=double_click,
                                      alternate_drag_modifier=QtCore.Qt.AltModifier,
                                      alternate_begin_drag=begin_extension_drag)
        actor=plotter.actors.get('main_part')
        if old_body is not None and actor is not None and actor.GetVisibility():
            if not old_body.prepare_display(actor,(target_index,)):
                owner.report_status(tr('The original Form Box body cannot be isolated for preview.'))
                return False
            old_body.actors['moving'].SetVisibility(False)
        refresh()
        approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        keys.close()
        if pointer is not None:pointer.close()
        clear()
        if old_body is not None:old_body.close(refresh_clipping=False)
        manager.refresh_camera_clipping();plotter.render()
        dialog.deleteLater()
    if not approved or candidate is None or not intact(after=True) or candidate.to_data()==graph.to_data():
        return False
    try:
        if manager.install_parametric_graph(candidate,preserve_camera=part is not None,
                                            initial_undo=graph if original is None else None) is False:
            return False
    except (ValueError,RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    tabs=getattr(owner,'tool_tabs',None)
    if tabs is not None and tabs.currentWidget() is owner.tool_tabs_widgets.get('form'):
        owner.leave_form_workspace()
    owner.report_status(tr('Finished as an ordinary solid. The editable Form Box was kept.' if editing is None
                           else 'Shared Cage Form Box saved as an editable solid.'))
    return True
