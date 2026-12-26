"""Nonpickable screen-sized names attached to visible parametric planes."""
from dataclasses import dataclass, field

import numpy as np
from vtkmodules.vtkRenderingCore import vtkBillboardTextActor3D, vtkTextRenderer

from UI.model.construction_display import (
    extended_datum_frame, extended_datum_label_anchor, extended_datum_points,
)


def _set_visible(actor, visible):
    if bool(actor.GetVisibility()) != bool(visible):
        actor.SetVisibility(visible)


def _label_margins(actor, dpi):
    bbox = [0, 0, 0, 0]
    text = vtkTextRenderer.GetInstance()
    if text is not None and text.GetBoundingBox(actor.GetTextProperty(), actor.GetInput(), bbox, dpi):
        # The billboard anchor is the font justification origin, not its center.
        return tuple(max(0, extent) + 4 for extent in (-bbox[0], bbox[1], -bbox[2], bbox[3]))
    return None


class _ExtendedLabelPlacement:
    def __init__(self):
        self.stamp = None
        self.fits = False

    def update(self, renderer, actor, frame, quad=None):
        camera = renderer.GetActiveCamera()
        window = renderer.GetRenderWindow()
        dpi = window.GetDPI() if window is not None else 72
        stamp = (frame, camera.GetMTime(), renderer.GetSize(), renderer.GetViewport(),
                 renderer.GetTiledAspectRatio(), actor.GetInput(), actor.GetTextProperty().GetMTime(), dpi)
        if stamp == self.stamp:
            return self.fits
        margins = _label_margins(actor, dpi)
        anchor = None
        if margins is not None:
            if quad is None:
                quad = extended_datum_points(renderer, frame)
            center = np.mean(quad, axis=0)
            preferred = center + .65 * (quad[-1] - center)
            anchor = extended_datum_label_anchor(renderer, frame, preferred, margins)
        self.stamp, self.fits = stamp, anchor is not None
        if anchor is not None and actor.GetPosition() != anchor:
            actor.SetPosition(*anchor)
        return self.fits


class DatumPlaneLabels:
    def __init__(self):
        self.visible = True
        self.entries = {}
        self.placements = {}

    def mirror_records(self, geometry_key):
        return {geometry_key(feature_id): (label, source, self.visible)
                for feature_id, (_, label, source) in self.entries.items()}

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
        self.placements.pop(feature_id, None)
        if entry := self.entries.pop(feature_id, None):
            renderer, actor, _ = entry
            renderer.RemoveActor(actor)

    def rename(self, feature_id, name):
        if entry := self.entries.get(feature_id):
            entry[1].SetInput(name)
            self._sync_label(feature_id)

    def anchor_extended(self, feature_id, frame, quad):
        if feature_id not in self.entries:
            return
        if feature_id not in self.placements or frame != self.placements[feature_id][0]:
            self.placements[feature_id] = frame, _ExtendedLabelPlacement()
        self._sync_label(feature_id, quad)

    def _sync_label(self, feature_id, quad=None):
        renderer, actor, source = self.entries[feature_id]
        visible = self.visible and source.GetVisibility()
        if visible and (extended := self.placements.get(feature_id)) is not None:
            frame, placement = extended
            visible = placement.update(renderer, actor, frame, quad)
        _set_visible(actor, visible)

    def sync(self):
        for feature_id in self.entries:
            self._sync_label(feature_id)

    def set_visible(self, visible):
        self.visible = bool(visible)
        self.sync()


@dataclass
class _MirroredDatumLabel:
    source: vtkBillboardTextActor3D
    actor: vtkBillboardTextActor3D
    placement: _ExtendedLabelPlacement = field(default_factory=_ExtendedLabelPlacement)
    style_stamp: int | None = None


class DatumLabelMirror:
    """Independent billboards, outside the geometric picking registry."""

    def __init__(self, renderer):
        self.renderer = renderer
        self.entries = {}

    def sync(self, records, mirror):
        missing = set(self.entries)
        for key, (label, source, enabled) in records.items():
            plane = mirror.actor(key)
            if plane is None:
                continue
            missing.discard(key)
            entry = self.entries.get(key)
            if entry is None or entry.source is not label:
                self._remove(key)
                actor = vtkBillboardTextActor3D()
                actor.PickableOff()
                actor.UseBoundsOff()
                self.renderer.AddViewProp(actor)
                entry = self.entries[key] = _MirroredDatumLabel(label, actor)
            self._sync_label(entry, source, plane, enabled)
        for key in missing:
            self._remove(key)

    def _sync_label(self, entry, source, plane, enabled):
        label, actor = entry.source, entry.actor
        name, style = label.GetInput(), label.GetTextProperty()
        if actor.GetInput() != name:
            actor.SetInput(name)
        style_stamp = style.GetMTime()
        if entry.style_stamp != style_stamp:
            actor.GetTextProperty().ShallowCopy(style)
            entry.style_stamp = style_stamp
        # Visibility of the primary billboard is camera-local. A caption
        # clipped there can still be visible on a secondary copy of its plane.
        visible = enabled and source.GetVisibility() and plane.GetVisibility()
        frame = extended_datum_frame(plane)
        if visible and frame is not None:
            visible = entry.placement.update(self.renderer, actor, frame)
        if visible and frame is None:
            entry.placement.stamp = None
            if actor.GetPosition() != label.GetPosition():
                actor.SetPosition(*label.GetPosition())
        _set_visible(actor, visible)

    def _remove(self, key):
        if entry := self.entries.pop(key, None):
            self.renderer.RemoveViewProp(entry.actor)

    def close(self):
        for key in tuple(self.entries):
            self._remove(key)
