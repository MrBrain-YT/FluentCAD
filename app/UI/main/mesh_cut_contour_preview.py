"""Debounced, latest-only intersection preview for the mesh Plane Cut tool."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import numpy as np
from PySide6 import QtCore
from pyvista import PolyData

from UI.model.document_mesh_section import mesh_section_segments, mesh_section_world_preview


MESH_CUT_PREVIEW_ACTOR='mesh-cut-contour-preview'
MESH_CUT_PREVIEW_TRIANGLES=100_000


def world_mesh_cut_contour(geometry, plane, offset, cancelled):
    # Use unsimplified shared-edge intersections. The 128 editable-sketch
    # edge limit doesn't apply to the temporary viewport contour.
    pieces=mesh_section_segments(geometry,plane,offset,cancelled=cancelled)
    if pieces is None or cancelled():
        return None
    world,_,_=mesh_section_world_preview(plane,offset,pieces)
    return tuple(tuple(tuple(point) for point in segment) for segment in world)


class MeshCutContourPreview(QtCore.QObject):
    def __init__(self,parent,plotter,geometry,status,valid,translate,*,calculate=world_mesh_cut_contour):
        super().__init__(parent)
        self.plotter=plotter
        self.geometry=geometry
        self.status=status
        self.valid=valid
        self.translate=translate
        self.calculate=calculate
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='mesh-cut-preview')
        self.debounce=QtCore.QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(110)
        self.debounce.timeout.connect(self._start)
        self.poll=QtCore.QTimer(self)
        self.poll.setInterval(25)
        self.poll.timeout.connect(self._complete)
        self.requested=None
        self.completed=None
        self.job=None
        self.closed=False

    def request(self, settings, enabled=True):
        if self.closed:
            return
        wanted=settings if enabled else None
        if wanted is not None and wanted==self.requested:
            return
        self.requested=wanted
        self.completed=None
        self.debounce.stop()
        if self.job is not None:
            self.job[1].set()
        self._erase()
        if wanted is None or not self.valid():
            self.status('')
            return
        if self.geometry.triangle_count>MESH_CUT_PREVIEW_TRIANGLES:
            self.status(self.translate('Contour preview is unavailable for this mesh size. You can still cut it.'))
            return
        self.status(self.translate('Checking the cut contour…'))
        self.debounce.start()

    def _erase(self):
        if self.plotter.remove_actor(MESH_CUT_PREVIEW_ACTOR,render=False):
            self.plotter.render()

    def _start(self):
        if self.closed or self.requested is None or self.completed==self.requested or not self.valid():
            return
        if self.job is not None:
            return  # The poll will start the latest pending options.
        plane,offset=self.requested
        cancelled=Event()
        future=self.executor.submit(self.calculate,self.geometry,plane,offset,cancelled.is_set)
        self.job=(future,cancelled,self.requested)
        self.poll.start()

    def _complete(self):
        if self.job is None or not self.job[0].done():
            return
        future,cancelled,settings=self.job
        self.job=None
        self.poll.stop()
        if not self.closed and not cancelled.is_set() and settings==self.requested and self.valid():
            self.completed=settings
            try:
                segments=future.result()
                if not segments:
                    raise ValueError('This cut has no confirmed contour to preview.')
                points=np.asarray(segments,dtype=float).reshape(-1,3)
                ids=np.arange(len(points),dtype=np.int64).reshape(-1,2)
                lines=np.column_stack((np.full(len(ids),2,dtype=np.int64),ids)).ravel()
                actor=self.plotter.add_mesh(PolyData(points,lines=lines),name=MESH_CUT_PREVIEW_ACTOR,
                                             color='#f4ce58',line_width=4.,lighting=False,
                                             pickable=False,reset_camera=False,render=False)
                actor.UseBoundsOff()
                self.plotter.render()
                self.status(self.translate('The yellow lines show the actual cut contour.'))
            except (ValueError,RuntimeError) as error:
                self._erase()
                self.status(self.translate(str(error)))
        if not self.debounce.isActive():
            self._start()

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.requested=None
        self.debounce.stop()
        self.poll.stop()
        if self.job is not None:
            self.job[1].set()
            self.job=None
        self.executor.shutdown(wait=False,cancel_futures=True)
        self._erase()
