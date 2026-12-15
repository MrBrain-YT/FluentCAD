"""Synchronize scene props into a secondary native renderer without remeshing."""
from dataclasses import dataclass

import vtk

from UI.model.construction_display import extended_datum_frame, extend_datum_actor, forget_datum_actor


# vtkProperty::DeepCopy in VTK 9.5 copies texture pointers without registering
# references. Repeated pane refreshes can free a texture still in use. For our
# textured solid actor copy its render settings and register its PBR maps explicitly.
_TEXTURED_PROPERTIES = (
    'Ambient', 'AmbientColor', 'Diffuse', 'DiffuseColor', 'Specular', 'SpecularColor',
    'SpecularPower', 'Opacity', 'Lighting', 'Interpolation', 'Representation', 'Shading',
    'Metallic', 'Roughness', 'OcclusionStrength', 'BaseIOR', 'NormalScale',
    'EmissiveFactor', 'ShowTexturesOnBackface', 'FrontfaceCulling', 'BackfaceCulling',
    'EdgeVisibility', 'EdgeColor', 'EdgeOpacity',
    'VertexVisibility', 'VertexColor', 'LineWidth', 'PointSize', 'RenderLinesAsTubes',
    'RenderPointsAsSpheres',
)


def same_vtk_texture(left, right):
    """Texture wrapper equality does not compare the underlying VTK image."""
    return left is right or (
        left is not None and right is not None
        and left.GetAddressAsString('') == right.GetAddressAsString('')
    )


def copy_viewport_property(target, source):
    maps = tuple((name, source.GetTexture(name)) for name in ('materialTex', 'albedoTex'))
    if all(texture is None for _, texture in maps):
        target.DeepCopy(source)
        return
    for name in _TEXTURED_PROPERTIES:
        getattr(target, f'Set{name}')(getattr(source, f'Get{name}')())
    # The shipped VTK 9.3 uses LineWidth for polygon edge thickness. Preserve
    # the separate controls only on newer releases exposing both accessors.
    for name in ('EdgeWidth', 'UseLineWidthForEdgeThickness'):
        setter = getattr(target, f'Set{name}', None)
        getter = getattr(source, f'Get{name}', None)
        if setter is not None and getter is not None:
            setter(getter())
    for name, texture in maps:
        old = target.GetTexture(name)
        if same_vtk_texture(old, texture):
            continue
        if old is not None:
            target.RemoveTexture(name)
        if texture is not None:
            target.SetTexture(name, texture)


@dataclass(frozen=True)
class ViewportHit:
    name: str
    cell_id: int
    position: tuple[float, float, float]


@dataclass
class _Mirror:
    source: object
    prop: object
    transform: object
    timestamp: tuple | None = None
    local_mapper: object | None = None


def capture_scene_props(actors):
    """Read canonical VTK state once, immediately before synchronizing panes."""
    props = {}
    for name, source in actors.items():
        if isinstance(source, vtk.vtkActor) and (mapper := source.GetMapper()) is not None:
            mesh = mapper.GetInputDataObject(0, 0)
            version = source.GetMTime(), mapper.GetMTime(), mesh.GetMTime() if mesh is not None else -1
            props[name] = (source, mapper, mesh, version)
    return props


class ViewportActorMirror:
    """Independent actor properties, shared pipeline and stable canonical names.

    The caller supplies only scene geometry. 2D labels, the selection overlay,
    and camera-dependent silhouettes belong to the owning pane, not this map.
    """

    def __init__(self, renderer, *, independent_mappers=()):
        self.renderer = renderer
        # Only actors whose display differs need a local mapper. Shallow
        # copies retain the owning VTK data/pipeline, not a second mesh.
        self.independent_mappers = frozenset(independent_mappers)
        self._mirrors = {}
        self._sources_by_prop = {}
        self._picker = vtk.vtkCellPicker()
        self._picker.SetTolerance(.004)
        self._picker.PickFromListOn()

    def _remove(self, name):
        entry = self._mirrors.pop(name)
        self._sources_by_prop.pop(entry.prop, None)
        forget_datum_actor(entry.prop)
        self.renderer.RemoveActor(entry.prop)

    def sync(self, actors):
        return self.sync_captured(capture_scene_props(actors))

    def sync_captured(self, props):
        changed = False
        for name, entry in tuple(self._mirrors.items()):
            state = props.get(name)
            if state is None or state[0] != entry.source:
                self._remove(name)
                changed = True
        for name, (source, mapper, mesh, version) in props.items():
            entry = self._mirrors.get(name)
            if entry is None:
                prop = vtk.vtkActor()
                transform = vtk.vtkMatrix4x4()
                prop.SetUserMatrix(transform)
                entry = self._mirrors[name] = _Mirror(source, prop, transform)
                self._sources_by_prop[prop] = name
                self.renderer.AddActor(prop)
            if version != entry.timestamp:
                frame = extended_datum_frame(source)
                self._copy_changes(entry, mapper, mesh, independent=name in self.independent_mappers,
                                   already_extended=frame is not None and extended_datum_frame(entry.prop) is not None)
                if frame is not None:
                    extend_datum_actor(entry.prop, self.renderer, frame)
                entry.timestamp = version
                changed = True
        return changed

    @staticmethod
    def _copy_changes(entry, mapper, mesh, *, independent, already_extended=False):
        source, prop = entry.source, entry.prop
        if already_extended:
            pass  # The mirrored mapper uses this pane's own frustum and mesh.
        elif independent:
            if entry.local_mapper is None or entry.local_mapper.GetClassName() != mapper.GetClassName():
                entry.local_mapper = mapper.NewInstance()
            entry.local_mapper.ShallowCopy(mapper)
            # vtkDataSetMapper does not copy input connections in all VTK
            # builds. Share the original pipeline explicitly when available.
            connection = mapper.GetInputConnection(0, 0)
            if connection is not None:
                entry.local_mapper.SetInputConnection(0, connection)
            elif mesh is not None:
                entry.local_mapper.SetInputDataObject(0, mesh)
            prop.SetMapper(entry.local_mapper)
        else:
            prop.SetMapper(mapper)
        shader = source.GetShaderProperty()
        if prop.GetShaderProperty() != shader:
            # The program itself is shared, but VTK evaluates camera matrices
            # against the renderer currently drawing this actor.
            prop.SetShaderProperty(shader)
        if prop.GetTexture() != source.GetTexture():
            prop.SetTexture(source.GetTexture())
        prop.SetVisibility(source.GetVisibility())
        prop.SetPickable(source.GetPickable())
        prop.SetUseBounds(source.GetUseBounds())
        entry.transform.DeepCopy(source.GetMatrix())
        copy_viewport_property(prop.GetProperty(), source.GetProperty())

    def actor(self, name):
        entry = self._mirrors.get(name)
        return entry.prop if entry is not None else None

    def pick(self, pixel):
        if pixel is None or not self.renderer.IsInViewport(*pixel):
            return None
        picker = self._picker
        picker.InitializePickList()
        for prop in self._sources_by_prop:
            if prop.GetVisibility() and prop.GetPickable():
                picker.AddPickList(prop)
        if not picker.Pick(*pixel, 0., self.renderer):
            return None
        name = self._sources_by_prop.get(picker.GetActor())
        cell = picker.GetCellId()
        return ViewportHit(name, cell, tuple(picker.GetPickPosition())) if name and cell >= 0 else None

    def clear(self):
        for name in tuple(self._mirrors):
            self._remove(name)
        self._picker.InitializePickList()
