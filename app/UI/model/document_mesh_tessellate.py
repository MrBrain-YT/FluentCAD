"""Generate an independent document mesh from one solid's world geometry."""
from UI.model.document_mesh import TriangleGeometry
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_export import MESH_REFINEMENT, prepare_mesh


def tessellate_solid_mesh(part, index, refinement, *, cancelled=None):
    if refinement not in MESH_REFINEMENT:
        raise ValueError('Choose a supported tessellation refinement.')
    if cancelled is not None and cancelled():
        return None
    deviation, normal_angle = MESH_REFINEMENT[refinement]
    # The exporter meshes a fresh OCC copy, welds shared face vertices and
    # returns world-space indexed triangles. Do not write a temporary export.
    prepared = prepare_mesh(part, (index,), format_name='3mf', separate=True,
                            deviation=deviation, normal_angle=normal_angle)
    if cancelled is not None and cancelled():
        return None
    native, = prepared.meshes_3mf
    result = TriangleGeometry(native.points.astype('<f8', copy=False).tobytes(),
                              native.facets.astype('<u4', copy=False).tobytes())
    if diagnose_mesh(result).issues:
        raise ValueError('The selected solid did not produce a closed, consistent mesh.')
    return result
