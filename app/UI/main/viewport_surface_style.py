"""Renderer-local surface styling without mutating the shared CAD mesh."""
import vtk

from UI.main.body_coloring import COLOR_ARRAY
from UI.main.display_edge_overlay import WIREFRAME_PICK_OPACITY
from UI.model.display_styles import DISPLAY_STYLES


def apply_viewport_surface_style(actor, style_key, *, linework):
    """Apply display only; face identifiers, scalars and topology stay intact.

    The caller must pass a local mapper for a pane whose style is independent.
    VTK actors in native secondary renderers are not wrapped PyVista objects.
    """
    if actor is None:
        return
    style = DISPLAY_STYLES[style_key]
    prop = actor.GetProperty()
    prop.SetEdgeVisibility(style.faces and style.visible_edges and not linework)
    opacity = .28 if style.translucent else 1.
    if not style.faces and not style.depth_mask and linework:
        opacity = WIREFRAME_PICK_OPACITY
    prop.SetOpacity(opacity)
    if not style.faces and (style.depth_mask or not linework):
        prop.SetRepresentationToWireframe()
    else:
        prop.SetRepresentationToSurface()

    mapper = actor.GetMapper()
    if mapper is None:
        return
    mesh = mapper.GetInputDataObject(0, 0)
    colors = mesh.GetCellData().GetArray(COLOR_ARRAY) if isinstance(mesh, vtk.vtkDataSet) else None
    if style.faces and colors is not None:
        mapper.SetScalarModeToUseCellFieldData()
        mapper.SetColorModeToDirectScalars()
        mapper.SelectColorArray(COLOR_ARRAY)
        mapper.ScalarVisibilityOn()
    else:
        mapper.ScalarVisibilityOff()
