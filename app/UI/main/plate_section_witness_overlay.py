"""Transient, noninteractive witness of a selected plate-clipped section branch."""
import numpy as np
from pyvista import PolyData


class PlateSectionWitnessOverlay:
    edge_name = 'section-plate-edge-witness'
    endpoint_name = 'section-plate-endpoint-witness'

    def __init__(self, plotter):
        self.plotter = plotter
        self.actors = ()

    def clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors = ()

    def show(self, witness):
        self.clear()
        if witness is None:
            return

        ends = np.asarray([tuple(vertex.center()) for vertex in witness.edge.vertices()],dtype=float)
        point = np.asarray([tuple(witness.endpoint)],dtype=float)
        if ends.shape != (2,3) or not np.isfinite(ends).all() or not np.isfinite(point).all():
            return
        line = PolyData(ends,lines=np.array([2,0,1]))
        edge = self.plotter.add_mesh(line,name=self.edge_name,color='#ffd477',line_width=4.,
                                     lighting=False,pickable=False,reset_camera=False,render=False)
        edge.UseBoundsOff()
        self.actors = (edge,)
        marker = self.plotter.add_points(point,name=self.endpoint_name,color='#fff0bb',point_size=10.,
                                         pickable=False,reset_camera=False,render=False)
        marker.UseBoundsOff()
        self.actors += (marker,)
