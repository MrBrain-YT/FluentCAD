"""Divide solid faces with faces, planes and projected planar sketches."""
from collections import Counter, defaultdict
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib
from OCP.Standard import Standard_Failure

from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry
from UI.model.parametric_sketch import ParametricSketch
from UI.model.profiles import sketch_edges
from UI.model.transforms import body_index_for_face


def split_face_selections(parameters):
    # Older projects stored one selection under 'face'.
    if 'faces' in parameters:
        return parameters['faces']
    return [parameters['face']] if 'face' in parameters else []


def split_face_tools(parameters):
    tools = parameters.get('tools', [parameters['tool']] if 'tool' in parameters else [])
    if (not isinstance(tools, list) or not tools
            or any(not isinstance(tool, dict) or tool.get('kind') not in ('face', 'sketch', 'plane', 'surface') for tool in tools)):
        raise ValueError('Select one or more splitting faces, sketches, planes or surfaces.')
    return tools


def splitting_sketch(sketch):
    if isinstance(sketch, cad.Face) and sketch.geom_type == cad.GeomType.PLANE:
        return cad.Plane(sketch), tuple(sketch.edges())
    if not isinstance(sketch, ParametricSketch):
        raise ValueError('Select a planar sketch as the splitting tool.')
    ignored = (sketch.off_plane_edge_names | sketch.mirror_construction_edges
               | sketch.pattern_construction_edges)
    derived = (*sketch.linked_edges, *sketch.detached_edges, *sketch.offset_edges,
               *sketch.corner_edges, *sketch.mirror_edges, *sketch.pattern_edges)
    native = sketch_edges([tool for tool in sketch.tools if not tool.is_construction],
                          tuple(sketch.plane.z_dir))
    return sketch.plane, (*native, *(edge for name, edge in derived if name not in ignored))


def _splitting_geometry(tool, source, source_id, names, results, target_bodies):
    if tool.get('kind') == 'face':
        index, face = resolve_operation_geometry(tool, source, source_id, names)
        owner = body_index_for_face(source, index)
        if owner is None or owner in target_bodies:
            raise ValueError('Choose a splitting face on a different body from the faces being split.')
        return face, None
    if tool.get('kind') == 'plane':
        return extrusion_target(tool, source, source_id, names, results), None
    if tool.get('kind') == 'surface':
        from UI.model.split_body_surface import split_tool_geometry

        return split_tool_geometry(tool, source, source_id, names, results), None
    if tool.get('kind') == 'sketch':
        plane, edges = splitting_sketch(results.get(tool.get('feature_id')))
        if not edges:
            raise ValueError('A splitting sketch has no non-construction geometry.')
        return plane, edges
    raise ValueError('Select a face, sketch, plane or surface as the splitting tool.')


def _plane_cutter(face, plane):
    local = plane.to_local_coords(face.center())
    center = plane.from_local_coords((local.X, local.Y, 0.))
    frame = cad.Plane(center, x_dir=plane.x_dir, z_dir=plane.z_dir)
    size = 2 * face.bounding_box().size.length + 1e-5
    return cad.Face.make_rect(size, size, frame)


