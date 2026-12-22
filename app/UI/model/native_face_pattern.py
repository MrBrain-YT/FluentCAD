"""Pattern reviewed local solid faces, not the history operation that created them."""
from dataclasses import dataclass
from math import isclose, isfinite, radians

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_ListOfShape
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.delete_face_heal import _heal_one
from UI.model.geometry_references import resolve_reference
from UI.model.path_pattern import open_path, path_instance_locations
from UI.model.pattern_axis import pattern_axis, pattern_direction
from UI.model.transforms import body_index_for_face, rectangular_options, rectangular_slots

FACE_PATTERN_KIND = 'face_pattern'
MAX_PATTERN_FACES = 48
MAX_FACE_INSTANCES = 48
MAX_SEED_REGIONS = 8
FACE_PATH_START = 'face_path_start_percent'
FACE_PATH_SYMMETRIC = 'face_path_symmetric'
FACE_MIXED_SEEDS='mixed_face_seed_groups'
FACE_MIXED_SEEDS_ARCHIVE=366
_GAP = 1.e-7


@dataclass(frozen=True)
class FacePatternSeed:
    owner: int
    operation: str
    material: tuple
    supports: tuple


def _boolean(algorithm, first, second):
    try:
        # Keep the reviewed and unrelated source topology immutable.
        arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
        arguments.Append(first.wrapped)
        tools.Append(second.wrapped)
        builder = algorithm()
        builder.SetArguments(arguments)
        builder.SetTools(tools)
        builder.SetNonDestructive(True)
        builder.Build()
        if not builder.IsDone():
            raise ValueError('The selected face pattern could not be calculated.')
        result = builder.Shape()
        return cad.Compound(result) if not result.IsNull() else None
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('The selected face pattern could not be calculated.') from exc


def _pieces(result):
    return () if result is None else tuple(result.solids())


def _volume(result):
    return sum(solid.volume for solid in _pieces(result))


def _near_box(a, b):
    return all(x1 <= y2 + _GAP and y1 <= x2 + _GAP for x1, x2, y1, y2 in
               zip(a.min, a.max, b.min, b.max, strict=True))


class _FaceCoverage:
    """Conservative bounds only reject disjoint candidates; area stays native."""

    def __init__(self, faces):
        by_type = {}
        for face in faces:
            by_type.setdefault(face.geom_type, []).append((face, face.bounding_box()))
        self.by_type = by_type

    def area(self, source):
        bounds = source.bounding_box()
        total = 0.
        for candidate, box in self.by_type.get(source.geom_type, ()):
            if source.is_same(candidate):
                total += source.area
            elif _near_box(bounds, box):
                common = _boolean(BRepAlgoAPI_Common, source, candidate)
                if common is not None:
                    total += sum(face.area for face in common.faces())
        return total

    def covers(self, source):
        return isclose(self.area(source), source.area, rel_tol=2.e-7, abs_tol=1.e-8)


