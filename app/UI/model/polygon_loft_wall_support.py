"""Reviewed complete polygon wall support for exact Loft end continuity."""
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

POLYGON_WALL_ENDS = 'loft_polygon_wall_ends'
POLYGON_WALL_ARCHIVE = 457


def polygon_wall_records(args):
    if POLYGON_WALL_ENDS not in args:
        return {}
    rows = args[POLYGON_WALL_ENDS]
    from UI.model.polygon_direction_loft import POLYGON_DIRECTION

    if (args.get(POLYGON_DIRECTION) is not True or not isinstance(rows, dict)
            or not rows or rows.keys() - {'start', 'end'}):
        raise ValueError('Polygon wall supports require the Polygon Direction mode.')
    directions = args.get('loft_takeoff', {})
    if not isinstance(directions, dict) or rows.keys() & directions.keys():
        raise ValueError('Choose either Direction or polygon wall continuity per end.')
    for row in rows.values():
        if (not isinstance(row, dict) or row.keys() != {'source_id', 'body', 'mode', 'weight'}
                or row['mode'] not in ('tangent', 'curvature')
                or any(not isinstance(row[key], str) or not 1 <= len(row[key]) <= 256 for key in ('source_id', 'body'))
                or type(row['weight']) not in (int, float, str)):
            raise ValueError('Select a named support body and a valid Polygon Loft end weight.')
        if (type(row['weight']) is str and not 1 <= len(row['weight']) <= 256
                or type(row['weight']) in (int, float) and not .1 <= row['weight'] <= 5.):
            raise ValueError('Polygon wall Tangency Weight must be between 0.1 and 5.')
    return rows


def polygon_wall_dependencies(args):
    return {row['source_id'] for row in polygon_wall_records(args).values()}


def resolve_polygon_wall_bodies(rows, results, names, number):
    resolved = {}
    for side, row in rows.items():
        source = row['source_id']
        shape = results.get(source)
        body_names = names.get(source, ())
        matches = [index for index, name in enumerate(body_names) if name == row['body']]
        if shape is None or not hasattr(shape, 'solids') or len(matches) != 1:
            raise ValueError('The reviewed Polygon Loft support body is missing or ambiguous.')
        bodies = tuple(shape.solids())
        index, = matches
        if index >= len(bodies):
            raise ValueError('The reviewed Polygon Loft support body is missing or ambiguous.')
        weight = number(row['weight'])
        if not .1 <= weight <= 5.:
            raise ValueError('Polygon wall Tangency Weight must be between 0.1 and 5.')
        resolved[side] = (row['mode'], bodies[index], weight)
    return resolved


def _matches_edge(edge, p, q, tol):
    if edge.geom_type != cad.GeomType.LINE:
        return False
    a, b = edge.position_at(0.), edge.position_at(1.)
    return ((a-p).length <= tol and (b-q).length <= tol
            or (a-q).length <= tol and (b-p).length <= tol)


def _plane_normal(face, tolerance):
    if not face.is_valid:
        return None
    if face.geom_type == cad.GeomType.PLANE:
        return face.normal_at()
    if face.geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
        return None
    # The taper kernel can store a planar side as a tensor surface. Check
    # every pole of its actual world-space support, not samples of the face.
    adaptor = BRepAdaptor_Surface(face.wrapped)
    surface = adaptor.Bezier() if face.geom_type == cad.GeomType.BEZIER else adaptor.BSpline()
    if surface.NbUPoles() * surface.NbVPoles() > 256:
        return None
    normal = face.normal_at()
    anchor = cad.Vector(surface.Pole(1, 1).Coord())
    for u in range(1, surface.NbUPoles()+1):
        for v in range(1, surface.NbVPoles()+1):
            value = surface.Weight(u, v)
            point = cad.Vector(surface.Pole(u, v).Coord())
            if not math.isfinite(value) or value <= 0. or abs((point-anchor).dot(normal)) > tolerance:
                return None
    return normal


def planar_wall_slopes(frame, height, contours, body, side, tolerance):
    """Verify a complete finite planar continuation on the outside of an end.

    The adjacent wall is locally given by n·xy = d + m(z-z₀). Requiring
    exact incident edges ties that law to the actual finite support, not an
    infinite plane or a tangent approximation. Its curvature is identically
    zero, so matching first derivative and zero second derivative is G2.
    """
    if not isinstance(body, cad.Solid) or not body.is_valid or side not in ('start', 'end'):
        raise ValueError('Select one valid solid as the Polygon Loft wall support.')
    faces = tuple(body.faces())
    if not faces or len(faces) > 384:
        raise ValueError('Polygon Loft wall support exceeds the planar face review budget.')
    candidates = []
    for face in faces:
        n = _plane_normal(face, tolerance)
        if n is None:
            continue
        normal = np.asarray([n.dot(frame.x_dir), n.dot(frame.y_dir)])
        norm = np.linalg.norm(normal)
        if norm <= 1.e-7:
            continue
        ends = [(edge, frame.to_local_coords(edge.position_at(0.)).Z,
                 frame.to_local_coords(edge.position_at(1.)).Z)
                for edge in face.edges() if edge.geom_type == cad.GeomType.LINE]
        edges = tuple(edge for edge, a, b in ends if abs(a-height) <= tolerance and abs(b-height) <= tolerance)
        if not edges:
            continue
        bounds = frame.to_local_coords(face).bounding_box(optimal=True)
        outward = (bounds.min.Z < height-tolerance and bounds.max.Z <= height+3.*tolerance if side == 'start'
                   else bounds.max.Z > height+tolerance and bounds.min.Z >= height-3.*tolerance)
        if outward:
            candidates.append((face, edges, normal/norm, -n.dot(frame.z_dir)/norm))
    used = set()
    all_slopes = []
    for polygons, normals in contours:
        slopes = []
        for index, (p, q) in enumerate(zip(polygons, np.roll(polygons, -1, axis=0), strict=True)):
            start, stop = (frame.from_local_coords((xy[0], xy[1], height)) for xy in (p, q))
            desired = normals[index]
            matches = []
            for face, edges, normal, slope in candidates:
                parallel = float(np.dot(desired, normal))
                if abs(parallel) < 1.-1.e-8 or not any(_matches_edge(edge, start, stop, tolerance) for edge in edges):
                    continue
                matches.append((face, math.copysign(1., parallel)*slope))
            if len(matches) != 1 or matches[0][0] in used:
                raise ValueError('The polygon support needs one exact outgoing planar wall for every rim edge.')
            face, slope = matches[0]
            if not math.isfinite(slope) or abs(slope) > 20.:
                raise ValueError('The polygon support wall is too shallow for a stable end condition.')
            used.add(face)
            slopes.append(slope)
        all_slopes.append(np.asarray(slopes))
    return tuple(all_slopes)
