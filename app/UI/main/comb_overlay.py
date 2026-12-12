"""Non-selectable edge-curvature teeth, shared by the same native CAD scene."""
import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

from UI.model.cad_curvature import edge_comb

COMB_ACTOR = 'curvature_comb_overlay'


def comb_geometry(groups, settings, *, include_baseline=True):
    points, cells = vtkPoints(), vtkCellArray()
    points.SetDataTypeToDouble()
    scale = settings.scale_mm2 * (1. if settings.flip else -1.)
    for teeth in groups:
        previous_tip = previous_base = None
        for item in teeth:
            base = points.InsertNextPoint(*item.point_mm)
            if include_baseline and previous_base is not None:
                cells.InsertNextCell(2)
                cells.InsertCellPoint(previous_base)
                cells.InsertCellPoint(base)
            previous_base = base
            tip = None
            if item.vector_per_mm is not None:
                position = np.asarray(item.point_mm) + scale * np.asarray(item.vector_per_mm)
                if np.isfinite(position).all():
                    tip = points.InsertNextPoint(*position)
                    if item.magnitude_per_mm > 1.e-12:
                        cells.InsertNextCell(2)
                        cells.InsertCellPoint(base)
                        cells.InsertCellPoint(tip)
                    if previous_tip is not None and not item.break_before:
                        cells.InsertNextCell(2)
                        cells.InsertCellPoint(previous_tip)
                        cells.InsertCellPoint(tip)
            previous_tip = tip
    data = vtkPolyData()
    data.SetPoints(points)
    data.SetLines(cells)
    return data


class CombOverlay:
    def __init__(self, plotter):
        self.plotter = plotter
        self.actor = None
        self._source = self._key = self._plane = None
        self._samples = {}

    def reset(self):
        self.clear()
        self._source = None
        self._samples.clear()

    def clear(self):
        if self.actor is None:
            return False
        self.plotter.remove_actor(self.actor, render=False)
        self.actor = self._key = self._plane = None
        return True

    def update(self, source, edge_ids, settings, section_plane=None):
        if source is not self._source:
            self._source = source
            self._key = None
            self._samples.clear()
        if source is None or not edge_ids:
            return self.clear()
        key = tuple(sorted(edge_ids)), settings
        changed = False
        if key != self._key:
            edges = tuple(source.edges())
            keep = {(index, settings.count) for index in edge_ids}
            self._samples = {key: value for key, value in self._samples.items() if key in keep}
            groups = []
            for index in key[0]:
                if not 0 <= index < len(edges):
                    continue
                sample_key = index, settings.count
                if sample_key not in self._samples:
                    try:
                        self._samples[sample_key] = edge_comb(edges[index], settings.count)
                    except ValueError:
                        self._samples[sample_key] = ()
                groups.append(self._samples[sample_key])
            mesh = comb_geometry(groups, settings)
            if mesh.GetNumberOfCells() == 0:
                return self.clear()
            if self.actor is None:
                self.actor = self.plotter.add_mesh(pv.wrap(mesh), name=COMB_ACTOR, color='#66d5f7', line_width=2.,
                                                   lighting=False, render=False, reset_camera=False, pickable=False)
                self.actor.UseBoundsOff()
                mapper = self.actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -4.)
            else:
                self.actor.GetMapper().SetInputData(mesh)
            self._key = key
            changed = True
        if self.plotter.actors.get(COMB_ACTOR) is not self.actor:
            self.plotter.add_actor(self.actor, name=COMB_ACTOR, reset_camera=False, pickable=False, render=False)
            changed = True
        if self._plane is not section_plane:
            mapper = self.actor.GetMapper()
            if self._plane is not None:
                mapper.RemoveClippingPlane(self._plane)
            self._plane = section_plane
            if section_plane is not None:
                mapper.AddClippingPlane(section_plane)
            changed = True
        return changed
