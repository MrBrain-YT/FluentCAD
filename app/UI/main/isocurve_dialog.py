"""Temporary native isocurve and curvature-comb inspection on one exact face."""

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from build123d import GeomType
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.Standard import Standard_Failure
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

from UI.main.comb_overlay import comb_geometry
from UI.model.cad_curvature import edge_comb
from UI.model.document_units import LENGTH_UNITS
from UI.model.measure_selection import MeasureSelection
from UI.model.surface_analysis import CombSettings
from UI.model.surface_isocurves import face_isocurves

ISOCURVE_ACTORS = ('isocurve-preview-u', 'isocurve-preview-v', 'isocurve-preview-comb')


def _curve_mesh(edges):
    points, lines = vtkPoints(), vtkCellArray()
    points.SetDataTypeToDouble()
    for edge in edges:
        if edge.geom_type == GeomType.LINE:
            samples = (tuple(edge.start_point()), tuple(edge.end_point()))
        elif edge.geom_type == GeomType.CIRCLE:
            samples = tuple(tuple(edge.position_at(float(t))) for t in np.linspace(0., 1., 97))
        else:
            curve = BRepAdaptor_Curve(edge.wrapped)
            tolerance = max(1.e-6, min(.025, edge.bounding_box().diagonal * .0004))
            drawing = GCPnts_QuasiUniformDeflection(curve, tolerance)
            if not drawing.IsDone() or not 2 <= drawing.NbPoints() <= 2048:
                raise ValueError('This spline isocurve is too detailed to preview.')
            samples = tuple(drawing.Value(i).Coord() for i in range(1, drawing.NbPoints() + 1))
        lines.InsertNextCell(len(samples))
        for sample in samples:
            lines.InsertCellPoint(points.InsertNextPoint(*sample))
    mesh = vtkPolyData()
    mesh.SetPoints(points)
    mesh.SetLines(lines)
    return mesh


