"""Divide solid faces with faces, planes and projected planar sketches."""
from collections import Counter, defaultdict
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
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
            or any(not isinstance(tool, dict) or tool.get('kind') not in ('face', 'sketch', 'plane') for tool in tools)):
        raise ValueError('Select one or more splitting faces, sketches or planes.')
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
    if tool.get('kind') == 'sketch':
        plane, edges = splitting_sketch(results.get(tool.get('feature_id')))
        if not edges:
            raise ValueError('A splitting sketch has no non-construction geometry.')
        return plane, edges
    raise ValueError('Select a face, sketch or plane as the splitting tool.')


def _cutters(face, surface, edges):
    if isinstance(surface, cad.Face):
        yield surface
    elif edges is None:
        plane = surface
        local = plane.to_local_coords(face.center())
        center = plane.from_local_coords((local.X, local.Y, 0.))
        plane = cad.Plane(center, x_dir=plane.x_dir, z_dir=plane.z_dir)
        size = 2 * face.bounding_box().size.length + 1e-5
        yield cad.Face.make_rect(size, size, plane)
    else:
        plane = surface
        bounds = plane.to_local_coords(face).bounding_box()
        margin = max(1e-5, .01 * bounds.size.length)
        shift = cad.Location(plane.z_dir * (bounds.min.Z - margin))
        direction = plane.z_dir * (bounds.size.Z + 2 * margin)
        for edge in edges:
            yield cad.Face.extrude(edge.moved(shift), direction)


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


def split_face(source, face_selections, tools, *, source_id=None, names=None, results=None):
    if source is None or not hasattr(source, 'solids') or not source.solids():
        raise ValueError('Split Face requires a solid.')
    if isinstance(face_selections, dict):
        face_selections = (face_selections,)
    if not face_selections:
        raise ValueError('Select one or more faces to split.')
    if isinstance(tools, dict):
        tools = [tools]
    if not tools:
        raise ValueError('Select one or more splitting faces, sketches or planes.')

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
    try:
        geometry = [_splitting_geometry(tool, source, source_id, names, results, target_bodies) for tool in tools]
        for index, (face, owner) in targets.items():
            splitter = BOPAlgo_Splitter()
            splitter.SetNonDestructive(True)
            splitter.AddArgument(face.wrapped)
            # Intersect all tools with the original face in one pass so crossing
            # cuts share the same vertices and are preserved in the resulting patches.
            for surface, edges in geometry:
                for cutter in _cutters(face, surface, edges):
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
