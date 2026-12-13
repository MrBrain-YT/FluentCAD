"""Re-review changed Thin Extrude references without mutating the live design."""
from dataclasses import dataclass, replace

from UI.model.thin_tangent_chain import ThinChainChanged, candidate_curves, resolve_tangent_plan

MAX_REVIEWED_OPERATIONS = 8


@dataclass(frozen=True)
class ChainReview:
    feature_id: str
    name: str
    retained: tuple
    added: tuple
    removed: tuple
    reoriented: tuple
    old_wires: int
    new_wires: int


@dataclass(frozen=True)
class ThinChainReviewPlan:
    original: object
    candidate: object
    reviews: tuple


def _review_one(error, original):
    context = error.repair_prefix()
    if context is None:
        return None
    prefix, operation = context
    if operation.kind != 'extrude' or operation.id not in original.results:
        return None
    args = operation.parameters
    source = operation.input_id
    original_feature = next((feature for feature in original.features if feature.id == operation.id), None)
    if original_feature is None or original_feature.input_id != source:
        return None
    old_record = original_feature.parameters.get('thin_tangent_chain')
    if not old_record or args.get('thin_tangent_chain') != old_record:
        return None
    plan, current_curves = resolve_tangent_plan(old_record['seeds'], source, prefix.results)
    new_record = plan.record()
    if old_record == new_record:
        return None
    before = {token: reverse for path in old_record['paths'] for token, reverse in path}
    after = {token: reverse for path in plan.paths for token, reverse in path}
    dropped = before.keys() - after.keys()
    old_curves = candidate_curves(original.results.get(source), wanted=dropped) if dropped else {}
    if dropped - old_curves.keys():
        return None
    review = ChainReview(
        operation.id, operation.name,
        tuple(current_curves[token] for token in after if token in before and after[token] == before[token]),
        tuple(current_curves[token] for token in after if token not in before),
        tuple(old_curves[token] for token in before if token in dropped),
        tuple(current_curves[token] for token in after if token in before and after[token] != before[token]),
        len(old_record['paths']), len(new_record['paths']),
    )
    args = {**args, 'curves': plan.references, 'thin_tangent_chain': new_record}
    return prefix, replace(operation, parameters=args), review


def prepare_thin_chain_review(error, original):
    """Offer an exact all-or-nothing candidate only for deterministically surveyed chains."""
    from UI.model.feature_graph import FeatureGraph, RebuildError

    if original is None:
        return None
    reviews, visited = [], set()
    for _ in range(MAX_REVIEWED_OPERATIONS):
        if not isinstance(error, RebuildError) or not isinstance(error.__cause__, ThinChainChanged):
            return None
        try:
            proposal = _review_one(error, original)
        except (ValueError, KeyError, RuntimeError):
            return None
        if proposal is None:
            return None
        prefix, feature, review = proposal
        if feature.id in visited:
            return None
        reviews.append(review)
        visited.add(feature.id)
        features, parameters = error.proposed
        try:
            candidate = FeatureGraph([feature if item.id == feature.id else item for item in features],
                                     parameters, previous=prefix)
        except RebuildError as next_error:
            error = next_error
            continue
        if not visited.issubset(candidate.results) or candidate.blocked.keys() - original.blocked.keys():
            return None
        if any(issues.keys() - original.link_issues.get(key, {}).keys() for key, issues in candidate.link_issues.items()):
            return None
        return ThinChainReviewPlan(original, candidate, tuple(reviews))
    return None
