"""Named slot center paths that are selectable without changing the solid profile."""
from copy import deepcopy
from dataclasses import replace

SLOT_KINDS = frozenset(('slot','polyline_slot','arc_slot','spline_slot','composite_path_slot'))


def _named_path(entity):
    points=entity.get('points')
    kind=entity.get('type')
    if not isinstance(points,list) or any(not isinstance(name,str) or not name for name in points):
        raise ValueError('The selected slot needs persistent named center path points.')
    if kind=='slot':
        if len(points)!=3 or len(set(points))!=3:
            raise ValueError('A straight slot needs two distinct centers and a width point.')
        return 'line',points[:2]
    if kind=='arc_slot':
        if len(points)!=3 or len(set(points))!=3:
            raise ValueError('An arc slot needs three distinct path points.')
        return 'arc',points
    if kind=='polyline_slot':
        if not 2<=len(points)<=100 or any(a==b for a,b in zip(points,points[1:])):
            raise ValueError('A polyline slot needs distinct adjacent path points.')
        return 'line',points
    raise ValueError('Choose a straight, arc or polyline slot.')


def _path_match(entity,kind,names):
    if entity.get('type')!=kind or not entity.get('construction',False):
        return False
    points=entity.get('points')
    if points==names:
        return True
    reverse=names[::-1] if kind=='line' else [names[1],names[0],names[2]]
    return points==reverse


def centerline_entities(entities,index):
    """Return exact authored entity indices; append ordinary construction only if needed."""
    if type(index) is not int or not 0<=index<len(entities):
        raise ValueError('The selected slot no longer exists.')
    slot=entities[index]
    kind=slot.get('type')
    if kind not in SLOT_KINDS:
        raise ValueError('Choose a slot boundary to select its centerline.')
    if kind in ('spline_slot','composite_path_slot'):
        refs=[slot.get('curve')] if kind=='spline_slot' else slot.get('curves')
        if (not isinstance(refs,list) or not refs or any(type(i) is not int or not 0<=i<len(entities) or i==index for i in refs)
                or len(set(refs))!=len(refs)):
            raise ValueError('The original ordered slot path is missing or ambiguous.')
        allowed=('spline','fit_spline','nurbs') if kind=='spline_slot' else ('line','arc','spline','fit_spline','nurbs')
        if any(entities[i].get('type') not in allowed for i in refs):
            raise ValueError('The original slot path changed geometry type.')
        return tuple(refs)
    path_kind,names=_named_path(slot)
    matches=[i for i,entity in enumerate(entities) if _path_match(entity,path_kind,names)]
    if len(matches)>1:
        raise ValueError('Multiple construction curves share these slot center points; select the intended curve directly.')
    if matches:
        return tuple(matches)
    entities.append({'type':path_kind,'points':list(names),'construction':True})
    return (len(entities)-1,)


def ensure_slot_centerline(graph,sketch_id,index):
    step=graph.feature_step(sketch_id)
    if step is None or step.kind!='planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Open the source sketch before selecting its slot centerline.')
    params=deepcopy(step.parameters)
    entities=params.get('entities',[])
    count=len(entities)
    selected=centerline_entities(entities,index)
    if len(entities)==count:
        return graph,selected
    # Appending avoids renumbering any existing curve IDs, constraints or
    # dependent slot, surface, projection and solid-profile references.
    candidate=graph.replacing(replace(step,parameters=params))
    before=graph.results[sketch_id]
    after=candidate.results[sketch_id]
    if before.profile_keys!=after.profile_keys or len(before.profiles)!=len(after.profiles):
        raise ValueError('The centerline must not change the existing slot profile.')
    return candidate,selected