def _closest_ring_plane(edge, face):
    """Return the plane containing the exact projected ring, never a sampled fit."""
    if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Curved Closest Point requires complete sketch circles.')
    curve = BRepAdaptor_Curve(edge.wrapped)
    if not math.isclose(curve.LastParameter() - curve.FirstParameter(), math.tau, rel_tol=0., abs_tol=1e-9):
        raise ValueError('Curved Closest Point requires complete sketch circles.')
    circle = curve.Circle()
    center = cad.Vector(circle.Location().Coord())
    normal = cad.Vector(circle.Axis().Direction().Coord())
    radius = circle.Radius()
    if not math.isfinite(radius) or radius <= 1e-7:
        raise ValueError('Curved Closest Point requires a nondegenerate circle.')

    if face.geom_type == cad.GeomType.CYLINDER:
        from UI.model.cylindrical_surface_offset import cylindrical_rectangle

        cylinder, _, full, _, _ = cylindrical_rectangle(face)
        if not full:
            raise ValueError('Closest Point requires a complete cylindrical side.')
        axis = cad.Vector(cylinder.Axis().Direction().Coord())
        origin = cad.Vector(cylinder.Location().Coord())
        delta = center - origin
        height = delta.dot(axis)
        transverse = delta - height * axis
        tolerance = max(1e-7, cylinder.Radius() * 1e-9)
        if transverse.length > tolerance or normal.cross(axis).length > 1e-9:
            raise ValueError('The splitting circle must be coaxial with the cylinder.')
        support = BRepAdaptor_Surface(face.wrapped, True)
        if not support.FirstVParameter() + tolerance < height < support.LastVParameter() - tolerance:
            raise ValueError('The splitting circle must project strictly between the cylindrical rims.')
        return cad.Plane(origin + height * axis, z_dir=axis)

    if face.geom_type == cad.GeomType.CONE:
        support = BRepAdaptor_Surface(face.wrapped, True)
        cone = support.Cone()
        axis = cad.Vector(cone.Axis().Direction().Coord())
        origin = cad.Vector(cone.Location().Coord())
        lower, upper = support.FirstVParameter(), support.LastVParameter()
        sine, cosine = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())
        radii = [cone.RefRadius() + v * sine for v in (lower, upper)]
        tolerance = max(1e-7, max(radii) * 1e-9)
        rims = [item for item in face.edges() if item.geom_type == cad.GeomType.CIRCLE and item.is_closed]
        if (not face.is_valid or face.inner_wires() or lower >= upper or min(radii) <= tolerance
                or not math.isclose(support.LastUParameter() - support.FirstUParameter(), math.tau,
                                    rel_tol=0., abs_tol=1e-9)
                or len(rims) != 2 or len(face.edges()) != 3
                or not math.isclose(face.area, math.pi * sum(radii) * (upper - lower), rel_tol=1e-9)):
            raise ValueError('Closest Point requires a complete conical band with two circular rims.')
        delta = center - origin
        height = delta.dot(axis)
        if (delta - height * axis).length > tolerance or normal.cross(axis).length > 1e-9:
            raise ValueError('The splitting circle must be coaxial with the cone.')
        # Closest point on each radial generator, in its (axial, radial) plane.
        foot = height * cosine + (radius - cone.RefRadius()) * sine
        if not lower + tolerance < foot < upper - tolerance:
            raise ValueError('The splitting circle must project strictly between the conical rims.')
        return cad.Plane(origin + (foot * cosine) * axis, z_dir=axis)

    if face.geom_type == cad.GeomType.SPHERE:
        from UI.model.project_to_surface import _complete_sphere

        center_array, sphere_radius = _complete_sphere(face)
        origin = cad.Vector(tuple(center_array))
        delta = center - origin
        height = delta.dot(normal)
        tolerance = max(1e-7, sphere_radius * 1e-9)
        if (delta - height * normal).length > tolerance:
            raise ValueError('The axis of the splitting circle must pass through the sphere center.')
        distance = math.hypot(height, radius)
        if sphere_radius * (radius / distance) <= tolerance:
            raise ValueError('The splitting circle projects too close to a sphere pole.')
        # All points of a centred ring have the same distance to the sphere center.
        return cad.Plane(origin + (sphere_radius * (height / distance)) * normal, z_dir=normal)

    raise ValueError('Curved Closest Point supports complete cylindrical, conical and spherical faces.')


def _cutters(face, surface, edges, projection, vector):
    if isinstance(surface, (cad.Face, cad.Shell)):
        yield surface
    elif edges is None:
        yield _plane_cutter(face, surface)
    elif projection == 'closest' and face.geom_type != cad.GeomType.PLANE:
        for edge in edges:
            yield _plane_cutter(face, _closest_ring_plane(edge, face))
    else:
        if projection == 'closest':
            axis = face.normal_at().normalized()
        elif projection == 'vector':
            axis = vector
        else:
            axis = surface.z_dir.normalized()
        frame = cad.Plane(origin=face.center(), z_dir=axis)
        bounds = frame.to_local_coords(face).bounding_box()
        margin = max(1e-5, .01 * bounds.size.length)
        for edge in edges:
            if edge.geom_type == cad.GeomType.LINE and edge.tangent_at(.5).cross(axis).length <= 1e-8:
                raise ValueError('A splitting sketch line is parallel to the projection vector.')
            source = frame.to_local_coords(edge).bounding_box()
            start = bounds.min.Z - source.max.Z - margin
            length = bounds.max.Z - source.min.Z + margin - start
            yield cad.Face.extrude(edge.moved(cad.Location(axis * start)), axis * length)


