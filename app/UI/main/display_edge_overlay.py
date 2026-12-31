"""Non-selectable CAD outlines alongside the original scene mesh."""
from collections import OrderedDict
import weakref

import vtk

from UI.model.display_edges import build_display_curves, display_edge_mesh, posed_display_curves
from UI.model.display_styles import DEFAULT_EDGE_STRENGTH, DISPLAY_STYLES


# A low-alpha surface does not contribute visibly at 8-bit color precision,
# but remains an input to both vtkCellPicker and vtkHardwareSelector. In
# particular, do not set its visibility off, opacity to zero, or discard the
# fragment in a custom shader: those approaches also disable selection.
WIREFRAME_PICK_OPACITY = .00001
NO_TRIANGLE_WIRE = 'FluentCAD_NoTriangleWire'
MASK_CACHE_SIZE = 3


def _line_mapper():
    mapper = vtk.vtkPolyDataMapper()
    mapper.ScalarVisibilityOff()
    mapper.SetResolveCoincidentTopologyToPolygonOffset()
    # Pull explicit curves slightly forward of their tessellated surfaces. The
    # adjustment is deliberately small so an unrelated foreground solid still
    # occludes the edge.
    mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1., -2.)
    return mapper


def _line_actor(mapper, width):
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.PickableOff()
    actor.UseBoundsOff()
    actor.GetProperty().SetLighting(False)
    actor.GetProperty().SetLineWidth(width)
    actor.VisibilityOff()
    return actor


