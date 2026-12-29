"""Noninteractive original corner and diagnostic cage outlines for Repair Body."""
import numpy as np
from pyvista import PolyData


class FormBodyMarksPreview:
    line_name='form-body-preflight-lines'
    point_name='form-body-preflight-points'

    def __init__(self,plotter):
        self.plotter=plotter

    def clear(self):
        for name in (self.line_name,self.point_name):
            self.plotter.remove_actor(name,render=False)

    def show(self,report):
        self.clear()
        style=dict(color='#ff4978',lighting=False,pickable=False,reset_camera=False,render=False)
        if report.points:
            mesh=PolyData(np.asarray(report.points,dtype=float))
            self.plotter.add_mesh(mesh,name=self.point_name,point_size=11.,**style).UseBoundsOff()
        if report.paths:
            points,cells=[],[]
            for path in report.paths:
                cells.extend((len(path),*range(len(points),len(points)+len(path))))
                points.extend(path)
            mesh=PolyData(np.asarray(points,dtype=float),lines=np.asarray(cells,dtype=np.int64))
            self.plotter.add_mesh(mesh,name=self.line_name,line_width=5.,**style).UseBoundsOff()
