"""Preserve finite native sheets in multi-tool Split Body and review piece identities.

OpenCascade provides the exact face history. Each true internal interface
must occur once on each of two solids, with opposing outward normals. Signs
are propagated through all interfaces not cut by the current sheet, rather
than using centroids or an assumed infinite analytic support.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FACE
from OCP.TopoDS import TopoDS

from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.boundary_fill import MIN_CELL_VOLUME, _corners, _plane_tool
from UI.model.boundary_fill_tool_options import adjust_sheet, extend_sheets
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.split_body import splitting_plane
from UI.model.split_body_mixed import (
    MAX_MIXED_CELLS, MIXED_BODY_SPLIT, NATIVE_GENERATED_EXTENT_ROW, NATIVE_SPLINE_RANGE_ROW,
    MixedPartition, _review_rows, _validate_keys,
)
from UI.model.generated_split_tool import (
    extend_generated_split_tool, extend_spline_range_split_tool, generated_split_supported, spline_range_split_supported,
)
from UI.model.split_body_mixed_batch import MixedBatch, _check_size, _validate_targets, saved_batch_targets
from UI.model.hinged_split_tool import HINGED_SHEET_ROW, extend_hinged_sheet
from UI.model.split_body_surface import split_tool_geometry
from UI.model.transforms import body_index_for_face

NATIVE_SPLIT_REVIEW = 'finite_native_partition'
NATIVE_SPLIT_REVIEW_VERSION = 296
NATIVE_BATCH_SPLINE_RANGE_VERSION = 421
NATIVE_BATCH_GENERATED_EXTENT_VERSION = 422
_MAX_TOOL_FACES = 48
_MAX_SCALE = 1.e6
_MAX_INTERFACES = 384


@dataclass(frozen=True)
class NativeSplitTool:
    cutter: cad.Shape

    def mark(self):
        patches = self.cutter.faces()
        return {'kind':'shell' if isinstance(self.cutter, cad.Shell) else 'face',
                'patches': [dict(type=face.geom_type.name, direction=list(_normal(face))) for face in patches]}


def native_review_used(args):
    record = args.get(MIXED_BODY_SPLIT)
    return isinstance(record, dict) and NATIVE_SPLIT_REVIEW in record


def native_batch_extension_used(args, marker):
    record = args.get(MIXED_BODY_SPLIT)
    tools = record.get('tools') if isinstance(record, dict) else None
    if not isinstance(tools, list) or not any(isinstance(row, dict) and marker in row for row in tools):
        return False
    if record.get(NATIVE_SPLIT_REVIEW) is not True:
        raise ValueError('Extended native sheet rows require finite native partition review.')
    _review_rows(tools, allow_single=True, allow_native_extensions=True)
    return True


def _normal(face, sample=None):
    if sample is not None:
        normal = face.normal_at(sample).normalized()
    else:
        normal = face.normal_at(.41, .47).normalized()
    if not all(math.isfinite(x) for x in normal) or normal.length < .99:
        raise ValueError('A finite splitting sheet does not have a regular oriented normal.')
    return normal


def _geometry(stock, source_id, names, original, target, rows, results, number):
    corners = _corners(original.bounding_box())
    solids, surfaces, plans = [original], [], []
    for row in rows:
        record, extend = row['tool'], row['extend']
        offset = number(row['offset'], 'length')
        if type(offset) not in (int,float) or not math.isfinite(offset) or abs(offset) > _MAX_SCALE:
            raise ValueError('Enter a finite splitting tool offset within the model range.')
        if record['kind'] == 'plane':
            if not extend:
                raise ValueError('A work plane always covers the target; enable Extend Tool.')
            plane = splitting_plane(record, offset, stock, source_id, names, results)
            plans.append(plane)
            surfaces.append((_plane_tool(plane, corners), False))
            continue
        if record['kind'] == 'face':
            index, _ = resolve_operation_geometry(record, stock, source_id, names)
            if body_index_for_face(stock, index) in (None, target):
                raise ValueError('Pick a splitting face on a different body from the target.')
        geometry = split_tool_geometry(record, stock, source_id, names, results)
        if not isinstance(geometry, (cad.Face,cad.Shell)) or not geometry.is_valid:
            raise ValueError('Select a valid native splitting face or sewn shell.')
        if not geometry.faces():
            raise ValueError('A selected tool has no native faces.')
        if NATIVE_SPLINE_RANGE_ROW in row:
            count = row[NATIVE_SPLINE_RANGE_ROW]
            if not spline_range_split_supported(geometry) or len(geometry.inner_wires()) != count:
                raise ValueError('The selected spline tool changed its reviewed openings or native support.')
            extended = extend_spline_range_split_tool(geometry, preserve_holes=count > 0)
            surfaces.append((extended, False))
        elif NATIVE_GENERATED_EXTENT_ROW in row:
            if not generated_split_supported(geometry) or geometry.geom_type.name.lower() != row[NATIVE_GENERATED_EXTENT_ROW]:
                raise ValueError('The selected tool changed its reviewed generated surface type.')
            surfaces.append((extend_generated_split_tool(geometry, original), False))
        elif HINGED_SHEET_ROW in row:
            surfaces.append((extend_hinged_sheet(geometry, original), False))
        else:
            surfaces.append((adjust_sheet(geometry, extend, offset), extend))
    tools = tuple(NativeSplitTool(cutter) for cutter in extend_sheets(solids, plans, surfaces))
    native_faces = [face for tool in tools for face in tool.cutter.faces()]
    if len(native_faces) > _MAX_TOOL_FACES:
        raise ValueError(f'Use no more than {_MAX_TOOL_FACES} native face patches across the split tools.')
    if len(set(native_faces)) != len(native_faces):
        raise ValueError('The same native splitting patch was selected more than once.')
    return tools


def _copy(shape):
    result = BRepBuilderAPI_Copy(shape.wrapped, True, False)
    if not result.IsDone() or result.Shape().IsNull():
        raise ValueError('Could not isolate the target and splitting sheets.')
    return result


def _cut_interfaces(splitter, tools, copied, cells):
    # A face shared by two resulting solids is an internal material
    # interface. The splitter's native modification map gives provenance.
    owners = defaultdict(list)
    for i, body in enumerate(cells):
        for face in body.faces():
            owners[face].append((i,face))
    shared = {face:pairs for face,pairs in owners.items() if len(pairs) == 2 and pairs[0][0] != pairs[1][0]}
    if any(len(pairs) > 2 for pairs in owners.values()) or not 1 <= len(shared) <= _MAX_INTERFACES:
        raise ValueError('The finite split did not produce bounded manifold interfaces.')
    interface_tools = {}
    seen_tools = set()
    for i, (tool, copy) in enumerate(zip(tools, copied, strict=True)):
        for face in tool.cutter.faces():
            mapped = copy.ModifiedShape(face.wrapped)
            if mapped.IsNull():
                raise ValueError('Could not trace a copied splitting-sheet patch.')
            history = tuple(splitter.Modified(mapped)) or (mapped,)
            for native in history:
                if native.ShapeType() != TopAbs_FACE:
                    continue
                patch = cad.Face(TopoDS.Face_s(native))
                if patch not in shared:
                    continue
                if patch in interface_tools:
                    raise ValueError('Two tool patches coincide on the same resulting material interface.')
                pair_a, pair_b = shared[patch]
                signs = []
                for _, owned_face in (pair_a, pair_b):
                    sample = patch.position_at(.41,.47)
                    dot = _normal(owned_face, sample).dot(_normal(face, sample))
                    if abs(dot) < 1.-1.e-6:
                        raise ValueError('Could not prove which side of a native sheet bounds a piece.')
                    # Outward normal toward the surface normal means the
                    # interior of that solid is on the negative tool side.
                    signs.append('n' if dot > 0 else 'p')
                if signs[0] == signs[1]:
                    raise ValueError('A native tool interface lacks opposite reviewed sides.')
                interface_tools[patch] = (pair_a[0],pair_b[0],i,*signs)
                seen_tools.add(i)
    if len(seen_tools) != len(tools):
        raise ValueError('Every native tool must create a reviewed internal material interface.')
    if set(interface_tools) != set(shared):
        raise ValueError('A resulting split interface has no unique native source patch.')
    return tuple(interface_tools.values())


def _sign_column(count, edges, tool):
    signs = [None]*count
    remaining_links = [[] for _ in range(count)]
    frontier = deque()
    for left,right,owner,sign_left,sign_right in edges:
        if owner == tool:
            for index, value in ((left,sign_left),(right,sign_right)):
                if signs[index] is not None and signs[index] != value:
                    raise ValueError('A native sheet does not separate pieces into consistent sides.')
                if signs[index] is None:
                    frontier.append(index)
                signs[index] = value
        else:
            remaining_links[left].append(right)
            remaining_links[right].append(left)
    while frontier:
        index = frontier.popleft()
        for other in remaining_links[index]:
            if signs[other] is None:
                signs[other] = signs[index]
                frontier.append(other)
            elif signs[other] != signs[index]:
                raise ValueError('A gap in a finite sheet lets opposite sides reconnect.')
    if None in signs:
        raise ValueError('A piece is disconnected from the reviewed sheet interfaces.')
    return signs


def native_piece_volume(solid):
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-10, True, False)
    volume = props.Mass()
    if not math.isfinite(error) or error > 1.e-7 or not math.isfinite(volume) or volume <= MIN_CELL_VOLUME:
        raise ValueError('Could not verify a positive finite volume for a native split piece.')
    return volume


def prepare_native_partition(stock, source_id, names, target, rows, results, number):
    _review_rows(rows, allow_single=True, allow_native_extensions=True)
    bodies = tuple(stock.solids()) if stock is not None else ()
    if (type(target) is not int or not 0 <= target < len(bodies) or not bodies[target].is_valid
            or not math.isfinite(bodies[target].volume) or bodies[target].volume <= MIN_CELL_VOLUME
            or bodies[target].bounding_box().size.length > _MAX_SCALE):
        raise ValueError('Select one valid closed target solid within the supported size.')
    original = bodies[target]
    try:
        tools = _geometry(stock, source_id, names, original, target, rows, results, number)
        splitter = BOPAlgo_Splitter()
        splitter.SetNonDestructive(True)
        target_copy = _copy(original)
        copies = tuple(_copy(tool.cutter) for tool in tools)
        splitter.AddArgument(target_copy.Shape())
        for copy in copies:
            splitter.AddTool(copy.Shape())
        splitter.Perform()
        if splitter.HasErrors() or splitter.Shape().IsNull():
            raise ValueError('The native sheets did not form a valid stock partition.')
        cells = tuple(cad.Compound(splitter.Shape()).solids())
        if (not 2 <= len(cells) <= MAX_MIXED_CELLS or any(not cell.is_valid or not math.isfinite(cell.volume)
                                                  or cell.volume <= MIN_CELL_VOLUME for cell in cells)):
            raise ValueError(f'The finite sheets must produce 2–{MAX_MIXED_CELLS} valid closed pieces.')
        if not math.isclose(sum(native_piece_volume(c) for c in cells), native_piece_volume(original),
                            rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError('The finite sheet split did not conserve the original stock volume.')
        edges = _cut_interfaces(splitter, tools, copies, cells)
        columns = [_sign_column(len(cells), edges, i) for i in range(len(tools))]
        marked = [(''.join(signs), body) for signs, body in zip(zip(*columns, strict=True), cells, strict=True)]
        if len({key for key, _ in marked}) != len(marked):
            raise ValueError('Several pieces have the same finite-tool side identity. Use a smaller split.')
        return MixedPartition(stock, target, tools, tuple(sorted(marked, key=lambda row:row[0])))
    except Standard_Failure as exc:
        raise ValueError('OpenCascade could not resolve the reviewed finite sheets.') from exc


def prepare_native_batch(stock, source_id, names, targets, rows, results, number):
    targets = _validate_targets(targets, stock, names)
    partitions, used = [], 0
    for target in targets:
        try:
            partition = prepare_native_partition(stock, source_id, names, target, rows, results, number)
        except ValueError as exc:
            raise ValueError(f'Body {target+1}: {exc}') from exc
        used = _check_size(used, partition)
        partitions.append(partition)
    return MixedBatch(stock, tuple(partitions))


def pack_native_partition(partition, rows, names, kept):
    _review_rows(rows, allow_single=True, allow_native_extensions=True)
    batch = isinstance(partition, MixedBatch)
    if batch:
        grouped = partition.selected_rows(kept)
        by_body = partition.partitions
    else:
        partition.commit(kept)
        grouped = {partition.target: [(key, body) for key, body in partition.cells if key in kept]}
        by_body = (partition,)
    payload = {'tools':list(rows), NATIVE_SPLIT_REVIEW:True}
    records = [{'target':solid_body_reference(p.source.solids(), names, p.target),
                'pieces':list(p.signatures), 'keep':[key for key, _ in grouped[p.target]],
                'marks':[tool.mark() for tool in p.tools]} for p in by_body]
    if batch:
        return {MIXED_BODY_SPLIT:dict(payload, targets=records)}
    target = records[0].pop('target')
    return {MIXED_BODY_SPLIT:dict(payload, **records[0]), 'target':target}


def _verify_marks(prior, actual, tools_count):
    if not isinstance(prior,list) or len(prior) != tools_count:
        raise ValueError('Invalid native sheet review directions.')
    for old,new in zip(prior,actual,strict=True):
        if (not isinstance(old,dict) or set(old) != {'kind','patches'} or old['kind'] != new['kind']
                or not isinstance(old['patches'],list) or len(old['patches']) != len(new['patches'])):
            raise ValueError('A native sheet changed its reviewed patches. Review the split again.')
        for seen, current in zip(old['patches'],new['patches'],strict=True):
            if (not isinstance(seen,dict) or set(seen) != {'type','direction'} or seen['type'] != current['type']
                    or not isinstance(n := seen['direction'],list) or len(n) != 3
                    or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x) > 1.00000001 for x in n)
                    or abs(math.hypot(*n)-1.) > 1.e-8
                    or cad.Vector(n).dot(cad.Vector(current['direction'])) <= 1.e-7):
                raise ValueError('A native sheet changed type or reversed its reviewed side. Review the split again.')


def _review_one(stock, source_id, names, target, rows, data, results, number):
    expected = _validate_keys(data['pieces'], width=len(rows))
    kept = _validate_keys(data['keep'], width=len(rows))
    if len(expected) < 2 or set(kept)-set(expected):
        raise ValueError('Select only pieces from the original reviewed split.')
    partition = prepare_native_partition(stock, source_id, names, target, rows, results, number)
    _verify_marks(data['marks'], [tool.mark() for tool in partition.tools], len(rows))
    if expected != partition.signatures:
        raise ValueError('The finite sheets now produce different pieces. Review the split again.')
    return partition, kept


def rebuild_native_split(stock, source_id, names, args, results, number):
    payload = args.get(MIXED_BODY_SPLIT)
    if not isinstance(payload,dict) or payload.get(NATIVE_SPLIT_REVIEW) is not True:
        raise ValueError('Invalid finite native partition settings.')
    keys = {'tools',NATIVE_SPLIT_REVIEW}
    rows = _review_rows(payload.get('tools'), allow_single=True, allow_native_extensions=True)
    if set(args) == {MIXED_BODY_SPLIT,'target'} and set(payload) == keys | {'pieces','keep','marks'}:
        target = resolve_solid_body_reference(args['target'], stock.solids(), names)
        partition, kept = _review_one(stock, source_id, names, target, rows, payload, results, number)
        result, selected = partition.commit(kept)
        return partition,result,selected
    if set(args) != {MIXED_BODY_SPLIT} or set(payload) != keys | {'targets'}:
        raise ValueError('Invalid reviewed finite-sheet split records.')
    saved = saved_batch_targets(stock, names, payload)
    partitions, kept, used = [], [], 0
    for target, data in sorted(saved.items()):
        partition, keys = _review_one(stock, source_id, names, target, rows, data, results, number)
        used = _check_size(used, partition)
        partitions.append(partition)
        kept.extend((target,key) for key in keys)
    batch = MixedBatch(stock,tuple(partitions))
    result, selected = batch.commit(kept)
    return batch,result,selected