class DisplayEdgeOverlay:
    def __init__(self, renderer, *, shared_geometry=None):
        self.renderer = renderer
        self.shared_geometry = shared_geometry
        self.part = None
        self.curves = None
        self.visible = None
        self.mask_cache = OrderedDict()
        self.installed = False
        self.line_mapper = _line_mapper()
        self.line_actor = _line_actor(self.line_mapper, 1.15)
        self.silhouette_mapper = _line_mapper()
        self.silhouette_actor = _line_actor(self.silhouette_mapper, 1.05)
        self.silhouette = vtk.vtkPolyDataSilhouette()
        self.silhouette.SetEnableFeatureAngle(False)
        self.silhouette.SetBorderEdges(False)
        self.silhouette_mapper.SetInputConnection(self.silhouette.GetOutputPort())
        self._surface = None
        self._prepared_mesh = None
        self._welded_surface = None
        self._source_observer = None
        self._part_to_world = None
        self._camera = None
        self._parallel = None
        self._flagged = None
        self._flags_before = None
        self._camera_observer = None
        self._dimmed = False
        self._dimmed_matrix = vtk.vtkTransform()
        self.dimmed_curves = vtk.vtkTransformPolyDataFilter()
        self.dimmed_curves.SetTransform(self._dimmed_matrix)
        self.dimmed_merge = vtk.vtkAppendPolyData()
        self.dimmed_merge.AddInputConnection(self.dimmed_curves.GetOutputPort())
        self.dimmed_silhouette = vtk.vtkTransformPolyDataFilter()
        self.dimmed_silhouette.SetTransform(self._dimmed_matrix)
        self.dimmed_silhouette.SetInputConnection(self.silhouette.GetOutputPort())
        self.dimmed_merge.AddInputConnection(self.dimmed_silhouette.GetOutputPort())
        self._near_plane = vtk.vtkPlane()
        self.dimmed_clip = vtk.vtkClipPolyData()
        self.dimmed_clip.SetClipFunction(self._near_plane)
        self.dimmed_clip.SetInputConnection(self.dimmed_merge.GetOutputPort())
        self.section_plane = None
        self.dimmed_section = vtk.vtkClipPolyData()
        self.dimmed_section.SetInputConnection(self.dimmed_clip.GetOutputPort())
        self.dimmed_mapper = vtk.vtkPolyDataMapper2D()
        self.dimmed_mapper.SetInputConnection(self.dimmed_clip.GetOutputPort())
        self.dimmed_mapper.ScalarVisibilityOff()
        coords = vtk.vtkCoordinate()
        coords.SetCoordinateSystemToWorld()
        self.dimmed_mapper.SetTransformCoordinate(coords)
        self.dimmed_mapper.TransformCoordinateUseDoubleOn()
        self.dimmed_actor = vtk.vtkActor2D()
        self.dimmed_actor.SetMapper(self.dimmed_mapper)
        self.dimmed_actor.PickableOff()
        self.dimmed_actor.VisibilityOff()
        self.dimmed_actor.GetProperty().SetDisplayLocationToForeground()

    def set_section_plane(self, plane):
        if self.section_plane is plane:
            return False
        self.section_plane = plane
        self.dimmed_section.SetClipFunction(plane)
        source = self.dimmed_section if plane is not None else self.dimmed_clip
        self.dimmed_mapper.SetInputConnection(source.GetOutputPort())
        return True

    def _attach(self):
        if not self.installed:
            self.renderer.AddActor(self.line_actor)
            self.renderer.AddActor(self.silhouette_actor)
            self.renderer.AddViewProp(self.dimmed_actor)
            self.installed = True

    def _detach(self):
        if self.installed:
            self.renderer.RemoveActor(self.line_actor)
            self.renderer.RemoveActor(self.silhouette_actor)
            self.renderer.RemoveViewProp(self.dimmed_actor)
            self.installed = False
        self._stop_camera_observer()
        self._observe_source(None)
        self.silhouette.SetProp3D(None)

    def _disable_triangle_wire(self, mesh):
        # VTK's hidden-line pass fills depth from the wireframe actor's
        # surfaces, then draws only flagged triangle edges. Zero flags retain
        # the depth pass without showing the tessellation; the CAD lines run
        # in that same pass and respect the resulting depth buffer.
        if self._flagged is mesh:
            return
        self._restore_triangle_wire()
        point_data = mesh.GetPointData()
        previous = point_data.GetAttribute(vtk.vtkDataSetAttributes.EDGEFLAG)
        if previous is not None and previous.GetName() != NO_TRIANGLE_WIRE:
            self._flags_before = previous
        flags = vtk.vtkUnsignedCharArray()
        flags.SetName(NO_TRIANGLE_WIRE)
        flags.SetNumberOfComponents(1)
        flags.SetNumberOfTuples(mesh.GetNumberOfPoints())
        flags.FillComponent(0, 0)
        point_data.SetAttribute(flags, vtk.vtkDataSetAttributes.EDGEFLAG)
        self._flagged = mesh

    def _restore_triangle_wire(self):
        if self._flagged is None:
            return
        point_data = self._flagged.GetPointData()
        point_data.RemoveArray(NO_TRIANGLE_WIRE)
        if self._flags_before is not None:
            point_data.SetAttribute(self._flags_before, vtk.vtkDataSetAttributes.EDGEFLAG)
        self._flagged = self._flags_before = None

    def _set_part(self, part):
        if part is not self.part:
            self.curves = posed_display_curves(self.part, part, self.curves)
            self.part = part
            self.visible = None
            self._surface = None
            self._prepared_mesh = None
            self._welded_surface = None
            self.mask_cache.clear()
            self.line_mapper.SetInputData(vtk.vtkPolyData())
            self.silhouette.SetInputData(vtk.vtkPolyData())

    def _masked_lines(self, hidden):
        if self.shared_geometry is not None:
            return self.shared_geometry._masked_lines(hidden)
        if self.curves is None:
            self.curves = build_display_curves(self.part)
        if hidden not in self.mask_cache:
            self.mask_cache[hidden] = display_edge_mesh(self.curves, hidden)
            if len(self.mask_cache) > MASK_CACHE_SIZE:
                self.mask_cache.popitem(last=False)
        self.mask_cache.move_to_end(hidden)
        return self.mask_cache[hidden]

    def _geometry_surface(self, data):
        if self.shared_geometry is not None:
            return self.shared_geometry._geometry_surface(data)
        if data == self._prepared_mesh:
            return self._welded_surface
        self._prepared_mesh = data
        # The silhouette needs shared vertices across face boundaries. Do not
        # weld or otherwise replace the picker's indexed mesh: read only its
        # topology, deliberately excluding data arrays changed by Appearance.
        geometry = vtk.vtkPolyData()
        geometry.CopyStructure(data)
        weld = vtk.vtkCleanPolyData()
        weld.SetInputData(geometry)
        weld.SetTolerance(0.)
        weld.ConvertLinesToPointsOff()
        weld.ConvertPolysToLinesOff()
        weld.ConvertStripsToPolysOff()
        weld.Update()
        self._welded_surface = weld.GetOutput()
        return self._welded_surface

    def _sync_surface(self, source):
        data = source.GetMapper().GetInput()
        if data != self._surface:
            self._surface = data
            self.silhouette.SetInputData(self._geometry_surface(data))

    def _sync_camera(self, source):
        camera = self.renderer.GetActiveCamera()
        if camera is not self._camera:
            self._stop_camera_observer()
            self._camera = camera
            self.silhouette.SetCamera(camera)
        parallel = bool(camera.GetParallelProjection())
        if parallel != self._parallel:
            self._parallel = parallel
            if parallel:
                self.silhouette.SetDirectionToCameraVector()
            else:
                self.silhouette.SetDirectionToCameraOrigin()
        if source is not self._part_to_world:
            self._observe_source(source)
            self.silhouette.SetProp3D(source)
        if self._dimmed and self._camera_observer is None:
            overlay = weakref.ref(self)

            def camera_modified(*_):
                if (active := overlay()) is not None:
                    active._update_near_plane()

            self._camera_observer = camera.AddObserver(vtk.vtkCommand.ModifiedEvent, camera_modified)
        if self._dimmed:
            self._update_near_plane()

    def _observe_source(self, source):
        if self._source_observer is not None:
            self._part_to_world.RemoveObserver(self._source_observer)
            self._source_observer = None
        self._part_to_world = source
        if source is not None:
            overlay = weakref.ref(self)

            def source_modified(*_):
                if (active := overlay()) is not None:
                    active._sync_source_visibility()

            self._source_observer = source.AddObserver(vtk.vtkCommand.ModifiedEvent, source_modified)

    def _sync_source_visibility(self):
        source = self._part_to_world
        visible = source is not None and bool(source.GetVisibility())
        lines = self.line_mapper.GetInput()
        self.line_actor.SetVisibility(visible and lines is not None and lines.GetNumberOfLines() > 0)
        self.silhouette_actor.SetVisibility(visible)
        self.dimmed_actor.SetVisibility(visible and self._dimmed)

    def _stop_camera_observer(self):
        if self._camera_observer is not None:
            self._camera.RemoveObserver(self._camera_observer)
            self._camera_observer = None

    def _update_near_plane(self, *_):
        camera = self._camera
        direction = camera.GetDirectionOfProjection()
        distance = camera.GetClippingRange()[0]
        self._near_plane.SetNormal(*direction)
        self._near_plane.SetOrigin(*(position + vector * distance
                                    for position, vector in zip(camera.GetPosition(), direction)))

    def sync_camera(self):
        if self.installed and self._part_to_world is not None:
            self._sync_camera(self._part_to_world)

    def _style_lines(self, mode, high_contrast, hidden_dimming):
        # Viewport backgrounds are set independently from window palettes.
        rgb = self.renderer.GetBackground()
        dark = .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2] < .45
        if not DISPLAY_STYLES[mode].faces:
            color = (.79, .85, .91) if dark else (.15, .20, .25)
        else:
            color = (.21, .29, .36) if dark else (.19, .23, .27)
        if high_contrast:
            color = (.94, .94, .94) if dark else (.08, .08, .08)
        for actor, width in ((self.line_actor, 1.15), (self.silhouette_actor, 1.05)):
            actor.GetProperty().SetColor(*color)
            actor.GetProperty().SetLineWidth(width + (.6 if high_contrast else 0.))
        # The 2D layer draws all relevant curves lightly. Visible curves
        # underneath already use the identical color, so dim ink does not
        # change them; occluded curves remain distinguishable.
        dim_property = self.dimmed_actor.GetProperty()
        dim_property.SetColor(*color)
        dim_property.SetOpacity(min(.999, hidden_dimming / 100.))
        dim_property.SetLineWidth(1.)

    def close(self):
        self._detach()
        self._restore_triangle_wire()
        self._set_part(None)

    def configure_depth_mask(self, source, required):
        if self.shared_geometry is not None:
            return
        mesh = source.GetMapper().GetInput() if source is not None and source.GetMapper() is not None else None
        if required and isinstance(mesh, vtk.vtkPolyData) and mesh.GetNumberOfPolys():
            self._disable_triangle_wire(mesh)
        else:
            self._restore_triangle_wire()

    def show(self, mode, part, source, hidden=(), *, high_contrast=False, hidden_dimming=DEFAULT_EDGE_STRENGTH,
             manage_depth_mask=True):
        self._set_part(part)
        style = DISPLAY_STYLES[mode]
        if not style.visible_edges or part is None or source is None:
            self._detach()
            if manage_depth_mask:
                self._restore_triangle_wire()
            return False
        mesh = source.GetMapper().GetInput()
        if not isinstance(mesh, vtk.vtkPolyData) or mesh.GetNumberOfPolys() == 0:
            self._detach()
            if manage_depth_mask:
                self._restore_triangle_wire()
            return False
        needs_depth = style.depth_mask
        # Only the canonical overlay owns flags on the shared mapper input.
        if manage_depth_mask:
            self.configure_depth_mask(source, needs_depth)
        for overlay in (self.line_actor, self.silhouette_actor):
            if needs_depth:
                overlay.GetProperty().SetRepresentationToWireframe()
            else:
                overlay.GetProperty().SetRepresentationToSurface()
        hidden = frozenset(hidden)
        if hidden != self.visible or self.line_mapper.GetInput() is None:
            lines = self._masked_lines(hidden)
            self.line_mapper.SetInputData(lines)
            self.dimmed_curves.SetInputData(lines)
            self.visible = hidden
        self._dimmed = style.hidden_edges and hidden_dimming > 0
        if not self._dimmed:
            self._stop_camera_observer()
        self._sync_surface(source)
        self._sync_camera(source)
        # Match the underlying part pose without making the supplemental
        # actors candidates for selection, camera fitting, or measurements.
        matrix = source.GetMatrix()
        self.line_actor.SetUserMatrix(matrix)
        self.silhouette_actor.SetUserMatrix(matrix)
        if self._dimmed:
            self._dimmed_matrix.SetMatrix(matrix)
        self._style_lines(mode, high_contrast, hidden_dimming)
        self._sync_source_visibility()
        self._attach()
        return True
