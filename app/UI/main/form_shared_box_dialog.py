"""Transactional native shared-volume Form Box cage editor."""
from copy import deepcopy
from dataclasses import replace
import math

import numpy as np
from pyvista import PolyData
from PySide6 import QtCore,QtWidgets

from UI.main.bezier_control_pick import BezierControlPick,visible_control_pole
from UI.main.bezier_z_drag import BezierZDrag
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_plane_dialog import _cage_geometry,_edit_selection
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import FORM_BOX_KIND,FACE_LABELS,FORM_BOX_AXIS_KNOTS,FACE_AXES
from UI.model.form_plane import MAX_SPANS,cage_selection,form_pick_sites,adjacent_face_strip
from UI.model.shared_box_topology import (simple_shared_station,remove_shared_station_exact,
                                          slide_shared_volume_slice,refine_shared_face_cell,extend_shared_box_face)
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SharedCageFoldError,shared_box_review,build_shared_form_box,convert_box_to_shared,insert_shared_volume_knot,
    shared_box_arguments,shared_box_chart,shared_face_chart,transform_shared_box_cage,
)


from UI.model.shared_box_repair import repair_shared_movement,relax_shared_cage

_PREFIX='shared-form-box-'
_ACTORS=(_PREFIX+'preview',_PREFIX+'selected',_PREFIX+'sites',*(_PREFIX+str(i) for i in range(6)))
_DIAGNOSTICS=(_PREFIX+'diagnostic-poles',_PREFIX+'diagnostic-links')
_NORMALS=((-1.,0.,0.),(1.,0.,0.),(0.,-1.,0.),(0.,1.,0.),(0.,0.,-1.),(0.,0.,1.))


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
        name=f'body:{editing.id}'
        names=graph.body_names.get(graph.latest_solid_id,())
        made=graph.results.get(editing.id)
        if names.count(name)!=1 or made is None or part is None:
            owner.report_status(tr('The original Form Box body is unavailable at the current Timeline step.'))
            return False
        target_index=names.index(name)
        if not part.solids()[target_index].is_same(made.solids()[-1]):
            owner.report_status(tr('Roll the Timeline back before editing a Form Box changed by a later operation.'))
            return False
    plotter=manager.plotter
    dialog=QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sharedFormBoxTool')
    dialog.setWindowTitle(tr('Shared Cage Form Box…'))
    form=QtWidgets.QFormLayout(dialog)
    instructions=QtWidgets.QLabel(tr(
        'One shared 3D cage connects all six faces. Moving an edge or corner changes every incident face. '
        'The exact solid is checked for fold-free volume before Finish Form.'))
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
                      ('faces_v','V Face Strip')):
        mode.addItem(tr(label),key)
    form.addRow(tr('Selection'),mode)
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
    relax=QtWidgets.QPushButton(tr('Relax shared cage offsets…'))
    relax.setObjectName('sharedFormRelax')
    relax.setToolTip(tr('Explicitly reduce all offsets toward the reference box while retaining its topology.'))
    form.addRow(diagnose)
    form.addRow(repair)
    form.addRow(relax)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    finish=buttons.button(QtWidgets.QDialogButtonBox.Ok)
    finish.setText(tr('Finish Form'))
    finish.setAutoDefault(False)
    form.addRow(buttons)
    candidate=None
    preview=None
    pick_keys=pick_points=()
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
        status.setText(tr('Shared cage derivative bounds: X {x:.3f}, Y {y:.3f}, Z {z:.3f}; limit 0.850. {state}').format(
            x=x,y=y,z=z,state=tr('Rejected proposal shown in red.' if failed else 'Current certified cage.')))
        manager.refresh_camera_clipping()
        plotter.render()

    def report_error(error):
        nonlocal rejected
        if isinstance(error,SharedCageFoldError):
            rejected=error
            repair.setEnabled(last_valid is not None)
            relax.setEnabled(True)
            draw_review(error.review,failed=True)
        else:
            rejected=None
            repair.setEnabled(False)
            for name in _DIAGNOSTICS:plotter.remove_actor(name,render=False)
            status.setText(tr(str(error)))

    def refresh(*_):
        nonlocal preview,pick_keys,pick_points,last_valid,rejected
        clear()
        rejected=None
        repair.setEnabled(False)
        relax.setEnabled(False)
        pick_keys=pick_points=()
        preview=None
        finish.setEnabled(False);transform.setEnabled(False);move.setEnabled(False);insert.setEnabled(False)
        remove.setEnabled(False);cell.setEnabled(False);slide.setEnabled(False);extend.setEnabled(False)
        try:
            if not intact():
                raise ValueError('The model changed while editing the surface.')
            proposal=arguments()
            chart=shared_box_chart(proposal)
            preview=build_shared_form_box(proposal)
            last_valid=deepcopy(proposal)
            relax.setEnabled(any(abs(component)>1.e-12 for values in proposal[SHARED_VOLUME_CAGE] for component in values))
            active=face.currentIndex()
            face_chart=shared_face_chart(chart,active)
            warning=None
            try:
                selection=cage_selection(face_chart,row.currentIndex(),point.currentIndex(),mode.currentData())
                transform.setEnabled(True);move.setEnabled(True)
            except ValueError as error:
                selection=((max(row.currentIndex(),0),max(point.currentIndex(),0)),)
                warning=tr(str(error))
            view=display.currentData()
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
                        sites=form_pick_sites(chart2,mode.currentData())
                        if sites:
                            pick_keys,pick_points=zip(*sites,strict=True)
                            plotter.add_mesh(PolyData(np.asarray(pick_points)),name=_ACTORS[2],color='#57dfea',
                                             point_size=8.,lighting=False,pickable=False,reset_camera=False,render=False)
                        plotter.add_mesh(PolyData(np.asarray(points)),name=_ACTORS[1],color='#e8f879',
                                         point_size=11.,lighting=False,pickable=False,reset_camera=False,render=False)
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
            extend.setEnabled(args['spans'][active//2]+3<=MAX_SPANS and args['size'][active//2]<9999.99)
            face_axes=FACE_AXES[active]
            cell.setEnabled(mode.currentData()=='face' and row.currentIndex()<row.count()-1
                            and point.currentIndex()<point.count()-1
                            and all(args['spans'][a]<MAX_SPANS for a in face_axes))
            status.setText(warning or tr('Six connected faces; the shared 3D cage and enclosed volume are verified.'))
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

    def change_face(*_):
        nonlocal prior_face,latest_face
        prior_face=latest_face=None
        populate()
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

    def click(position):
        nonlocal prior_face,latest_face
        anchor=picked(position)
        if anchor is not None:
            if mode.currentData()=='face' and latest_face!=anchor:
                prior_face,latest_face=latest_face,anchor
            choose_anchor(anchor)

    def double_click(position):
        anchor=picked(position)
        if anchor is None:return False
        if mode.currentData() in ('u_edge','v_edge'):
            choose_anchor(anchor,'u_row' if mode.currentData()=='u_edge' else 'v_col')
            return True
        if mode.currentData()=='face':
            first=prior_face if latest_face==anchor else latest_face
            strip=adjacent_face_strip(first,anchor)
            if strip is not None:
                choose_anchor(anchor,strip)
                return True
        return False

    def begin_drag(position):
        anchor=picked(position)
        if anchor is None or mode.currentData()!='vertex':
            return None
        index=pick_keys.index(anchor)
        side=face.currentIndex()
        try:
            drag=BezierZDrag(plotter,position,pick_points[index],min(args['size'])/4.,_NORMALS[side])
        except ValueError as error:
            status.setText(tr(str(error)))
            return None
        choose_anchor(anchor)
        return drag,arguments(),side,anchor

    def begin_extension_drag(position):
        anchor=picked(position)
        if anchor is None or mode.currentData()!='face' or not extend.isEnabled():
            return None
        index=pick_keys.index(anchor)
        side=face.currentIndex()
        try:
            drag=BezierZDrag(plotter,position,pick_points[index],min(args['size'])/4.,_NORMALS[side])
        except ValueError as error:
            status.setText(tr(str(error)))
            return None
        return drag,arguments(),side,anchor,'extension'

    def drag_move(state,position):
        drag,before,side,anchor=state[:4]
        delta=drag.delta(position)
        if delta is None or not intact() or face.currentIndex()!=side:
            return
        try:
            if len(state)>4:
                distance=round(delta/scale,6)*scale
                proposal=before if distance<.01 else extend_shared_box_face(before,side,distance)
                install_draft(proposal,repopulate=True)
            else:
                proposal=transform_shared_box_cage(before,side,*anchor,'vertex',
                    translation=tuple(delta*x for x in _NORMALS[side]),rotation_axis='z',degrees=0.,factor=1.)
                install_draft(proposal)
        except (ValueError,RuntimeError) as error:
            report_error(error)

    def undo_drag(state):
        if intact():install_draft(state[1],repopulate=len(state)>4)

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
            next_graph=graph.inserting(len(graph.features),[step]) if editing is None else graph.replacing(step)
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
    mode.currentIndexChanged.connect(refresh);display.currentIndexChanged.connect(refresh)
    axis.currentIndexChanged.connect(refresh)
    transform.clicked.connect(edit_selection);move.clicked.connect(move_selected);insert.clicked.connect(insert_station)
    remove.clicked.connect(remove_station);cell.clicked.connect(insert_cell);slide.clicked.connect(slide_slice)
    extend.clicked.connect(extend_face)
    diagnose.clicked.connect(diagnose_cage)
    repair.clicked.connect(reduce_movement)
    relax.clicked.connect(relax_cage)
    buttons.accepted.connect(accept);buttons.rejected.connect(dialog.reject)
    populate()
    keys=FormDisplayShortcuts(owner,dialog,display.setCurrentIndex)
    try:
        if isinstance(plotter,QtWidgets.QWidget) and getattr(owner,'panel_inputs',None) is not None:
            pointer=BezierControlPick(plotter,getattr(owner,'mouse_navigation',None),click,begin_drag,drag_move,
                                      undo_drag,on_double_click=double_click)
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
    manager.install_parametric_graph(candidate,preserve_camera=part is not None,
                                     initial_undo=graph if original is None else None)
    owner.report_status(tr('Shared Cage Form Box saved as an editable solid.'))
    return True
