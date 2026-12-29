"""Three bridge display modes without touching the model or source actors."""
import numpy as np
from pyvista import PolyData

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_bridge_display_net import native_bridge_display_net


class FormBridgeDisplayPreview:
    surface='form-bridge-preview'
    cage='form-bridge-control-net'

    def __init__(self,plotter):
        self.plotter=plotter
        self._surface=None
        self._cage=None

    def clear(self):
        self._surface=self._cage=None
        self._remove()

    def _remove(self):
        for name in (self.surface,self.cage):
            self.plotter.remove_actor(name,render=False)

    def prepare(self,body,quilt):
        self.clear()
        net=native_bridge_display_net(body)
        lines=[value for line in net.paths for value in (len(line),*line)]
        self._cage=PolyData(np.asarray(net.poles,dtype=float),lines=np.asarray(lines,dtype=np.int64))
        self._surface=b123d_to_pro_mesh(body.face if quilt is None else quilt.shell)

    def show(self,mode):
        self._remove()
        if self._surface is None or self._cage is None:
            return
        if mode in ('frame','smooth'):
            self.plotter.add_mesh(self._surface,name=self.surface,color='#f4a62a',opacity=.6,
                                  pickable=False,reset_camera=False,render=False)
        if mode in ('box','frame'):
            actor=self.plotter.add_mesh(self._cage,name=self.cage,color='#f3cb8b',line_width=2.,lighting=False,
                                        pickable=False,reset_camera=False,render=False)
            actor.UseBoundsOff()
