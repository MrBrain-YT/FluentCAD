"""Direct selection of visible indexed triangles for local mesh operations."""
from dataclasses import dataclass

import numpy as np
from PySide6 import QtCore, QtWidgets
from pyvista import PolyData
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.mesh_cut_face_picker import _temporarily_pickable
from UI.model.document_units import LENGTH_UNITS


ERASE_SELECTION_ACTOR='mesh-erase-face-selection'


@dataclass(frozen=True)
class MeshTriangleWitness:
    actor: object
    dataset: object
    dataset_time: int
    geometry: object

    @classmethod
    def capture(cls, actor, geometry):
        dataset=actor.GetMapper().GetInput()
        if dataset is None or dataset.GetNumberOfCells()!=geometry.triangle_count:
            raise ValueError('The displayed mesh no longer matches the source triangles.')
        return cls(actor,dataset,dataset.GetMTime(),geometry)

    def matches(self, actor):
        return (actor is self.actor and actor.GetMapper().GetInput()==self.dataset
                and self.dataset.GetMTime()==self.dataset_time)

    def pick(self, manager, occluders):
        if not self.actor.GetVisibility() or not self.matches(self.actor):
            return None
        plotter=manager.plotter
        renderer=plotter.renderer
        x,y=plotter.iren.get_event_position()
        picker=vtkCellPicker()
        picker.SetTolerance(1.e-6)
        picker.PickFromListOn()
        picker.AddPickList(self.actor)
        blockers=tuple(a for a in occluders if a is not None and a is not self.actor and a.GetVisibility())
        with _temporarily_pickable((self.actor,*blockers)):
            if not picker.Pick(x,y,0.,renderer) or picker.GetActor()!=self.actor:
                return None
            cell=int(picker.GetCellId())
            u,v,_=picker.GetPCoords()
            # Do not silently choose between two triangles on a shared edge.
            if (not 0<=cell<self.geometry.triangle_count or not np.isfinite((u,v)).all()
                    or min(u,v,1.-u-v)<=2.e-5):
                return None
            hit=picker.GetPickPosition()
            if blockers:
                picker.InitializePickList()
                for actor in blockers:
                    picker.AddPickList(actor)
                if picker.Pick(x,y,0.,renderer):
                    other=picker.GetPickPosition()
                    forward=np.asarray(renderer.GetActiveCamera().GetDirectionOfProjection())
                    scale=max(1.,np.linalg.norm(hit),np.linalg.norm(other))
                    margin=max(1.e-8,64.*np.finfo(float).eps*scale)
                    if float(np.dot(np.subtract(other,hit),forward))<=margin:
                        return None
        obstructed=getattr(manager,'section_obscures_pick',None)
        if obstructed is not None and obstructed(renderer,(x,y),hit):
            return None
        return cell

    def draw(self, plotter, selected):
        plotter.remove_actor(ERASE_SELECTION_ACTOR,render=False)
        if selected:
            triangles=self.geometry.faces[np.asarray(sorted(selected),dtype=np.intp)]
            points=self.geometry.points[triangles.ravel()]
            cells=np.column_stack((np.full(len(triangles),3),np.arange(len(points)).reshape(-1,3)))
            mesh=PolyData(points,cells.astype(np.int64).ravel())
            preview=plotter.add_mesh(mesh,name=ERASE_SELECTION_ACTOR,color='#fecf59',show_edges=True,
                                     edge_color='#693b19',lighting=False,pickable=False,
                                     reset_camera=False,render=False)
            preview.SetUserMatrix(self.actor.GetUserMatrix())
            preview.UseBoundsOff()
            mapper=preview.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1.,-2.)
        plotter.render()


def add_smoothing_controls(layout,translate,unit):
    factor=LENGTH_UNITS[unit]
    passes=QtWidgets.QSpinBox()
    passes.setObjectName('meshSmoothPasses')
    passes.setRange(1,30)
    passes.setValue(5)
    layout.addRow(translate('Smoothing passes'),passes)
    crease=QtWidgets.QDoubleSpinBox()
    crease.setObjectName('meshSmoothCreaseAngle')
    crease.setDecimals(1)
    crease.setRange(0.,180.)
    crease.setValue(35.)
    crease.setSuffix('°')
    layout.addRow(translate('Preserve angles above'),crease)
    travel=QtWidgets.QDoubleSpinBox()
    travel.setObjectName('meshSmoothMaxTravel')
    travel.setDecimals(9)
    travel.setRange(.00001/factor,1.e6/factor)
    travel.setValue(.2/factor)
    travel.setSuffix(' '+unit)
    layout.addRow(translate('Maximum vertex travel'),travel)
    return passes,crease,travel


class SelectMeshFacesDialog(QtWidgets.QDialog):
    def __init__(self,parent,source,translate,draw,*,smoothing_unit=None):
        super().__init__(parent)
        self.translate=translate
        self.draw=draw
        self.maximum=source.geometry.triangle_count-1
        self.selected=set()
        smooth=smoothing_unit is not None
        self.setObjectName('meshSmoothFacesDialog' if smooth else 'meshEraseFillFacesDialog')
        self.setWindowTitle(translate('Smooth Selected Mesh Faces as Copy…' if smooth else 'Erase and Fill Mesh Faces as Copy…'))
        layout=QtWidgets.QVBoxLayout(self)
        name=QtWidgets.QLabel(source.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(name)
        hint=QtWidgets.QLabel(translate(
            'Click the triangles to smooth. Vertices shared with unselected triangles stay fixed.' if smooth else
            'Click individual triangles to select or deselect them. Choose one connected patch.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.count=QtWidgets.QLabel()
        layout.addWidget(self.count)
        self.note=QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)
        self.clear_button=QtWidgets.QPushButton(translate('Clear selection'))
        self.clear_button.setObjectName('meshSmoothFacesClear' if smooth else 'meshEraseFillClear')
        self.clear_button.clicked.connect(self.clear)
        layout.addWidget(self.clear_button)
        if smooth:
            form=QtWidgets.QFormLayout()
            self.smoothing_fields=add_smoothing_controls(form,translate,smoothing_unit)
            self.smoothing_factor=LENGTH_UNITS[smoothing_unit]
            layout.addLayout(form)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.confirm=self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText(translate('Preview'))
        self.confirm.setAutoDefault(False)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.update_count()

    def update_count(self):
        count=len(self.selected)
        self.count.setText(self.translate('Selected triangles: {count}').format(count=count))
        self.confirm.setEnabled(bool(count))
        self.clear_button.setEnabled(bool(count))

    def message(self,key=''):
        self.note.setText(self.translate(key) if key else '')
        self.note.setVisible(bool(key))

    def toggle(self,index):
        if index in self.selected:
            self.selected.remove(index)
        elif len(self.selected)<self.maximum:
            self.selected.add(index)
        else:
            self.message('Choose distinct mesh faces, but not the entire mesh.')
            return
        self.message()
        self.update_count()
        self.draw(self.selected)

    def clear(self):
        self.selected.clear()
        self.message()
        self.update_count()
        self.draw(self.selected)

    def accept(self):
        if self.selected:
            super().accept()
