"""Reviewed construction at coordinates in the active component's origin frame."""
from dataclasses import replace

import build123d as cad
import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.component_datum_scope import (
    COMPONENT_LOCAL_DATUM,authored_local_datum,DATUM_KINDS,PLANES,DIRECTIONS,read_datum_scope,
)
from UI.model.construction_size import fitted_plane_mesh
from UI.model.feature_graph import Feature


class ComponentDatumDialog(QtWidgets.QDialog):
    kind='component_datum'

    def __init__(self,owner,occurrence,*,editing=None):
        super().__init__(owner.window)
        self.owner,self.manager=owner,owner.action_manager
        self.graph=self.manager.parametric_graph
        self.occurrence=occurrence
        self.editing=editing
        self.draft=editing or Feature.create('Component Construction','datum_plane',{})
        self.prefix=self.graph.before(editing.id) if editing is not None else self.graph
        text=self.translate=getattr(getattr(owner,'shell_language',None),'text',str)
        self.setProperty('anchorUnderCube',True)
        self.setWindowTitle(text('Edit Component Construction' if editing else 'New Component Construction'))
        self.preview=self.candidate=self.result_shape=self.feature=None
        layout=QtWidgets.QVBoxLayout(self)
        form=QtWidgets.QFormLayout()
        self.type_field=QtWidgets.QComboBox()
        for kind,name in zip(DATUM_KINDS,('Plane','Axis','Point'),strict=True):
            self.type_field.addItem(text(name),kind)
        if editing:
            self.type_field.setCurrentIndex(self.type_field.findData(editing.kind))
            self.type_field.setEnabled(False)
        form.addRow(text('Construction type'),self.type_field)
        self.direction=QtWidgets.QComboBox()
        form.addRow(text('Local direction'),self.direction)
        self.form=form
        args=editing.parameters if editing else {}
        values=self.prefix.values_for()
        self.coordinates=[]
        for axis,value in zip(('X','Y','Z'),args.get('coordinates',(0.,0.,0.)),strict=True):
            field=ExpressionSpinBox()
            field.setRange(-1.e6,1.e6)
            field.setDecimals(5)
            field.setKeyboardTracking(False)
            field.set_length_unit(self.manager.document_units)
            field.load_parameter(value,values)
            field.setAccessibleName(text('Local {axis}').format(axis=axis))
            self.coordinates.append(field)
            form.addRow(field.accessibleName(),field)
            field.valueChanged.connect(self.review)
            field.editingFinished.connect(self.review)
        self._direction_options(args.get('direction'))
        self.type_field.currentIndexChanged.connect(self._type_changed)
        self.direction.currentIndexChanged.connect(self.review)
        layout.addLayout(form)
        self.message=QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.ok=self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.clear)
        self.review()

    def _direction_options(self,saved=None):
        kind=self.type_field.currentData()
        with QtCore.QSignalBlocker(self.direction):
            self.direction.clear()
            for item in (PLANES if kind=='datum_plane' else DIRECTIONS if kind=='datum_axis' else ()):
                self.direction.addItem(item,item)
            if saved is not None and self.direction.findData(saved)>=0:
                self.direction.setCurrentIndex(self.direction.findData(saved))
        self.form.setRowVisible(self.direction,kind!='datum_point')

    def _type_changed(self,*_):
        self._direction_options()
        self.review()

    def clear(self,*_,render=True):
        if self.preview is not None:
            self.manager.highlight_renderer.RemoveActor(self.preview)
            self.preview=None
        if render:
            self.manager.plotter.render()

    def review(self,*_):
        self.clear(render=False)
        self.candidate=self.result_shape=self.feature=None
        self.ok.setEnabled(False)
        try:
            if self.manager.parametric_graph is not self.graph or (self.manager.active_component_occurrence not in (None,self.occurrence)):
                raise ValueError('The modeling context changed. Reopen this construction.')
            if self.editing is None and self.manager.active_component_occurrence!=self.occurrence:
                raise ValueError('Activate the original component before creating its construction.')
            kind=self.type_field.currentData()
            coordinates=[field.stored_expression() if field.stored_expression() is not None else field.value()
                         for field in self.coordinates]
            params=authored_local_datum(self.prefix,self.occurrence,kind,coordinates,self.direction.currentData())
            if self.editing is not None:
                if read_datum_scope(self.editing.parameters)!=read_datum_scope(params):
                    raise ValueError('The construction owner cannot be changed in this editor.')
                feature=replace(self.editing,parameters=params)
                candidate=self.graph.replacing(feature)
            else:
                feature=replace(self.draft,name=self.translate({'datum_plane':'Component Plane','datum_axis':'Component Axis',
                                                                'datum_point':'Component Point'}[kind]),
                                kind=kind,parameters=params)
                candidate=self.graph.inserting(len(self.graph.features),[feature])
            datum=candidate.results.get(feature.id)
            if datum is None:
                raise ValueError('The component construction could not be rebuilt.')
            if isinstance(datum,cad.Plane):
                mesh=fitted_plane_mesh(candidate,feature,datum)
                self.preview=self.manager._highlight_geometry(mesh,'#53bde7',opacity=.34)
            elif isinstance(datum,cad.Axis):
                mesh=pv.Line(tuple(datum.position-datum.direction*10.),tuple(datum.position+datum.direction*10.))
                self.preview=self.manager._highlight_geometry(mesh,'#53bde7',width=3.)
            else:
                mesh=pv.PolyData([tuple(datum)])
                self.preview=self.manager._highlight_geometry(mesh,'#53bde7',size=10.)
            self.preview.UseBoundsOff()
            self.feature,self.candidate,self.result_shape=feature,candidate,datum
            self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError,RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        self.manager.plotter.render()

    def accept(self):
        for field in self.coordinates:
            field.interpretText()
        self.review()
        if self.candidate is not None:
            super().accept()