def split_face_direction(selection, source, source_id, names, results):
    if not isinstance(selection, dict):
        raise ValueError('Select a world axis, named axis or straight edge for Along Vector.')
    kind = selection.get('kind')
    if kind == 'world' and set(selection) == {'kind', 'axis'}:
        direction = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}.get(selection['axis'])
        if direction is not None:
            return cad.Vector(*direction)
    elif kind == 'datum' and set(selection) == {'kind', 'feature_id'}:
        datum = results.get(selection['feature_id'])
        if isinstance(datum, cad.Axis):
            return datum.direction.normalized()
    elif kind == 'edge':
        _, edge = resolve_operation_geometry(selection, source, source_id, names)
        if edge.geom_type == cad.GeomType.LINE:
            return edge.tangent_at(.5).normalized()
    raise ValueError('The selected Along Vector axis is unavailable or not straight.')


def _replace_faces(body, replacements):
    shells = body.shells()
    builder = BRepBuilderAPI_MakeSolid()
    for shell in shells:
        faces = shell.faces()
        if any(face in replacements for face in faces):
            kept = [face for face in faces if face not in replacements]
            shell = cad.Shell([*kept, *(patch for face in faces for patch in replacements.get(face, ()))])
        builder.Add(shell.wrapped)
    result = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(result):
        raise ValueError('The divided face could not be joined back into a closed solid.')
    solid = cad.Solid(result)
    extra_faces = sum(len(patches) - 1 for patches in replacements.values())
    if (not solid.is_valid or len(solid.shells()) != len(shells)
            or len(solid.faces()) != len(body.faces()) + extra_faces
            or not math.isclose(solid.volume, body.volume, rel_tol=1e-6, abs_tol=1e-8)):
        raise ValueError('The split did not preserve the solid.')
    return solid


def split_face(source, face_selections, tools, *, source_id=None, names=None, results=None,
               projection='sketch_normal', axis_selection=None):
    if source is None or not hasattr(source, 'solids') or not source.solids():
        raise ValueError('Split Face requires a solid.')
    if isinstance(face_selections, dict):
        face_selections = (face_selections,)
    if not face_selections:
        raise ValueError('Select one or more faces to split.')
    if isinstance(tools, dict):
        tools = [tools]
    if not tools:
        raise ValueError('Select one or more splitting faces, sketches, planes or surfaces.')
    if projection not in ('sketch_normal', 'closest', 'vector') or (axis_selection is not None) != (projection == 'vector'):
        raise ValueError('Choose a supported Split Face projection.')
    if projection != 'sketch_normal' and not any(tool.get('kind') == 'sketch' for tool in tools):
        raise ValueError('Projection modes require a splitting sketch.')

    targets = {}
    for selection in face_selections:
        if not isinstance(selection, dict) or selection.get('kind') != 'face':
            raise ValueError('Select the faces to split.')
        index, face = resolve_operation_geometry(selection, source, source_id, names)
        owner = body_index_for_face(source, index)
        if owner is None:
            raise ValueError(f'Could not identify the solid that owns face {index + 1}.')
        targets[index] = (face, owner)

    seams = []
    replacements = defaultdict(dict)
    bodies = list(source.solids())
    target_bodies = {owner for _, owner in targets.values()}
    results = results or {}
    vector = split_face_direction(axis_selection, source, source_id, names, results) if projection == 'vector' else None
    try:
        geometry = [_splitting_geometry(tool, source, source_id, names, results, target_bodies) for tool in tools]
        for index, (face, owner) in targets.items():
            splitter = BOPAlgo_Splitter()
            splitter.SetNonDestructive(True)
            splitter.AddArgument(face.wrapped)
            # Intersect all tools with the original face in one pass so crossing
            # cuts share the same vertices and are preserved in the resulting patches.
            for surface, edges in geometry:
                for cutter in _cutters(face, surface, edges, projection, vector):
                    splitter.AddTool(cutter.wrapped)
            splitter.Perform()
            if splitter.HasErrors():
                raise ValueError(f'Could not divide face {index + 1} with the selected tools.')
            patches = cad.Compound(splitter.Shape()).faces()
            if len(patches) < 2:
                raise ValueError(f'The selected tools must divide face {index + 1} into separate regions.')
            # Internal edges belong to two patches. Free edges are part of the old perimeter.
            counts = Counter(edge for patch in patches for edge in patch.edges())
            seams.extend(edge for edge, count in counts.items() if count > 1)
            replacements[owner][face] = patches
        for owner, patches in replacements.items():
            bodies[owner] = _replace_faces(bodies[owner], patches)
    except Standard_Failure as exc:
        raise ValueError('Could not rebuild a closed solid from the divided faces.') from exc
    return cad.Part(bodies), tuple(seams)