def prepare_face_pattern(shape, indices):
    """Recover an additive boss or subtractive cavity from its actual BRep faces."""
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Choose a valid solid body before patterning faces.')
    faces, bodies = list(shape.faces()), list(shape.solids())
    selected = tuple(indices)
    if (not 1 <= len(selected) <= MAX_PATTERN_FACES
            or any(type(i) is not int or not 0 <= i < len(faces) for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError(f'Select one to {MAX_PATTERN_FACES} distinct local faces.')
    owners = {body_index_for_face(shape, index) for index in selected}
    if len(owners) != 1 or None in owners:
        raise ValueError('Select local faces from one unambiguous solid body.')
    owner, = owners
    stock = bodies[owner]
    chosen = tuple(faces[i] for i in selected)
    if len(chosen) == 1 and chosen[0].geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.CONE):
        raise ValueError('Select the complete walls and floor or top of the local feature.')
    healed = _heal_one(stock, chosen)
    removed = _boolean(BRepAlgoAPI_Cut, healed, stock)
    added = _boolean(BRepAlgoAPI_Cut, stock, healed)
    losses, gains = _volume(removed), _volume(added)
    if (losses > 1.e-8) == (gains > 1.e-8):
        raise ValueError('Select a complete recess or protrusion without mixed material changes.')
    operation = 'cut' if losses > 1.e-8 else 'join'
    material = _pieces(removed if operation == 'cut' else added)
    if (not 1 <= len(material) <= MAX_SEED_REGIONS or any(not item.is_valid or item.volume <= 1.e-8 for item in material)
            or not isclose(abs(healed.volume-stock.volume), max(losses, gains), rel_tol=1.e-7, abs_tol=1.e-8)):
        raise ValueError('The selected region did not recover a valid local solid volume.')

    recovered = _FaceCoverage(face for region in material for face in region.faces())
    if not all(recovered.covers(face) for face in chosen):
        raise ValueError('Select all walls and the floor or top of the same local feature.')
    supports = []
    selected_coverage = _FaceCoverage(chosen)
    remaining = _FaceCoverage(healed.faces())
    exterior = _FaceCoverage(face for face in stock.faces() if not any(face.is_same(item) for item in chosen))
    for region in material:
        caps = []
        active = False
        for face in region.faces():
            if selected_coverage.covers(face):
                active = True
                continue
            if not remaining.covers(face) or exterior.area(face) > 1.e-8:
                raise ValueError('Healing altered an unselected face; select the complete local feature.')
            caps.append(face)
        if not active or not caps:
            raise ValueError('Each patterned region needs selected boundary faces and a reviewed opening or contact.')
        supports.append(tuple(caps))
    return FacePatternSeed(owner, operation, material, tuple(supports))



@dataclass(frozen=True)
class MixedFacePatternSeed:
    owner: int
    groups: tuple
    members: tuple
    operation: str='mixed'

    @property
    def material(self):
        return tuple(region for group in self.groups for region in group.material)

    @property
    def supports(self):
        return tuple(support for group in self.groups for support in group.supports)

    def record(self,ordered_indices):
        positions={index:i for i,index in enumerate(ordered_indices)}
        return [{'members':[positions[index] for index in members],
                 'operation':group.operation,'regions':len(group.material)}
                for members,group in zip(self.members,self.groups,strict=True)]


def _connected_face_groups(shape,indices):
    faces=shape.faces()
    indices=tuple(indices)
    if (not 2<=len(indices)<=MAX_PATTERN_FACES
            or any(type(i) is not int or not 0<=i<len(faces) for i in indices)
            or len(set(indices))!=len(indices)):
        raise ValueError('Select distinct complete local face groups for the mixed pattern.')
    indices=tuple(sorted(indices))
    owners={body_index_for_face(shape,index) for index in indices}
    if len(owners)!=1 or None in owners:
        raise ValueError('Mixed Face Pattern requires local face groups on one reviewed body.')
    remaining=set(indices)
    # Exact shared BREP edges, not centroid distances or viewport triangles.
    # A cut and boss whose boundaries touch cannot be treated as independent.
    edges={index:tuple(faces[index].edges()) for index in indices}
    groups=[]
    while remaining:
        seed=min(remaining)
        remaining.remove(seed)
        connected=[seed]
        while True:
            neighbors=[index for index in sorted(remaining)
                       if any(a.is_same(b) for member in connected
                              for a in edges[member] for b in edges[index])]
            if not neighbors:
                break
            connected.extend(neighbors)
            remaining.difference_update(neighbors)
        groups.append(tuple(sorted(connected)))
    if not 2<=len(groups)<=MAX_SEED_REGIONS:
        raise ValueError('Mixed Face Pattern needs two to eight disconnected complete local feature groups.')
    return tuple(groups)


def prepare_mixed_face_pattern(shape,indices):
    """Review complete disconnected positive and negative material regions.

    Recover each region from the unchanged source body independently.
    Group membership, material polarity and recovered region counts are
    persisted; rebuilding cannot silently reinterpret the selection.
    """
    members=_connected_face_groups(shape,indices)
    groups=tuple(prepare_face_pattern(shape,indices) for indices in members)
    if {group.operation for group in groups}!={'cut','join'}:
        raise ValueError('Mixed Face Pattern requires at least one complete recess and one complete protrusion.')
    owner=groups[0].owner
    if any(group.owner!=owner for group in groups):
        raise ValueError('Mixed Face Pattern requires local face groups on one reviewed body.')
    result=MixedFacePatternSeed(owner,groups,members)
    if len(result.material)>MAX_SEED_REGIONS:
        raise ValueError(f'Use at most {MAX_SEED_REGIONS} independently recovered seed regions.')
    for i,region in enumerate(result.material):
        if any(_touching(region,other) for other in result.material[:i]):
            raise ValueError('The mixed seed regions overlap or touch each other.')
    return result


def _validate_mixed_records(records,indices,seed):
    if (not isinstance(records,list) or not 2<=len(records)<=MAX_SEED_REGIONS
            or any(not isinstance(row,dict) or set(row)!={'members','operation','regions'}
                   or not isinstance(row['members'],list) or not row['members']
                   or any(type(i) is not int or not 0<=i<len(indices) for i in row['members'])
                   or row['operation'] not in ('cut','join') or type(row['regions']) is not int
                   or not 1<=row['regions']<=MAX_SEED_REGIONS for row in records)):
        raise ValueError('Invalid reviewed mixed Face Pattern records.')
    # The input face list has stable reference order. Compare group member
    # sets instead of incidental native face-explorer order after a rebuild.
    def key(row):
        return (tuple(sorted(row['members'])),row['operation'],row['regions'])
    if sorted(key(row) for row in records)!=sorted(key(row) for row in seed.record(indices)):
        raise ValueError('The reviewed mixed Face Pattern groups changed membership or material type.')
    return seed

def _circular_locations(quantity, angle, axis, symmetric=False):
    if type(quantity) is not int or not 2 <= quantity <= MAX_FACE_INSTANCES:
        raise ValueError(f'Choose between 2 and {MAX_FACE_INSTANCES} total instances.')
    if not isfinite(angle) or not 1.e-8 < abs(angle) <= 360. or type(symmetric) is not bool:
        raise ValueError('Choose a finite, non-zero angle no greater than 360°.')
    full = isclose(abs(angle), 360., abs_tol=1.e-8)
    if symmetric and (full or quantity % 2 == 0):
        raise ValueError('A symmetric circular pattern needs an odd count and an angle below 360°.')
    factor = angle / (quantity if full else quantity - 1)
    if symmetric:
        factor = abs(factor)
    indices = ([0, *(i for k in range(1, quantity//2 + 1) for i in (k, -k))]
               if symmetric else range(quantity))
    rotation_axis = gp_Ax1(gp_Pnt(*axis.position), gp_Dir(*axis.direction))
    positions = []
    for index in indices:
        transform = gp_Trsf()
        transform.SetRotation(rotation_axis, radians(index * factor))
        positions.append((str(index), cad.Location(transform)))
    return positions


def face_pattern_slots(args, shape, feature_id, names, results, number, count, *, include_suppressed=False):
    layout = args.get('layout')
    if layout == 'rectangular':
        x, y = count(args['count_x']), count(args['count_y'])
        if not 2 <= x*y <= MAX_FACE_INSTANCES or min(x, y) < 1:
            raise ValueError(f'Use between 2 and {MAX_FACE_INSTANCES} total instances.')
        first = pattern_direction(args.get('direction_x', 'X'), shape, feature_id, names, results)
        second = pattern_direction(args.get('direction_y', 'Y'), shape, feature_id, names, results)
        a, b, options = rectangular_options(args, number)
        slots = rectangular_slots(x, y, a, b, first, second, **options)
        original = '0,0'
    elif layout == 'circular':
        record = args.get('axis_selection', 'Z')
        if isinstance(record, str):
            center = tuple(number(value) for value in args.get('center', (0., 0., 0.)))
            if len(center) != 3 or not all(isfinite(x) for x in center):
                raise ValueError('Choose a finite circle center.')
            axis = cad.Axis(center, pattern_direction(record, shape, feature_id, names, results))
        else:
            axis = pattern_axis(record, shape, feature_id, names, results)
        slots = _circular_locations(count(args['count']), number(args['angle']), axis, args.get('symmetric', False))
        original = '0'
    elif layout == 'path':
        from UI.model.body_pattern import CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH, model_body_path_dependency

        quantity = count(args['count'])
        follow = args.get('follow_path', False)
        reverse = args.get('reverse_path', False)
        symmetric = args.get(FACE_PATH_SYMMETRIC, False)
        if (not 2 <= quantity <= MAX_FACE_INSTANCES
                or any(type(value) is not bool for value in (follow, reverse, symmetric))):
            raise ValueError(f'Use between 2 and {MAX_FACE_INSTANCES} total instances with valid direction settings.')
        distribution = args.get('path_distribution', 'full_path')
        distance = number(args.get('path_distance', 0.))
        if {CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH, FACE_PATH_START, FACE_PATH_SYMMETRIC} & args.keys():
            from UI.model.component_spatial_pattern import spatial_path_positions

            if MODEL_BODY_PATH in args:
                if model_body_path_dependency(args) != feature_id:
                    raise ValueError('The model path must belong to this face pattern input.')
                path = args[MODEL_BODY_PATH]
                closed = 'circle' in path
            else:
                if CLOSED_BODY_PATH in args and (args[CLOSED_BODY_PATH] is not True or PLANAR_BODY_PATH in args):
                    raise ValueError('Choose a valid closed face pattern path.')
                if PLANAR_BODY_PATH in args and (args[PLANAR_BODY_PATH] is not True or not follow):
                    raise ValueError('Use Path Direction for the planar face pattern path.')
                path = {'sketch':args.get('path')}
                closed = args.get(CLOSED_BODY_PATH, False)
            if closed and symmetric:
                raise ValueError('Use a nonsymmetric face pattern for a closed path.')
            spec = {'path':path, 'count':quantity, 'distribution':distribution, 'distance':distance,
                    'start':number(args.get(FACE_PATH_START, 0.))/100., 'follow':follow, 'reverse':reverse,
                    'symmetric':symmetric, 'closed':closed}
            placements = spatial_path_positions(spec, results, {feature_id:names})
        else:
            wire = open_path(args.get('path'), results, reverse)
            placements = path_instance_locations(wire, quantity, distribution, distance, follow=follow)
        indices = ([i for n in range(1, quantity//2 + 1) for i in (n,-n)]
                   if symmetric else range(1, quantity))
        slots = [('0', cad.Location()), *((str(i), pose) for i, pose in zip(indices, placements, strict=True))]
        original = '0'
    else:
        raise ValueError('Choose Rectangular, Circular or Path pattern.')
    disabled = args.get('suppressed_slots', [])
    possible = {slot for slot, _ in slots} - {original}
    if (not isinstance(disabled, list) or any(not isinstance(slot, str) or slot not in possible for slot in disabled)
            or len(set(disabled)) != len(disabled)):
        raise ValueError('Suppressed instances must identify existing non-original pattern slots.')
    copies = [(slot, placement) for slot, placement in slots if slot != original and (include_suppressed or slot not in disabled)]
    if not copies:
        raise ValueError('Keep at least one pattern instance besides the original.')
    return copies


def _touching(first, second):
    if not _near_box(first.bounding_box(), second.bounding_box()):
        return False
    return first.distance_to(second) <= _GAP or _volume(_boolean(BRepAlgoAPI_Common, first, second)) > 1.e-8


def apply_face_pattern(shape, seed, copies, *, transform=None):
    """Apply the same reviewed delta at every enabled slot, or apply none."""
    if isinstance(seed,MixedFacePatternSeed):
        return apply_mixed_face_pattern(shape,seed,copies,transform=transform)
    if not copies or len(copies) * len(seed.material) > MAX_FACE_INSTANCES:
        raise ValueError(f'Use at most {MAX_FACE_INSTANCES} copied local regions.')
    bodies = list(shape.solids())
    stock = bodies[seed.owner]
    neighbors = tuple(body for i, body in enumerate(bodies) if i != seed.owner)
    stock_faces = _FaceCoverage(stock.faces())
    prior_regions = list(seed.material)
    reviewed = []
    volume_delta = 0.
    for slot, placement in copies:
        for original, supports in zip(seed.material, seed.supports, strict=True):
            copy = original.moved(placement) if transform is None else transform(original, placement)
            if any(_touching(copy, item) for item in prior_regions):
                raise ValueError(f'Instance {slot} overlaps or touches another patterned region.')
            if any(_touching(copy, body) for body in neighbors):
                raise ValueError(f'Instance {slot} would touch a different body.')
            if not all(stock_faces.covers(face.moved(placement) if transform is None else transform(face, placement))
                       for face in supports):
                raise ValueError(f'Instance {slot} does not have the same complete support on the body.')
            overlap = _volume(_boolean(BRepAlgoAPI_Common, stock, copy))
            if seed.operation == 'cut':
                if not isclose(overlap, original.volume, rel_tol=1.e-7, abs_tol=1.e-8):
                    raise ValueError(f'Instance {slot} is only partly inside the selected stock.')
                volume_delta -= original.volume
            else:
                if overlap > 1.e-8:
                    raise ValueError(f'Instance {slot} intersects existing material.')
                volume_delta += original.volume
            prior_regions.append(copy)
            reviewed.append(copy)
    # Each region was checked independently above. One native boolean
    # avoids repeating an increasingly expensive boolean on growing stock.
    tool = reviewed[0] if len(reviewed) == 1 else cad.Part(reviewed)
    edited = _boolean(BRepAlgoAPI_Cut if seed.operation == 'cut' else BRepAlgoAPI_Fuse, stock, tool)
    solids = _pieces(edited)
    if (len(solids) != 1 or not solids[0].is_valid
            or not isclose(solids[0].volume, stock.volume + volume_delta, rel_tol=1.e-7, abs_tol=1.e-8)):
        raise ValueError('The verified instances did not preserve one valid body with the expected volume.')
    bodies[seed.owner] = solids[0]
    result = cad.Part(bodies)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('The face pattern did not preserve the source solid count.')
    return result



def apply_mixed_face_pattern(shape,seed,copies,*,transform=None):
    if not isinstance(seed,MixedFacePatternSeed) or not copies or len(copies)*len(seed.material)>MAX_FACE_INSTANCES:
        raise ValueError(f'Use at most {MAX_FACE_INSTANCES} copied local regions.')
    bodies=list(shape.solids())
    stock=bodies[seed.owner]
    neighbors=tuple(body for i,body in enumerate(bodies) if i!=seed.owner)
    stock_faces=_FaceCoverage(stock.faces())
    occupied=list(seed.material)
    reviewed={'cut':[],'join':[]}
    delta=0.
    relocate=(lambda entity,placement:entity.moved(placement)) if transform is None else transform
    for slot,placement in copies:
        for group in seed.groups:
            for region,supports in zip(group.material,group.supports,strict=True):
                replica=relocate(region,placement)
                if any(_touching(replica,prior) for prior in occupied):
                    raise ValueError(f'Instance {slot} overlaps or touches another patterned region.')
                if any(_touching(replica,body) for body in neighbors):
                    raise ValueError(f'Instance {slot} would touch a different body.')
                if not all(stock_faces.covers(relocate(face,placement)) for face in supports):
                    raise ValueError(f'Instance {slot} does not have the same complete support on the body.')
                overlap=_volume(_boolean(BRepAlgoAPI_Common,stock,replica))
                if group.operation=='cut':
                    if not isclose(overlap,region.volume,rel_tol=1.e-7,abs_tol=1.e-8):
                        raise ValueError(f'Instance {slot} is only partly inside the selected stock.')
                    delta-=region.volume
                else:
                    if overlap>1.e-8:
                        raise ValueError(f'Instance {slot} intersects existing material.')
                    delta+=region.volume
                occupied.append(replica)
                reviewed[group.operation].append(replica)
    # Every copied region has independent support and nonoverlap proof on
    # original stock. Only then carry out the two commuting native booleans.
    edited=stock
    expected=stock.volume
    for operation,algorithm,sign in (('cut',BRepAlgoAPI_Cut,-1.),('join',BRepAlgoAPI_Fuse,1.)):
        tools=reviewed[operation]
        expected+=sign*sum(tool.volume for tool in tools)
        tool=tools[0] if len(tools)==1 else cad.Part(tools)
        solids=_pieces(_boolean(algorithm,edited,tool))
        if (len(solids)!=1 or not solids[0].is_valid
                or not isclose(solids[0].volume,expected,rel_tol=1.e-7,abs_tol=1.e-8)):
            raise ValueError('Mixed Face Pattern did not preserve a valid body at the reviewed intermediate material state.')
        edited=solids[0]
    if not isclose(edited.volume,stock.volume+delta,rel_tol=1.e-7,abs_tol=1.e-8):
        raise ValueError('Mixed Face Pattern did not preserve the reviewed net material change.')
    bodies[seed.owner]=edited
    result=cad.Part(bodies)
    if not result.is_valid or len(result.solids())!=len(bodies):
        raise ValueError('The mixed face pattern did not preserve the source solid count.')
    return result

def face_pattern_dependencies(args):
    from UI.model.body_pattern import MODEL_BODY_PATH, model_body_path_dependency

    choices = (args.get('direction_x'), args.get('direction_y'), args.get('axis_selection'))
    axis_ids = [item['feature_id'] for item in choices if isinstance(item, dict)
                and item.get('kind') == 'datum_axis' and isinstance(item.get('feature_id'), str)]
    path = args.get('path')
    path_ids = ([ref[0] for ref in path if isinstance(ref, list) and len(ref) == 2 and isinstance(ref[0], str)]
                if isinstance(path, list) else ())
    if MODEL_BODY_PATH in args:
        path_ids = (*path_ids, model_body_path_dependency(args))
    return tuple(dict.fromkeys([*axis_ids, *path_ids]))


def face_pattern_seed_indices(shape, feature_id, names, refs):
    if not isinstance(refs, list) or not 1 <= len(refs) <= MAX_PATTERN_FACES:
        raise ValueError('Choose an associated group of solid faces to pattern.')
    indices = []
    for reference in refs:
        if not isinstance(reference, dict) or reference.get('kind') != 'face' or reference.get('body_frame') is not True:
            raise ValueError('Face pattern needs exact saved faces on a named body.')
        indices.append(resolve_reference(reference, shape, feature_id, body_names=names))
    return indices


def rebuild_face_pattern(shape, feature_id, names, args, results, number, count):
    indices=face_pattern_seed_indices(shape,feature_id,names,args.get('seed_faces'))
    if FACE_MIXED_SEEDS in args:
        seed=_validate_mixed_records(args[FACE_MIXED_SEEDS],indices,prepare_mixed_face_pattern(shape,indices))
    else:
        seed=prepare_face_pattern(shape,indices)
    if (args.get('seed_operation') != seed.operation or type(args.get('seed_regions')) is not int
            or args['seed_regions'] != len(seed.material)):
        raise ValueError('The reviewed faces changed material type or region count; select the seed again.')
    copies = face_pattern_slots(args, shape, feature_id, names, results, number, count)
    return apply_face_pattern(shape, seed, copies), seed.owner
