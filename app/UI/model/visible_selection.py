"""Use the viewport depth buffer when window selection is limited to visible objects."""
import numpy as np
import vtk
from vtk.util.numpy_support import vtk_to_numpy


def visible_cells(renderer, start, end, solid=None):
    width, height = renderer.GetRenderWindow().GetSize()
    if width <= 0 or height <= 0:
        return {}
    x0, x1 = sorted(int(np.clip(point[0], 0, width - 1)) for point in (start, end))
    y0, y1 = sorted(int(np.clip(point[1], 0, height - 1)) for point in (start, end))
    selector = vtk.vtkHardwareSelector()
    selector.SetRenderer(renderer)
    selector.SetFieldAssociation(vtk.vtkDataObject.FIELD_ASSOCIATION_CELLS)
    selector.SetArea(x0, y0, x1, y1)
    # Hidden-line style uses a depth-only solid with no triangle wires.
    # Select its actual faces for the ID pass, not its temporary draw style.
    prop = solid.GetProperty() if solid is not None else None
    wire = prop is not None and prop.GetRepresentation() == vtk.VTK_WIREFRAME
    if wire:
        hidden_lines = renderer.GetUseHiddenLineRemoval()
        renderer.SetUseHiddenLineRemoval(False)
        prop.SetRepresentationToSurface()
    try:
        result = selector.Select()
    finally:
        if wire:
            prop.SetRepresentationToWireframe()
            renderer.SetUseHiddenLineRemoval(hidden_lines)
    visible = {}
    if result is not None:
        for i in range(result.GetNumberOfNodes()):
            node = result.GetNode(i)
            actor = node.GetProperties().Get(vtk.vtkSelectionNode.PROP())
            ids = node.GetSelectionList()
            if actor is not None and ids is not None:
                visible.setdefault(actor, set()).update(vtk_to_numpy(ids).tolist())
    return visible
