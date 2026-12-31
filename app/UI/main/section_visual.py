"""Non-destructive VTK Section Analysis; the canonical CAD actor stays intact."""

from dataclasses import dataclass

import pyvista as pv
from vtkmodules.vtkCommonCore import reference
from vtkmodules.vtkCommonDataModel import vtkPlane, vtkStaticCellLocator

from UI.model.section_cap import SectionCap, section_hatch


@dataclass(frozen=True)
class SectionBody:
    identity: int
    surface: object
    color: object = None
    solid: object = None


@dataclass
class _CapProps:
    pipeline: SectionCap
    surface: object = None
    lines: object = None
    cap_data: object = None
    hatch_data: object = None
    hatch_basis: tuple | None = None
    locator: object = None


class SectionVisual:
    """Attach one owned clipping plane and disposable cap overlays.

    The mapper keeps its original dataset and face IDs, so rendering and
    selection continue to use a canonical model. Caps are visual only.
    """

    def __init__(self, plotter):
        self.plotter = plotter
        self.plane = vtkPlane()
        self.mappers = {}
        self.parts = {}
        self._geometry = None

    @staticmethod
    def _address(prop):
        return prop.GetAddressAsString('')

    def _sync_mappers(self, mappers):
        plane_id = self._address(self.plane)
        next_mappers = {self._address(mapper): mapper for mapper in mappers if mapper is not None}
        changed = False
        for key in list(self.mappers):
            if key not in next_mappers:
                self.mappers[key].RemoveClippingPlane(self.plane)
                changed = True
        for mapper in next_mappers.values():
            # Native shallow copies may share the same clipping collection.
            # Do not append a second instance when that has already happened.
            existing = mapper.GetClippingPlanes()
            if existing is None or all(self._address(existing.GetItemAsObject(i)) != plane_id
                                       for i in range(existing.GetNumberOfItems())):
                mapper.AddClippingPlane(self.plane)
                changed = True
        self.mappers = next_mappers
        return changed

    def obscures_pick(self, renderer, pixel, hit):
        """A non-pickable slice face still blocks the CAD surface behind it."""
        if not self.parts:
            return False
        renderer.SetDisplayPoint(*pixel, 0.)
        renderer.DisplayToWorld()
        x, y, z, w = renderer.GetWorldPoint()
        if not w:
            return False
        start = (x / w, y / w, z / w)
        if self.plane.EvaluateFunction(start) >= 0. or self.plane.EvaluateFunction(hit) <= 1.e-7:
            return False
        for props in self.parts.values():
            if props.cap_data is None:
                continue
            if props.locator is None:
                locator = props.locator = vtkStaticCellLocator()
                locator.SetDataSet(props.cap_data)
                locator.BuildLocator()
            t, sub, cell = reference(0.), reference(0), reference(0)
            point, coordinates = [0.] * 3, [0.] * 3
            if props.locator.IntersectWithLine(start, hit, 1.e-7, t, point, coordinates, sub, cell):
                if float(t) < 1. - 1.e-8:
                    return True
        return False

    def _remove_part(self, identity):
        props = self.parts.pop(identity)
        for actor in (props.surface, props.lines):
            if actor is not None:
                self.plotter.remove_actor(actor, render=False)

    def clear(self, *, render=True):
        changed = self._sync_mappers(())
        for identity in tuple(self.parts):
            self._remove_part(identity)
            changed = True
        self._geometry = None
        if changed and render:
            self.plotter.render()
        return changed

    def refresh(self, primary, bodies, cut, parameters, *, extra_mappers=(), render=True):
        if primary is None or not primary.GetVisibility() or cut is None:
            return self.clear(render=render)
        signature = cut.origin, cut.retained_normal
        changed = signature != self._geometry
        if changed:
            self._geometry = signature
            self.plane.SetOrigin(cut.origin)
            self.plane.SetNormal(cut.retained_normal)
        changed = self._sync_mappers((primary.GetMapper(), *extra_mappers)) or changed
        visible = {body.identity: body for body in bodies}
        for identity in tuple(self.parts):
            if identity not in visible:
                self._remove_part(identity)
                changed = True
        for body in visible.values():
            if body.identity not in self.parts:
                self.parts[body.identity] = _CapProps(SectionCap())
            props = self.parts[body.identity]
            changed = self._set_cap_props(primary, cut, parameters, body, props) or changed
        if changed and render:
            self.plotter.render()
        return changed

    def _set_cap_props(self, primary, cut, parameters, body, props):
        props.pipeline.update_source(body.surface, body.solid)
        cap = props.pipeline.cap(cut)
        color = parameters.color if parameters.color_mode == 'custom' else body.color
        if color is None:
            color = primary.GetProperty().GetColor()
        changed, props.surface = self._update_actor(f'section_cap_{body.identity}', props.surface,
                                                    props.cap_data, cap, color)
        line_coordinates = cut.origin, cut.x_axis, cut.y_axis
        if parameters.hatch and cap is not None:
            hatch = (section_hatch(cap, cut) if props.hatch_basis != line_coordinates or props.cap_data is not cap
                     else props.hatch_data)
        else:
            hatch = None
        line_color = self._hatch_color(color)
        update, props.lines = self._update_actor(f'section_hatch_{body.identity}', props.lines,
                                                props.hatch_data, hatch, line_color, line=True)
        if props.cap_data is not cap:
            props.locator = None
        props.cap_data, props.hatch_data = cap, hatch
        props.hatch_basis = line_coordinates if parameters.hatch else None
        return changed or update

    @staticmethod
    def _hatch_color(color):
        rgb = pv.Color(color).float_rgb
        return tuple(channel * .57 if max(rgb) > .40 else .45 + channel * .45 for channel in rgb)

    def _update_actor(self, name, actor, previous, current, color, *, line=False):
        if current is None:
            if actor is not None:
                self.plotter.remove_actor(actor, render=False)
            return actor is not None, None
        rgb = pv.Color(color).float_rgb
        if actor is not None and not self.plotter.renderer.HasViewProp(actor):
            # Rebuilding a display style can remove a transient actor even
            # when the section plane and cached geometry have not changed.
            actor = None
        if actor is None:
            actor = self.plotter.add_mesh(current, name=name, color=rgb, lighting=False,
                                          pickable=False, reset_camera=False, render=False,
                                          show_scalar_bar=False, line_width=1.)
            actor.UseBoundsOff()
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.ScalarVisibilityOff()
            if line:
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -8.)
            return True, actor
        changed = previous is not current
        if changed:
            actor.GetMapper().SetInputData(current)
        prop = actor.GetProperty()
        if prop.GetColor() != rgb:
            prop.SetColor(*rgb)
            changed = True
        return changed, actor
