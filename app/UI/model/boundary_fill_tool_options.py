"""Exact independently adjusted splitting tools for Boundary Fill partitions."""
from math import isfinite

import build123d as cad

from UI.model.boundary_fill import _corners, _plane_intersections, _plane_tool
from UI.model.conical_surface_offset import conical_offset
from UI.model.cylindrical_surface_offset import cylindrical_offset
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, extend_round_split_tool
from UI.model.round_surface_thicken import spherical_offset
from UI.model.surface_body import planar_offset
from UI.model.toroidal_surface_tools import extend_toroidal_split_tool, toroidal_offset

BOUNDARY_TOOL_OPTIONS = 'tool_options'
BOUNDARY_TOOL_OPTIONS_VERSION = 291
MAX_OFFSET = 1.e6
_OFFSETTERS = {
    cad.GeomType.PLANE: lambda face, distance: planar_offset(face, distance).face,
    cad.GeomType.CYLINDER: lambda face, distance: cylindrical_offset(face, distance).face,
    cad.GeomType.CONE: lambda face, distance: conical_offset(face, distance).face,
    cad.GeomType.SPHERE: spherical_offset,
    cad.GeomType.TORUS: toroidal_offset,
}


def tool_identity(record):
    return {key: value for key, value in record.items() if key != BOUNDARY_TOOL_OPTIONS}


def read_tool_options(record, number=None):
    if BOUNDARY_TOOL_OPTIONS not in record:
        return False, 0.
    options = record[BOUNDARY_TOOL_OPTIONS]
    if (record.get('kind') not in ('plane', 'face', 'surface') or not isinstance(options, dict)
            or set(options) != {'extend', 'offset'} or type(options['extend']) is not bool
            or options['extend'] and record['kind'] == 'plane'):
        raise ValueError('Invalid Boundary Fill splitting tool options.')
    offset = options['offset']
    if isinstance(offset, str):
        if not offset.strip() or len(offset) > 1024:
            raise ValueError('Invalid Boundary Fill offset expression.')
        if number is not None:
            offset = number(offset, 'length')
    if not isinstance(offset, str) and (type(offset) not in (int, float)
                                         or not isfinite(offset) or abs(offset) > MAX_OFFSET):
        raise ValueError('Boundary Fill tool offset must be within ±1,000,000 mm.')
    return options['extend'], offset


def adjust_plane(plane, distance):
    if not distance:
        return plane
    return cad.Plane(plane.origin + plane.z_dir*distance, x_dir=plane.x_dir, z_dir=plane.z_dir)


def adjust_sheet(face, extend, distance):
    if not (extend or distance):
        return face
    if not isinstance(face, cad.Face) or not face.is_valid or face.geom_type not in _OFFSETTERS:
        raise ValueError('Adjust one exact planar, cylindrical, conical, spherical or toroidal face.')
    return _OFFSETTERS[face.geom_type](face, distance) if distance else face


def extend_sheets(stock, planes, entries):
    """Build finite representatives without letting tool bounds grow iteratively.

    Plane arrangements contribute finite vertices. Cylinder/cone extension
    needs a bounded envelope; an arbitrary default radius or length would let
    the resulting topology depend on a hidden unit or viewport setting.
    """
    if not any(flag for _, flag in entries):
        return tuple(face for face, _ in entries)
    extended_planes = [cad.Plane(face) for face, flag in entries
                       if flag and face.geom_type == cad.GeomType.PLANE]
    finite = [*stock, *(face for face, _ in entries)]
    vertices = _plane_intersections((*planes, *extended_planes))
    points = [point for shape in finite for point in _corners(shape.bounding_box())]
    envelope = cad.Compound([*finite, *(cad.Vertex(*tuple(p)) for p in vertices)])
    points.extend(vertices)
    result = []
    for face, extend in entries:
        if not extend:
            result.append(face)
        elif face.geom_type == cad.GeomType.PLANE:
            result.append(_plane_tool(cad.Plane(face), points))
        elif face.geom_type == cad.GeomType.TORUS:
            result.append(extend_toroidal_split_tool(face))
        elif face.geom_type in ROUND_SUPPORT_TYPES:
            if face.geom_type != cad.GeomType.SPHERE and not stock and not vertices and len(entries) < 2:
                raise ValueError('Extend this analytic sheet against stock or other finite tools.')
            result.append(extend_round_split_tool(face, envelope))
    return tuple(result)
