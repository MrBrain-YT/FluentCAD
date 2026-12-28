"""Nonpickable start/end markers and native donor traces on the cylinder."""
import numpy as np
from pyvista import PolyData


class CylinderEndpointWitnessOverlay:
    _slots = ('start', 'end')
    _colors = (('#ffd477', '#fff0bb'), ('#68dce9', '#b0f4fc'))

    def __init__(self, plotter):
        self.plotter = plotter
        self.actors = ()

    def clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors = ()

    def show(self, witnesses):
        self.clear()
        if len(witnesses) != 2:
            return
        prepared = []
        for witness in witnesses:
            kind = witness.edge.geom_type.name
            if kind not in ('LINE', 'CIRCLE'):
                return
            # Sampling is only used for rendering the already proved edge,
            # never for choosing a donor or constructing the section.
            stations = np.linspace(0., 1., 65 if kind == 'CIRCLE' else 2)
            xyz = np.asarray([tuple(witness.edge.position_at(float(t))) for t in stations],dtype=float)
            endpoint = np.asarray([tuple(witness.endpoint)],dtype=float)
            if xyz.shape != (len(stations),3) or not np.isfinite(xyz).all() or not np.isfinite(endpoint).all():
                return
            indices = np.concatenate(([len(stations)],np.arange(len(stations),dtype=np.int64)))
            line = PolyData(xyz,lines=indices)
            prepared.append((line,endpoint))
        for slot,colors,(line,endpoint) in zip(self._slots,self._colors,prepared,strict=True):
            edge = self.plotter.add_mesh(line,name=f'section-cylinder-{slot}-edge',color=colors[0],
                                         line_width=4.,lighting=False,pickable=False,reset_camera=False,render=False)
            edge.UseBoundsOff()
            self.actors += (edge,)
            marker = self.plotter.add_points(endpoint,name=f'section-cylinder-{slot}-point',color=colors[1],
                                             point_size=10.,pickable=False,reset_camera=False,render=False)
            marker.UseBoundsOff()
            self.actors += (marker,)
