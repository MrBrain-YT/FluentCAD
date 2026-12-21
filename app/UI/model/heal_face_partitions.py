"""Remove only reviewed subdivision seams on coincident native surfaces."""

from collections import defaultdict, deque
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.Standard import Standard_Failure, Standard_OutOfRange
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape

from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, support_of
from UI.model.advanced_seam_domains import ADVANCED_SEAM_TYPES, advanced_same_domain
from UI.model.split_face_review import native_face_area

HEAL_PARTITIONS = 'heal_partitions'
_SUPPORTED = ROUND_SUPPORT_TYPES | {cad.GeomType.PLANE}
MAX_FACE_PARTITIONS = 96


def _same_domain(first, second, edge, tol, *, advanced=False):
    kind = first.geom_type
    if advanced and kind in ADVANCED_SEAM_TYPES:
        return advanced_same_domain(first,second,edge,tol)
    if kind not in _SUPPORTED or second.geom_type != kind:
        return False
    point = edge.position_at(.43)
    # The two faces must describe the same outward side, not a fold or
    # zero-thickness pair with reversed normals.
    if first.normal_at(point).dot(second.normal_at(point)) < 1.-1.e-9:
        return False
    if kind == cad.GeomType.PLANE:
        a, b = cad.Plane(first), cad.Plane(second)
        return a.z_dir.cross(b.z_dir).length <= 1.e-9 and abs((a.origin-b.origin).dot(a.z_dir)) <= tol
    a, b = support_of(first), support_of(second)
    if kind == cad.GeomType.SPHERE:
        return (a.center-b.center).length <= tol and abs(a.base_radius-b.base_radius) <= tol
    if a.axis.cross(b.axis).length > 1.e-9 or (a.center-b.center).cross(a.axis).length > tol:
        return False
    return (abs(a.slope-b.slope*a.axis.dot(b.axis)) <= 1.e-9 and
            abs(a.base_radius-b.radius(b.station(a.center))) <= tol)


def _component_members(neighbors):
    components, queued = [], set(neighbors)
    while queued:
        start = min(queued)
        found, frontier = {start}, deque([start])
        while frontier:
            for index in neighbors[frontier.popleft()]:
                if index not in found:
                    found.add(index)
                    frontier.append(index)
        components.append(frozenset(found))
        queued.difference_update(found)
    return tuple(components)


def _area_covered(part, support, tol, *, advanced=False):
    if part.is_same(support):
        return True
    if part.geom_type != support.geom_type:
        return False
    left, right = TopTools_ListOfShape(), TopTools_ListOfShape()
    # Checking a witness must not inflate tolerances on the source's
    # periodic seam vertices; compare isolated B-reps rather than wrappers.
    left.Append(BRepBuilderAPI_Copy(part.wrapped, True, False).Shape())
    right.Append(BRepBuilderAPI_Copy(support.wrapped, True, False).Shape())
    test = BRepAlgoAPI_Common()
    test.SetNonDestructive(True)
    test.SetArguments(left)
    test.SetTools(right)
    test.Build()
    if not test.IsDone() or test.Shape().IsNull():
        return False
    overlap = cad.Compound(test.Shape())
    measure = native_face_area if advanced else lambda face:face.area
    return math.isclose(sum(measure(face) for face in overlap.faces()),measure(part),rel_tol=5.e-8,abs_tol=tol**2)


def _selected_patches(body, selected, *, advanced=False):
    original = tuple(body.faces())
    wanted = {i for i, face in enumerate(original) if any(face.is_same(target) for target in selected)}
    if len(wanted) != len(selected) or len(wanted) < 2:
        raise ValueError('Select at least two adjacent face regions on each solid.')
    mapper = TopTools_IndexedMapOfShape()
    uses = defaultdict(set)
    for i, face in enumerate(original):
        for edge in face.edges():
            uses[mapper.Add(edge.wrapped)].add(i)
    tol = max(1.e-7, 1.e-9*body.bounding_box().size.length)
    merge_edges, neighbors = set(), defaultdict(set)
    for i, incident in uses.items():
        if len(incident) != 2 or not incident <= wanted:
            continue
        a, b = sorted(incident)
        edge = cad.Edge(mapper.FindKey(i))
        if edge.length <= tol or not _same_domain(original[a], original[b], edge, tol, advanced=advanced):
            continue
        merge_edges.add(i)
        neighbors[a].add(b)
        neighbors[b].add(a)
    if set(neighbors) != wanted:
        raise ValueError('Every chosen region must share a removable seam with another chosen region on the same support.')
    protected = set(uses) - merge_edges
    # A periodic face's own seam isn't an inter-face boundary. Keeping two
    # such seam segments prevents the native merge from making one patch.
    protected = {i for i in protected if len(uses[i]) > 1}
    return original, wanted, mapper, protected, _component_members(neighbors), tol


def _exact_volume(shape):
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(shape.wrapped,props,1.e-10,True,False)
    value = props.Mass()
    if not math.isfinite(error) or error>1.e-7 or not math.isfinite(value) or value<=0.:
        raise ValueError('Could not measure the advanced seam healing volume.')
    return value


