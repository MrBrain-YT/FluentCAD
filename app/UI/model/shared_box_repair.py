"""Conservative, explicit repair of a rejected shared-volume move."""
from copy import deepcopy
import math

import numpy as np

from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SHARED_WEIGHTED_CAGE,SharedCageFoldError,shared_box_chart,shared_box_review,build_shared_form_box,
)

# Keep margin below the strict .85 certificate. Never accept a repaired
# draft based only on sampled geometry or on a rejected OCC solid.
_REPAIR_LIMIT=.83


def _same_reference(first,second):
    a=shared_box_chart(first)
    from UI.model.form_shared_box import _parse_shared_box

    origin,size,spans,knots,_,_=_parse_shared_box(second)
    return (a.origin==origin and a.size==size and a.spans==spans and a.knots==knots)


def _within_bound(args,limit=_REPAIR_LIMIT):
    bounds=shared_box_review(args).component_bounds
    return all(math.isfinite(b) and b<=limit for b in bounds)


def _interpolate(first,second,fraction):
    old=np.asarray(first[SHARED_VOLUME_CAGE],dtype=float)
    changed=np.asarray(second[SHARED_VOLUME_CAGE],dtype=float)
    result=deepcopy(second)
    result[SHARED_VOLUME_CAGE]=(old+fraction*(changed-old)).tolist()
    return result


def repair_shared_movement(previous,rejected):
    """Find a bounded fraction of the requested move on the same lattice.

    Returns a proposal and fraction. Previous and rejected dictionaries
    remain unchanged. The contraction bound is convex along this segment,
    so bisection locates the last certified part; unaffected poles retain
    their exact original values. An entirely unrelated cage or shape
    changes caused by rescaling/extension cannot be treated as a movement.
    """
    shared_box_chart(previous)
    if previous.get(SHARED_WEIGHTED_CAGE) != rejected.get(SHARED_WEIGHTED_CAGE):
        raise ValueError('Repair requires the same fixed cage verification metric before and after the move.')
    if not _same_reference(previous,rejected):
        raise ValueError('This rejected change has a different cage. Use Relax Cage instead.')
    if shared_box_review(rejected).certified:
        raise ValueError('The requested cage does not need a movement repair.')
    if not _within_bound(previous):
        # A previous certified cage may be very close to the limit;
        # use its bound as the interior target, rather than weakening
        # validation or accidentally forcing an unrelated change.
        limit=min(.849,max(shared_box_review(previous).component_bounds))
        if not _within_bound(previous,limit):
            raise ValueError('The original cage is already at the repair bound. Use Relax Cage instead.')
    else:
        limit=_REPAIR_LIMIT
    low,high=0.,1.
    for _ in range(35):
        middle=(low+high)*.5
        if _within_bound(_interpolate(previous,rejected,middle),limit):
            low=middle
        else:
            high=middle
    if low<1.e-5:
        raise ValueError('No nonzero part of this movement can be repaired safely.')
    # Step strictly inside the convex feasible interval.
    fraction=low*.999
    result=_interpolate(previous,rejected,fraction)
    shared_box_chart(result)
    build_shared_form_box(result)
    return result,fraction


def relax_shared_cage(args):
    """Uniformly reduce offsets, preserving lattice and the reference box.

    Only used after an explicit user click. The derivative certificate
    scales linearly with all offsets, making the result provable.
    """
    review=shared_box_review(args)
    maximum=max(review.component_bounds)
    if not math.isfinite(maximum) or maximum<=0.:
        raise ValueError('The shared cage has no editable offsets to relax.')
    fraction=min(.95,_REPAIR_LIMIT/maximum)
    if fraction<=0.:
        raise ValueError('The shared cage cannot be relaxed safely.')
    result=deepcopy(args)
    result[SHARED_VOLUME_CAGE]=(np.asarray(args[SHARED_VOLUME_CAGE])*fraction).tolist()
    shared_box_chart(result)
    build_shared_form_box(result)
    return result,fraction
