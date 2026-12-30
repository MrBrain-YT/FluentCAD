"""One exact open shell from an ordered run of authored Form Bridges."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Standard import Standard_Failure

from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options
from UI.model.form_bridge_quilt import (
    FormQuiltRejected, _SEAM_TOL, _build_shell, _review_shell_topology, _reviewed_faces, quilt_tolerance_issue,
)
from UI.model.form_plane import FORM_PLANE_KIND


FORM_BRIDGE_CHAIN_KIND = 'form_bridge_chain_result'
FORM_BRIDGE_CHAIN_ARCHIVE = 866
MIN_CHAIN_BRIDGES = 2
MAX_CHAIN_BRIDGES = 4


@dataclass(frozen=True, slots=True)
class FormBridgeChain:
    axis: str
    members: tuple
    faces: tuple

    @property
    def source_ids(self):
        return tuple(step.id for step in self.members)


def bridge_chain_ids(params):
    if (not isinstance(params,dict) or set(params)!={'bridges'} or not isinstance(params['bridges'],list)
            or not MIN_CHAIN_BRIDGES<=len(params['bridges'])<=MAX_CHAIN_BRIDGES
            or any(not isinstance(key,str) or not key for key in params['bridges'])
            or len(set(params['bridges']))!=len(params['bridges'])):
        raise ValueError('Choose two to four different ordered Form Bridges.')
    return tuple(params['bridges'])


def _chain_members(bridges, records):
    axis, members, ends = None, [], set()
    for bridge in bridges:
        if bridge is None or bridge.suppressed or bridge.kind!=FORM_BRIDGE_KIND:
            raise ValueError('The Form chain requires active editable bridges.')
        last_id,direction,*_ = bridge_options(bridge.parameters)
        first,last=records.get(bridge.input_id),records.get(last_id)
        if any(source is None or source.suppressed or source.kind!=FORM_PLANE_KIND for source in (first,last)):
            raise ValueError('All original Form Planes must remain active in the chain.')
        if axis is None:
            axis=direction
            members.append(first)
            ends.add(first.id)
        if direction!=axis or members[-1].id!=first.id or last.id in ends:
            raise ValueError('Keep the original shared Form Plane and one direction between neighboring bridges.')
        members.extend((bridge,last))
        ends.add(last.id)
    support=members[0].input_id
    if any(source.input_id!=support for source in members[::2]):
        raise ValueError('All Form Planes in a chain must use the same original support.')
    return axis,tuple(members),support


def reserved_form_chain_owners(bridge_ids, features):
    """Keep authored ownership while a non-suppressed output is blocked."""
    keys=set(bridge_ids)
    owners=set(keys)
    for step in features:
        if step.id in keys and step.kind==FORM_BRIDGE_KIND:
            for owner in (step.input_id,step.parameters.get('end')):
                if isinstance(owner,str) and owner:
                    owners.add(owner)
    return owners


def authored_form_chain_members(bridge_ids, features):
    ids=bridge_chain_ids({'bridges':list(bridge_ids)})
    records={step.id:step for step in features}
    return _chain_members(tuple(records.get(key) for key in ids),records)


def _station_hull(face, axis, support):
    # A non-rational tensor B-spline lies within the convex hull of its
    # native poles. For a finite positive rational basis this remains true.
    # Work in the one authored support frame, not world axis or tessellation.
    native=BRepAdaptor_Surface(face.wrapped,True).BSpline()
    stations=[]
    for i in range(1,native.NbUPoles()+1):
        for j in range(1,native.NbVPoles()+1):
            values=native.Pole(i,j).Coord()
            weight=native.Weight(i,j)
            if not math.isfinite(weight) or weight<=0. or not all(map(math.isfinite,values)):
                raise ValueError('The Form chain has no finite validated pole hull.')
            local=values if support is None else tuple(support.to_local_coords(cad.Vector(*values)))
            stations.append(local[axis])
    return min(stations),max(stations)


def _certify_separated_non_neighbors(chain, support):
    # Every neighboring seam already has a verified bridge profile. Never
    # sew a larger run if two nonadjacent tiles could touch or overlap.
    axis=0 if chain.axis=='u' else 1
    ranges=tuple(_station_hull(face,axis,support) for face in chain.faces)
    for index,(_,end) in enumerate(ranges):
        for later,(start,_) in enumerate(ranges[index+2:],index+2):
            if start-end <= 10.*_SEAM_TOL:
                raise FormQuiltRejected('chain-non-neighbor',
                    'Nonadjacent Form charts could meet. Increase their separation before finishing.',
                    features=(chain.members[index].id,chain.members[later].id))


def reviewed_form_bridge_chain(bridge_ids, features, results):
    """Review membership and exact faces without installing a new shell."""
    axis,members,support_id=authored_form_chain_members(bridge_ids,features)
    support=results.get(support_id)
    if support_id is not None and not isinstance(support,cad.Plane):
        raise ValueError('The earlier support of the Form chain is missing.')
    if any(step.id not in results for step in members):
        raise ValueError('Rebuild all original Form Planes and bridges before finishing the chain.')
    faces=[]
    try:
        for index in range(1,len(members),2):
            first,bridge,last=members[index-1:index+2]
            sources=first,last
            bodies=tuple(results[step.id] for step in (first,bridge,last))
            _,_,reviewed=_reviewed_faces(bridge,bodies,sources,support)
            faces.extend(reviewed if not faces else reviewed[1:])
        chain=FormBridgeChain(axis,members,tuple(faces))
        _certify_separated_non_neighbors(chain,support)
    except Standard_Failure as error:
        raise FormQuiltRejected('chain-kernel','The exact Form chain model could not be certified.') from error
    return chain


def sew_form_bridge_chain(bridge_ids, features, results):
    """Convert exact adjacent charts to one native open shell, without fitting."""
    chain=reviewed_form_bridge_chain(bridge_ids,features,results)
    try:
        return _build_shell(chain.faces,chain.axis,chain.source_ids,operation=FORM_BRIDGE_CHAIN_KIND)
    except Standard_Failure as error:
        raise FormQuiltRejected('chain-kernel','The exact Form chain model could not be certified.') from error


def review_saved_form_bridge_chain(step, features, results, *, source_ids=None):
    """Return the proven actual face map and findings only after validating the saved record."""
    from UI.model.surface_body import SewnSurfaceBody

    actual = results.get(step.id)
    if source_ids is None:
        _, members, _ = authored_form_chain_members(bridge_chain_ids(step.parameters), features)
        source_ids = tuple(member.id for member in members)
    if (step.kind != FORM_BRIDGE_CHAIN_KIND or step.suppressed
            or type(actual) is not SewnSurfaceBody or actual.operation != FORM_BRIDGE_CHAIN_KIND
            or actual.source_ids != source_ids or not isinstance(actual.shell, cad.Shell)):
        raise FormQuiltRejected('chain-result', 'The saved Form chain does not identify its original ordered shell.',
                                features=(step.id,))
    reviewed = reviewed_form_bridge_chain(bridge_chain_ids(step.parameters), features, results)
    checked, findings = _review_shell_topology(actual.shell, reviewed.faces, reviewed.axis, source_ids,
                                              operation=FORM_BRIDGE_CHAIN_KIND)
    if (len(actual.source_faces) != len(source_ids)
            or any(not saved.is_same(proven)
                   for saved, proven in zip(actual.source_faces, checked.source_faces, strict=True))
            or len(actual.free_edges) != len(checked.free_edges)
            or any(sum(saved.is_same(proven) for saved in actual.free_edges) != 1
                   for proven in checked.free_edges)):
        raise FormQuiltRejected('chain-record', 'The saved Form chain no longer matches the verified faces or perimeter.',
                                features=(step.id,))
    return checked, findings


def check_saved_form_bridge_chain(step, features, results, *, source_ids=None):
    """Strict conversion gate: never return a saved shell with an excessive tolerance."""
    checked, findings = review_saved_form_bridge_chain(step, features, results, source_ids=source_ids)
    if findings:
        issue = quilt_tolerance_issue(findings)
        raise FormQuiltRejected(issue.code, issue.message, features=issue.features,
                                boundaries=issue.boundaries, findings=findings)
    return checked
