"""Nonselectable Timeline rendering for currently visible sketch geometry."""

import vtk


def visible_sketch_sources(manager, feature_ids):
    """Use only the original props for shown curves, never generated profiles."""
    sources = []
    for identity in sorted(feature_ids):
        for actor in manager.sketch_spatial_by_feature.get(identity, ()):
            if actor not in manager.sketch_curve_sources or not actor.GetVisibility():
                continue
            data = actor.GetMapper().GetInput()
            if isinstance(data, vtk.vtkPolyData) and data.GetNumberOfLines():
                matrix = actor.GetMatrix()
                stamp = (actor.GetAddressAsString(''), data.GetAddressAsString(''),
                         data.GetMeshMTime(), matrix.GetMTime())
                sources.append((data, matrix, stamp))
    return sources


def combined_sketch_curves(sources):
    """Convert actor-local polylines to world coordinates in one overlay prop."""
    if not sources:
        return None
    transforms = []
    combine = vtk.vtkAppendPolyData()
    for data, matrix, _stamp in sources:
        if matrix.IsIdentity():
            combine.AddInputData(data)
        else:
            placement = vtk.vtkTransform()
            placement.SetMatrix(matrix)
            instance = vtk.vtkTransformPolyDataFilter()
            instance.SetInputData(data)
            instance.SetTransform(placement)
            combine.AddInputConnection(instance.GetOutputPort())
            transforms.append(instance)
    combine.Update()
    result = combine.GetOutput()
    return result if result.GetNumberOfLines() else None