class IsocurveDialog(QtWidgets.QDialog):
    kind = 'isocurve_analysis'
    scene_read_only = True
    result_shape = None  # Display only; never enters a modeling commit callback.

    def __init__(self, owner, *, surface=None, source_actor=None, name=None, translate=None):
        super().__init__(owner.window)
        self.text = translate or (lambda value: value)
        self.owner = owner
        self.manager = owner.action_manager
        self.selection = MeasureSelection(self.manager)
        self.plotter = self.manager.plotter
        self.surface = surface
        self.source_actor = source_actor
        self.face = surface
        self.rendered = None
        self._cache = None
        self._comb_samples = None
        self.setWindowTitle(self.text('Isocurve Analysis'))
        self.setMinimumWidth(305)
        layout = QtWidgets.QVBoxLayout(self)
        self.help = QtWidgets.QLabel(self.text('Temporary preview. Choose a planar, analytic, spline, native extrusion or revolution face.'))
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        form = QtWidgets.QFormLayout()
        self.selection_label = QtWidgets.QLabel()
        self.selection_label.setTextFormat(QtCore.Qt.PlainText)
        self.selection_label.setText(name or self.text('Click one solid face in the canvas.'))
        self.selection_label.setWordWrap(True)
        form.addRow(self.text('Source'), self.selection_label)
        self.u_count, self.v_count = (QtWidgets.QSpinBox() for _ in range(2))
        for field, label in ((self.u_count, 'Constant U (blue)'), (self.v_count, 'Constant V (orange)')):
            field.setRange(0, 16)
            field.setValue(4)
            field.setKeyboardTracking(False)
            form.addRow(self.text(label), field)
        self.comb = QtWidgets.QCheckBox(self.text('Show Isocurve Curvature Comb'))
        self.comb.setEnabled(False)
        form.addRow(self.comb)
        self.comb_family=QtWidgets.QComboBox()
        for label,key in (('Both families','both'),('Constant U','u'),('Constant V','v')):
            self.comb_family.addItem(self.text(label),key)
        self.comb_density=QtWidgets.QSpinBox()
        self.comb_density.setRange(8,128)
        self.comb_density.setValue(32)
        self.comb_density.setKeyboardTracking(False)
        self.comb_scale=QtWidgets.QSpinBox()
        self.comb_scale.setRange(10,250)
        self.comb_scale.setValue(100)
        self.comb_scale.setSuffix('%')
        self.comb_scale.setKeyboardTracking(False)
        for label,field in (('Comb family',self.comb_family),('Comb samples per curve',self.comb_density),
                            ('Comb display scale',self.comb_scale)):
            form.addRow(self.text(label),field)
            form.setRowVisible(field,False)
        self.form=form
        layout.addLayout(form)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.u_count.valueChanged.connect(self.refresh_preview)
        self.v_count.valueChanged.connect(self.refresh_preview)
        self.comb.toggled.connect(self.refresh_preview)
        self.comb_family.currentIndexChanged.connect(self.refresh_preview)
        self.comb_density.valueChanged.connect(self.refresh_preview)
        self.comb_scale.valueChanged.connect(self.refresh_preview)
        self.finished.connect(self.clear_preview)

    def activate(self):
        if self.face is None:
            chosen = self.selection.preselected('face')
            if len(chosen) == 1:
                self._set_face(chosen[0])
        self.refresh_preview()

    def _set_face(self, target):
        self.face = target.geometry
        self.source_actor = self.plotter.actors.get('main_part')
        self.selection_label.setText(self.text('Solid Face {number}').format(number=target.identity + 1))

    def scene_click(self):
        if self.surface is not None:
            return False
        target = self.selection.pick('face')
        if target is None:
            return False
        self._set_face(target)
        self.refresh_preview()
        return True

    def _set_actor(self, name, mesh, color, width):
        primary = self.plotter.actors.get(name)
        if mesh is None or not mesh.GetNumberOfCells():
            if primary is not None:
                self.plotter.remove_actor(name, render=False)
            return
        if primary is None:
            primary = self.plotter.add_mesh(pv.wrap(mesh), name=name, color=color, line_width=width,
                                            lighting=False, pickable=False, reset_camera=False, render=False)
            primary.UseBoundsOff()
            mapper = primary.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            # Exact BRep iso lines can fall fractionally behind the body’s
            # independent display tessellation. Bias depth, not world points;
            # the rear side remains occluded by the solid.
            mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -512. if name != ISOCURVE_ACTORS[2] else -5.)
        else:
            mapper = primary.GetMapper()
            mapper.SetInputData(mesh)
        if self.source_actor is not None:
            primary.SetUserMatrix(self.source_actor.GetMatrix())
        if self.surface is None:
            section = getattr(self.owner, 'section_analysis', None)
            if section is not None and section.visual.mappers and mapper.GetNumberOfClippingPlanes() == 0:
                mapper.AddClippingPlane(section.visual.plane)

    def _comb_controls(self,visible):
        for field in (self.comb_family,self.comb_density,self.comb_scale):
            self.form.setRowVisible(field,visible)

    def _comb_result(self,native,face):
        family=self.comb_family.currentData()
        edges=(native.constant_u if family=='u' else native.constant_v if family=='v'
               else (*native.constant_u,*native.constant_v))
        curved=tuple(edge for edge in edges if edge.geom_type!=GeomType.LINE)
        if not curved:
            return None,()
        count=self.comb_density.value()
        cache=self._comb_samples
        if cache is None or cache[0] is not native or cache[1:3]!=(family,count):
            sampled=tuple(edge_comb(edge,count) for edge in curved)
            values=tuple(value for teeth in sampled for tooth in teeth
                         if (value:=tooth.magnitude_per_mm) is not None)
            self._comb_samples=(native,family,count,sampled,values)
        _,_,_,sampled,values=self._comb_samples
        if not values:
            return None,()
        # A mixed circular/spline family uses measured local derivatives.
        # The old circular-only display scale is retained for analytic arcs.
        all_circular=all(edge.geom_type==GeomType.CIRCLE for edge in curved)
        scale=(.18*min(edge.radius for edge in curved)**2 if all_circular else
               .075*face.bounding_box().diagonal/max(max(values),1.e-9))
        scale*=self.comb_scale.value()/100.
        settings=CombSettings(count,min(1.e6,max(1.e-6,scale)))
        return comb_geometry(sampled,settings,include_baseline=False),values

    def refresh_preview(self, *_):
        if (self.face is None or self.source_actor is None or not self.source_actor.GetVisibility()
                or (self.surface is None and not self.selection.current)):
            self.clear_preview()
            self.comb.setEnabled(False)
            self._comb_controls(False)
            return
        key = self.u_count.value(), self.v_count.value()
        try:
            if self._cache is None or self._cache[0] is not self.face or self._cache[1] != key:
                native = face_isocurves(self.face, *key)
                meshes = _curve_mesh(native.constant_u), _curve_mesh(native.constant_v)
                self._cache = self.face, key, native, meshes
                self._comb_samples=None
            face,key,native,meshes=self._cache
            self.rendered=native
            radii=native.circular_radii_mm
            curved=tuple(edge for edge in (*native.constant_u,*native.constant_v)
                         if edge.geom_type!=GeomType.LINE)
            self.comb.setEnabled(bool(curved))
            visible=self.comb.isEnabled() and self.comb.isChecked()
            self._comb_controls(visible)
            teeth,values=self._comb_result(native,face) if visible else (None,())
        except (ValueError,RuntimeError,Standard_Failure) as exc:
            self.clear_preview()
            self.comb.setEnabled(False)
            self._comb_controls(False)
            self.message.setText(self.text(str(exc)))
            return
        self._set_actor(ISOCURVE_ACTORS[0],meshes[0],'#3fa9ff',2.)
        self._set_actor(ISOCURVE_ACTORS[1],meshes[1],'#ff9e42',2.)
        self._set_actor(ISOCURVE_ACTORS[2],teeth,'#45e6ae',1.5)
        if not curved:
            message=self.text('Straight isocurves have zero curvature.')
        elif visible and not values:
            message=self.text('The selected isocurve family has no defined curved samples.')
        elif len(radii)==len(curved):
            unit=self.manager.document_units
            curvatures=tuple(LENGTH_UNITS[unit]/radius for radius in radii)
            value=(f'{min(curvatures):.6g}–{max(curvatures):.6g}' if max(curvatures)-min(curvatures)>1.e-12
                   else f'{curvatures[0]:.6g}')
            message=self.text('Circular isocurve curvature: {value} {unit}⁻¹. Comb length is scaled for display.').format(
                value=value,unit=unit)
        elif values:
            unit=self.manager.document_units
            factor=LENGTH_UNITS[unit]
            message=self.text('Sampled local isocurve curvature: {low:.6g}–{high:.6g} {unit}⁻¹.').format(
                low=min(values)*factor,high=max(values)*factor,unit=unit)
        else:
            message=self.text('Native curved isocurves follow the trimmed face. The comb shows local curvature.')
        self.message.setText(message)
        self.plotter.render()

    def clear_preview(self, *_):
        for name in ISOCURVE_ACTORS:
            self.plotter.remove_actor(name, render=False)
        self.rendered = None
        self.plotter.render()
