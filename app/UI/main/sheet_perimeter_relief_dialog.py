"""Docked perimeter relief editor with four independent bends and corner cuts."""
from dataclasses import replace

from PySide6 import QtCore,QtWidgets

from UI.main.external_component_commands import _document_context
from UI.main.move_display_preview import MoveDisplayPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS,length_expression
from UI.model.feature_graph import Feature,RebuildError
from UI.model.sheet_corner_relief import SHEET_CORNER_RELIEF_KIND
from UI.model.sheet_edge_flange import has_base_cutouts
from UI.model.sheet_perimeter_relief import CORNERS,SIDES,PERIMETER_RELIEF,perimeter_relief_parameters


def open_sheet_perimeter_relief(owner,*,edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager=owner.action_manager
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    pin=_document_context(owner)
    graph=pin[1]
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Corner Relief needs the active flat Base Flange.'))
        return False
    editing=graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind!=SHEET_CORNER_RELIEF_KIND
                                or editing.suppressed or PERIMETER_RELIEF not in editing.parameters):
        return False
    prefix=graph.before(editing.id) if editing else graph
    base=prefix.feature_step(prefix.latest_solid_id)
    if base is None or base.kind!='sheet_base_flange' or (editing is not None and editing.input_id!=base.id):
        owner.report_status(tr('Corner Relief needs the active flat Base Flange.'))
        return False
    snapshot=graph.to_data()
    unit=manager.document_units
    scale=LENGTH_UNITS[unit]
    target_id=prefix.body_names[base.id][-1]
    settings=editing.parameters[PERIMETER_RELIEF] if editing else {
        'corners':{name:{'shape':'rectangle','x':2.,'y':2.} for name in CORNERS},
        'bends':{name:{'radius':base.parameters['rule'].get('bend_radius',1.),'angle':90.,
                       'length':8.,'direction':'positive'} for name in SIDES},
    }
    dialog=QtWidgets.QDialog(owner.window)
    dialog.setObjectName('sheetPerimeterRelief')
    dialog.setProperty('anchorUnderCube',True)
    dialog.setWindowTitle(tr('Four-sided Perimeter Relief…'))
    layout=QtWidgets.QVBoxLayout(dialog)
    instructions=QtWidgets.QLabel(tr(
        'Set the four corner cutouts and the four independent bend returns. '
        'The developed blank contains one connected cut outline and all four bend guides.'))
    instructions.setWordWrap(True)
    layout.addWidget(instructions)
    group=QtWidgets.QTabWidget()
    group.setObjectName('perimeterSettings')
    layout.addWidget(group)
    corners,bends={},{}
    edits,combos=[],[]

    def field(form,label,name,value,factor):
        try:
            displayed=f'{float(value)/factor:.12g}'
        except (ValueError,TypeError):
            displayed=str(value)
        item=QtWidgets.QLineEdit(displayed)
        item.setObjectName(name)
        item.setMaxLength(256)
        form.addRow(label,item)
        edits.append(item)
        return item,value,displayed

    def choice(form,label,name,values,current):
        item=QtWidgets.QComboBox()
        item.setObjectName(name)
        for key,text in values:
            item.addItem(tr(text),key)
        item.setCurrentIndex(item.findData(current))
        form.addRow(tr(label),item)
        combos.append(item)
        return item

    corner_tabs=QtWidgets.QTabWidget()
    corner_tabs.setObjectName('perimeterCorners')
    group.addTab(corner_tabs,tr('Corner cutouts'))
    for i,name in enumerate(CORNERS):
        data=settings['corners'][name]
        panel=QtWidgets.QWidget()
        form=QtWidgets.QFormLayout(panel)
        shape=choice(form,'Cutout shape',f'perimeterCorner{i}Shape',
                     (('rectangle','Rectangular cutout'),('triangle','Triangular cutout'),('round','Round cutout')),
                     data['shape'])
        x=field(form,f'{tr("Cutout size along X")} ({unit})',f'perimeterCorner{i}X',data['x'],scale)
        y=field(form,f'{tr("Cutout size along Y")} ({unit})',f'perimeterCorner{i}Y',data['y'],scale)
        form.labelForField(x[0]).setWordWrap(True)
        def shape_changed(*_,widget=shape,y_field=y[0]):
            y_field.setEnabled(widget.currentData()!='round')
        shape.currentIndexChanged.connect(shape_changed)
        shape_changed()
        corners[name]=shape,x,y
        corner_tabs.addTab(panel,name.replace('/',' / '))

    bend_tabs=QtWidgets.QTabWidget()
    bend_tabs.setObjectName('perimeterBends')
    group.addTab(bend_tabs,tr('Perimeter bends'))
    for i,name in enumerate(SIDES):
        data=settings['bends'][name]
        panel=QtWidgets.QWidget()
        form=QtWidgets.QFormLayout(panel)
        direction=choice(form,'Bend direction',f'perimeterBend{i}Direction',
                         (('positive','Positive'),('negative','Negative')),data['direction'])
        radius=field(form,f'{tr("Inside bend radius")} ({unit})',f'perimeterBend{i}Radius',data['radius'],scale)
        angle=field(form,f'{tr("Bend angle")} (°)',f'perimeterBend{i}Angle',data['angle'],1.)
        length=field(form,f'{tr("Flange leg length")} ({unit})',f'perimeterBend{i}Length',data['length'],scale)
        bends[name]=direction,radius,angle,length
        bend_tabs.addTab(panel,name)

    status=QtWidgets.QLabel()
    status.setObjectName('perimeterReliefStatus')
    status.setWordWrap(True)
    status.setTextFormat(QtCore.Qt.PlainText)
    layout.addWidget(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    preview_button=buttons.addButton(tr('Preview'),QtWidgets.QDialogButtonBox.ActionRole)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    layout.addWidget(buttons)
    candidate=None
    feature=editing or Feature.create(tr('Perimeter Relief'),SHEET_CORNER_RELIEF_KIND,{},base.id)
    previous=MoveDisplayPreview(manager,actor_prefix='sheet-perimeter-before-')
    actor_name='sheet-perimeter-preview'
    active_preview=False

    def intact():
        return (owner.action_manager is manager and manager.active_component_occurrence is None and
                all(a is b for a,b in zip(pin,_document_context(owner),strict=True)) and
                manager.document_units==unit and graph.to_data()==snapshot)

    def number(record,angular=False):
        item,raw,displayed=record
        text=item.text().strip()
        if text==displayed:
            return raw
        normalized=text.replace(',','.')
        if angular:
            try:return float(normalized)
            except ValueError:return normalized
        return length_expression(normalized,unit)

    def clear():
        nonlocal active_preview
        if active_preview:
            manager.plotter.remove_actor(actor_name,render=False)
        previous.close(refresh_clipping=False)
        if active_preview:
            manager.refresh_camera_clipping()
            manager.plotter.render()
        active_preview=False

    def invalidate(*_):
        nonlocal candidate
        candidate=None
        clear()
        status.clear()

    def build(show):
        nonlocal candidate,active_preview
        invalidate()
        try:
            if not intact():
                raise ValueError('The sheet changed. Reopen Corner Relief.')
            corner_data={}
            for name,(profile,x,y) in corners.items():
                shape=profile.currentData()
                first=number(x)
                corner_data[name]={'shape':shape,'x':first,'y':first if shape=='round' else number(y)}
            bend_data={name:{'direction':direction.currentData(),'radius':number(radius),
                             'angle':number(angle,angular=True),'length':number(length)}
                       for name,(direction,radius,angle,length) in bends.items()}
            args=perimeter_relief_parameters(corner_data,bend_data,
                            base_cutouts=has_base_cutouts(prefix.results[base.input_id],base.parameters))
            updated=replace(feature,parameters=args)
            next_graph=graph.replacing(updated) if editing else graph.inserting(len(graph.features),[updated])
            if feature.id not in next_graph.results or next_graph.blocked.keys()-graph.blocked.keys():
                raise ValueError('This change would break a later sheet operation.')
            if show:
                old_ids=graph.body_names[graph.latest_solid_id]
                new_ids=next_graph.body_names[next_graph.latest_solid_id]
                if old_ids.count(target_id)!=1 or new_ids.count(target_id)!=1:
                    raise ValueError('The original sheet cannot be isolated for preview.')
                source=manager.plotter.actors.get('main_part')
                mesh=b123d_to_pro_mesh(next_graph.latest_solid.solids()[new_ids.index(target_id)],.1,.2)
                if source is not None and source.GetVisibility():
                    if not previous.prepare_display(source,(old_ids.index(target_id),)):
                        raise ValueError('The original sheet cannot be isolated for preview.')
                    previous.actors['moving'].SetVisibility(False)
                active_preview=True
                manager.plotter.add_mesh(mesh,name=actor_name,color='#8bbdf2',pickable=False,
                                         reset_camera=False,render=False)
                manager.refresh_camera_clipping()
                manager.plotter.render()
            status.setText(tr('Four corner cuts and four connected bend returns verified.'))
            candidate=next_graph
            return True
        except (ValueError,RuntimeError) as error:
            invalidate()
            if isinstance(error,RebuildError) and error.feature_id==feature.id and error.__cause__ is not None:
                error=error.__cause__
            status.setText(tr(str(error)))
            return False

    for item in edits:item.textChanged.connect(invalidate)
    for item in combos:item.currentIndexChanged.connect(invalidate)
    preview_button.clicked.connect(lambda:build(True))
    buttons.accepted.connect(lambda:dialog.accept() if build(False) else None)
    buttons.rejected.connect(dialog.reject)
    try:
        approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        clear()
        dialog.deleteLater()
    if not approved or candidate is None or not intact() or not owner._direct_model_allowed() or candidate.to_data()==snapshot:
        return False
    if manager.install_parametric_graph(candidate,allow_empty=True,preserve_camera=True) is False:
        return False
    owner.report_status(tr('Perimeter relief saved with four independent bends.'))
    return True
