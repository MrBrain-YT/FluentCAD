"""Review an exact finite polygonal spline-side edit before installing it."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets
import numpy as np
import pyvista as pv

from UI.main.offset_surface_dialog import _ReviewedSurfaceDistance
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.bezier_polygon_continuation import (
    BEZIER_POLYGON_CONTINUE_KIND,BSPLINE_POLYGON_CONTINUE,bezier_continuation_sides,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.polygonal_spline_range import (
    POLYGON_SPLINE_SIDE_KIND,PRESERVE_POLYGON_SPLINE_HOLES,PolygonSplineSide,polygon_spline_record,polygonal_spline_sides,
)
from UI.model.surface_body import PolygonalSplineEditBody


class PolygonalSplineRangeDialog(_ReviewedSurfaceDistance):
    title = 'Adjust Polygonal Spline Side'
    continuation_label = 'Continue original Bézier support'
    description = ('Move selected sides on the original finite spline support. Distances are measured in the corner projection. '
                   'The preview highlights only the regions to add or remove.')

    def __init__(self,build,unit,source,choices,saved,parent,*,continuation=False,**kwargs):
        saved_rows,saved_mode = saved if saved is not None else ((),None)
        distance=saved_rows[0][1] if saved_rows else 0.
        super().__init__(build,unit,source,distance,parent,**kwargs)
        self.continuation=continuation
        self.setObjectName('polygonalSplineRangePanel')
        self.setProperty('anchorUnderCube',True)
        self.distance.setObjectName('polygonalSplineDistance')
        self.mode=QtWidgets.QComboBox(self)
        self.mode.setObjectName('polygonalSplineDirection')
        if continuation:
            self.mode.addItem(self.translate(self.continuation_label),True)
            self.mode.setEnabled(False)
        else:
            self.mode.addItem(self.translate('Extend within native support'),True)
            self.mode.addItem(self.translate('Trim inward'),False)
        self.count=QtWidgets.QSpinBox(self)
        self.count.setObjectName('polygonalSplineSideCount')
        self.count.setRange(1,1 if continuation else min(8,len(choices)))
        self.count.setEnabled(not continuation)
        self.count.setValue(len(saved_rows) or 1)
        self.choices=choices
        scale=LENGTH_UNITS[unit]
        labels=[self.translate('Side {number} · {centre}').format(number=i+1,
                centre=', '.join(f'{value/scale:.4g}' for value in option.midpoint))
                for i,option in enumerate(choices)]
        self.selectors=[]
        self.distances=[]
        self.limits=[]
        self.more_rows=[]
        form=self.layout()
        form.insertRow(1,self.translate('Operation'),self.mode)
        form.insertRow(2,self.translate('Side count'),self.count)
        suggested=next((i for i,option in enumerate(choices) if option.outward_mm>.01),None)
        self.mode.setCurrentIndex(0 if (saved_mode is True or (saved_mode is None and suggested is not None)) else 1)
        preferred=[i for i,option in enumerate(choices)
                   if (option.outward_mm if self.mode.currentData() else option.inward_mm)>.01]
        preferred.extend(i for i in range(len(choices)) if i not in preferred)
        for row in range(self.count.maximum()):
            selector=QtWidgets.QComboBox(self)
            selector.setObjectName(f'polygonalSplineSide{row}')
            for i,label in enumerate(labels):
                selector.addItem(label,i)
            line=self.distance if row==0 else QtWidgets.QLineEdit(self)
            if row>0:
                line.setObjectName(f'polygonalSplineDistance{row}')
            if row<len(saved_rows):
                reference,raw=saved_rows[row]
                selector.setCurrentIndex(next(i for i,option in enumerate(choices)
                                              if _same_reference(option.reference(),reference)))
                try:
                    line.setText(f'{float(raw)/scale:.12g}')
                except (ValueError,TypeError):
                    line.setText(str(raw))
            else:
                selector.setCurrentIndex(preferred[row])
                option=choices[preferred[row]]
                limit=option.outward_mm if self.mode.currentData() else option.inward_mm
                default=.5*(option.required_mm+limit) if continuation else min(scale,limit*.25)
                line.setText(f'{default/scale:.8g}')
            limit=QtWidgets.QLabel(self)
            limit.setTextFormat(QtCore.Qt.PlainText)
            limit.setWordWrap(True)
            self.selectors.append(selector)
            self.distances.append(line)
            self.limits.append(limit)
            if row==0:
                form.insertRow(3,self.translate('Native trim side'),selector)
                form.insertRow(5,limit)
                continue
            group=QtWidgets.QWidget(self)
            layout=QtWidgets.QFormLayout(group)
            layout.setContentsMargins(14,0,0,0)
            layout.addRow(self.translate('Native trim side'),selector)
            layout.addRow(f'{self.translate("Distance")} ({unit})',line)
            layout.addRow(limit)
            form.insertRow(5+row,self.translate('Adjustment {number}').format(number=row+1),group)
            self.more_rows.append(group)
            line.textChanged.connect(self._invalidate)
        self.side=self.selectors[0]
        self.limit=self.limits[0]
        for selector in self.selectors:
            selector.currentIndexChanged.connect(self._selection_changed)
        self.mode.currentIndexChanged.connect(self._selection_changed)
        self.count.valueChanged.connect(self._selection_changed)
        self._selection_changed()
        self.resize(455,self.sizeHint().height())

    def _selection_changed(self,*_):
        self._invalidate('')
        direction=self.mode.currentData()
        for selector,limit in zip(self.selectors,self.limits,strict=True):
            option=self.choices[selector.currentData()]
            maximum=option.outward_mm if direction else option.inward_mm
            if self.continuation:
                limit.setText(self.translate('Beyond-boundary range: {minimum:.5g}–{maximum:.5g} {unit}').format(
                    minimum=option.required_mm/LENGTH_UNITS[self.unit],
                    maximum=maximum/LENGTH_UNITS[self.unit],unit=self.unit))
            else:
                limit.setText(self.translate('Available distance: {distance:.5g} {unit}').format(
                    distance=maximum/LENGTH_UNITS[self.unit],unit=self.unit))
        for index,group in enumerate(self.more_rows,1):
            self.layout().setRowVisible(group,index<self.count.value())

    def _value(self):
        rows=tuple((selector.currentData(),self._parse_scalar(line))
                   for selector,line in zip(self.selectors[:self.count.value()],
                                             self.distances[:self.count.value()],strict=True))
        if len({index for index,_ in rows})!=len(rows):
            raise ValueError('A native polygonal trim side may only be adjusted once per operation.')
        return rows,self.mode.currentData()


class BezierContinuationDialog(PolygonalSplineRangeDialog):
    title = 'Continue Bézier Trim Side'
    description = ('Continue the original polynomial beyond its current boundary. '
                   'Only the certified continuation and its changed strip are previewed.')


class BSplineContinuationDialog(BezierContinuationDialog):
    title = 'Continue B-spline Trim Side'
    continuation_label = 'Continue original B-spline end spans'
    description = ('Continue the original B-spline end spans without moving any interior knots. '
                   'Only the certified continuation and its changed strip are previewed.')


def _same_reference(a,b):
    if not isinstance(b,dict) or set(b)!={'start','end'}:
        return False
    try:
        ap,aq,bp,bq=map(lambda v:np.asarray(v,dtype=float),(a['start'],a['end'],b['start'],b['end']))
        return (np.linalg.norm(ap-bp)<=1.e-7 and np.linalg.norm(aq-bq)<=1.e-7) or (
            np.linalg.norm(ap-bq)<=1.e-7 and np.linalg.norm(aq-bp)<=1.e-7)
    except (ValueError,TypeError):
        return False


def open_polygonal_spline_range(owner,*,source_id=None,edit_id=None,continuation=False):
    from build123d import GeomType
    if not owner._direct_model_allowed():
        return False
    manager=owner.action_manager
    graph=manager.parametric_graph
    if graph is None or manager.active_component_occurrence is not None:
        return False
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    editing=graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind not in (POLYGON_SPLINE_SIDE_KIND,BEZIER_POLYGON_CONTINUE_KIND) or edit_id not in graph.results):
        return False
    if editing is not None:
        source_id=editing.input_id
        continuation=editing.kind==BEZIER_POLYGON_CONTINUE_KIND
    source=graph.results.get(source_id)
    scene=getattr(owner,'surface_body_scene',None)
    actor=getattr(scene,'actors',{}).get(source_id)
    if actor is None or not actor.GetVisibility():
        owner.report_status(tr('Show the source surface in the Browser before selecting an edge.'))
        return False
    preserve=bool(getattr(getattr(source,'face',None),'inner_wires',lambda:())())
    try:
        if editing is not None and preserve!=(editing.parameters.get(PRESERVE_POLYGON_SPLINE_HOLES) is True):
            raise ValueError('The reviewed native spline hole mode has changed.')
        if continuation:
            bspline=source.face.geom_type==GeomType.BSPLINE if source is not None else False
            if editing is not None and bspline!=(editing.parameters.get(BSPLINE_POLYGON_CONTINUE) is True):
                raise ValueError('The saved polynomial continuation source type has changed.')
            choices=tuple(PolygonSplineSide(tuple(ref['start']),tuple(ref['end']),point,maximum,0.,minimum)
                          for ref,minimum,maximum,point in bezier_continuation_sides(source,bspline=bspline))
            saved=((((editing.parameters['side'],editing.parameters['distance']),),True)
                   if editing is not None else None)
            if not choices:
                raise ValueError('No polygonal side can continue beyond the original spline boundary.')
        else:
            choices=polygonal_spline_sides(source,preserve_holes=preserve)
            saved=polygon_spline_record(editing.parameters) if editing is not None else None
        if saved is not None and any(sum(_same_reference(option.reference(),ref) for option in choices)!=1
                                     for ref,_ in saved[0]):
            raise ValueError('The saved native spline trim side is missing or ambiguous.')
    except (ValueError,RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    baseline=owner._model_edit_baseline(manager,graph)
    plotter=manager.plotter

    def current():
        return (baseline() and manager.plotter is plotter and manager.active_component_occurrence is None
                and getattr(owner,'surface_body_scene',None) is scene and scene.actors.get(source_id) is actor
                and actor.GetVisibility())

    def build(values):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        rows,outward=values
        sides=[choices[index].reference() for index,_ in rows]
        distances=[distance for _,distance in rows]
        if continuation:
            params={'side':sides[0],'distance':distances[0]}
            if bspline:
                params[BSPLINE_POLYGON_CONTINUE]=True
        else:
            params=({'side':sides[0],'distance':distances[0],'outward':outward} if len(sides)==1
                    else {'sides':sides,'distances':distances,'outward':outward})
            if preserve:
                params[PRESERVE_POLYGON_SPLINE_HOLES]=True
        kind=BEZIER_POLYGON_CONTINUE_KIND if continuation else POLYGON_SPLINE_SIDE_KIND
        step=(replace(editing,parameters=params) if editing is not None else
              Feature.create(tr(widget.title),kind,params,source_id))
        draft=(graph if step==editing else graph.replacing(step)) if editing is not None else graph.inserting(len(graph.features),[step])
        result=draft.results.get(step.id)
        if not isinstance(result,PolygonalSplineEditBody) or draft.blocked.keys()-graph.blocked.keys():
            raise ValueError(draft.blocked.get(step.id) or 'Could not rebuild the spline surface range.')
        return draft,result.strip,tuple(choices[index].midpoint for index,_ in rows),outward

    def preview(value):
        plotter.remove_actor('polygonal-spline-range-preview',render=False)
        plotter.remove_actor('polygonal-spline-side-target',render=False)
        if value is not None and current():
            _,strip,midpoints,outward=value
            mesh=plotter.add_mesh(b123d_to_pro_mesh(strip),name='polygonal-spline-range-preview',
                                  color='#5bd5bc' if outward else '#ee8b77',opacity=.75,pickable=False,
                                  reset_camera=False,render=False)
            mesh.UseBoundsOff()
            mapper=mesh.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-5.,-5.)
            plotter.add_mesh(pv.PolyData(np.asarray(midpoints,dtype=float)),name='polygonal-spline-side-target',
                             point_size=13,color='#ffab46',lighting=False,pickable=False,
                             reset_camera=False,render=False).UseBoundsOff()
        plotter.render()

    widget=((BSplineContinuationDialog if bspline else BezierContinuationDialog)
            if continuation else PolygonalSplineRangeDialog)
    dialog=widget(build,manager.document_units,graph.feature_name(source_id),choices,
                  saved,owner.window,preview=preview,current=current,translate=tr,continuation=continuation)
    try:
        if owner.exec_viewport_tool(dialog)!=QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        staged=dialog.candidate[0]
        if staged is graph:
            return False
        if manager.install_parametric_graph(staged,allow_empty=True,preserve_camera=True) is False:
            return False
    finally:
        dialog.clear_review()
        dialog.deleteLater()
    owner.report_status(tr('Spline surface range updated. The original surface was kept.'))
    return True
