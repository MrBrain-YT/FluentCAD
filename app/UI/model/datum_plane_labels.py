"""Nonpickable screen-sized names attached to visible parametric planes."""
from vtkmodules.vtkRenderingCore import vtkBillboardTextActor3D


class DatumPlaneLabels:
    def __init__(self):
        self.visible = True
        self.entries = {}

    def add(self, renderer, feature_id, name, anchor, source):
        self.remove(feature_id)
        actor = vtkBillboardTextActor3D()
        actor.SetInput(name)
        actor.SetPosition(*anchor)
        actor.PickableOff()
        actor.UseBoundsOff()
        text = actor.GetTextProperty()
        text.SetFontFamilyToArial()
        text.SetFontSize(12)
        text.SetColor(.98, .83, .57)
        text.SetBackgroundColor(.10, .12, .15)
        text.SetBackgroundOpacity(.9)
        self.entries[feature_id] = (renderer, actor, source)
        renderer.AddActor(actor)
        actor.SetVisibility(self.visible and source.GetVisibility())

    def remove(self, feature_id):
        if entry := self.entries.pop(feature_id, None):
            renderer, actor, _ = entry
            renderer.RemoveActor(actor)

    def rename(self, feature_id, name):
        if entry := self.entries.get(feature_id):
            entry[1].SetInput(name)

    def anchor(self, feature_id, point):
        if entry := self.entries.get(feature_id):
            entry[1].SetPosition(*point)

    def sync(self):
        for _, actor, source in self.entries.values():
            actor.SetVisibility(self.visible and source.GetVisibility())

    def set_visible(self, visible):
        self.visible = bool(visible)
        self.sync()
