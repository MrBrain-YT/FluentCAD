"""Capture a native viewport click only during explicit mosaic joint selection."""
import math
from PySide6 import QtCore
from UI.main.shell_region_picker import SurfaceActorPicker
from UI.model.form_mosaic_joint_pick import MosaicJointPickMap


class MosaicJointCanvasPicker:
    def __init__(self,owner,dialog,graph,source,choice,button,status,joints,current,tr,clear_preview):
        self.owner,self.dialog,self.graph=owner,dialog,graph
        self.manager,self.scene=owner.action_manager,owner.surface_body_scene
        self.source,self.choice,self.button,self.status=source,choice,button,status
        self.joints,self.current,self.tr,self.clear_preview=joints,current,tr,clear_preview
        self.picker=SurfaceActorPicker(self.manager);self.callback=self.pick;self.mapping=None
        button.toggled.connect(self.toggle)
        dialog.setProperty('cancelPickBeforeClose',True);dialog.cancel_geometry_pick=self.cancel

    def available(self):
        key=self.source.currentData()
        if not self.current() or not self.joints or self.scene.timeline_end is not None:return False
        return any(identity==key and visible for identity,_,visible in self.scene.rows)

    def refresh(self):
        self.button.setEnabled(self.available())
        if not self.button.isEnabled():self.cancel()

    def _visible(self):
        if not self.current() or self.scene.timeline_end is not None:return None
        if (meshes:=getattr(self.owner,'document_meshes',None)) is not None and meshes():return None
        sources=self.scene.selection_sources(self.graph)
        shown={key for key,_,visible in self.scene.rows if visible}
        if not 1<=len(sources)<=64 or shown!={item.identity for item in sources}:return None
        return sources

    def toggle(self,enabled):
        if not enabled:self.release();return
        self.clear_preview()
        sources=self._visible();source=self.scene.selection_source(self.graph,self.source.currentData())
        try:
            if sources is None or source is None or self.manager.operation_scene_click is not None or self.manager.interaction_locked:
                raise ValueError('Show the mosaic or use the authored joint list.')
            self.mapping=MosaicJointPickMap(source,self.joints)
        except (ValueError,RuntimeError) as error:
            self.cancel();self.status.setText(self.tr(str(error)));return
        self.manager.operation_scene_click=self.callback;self.manager.interaction_locked=True;self.manager.clear_scene_hover()
        self.status.setText(self.tr('Click a visible shared seam or junction of the mosaic.'))

    def release(self):
        if self.manager.operation_scene_click is self.callback:
            self.manager.operation_scene_click=None;self.manager.interaction_locked=False
        self.mapping=None

    def cancel(self):
        if not self.button.isChecked():return False
        with QtCore.QSignalBlocker(self.button):self.button.setChecked(False)
        self.release();return True

    def pick(self):
        sources=self._visible();mapping=self.mapping
        if (sources is None or mapping is None or self.owner.panel_inputs.active_dialog is not self.dialog
                or not mapping.current(self.scene.selection_source(self.graph,self.source.currentData()))):
            self.cancel();self.status.setText(self.tr('The visible Form mosaic changed. Reopen the selection.'));return
        plotter=self.manager.plotter
        hit=self.picker.at_pointer(tuple(item.actor for item in sources),plotter.actors.get('main_part'))
        if hit is None or hit[0] is not mapping.source.actor:
            self.status.setText(self.tr('No visible shared mosaic joint was picked.'));return
        renderer=plotter.renderer
        def project(point):
            renderer.SetWorldPoint(*map(float,point),1.);renderer.WorldToDisplay();return renderer.GetDisplayPoint()
        cursor=plotter.iren.get_event_position();depth=project(hit[2])[2]
        def unproject(x,y):
            renderer.SetDisplayPoint(float(x),float(y),depth);renderer.DisplayToWorld();p=renderer.GetWorldPoint()
            if not math.isfinite(p[3]) or abs(p[3])<1.e-15:raise ValueError('The mosaic view depth is not finite.')
            return tuple(value/p[3] for value in p[:3])
        try:
            base=unproject(*cursor);local=max(math.dist(base,unproject(cursor[0]+1,cursor[1])),math.dist(base,unproject(cursor[0],cursor[1]+1)))
            scale=getattr(plotter,'devicePixelRatioF',lambda:1.)()
            choice=mapping.pick(hit[1],cursor,hit[2],project,local,tolerance=5.*scale)
        except (ValueError,RuntimeError):choice=None
        if choice is None:
            self.status.setText(self.tr('No visible shared mosaic joint was picked.'));return
        index=self.choice.findData(choice)
        if index<=0:
            self.status.setText(self.tr('No visible shared mosaic joint was picked.'));return
        self.choice.setCurrentIndex(index)
