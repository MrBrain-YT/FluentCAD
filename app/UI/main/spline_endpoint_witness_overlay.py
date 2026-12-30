"""Noninteractive traces of the exact selected spline branch's physical boundaries."""
import numpy as np
from pyvista import PolyData


class SplineEndpointWitnessOverlay:
    _slots=('start','end')
    _colors=(('#ffd477','#fff0bb'),('#68dce9','#b0f4fc'))

    def __init__(self,plotter):
        self.plotter=plotter
        self.actors=()

    def clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor,render=False)
        self.actors=()

    def show(self,ends,*,joins=()):
        self.clear()
        if len(ends)!=2 or len(joins)>15:
            return
        slots=(*self._slots, *(f'join-{index}' for index in range(1,len(joins)+1)))
        palettes=(*self._colors, *(('#c59cf5','#e8d1ff') for _ in joins))
        self._draw((*ends,*joins),slots,palettes)

    def show_closed_anchor(self,point,edge):
        """One actual periodic seam anchor, with no fictitious open ends."""
        self.clear()
        self._draw(((point,(edge,)),),('closed-seam',),(('#c59cf5','#e8d1ff'),))

    def _draw(self,witnesses,slots,palettes):
        prepared=[]
        for point,edges in witnesses:
            if not 1<=len(edges)<=2:
                return
            marker=np.asarray([tuple(point)],dtype=float)
            if marker.shape!=(1,3) or not np.isfinite(marker).all():
                return
            traces=[]
            for edge in edges:
                # The model already verified these exact native owners.
                # This display polyline cannot be selected as geometry.
                stations=np.linspace(0.,1.,2 if edge.geom_type.name=='LINE' else 65)
                points=np.asarray([tuple(edge.position_at(float(t))) for t in stations],dtype=float)
                if points.shape!=(len(stations),3) or not np.isfinite(points).all():
                    return
                indices=np.concatenate(([len(stations)],np.arange(len(stations),dtype=np.int64)))
                traces.append(PolyData(points,lines=indices))
            prepared.append((marker,traces))
        for slot,colors,(marker,traces) in zip(slots,palettes,prepared,strict=True):
            for i,trace in enumerate(traces,1):
                actor=self.plotter.add_mesh(trace,name=f'section-spline-{slot}-edge-{i}',
                    color=colors[0],line_width=4.,lighting=False,pickable=False,reset_camera=False,render=False)
                actor.UseBoundsOff()
                self.actors+=(actor,)
            actor=self.plotter.add_points(marker,name=f'section-spline-{slot}-point',color=colors[1],
                    point_size=10.,pickable=False,reset_camera=False,render=False)
            actor.UseBoundsOff()
            self.actors+=(actor,)
