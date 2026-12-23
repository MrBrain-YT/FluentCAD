"""Non-destructive native extraction of one stable solid-face occurrence."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopoDS import TopoDS

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, SurfaceBody


def solid_face_extraction_reference(graph, index):
    solid, source_id = graph.latest_solid, graph.latest_solid_id
    if solid is None or type(index) is not int or not 0 <= index < len(solid.faces()):
        raise ValueError('Select a solid face to extract.')
    ref = make_reference(source_id, solid, 'face', index, graph.body_names.get(source_id), body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('An extracted face needs a unique stable body identity.')
    ref['track_survivors'] = False
    return ref


def extract_solid_face(source, source_id, parameters, names):
    if (not callable(getattr(source, 'solids', None)) or not source.solids() or set(parameters) != {'face'}
            or not isinstance(ref := parameters['face'], dict)
            or ref.get('kind') != 'face' or ref.get('version') != 3 or ref.get('body_frame') is not True
            or ref.get('track_survivors') is not False):
        raise ValueError('An extracted face needs a unique stable body identity.')
    native = source.faces()[resolve_reference(ref, source, source_id, body_names=names)]
    return SurfaceBody(independent_exact_face(native), EXTRACT_SOLID_FACE_KIND)


def independent_exact_face(native):
    copier = BRepBuilderAPI_Copy(native.wrapped, True, False)
    if not copier.IsDone():
        raise ValueError('Could not extract an independent exact face.')
    copied = cad.Face(TopoDS.Face_s(copier.Shape()))
    if (copied.wrapped.IsPartner(native.wrapped) or copied.geom_type != native.geom_type or not copied.is_valid
            or not math.isfinite(copied.area) or copied.area <= 1.e-9
            or copied.wrapped.Orientation() != native.wrapped.Orientation()
            or len(copied.wires()) != len(native.wires()) or len(copied.edges()) != len(native.edges())
            or not math.isclose(copied.area, native.area, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('Could not extract an independent exact face.')
    return copied
