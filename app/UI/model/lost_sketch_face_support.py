"""Recognize a recoverable loss of an authored planar sketch support.

The native reference resolver distinguishes an unavailable owner/geometry
from a malformed reference. A persisted sketch-support descriptor still
needs strict structural validation before an unavailable face may become a
blocked Timeline result. Never guess a replacement face or old frame.
"""
import math

PRESERVED_LOST_FACE_SUPPORT = 'preserved_lost_face_support'
LOST_FACE_SUPPORT_ARCHIVE = 906
LOST_FACE_SUPPORT_MESSAGE = 'The original sketch support face is unavailable. Redefine Sketch Plane.'


def _vector(value):
    return (type(value) in (tuple,list) and len(value)==3 and
            all(type(item) in (int,float) and math.isfinite(item) and abs(item)<=1.e8 for item in value))


def _count(value,minimum=0):
    return type(value) is int and minimum<=value<=1000000


def _planar_descriptor(reference,feature_id):
    if type(reference) is not dict or set(reference)-{'version','feature_id','kind','topology','geometry','center','normal','boundary_edges','witnesses'}:
        return False
    if (type(reference.get('version')) is not int or reference['version']!=2
            or reference.get('feature_id')!=feature_id or reference.get('kind')!='face'
            or reference.get('geometry')!='PLANE' or not _vector(reference.get('center'))
            or not _vector(reference.get('normal')) or not _count(reference.get('boundary_edges'),1)):
        return False
    if abs(math.sqrt(sum(value*value for value in reference['normal']))-1.)>1.e-4:return False
    topology=reference.get('topology')
    if (type(topology) is not dict or set(topology)!={'solids','faces','edges'}
            or not all(_count(value) for value in topology.values()) or topology['faces']<1
            or topology['edges']<reference['boundary_edges']):return False
    witnesses=reference.get('witnesses',[])
    return (type(witnesses) is list and len(witnesses)<=8 and all(type(witness) is dict
            and set(witness)=={'point'} and _vector(witness['point']) for witness in witnesses))


def is_reviewable_planar_support_reference(reference,feature_id):
    if type(feature_id) is not str or not feature_id or type(reference) is not dict:return False
    if _planar_descriptor(reference,feature_id):return True
    if (set(reference)-{'version','feature_id','kind','body_id','local','track_survivors','body_frame'}
            or type(reference.get('version')) is not int or reference['version']!=3
            or reference.get('feature_id')!=feature_id or reference.get('kind')!='face'
            or type(reference.get('body_id')) is not str or not reference['body_id']
            or any(type(reference[key]) is not bool for key in ('track_survivors','body_frame') if key in reference)):
        return False
    return _planar_descriptor(reference.get('local'),feature_id)


def recoverable_face_support_loss(datum,later,previous,reference):
    if datum.kind!='datum_plane' or not is_reviewable_planar_support_reference(reference,datum.input_id):return False
    marker=datum.parameters.get(PRESERVED_LOST_FACE_SUPPORT)
    if PRESERVED_LOST_FACE_SUPPORT in datum.parameters and marker is not True:return False
    direct=any(step.kind=='planar_sketch' and step.input_id==datum.id and not step.suppressed for step in later)
    # The marker is authored by a reviewed actual loss, not by guessing a
    # substitute face. It remains if Redefine reassigns the last sketch,
    # so the intentionally retained old orphan datum can reopen safely.
    if previous is None:return marker is True
    original=previous.feature_step(datum.id)
    if (original is None or original.kind!='datum_plane' or original.input_id!=datum.input_id
            or original.parameters.get('face')!=reference):return False
    if original.parameters.get(PRESERVED_LOST_FACE_SUPPORT) is True:return marker is True
    return direct and (datum.id in previous.results or previous.blocked.get(datum.id)==LOST_FACE_SUPPORT_MESSAGE)
