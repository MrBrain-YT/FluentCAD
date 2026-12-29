"""Read-only highlighted seam witnesses for the Form Bridge panel."""
import numpy as np
from pyvista import PolyData


class FormBridgeSeamPreview:
    _layers=(('form-bridge-start-boundary','#6be5ed'),('form-bridge-end-boundary','#d9a1fa'))

    def __init__(self, plotter):
        self.plotter=plotter

    def clear(self):
        for name,_ in self._layers:
            self.plotter.remove_actor(name,render=False)

    def show(self, seams):
        for (name,color),seam in zip(self._layers,seams,strict=True):
            count=len(seam.samples)
            tip,first,second=seam.arrow
            nodes=PolyData(np.asarray((*seam.samples,first,tip,second),dtype=float),
                           lines=np.asarray((count,*range(count),3,count,count+1,count+2),dtype=np.int64))
            actor=self.plotter.add_mesh(nodes,name=name,color=color,line_width=4.,lighting=False,
                                        pickable=False,reset_camera=False,render=False)
            actor.UseBoundsOff()


class FormBridgeCreasePreview:
    _lines='form-bridge-crease-paths'
    _owners='form-bridge-crease-source-ends'

    def __init__(self, plotter):
        self.plotter=plotter

    def clear(self):
        for name in (self._lines,self._owners):
            self.plotter.remove_actor(name,render=False)

    def show(self, witnesses):
        self.clear()
        if not witnesses:
            return
        points, lines = [], []
        for witness in witnesses:
            lines.extend((len(witness.samples), *range(len(points), len(points)+len(witness.samples))))
            points.extend(witness.samples)
        paths=PolyData(np.asarray(points,dtype=float),lines=np.asarray(lines,dtype=np.int64))
        actor=self.plotter.add_mesh(paths,name=self._lines,color='#f7e587',line_width=4.,lighting=False,
                                    pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()
        anchors=PolyData(np.asarray([point for witness in witnesses for point in witness.owned_points],dtype=float))
        actor=self.plotter.add_mesh(anchors,name=self._owners,color='#fff0aa',point_size=10.,lighting=False,
                                    pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()