def _restore_single_torus(body,original,group,tolerance):
    if len(group)!=len(original) or any(face.geom_type!=cad.GeomType.TORUS for face in original):
        return None
    torus=BRepAdaptor_Surface(original[0].wrapped,True).Torus()
    frame=cad.Plane(origin=torus.Location().Coord(),x_dir=torus.Position().XDirection().Coord(),
                    z_dir=torus.Axis().Direction().Coord())
    reconstructed=cad.Solid.make_torus(torus.MajorRadius(),torus.MinorRadius(),plane=frame)
    if not reconstructed.is_valid or len(reconstructed.faces())!=1:
        raise ValueError('Could not rebuild one complete native torus without its partition edges.')
    exterior=reconstructed.faces()[0]
    if (not math.isclose(sum(native_face_area(face) for face in original),native_face_area(exterior),
                         rel_tol=5.e-8,abs_tol=tolerance**2)
            or not math.isclose(_exact_volume(reconstructed),_exact_volume(body),rel_tol=5.e-8,abs_tol=1.e-7)
            or any(not _area_covered(face,exterior,tolerance,advanced=True) for face in original)):
        raise ValueError('The selected toroidal regions do not form one unchanged complete exterior.')
    return reconstructed


def _heal_one(body, chosen, *, advanced=False):
    if advanced:
        copy = BRepBuilderAPI_Copy(body.wrapped,True,False)
        if not copy.IsDone() or copy.Shape().IsNull():
            raise ValueError('Could not isolate the selected native partition faces.')
        picks = [copy.ModifiedShape(face.wrapped) for face in chosen]
        body = cad.Solid(copy.Shape())
        chosen = tuple(face for face in body.faces() if any(face.wrapped.IsSame(pick) for pick in picks))
        if len(chosen)!=len(picks):
            raise ValueError('A reviewed native partition face could not be preserved during isolation.')
    original, wanted, mapper, protected, groups, tol = _selected_patches(body, chosen, advanced=advanced)
    measure = native_face_area if advanced else lambda face:face.area
    volume = _exact_volume if advanced else lambda solid:solid.volume
    if advanced and len(groups)==1:
        complete = _restore_single_torus(body,original,groups[0],tol)
        if complete is not None:
            return complete
    unify = ShapeUpgrade_UnifySameDomain(body.wrapped, False, True, False)
    unify.SetSafeInputMode(True)
    unify.AllowInternalEdges(False)
    unify.SetLinearTolerance(tol)
    unify.SetAngularTolerance(1.e-9)
    for i in sorted(protected):
        unify.KeepShape(mapper.FindKey(i))
    unify.Build()
    native = unify.Shape()
    if native.IsNull():
        raise ValueError('No valid same-support healing result was produced.')
    bodies = tuple(cad.Compound(native).solids())
    if (len(bodies) != 1 or not bodies[0].is_valid or len(bodies[0].shells()) != len(body.shells())
            or not math.isclose(volume(bodies[0]),volume(body),rel_tol=5.e-8,abs_tol=1.e-7)):
        raise ValueError('Removing the seams did not preserve the exact solid.')
    after = list(bodies[0].faces())
    if len(after) != len(original)-len(wanted)+len(groups):
        raise ValueError('Not all reviewed seams could be removed without touching other boundaries.')
    for j in sorted(set(range(len(original)))-wanted):
        face = original[j]
        candidates = [i for i, patch in enumerate(after) if
                      math.isclose(measure(patch),measure(face),rel_tol=5.e-8,abs_tol=tol**2) and
                      _area_covered(face,patch,tol,advanced=advanced)]
        if len(candidates) != 1:
            raise ValueError('An unselected face or perimeter changed during healing.')
        after.pop(candidates[0])
    for group in groups:
        area = sum(measure(original[i]) for i in group)
        hits = [j for j, patch in enumerate(after) if math.isclose(measure(patch),area,rel_tol=5.e-8,abs_tol=tol**2)
                and all(_area_covered(original[i],patch,tol,advanced=advanced) for i in group)]
        if len(hits) != 1:
            raise ValueError('The healed face did not cover exactly the reviewed partition.')
        after.pop(hits[0])
    return bodies[0]


def heal_face_partitions(shape, indices, *, advanced=False):
    """Heal only shared coincident edges; preserve all other face boundaries."""
    faces, bodies = tuple(shape.faces()), tuple(shape.solids())
    indices = tuple(indices)
    if (not shape.is_valid or not 2 <= len(indices) <= MAX_FACE_PARTITIONS or len(set(indices)) != len(indices)
            or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)):
        raise ValueError('Select 2–96 distinct solid face partitions.')
    selected = tuple(faces[i] for i in indices)
    if advanced and not any(face.geom_type in ADVANCED_SEAM_TYPES for face in selected):
        raise ValueError('Select toroidal, B-spline or Bézier patches to use advanced seam healing.')
    groups = [tuple(face for face in body.faces() if any(face.is_same(target) for target in selected)) for body in bodies]
    if any(sum(face.is_same(patch) for group in groups for patch in group) != 1 for face in selected):
        raise ValueError('Every selected region must have one stable solid owner.')
    try:
        pieces = [_heal_one(body,group,advanced=advanced) if group else body for body, group in zip(bodies, groups, strict=True)]
        result = cad.Part(pieces)
        if not result.is_valid or len(result.solids()) != len(bodies):
            raise ValueError('Healing failed to preserve the reviewed solid list.')
        return result
    except (RuntimeError, Standard_Failure, Standard_OutOfRange) as exc:
        raise ValueError('OpenCascade could not remove only those reviewed face seams.') from exc
