"""Trim a native surface to the overlap with, or outside of, one closed solid."""
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FACE
from OCP.TopoDS import TopoDS, TopoDS_Iterator

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.surface_body import SOLID_TRIM_SURFACE_KIND, SurfaceBody


def solid_trim_arguments(args):
    if (set(args) != {'tool', 'operation'} or args['operation'] not in ('keep', 'remove')
            or not isinstance(tool := args['tool'], dict) or set(tool) != {'feature_id', 'body_id'}
            or any(not isinstance(value, str) or not value for value in tool.values())):
        raise ValueError('Choose a saved trim solid and either Keep or Remove.')
    return tool['feature_id'], tool['body_id']


def _partition(source, solid, algorithm):
    copied = [BRepBuilderAPI_Copy(item.wrapped, True, False) for item in (source, solid)]
    if not all(item.IsDone() for item in copied):
        raise ValueError('Could not copy the surface and trim solid.')
    operation = algorithm(*(item.Shape() for item in copied))
    if not operation.IsDone():
        raise ValueError('The exact surface trim by solid failed.')

    def faces(shape):
        if shape.IsNull():
            return
        if shape.ShapeType() == TopAbs_COMPOUND:
            it = TopoDS_Iterator(shape)
            while it.More():
                yield from faces(it.Value())
                it.Next()
        elif shape.ShapeType() == TopAbs_FACE:
            result = cad.Face(TopoDS.Face_s(shape))
            if (not result.is_valid or result.geom_type != source.geom_type
                    or not math.isfinite(result.area) or result.area <= 1.e-9
                    or not result.outer_wire().is_closed or any(not w.is_closed for w in result.inner_wires())):
                raise ValueError('The trim would not leave valid exact face regions.')
            yield result
        else:
            raise ValueError('The trim left ambiguous edge or point contacts.')

    return tuple(faces(operation.Shape()))


def trim_surface_with_solid(surface, tool_shape, names, args):
    _, identity = solid_trim_arguments(args)
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose one valid surface face to trim.')
    source = surface.face
    if not source.is_valid or not math.isfinite(source.area) or source.area <= 1.e-9:
        raise ValueError('Choose one valid surface face to trim.')
    if not callable(getattr(tool_shape, 'solids', None)) or not (bodies := tool_shape.solids()):
        raise ValueError('The saved trim solid is missing or ambiguous.')
    body = bodies[resolve_solid_body_reference(identity, bodies, tuple(names))]
    if not body.is_valid or not math.isfinite(body.volume) or body.volume <= 1.e-9:
        raise ValueError('Choose one valid closed trim solid.')
    inside = _partition(source, body, BRepAlgoAPI_Common)
    outside = _partition(source, body, BRepAlgoAPI_Cut)
    all_faces = (*inside, *outside)
    if (not inside or not outside or not math.isclose(sum(face.area for face in all_faces), source.area,
                                                     rel_tol=5.e-7, abs_tol=1.e-8)):
        raise ValueError('The solid must divide the surface into nonempty, complementary regions.')
    retained = inside if args['operation'] == 'keep' else outside
    if len(retained) != 1:
        raise ValueError('The selected trim operation must leave one connected surface face.')
    face, = retained
    # OCC split faces use the same underlying surface and parameterization;
    # enforce the input occurrence orientation explicitly.
    if face.wrapped.Orientation() != source.wrapped.Orientation():
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    return SurfaceBody(face, SOLID_TRIM_SURFACE_KIND)
