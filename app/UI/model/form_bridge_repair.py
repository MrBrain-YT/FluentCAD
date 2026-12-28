"""Review a tangent-only alternative without altering the requested bridge."""
from dataclasses import dataclass, replace

import build123d as cad

from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options, build_form_bridge
from UI.model.form_bridge_seams import reviewed_form_bridge_seams
from UI.model.form_warped_bridge import BridgeProjectionRisk, CURVATURE_BRIDGE


@dataclass(frozen=True, slots=True)
class FormBridgeRepair:
    original: object
    alternative: object
    piece: str
    reason: str
    seams: tuple


@dataclass(frozen=True, slots=True)
class BridgeRiskSegment:
    direction: str
    poles: tuple
    points: tuple


def bridge_risk_segments(failure, support):
    """Resolve the measured cage edges into the shared Form Plane frame."""
    if not isinstance(failure,BridgeProjectionRisk) or support is not None and not isinstance(support,cad.Plane):
        return ()
    seen=set()
    segments=[]
    for witness in failure.witnesses:
        for edge in (witness.u,witness.v):
            if abs(edge.derivative) <= 1.e-12 or edge.poles in seen:
                continue
            seen.add(edge.poles)
            points=edge.points if support is None else tuple(tuple(support.from_local_coords(p)) for p in edge.points)
            segments.append(BridgeRiskSegment(edge.direction,edge.poles,points))
    return tuple(segments)


def review_form_bridge_repair(feature, features, results, *, rejected=None):
    """Offer only a separately verified tangent match on the same source seams."""
    if (feature.kind!=FORM_BRIDGE_KIND
            or rejected is not None and not isinstance(rejected,BridgeProjectionRisk)):
        return None
    try:
        end,axis,_,_,warped,curvature=bridge_options(feature.parameters)
    except ValueError:
        return None
    if not warped or not curvature:
        return None
    if rejected is None:
        try:
            build_form_bridge(feature,features,results)
        except BridgeProjectionRisk as exc:
            rejected=exc
        except (ValueError,RuntimeError):
            return None
        else:
            return None
    params={key:value for key,value in feature.parameters.items() if key!=CURVATURE_BRIDGE}
    alternative=replace(feature,parameters=params)
    try:
        body=build_form_bridge(alternative,features,results)
        supports=(feature.input_id,end)
        seams=reviewed_form_bridge_seams(body,supports,tuple(results[key] for key in supports),axis)
    except (KeyError,ValueError,RuntimeError):
        return None
    return FormBridgeRepair(feature,alternative,rejected.piece,str(rejected),seams)
