"""One atomic reviewed Split Body operation across separate target solids."""

from dataclasses import dataclass
from uuid import NAMESPACE_OID, uuid5

import build123d as cad

from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.split_body_mixed import (
    MIXED_BODY_SPLIT, MixedPartition, _review_rows, prepare_mixed_partition, review_saved_mixed_partition,
)


MIXED_BATCH_VERSION = 283
MAX_BATCH_TARGETS = 8
MAX_BATCH_PIECES = 64


def mixed_batch_used(args):
    mixed = args.get(MIXED_BODY_SPLIT)
    return isinstance(mixed, dict) and 'targets' in mixed


@dataclass(frozen=True, slots=True)
class MixedBatch:
    source: cad.Part
    partitions: tuple[MixedPartition, ...]

    @property
    def cells(self):
        return tuple(((partition.target, key), body)
                     for partition in self.partitions for key, body in partition.cells)

    @property
    def signatures(self):
        return tuple(key for key, _ in self.cells)

    def selected_rows(self, selected):
        selected = tuple(selected)
        if (not selected or len(set(selected)) != len(selected)
                or set(selected) - set(self.signatures)):
            raise ValueError('Select distinct reviewed split pieces to keep.')
        kept = set(selected)
        grouped = {partition.target: tuple((key, body) for key, body in partition.cells
                                          if (partition.target, key) in kept)
                   for partition in self.partitions}
        if any(not members for members in grouped.values()):
            raise ValueError('Keep at least one piece from each reviewed target body.')
        return grouped

    def _render_rows(self, grouped):
        solids = tuple(self.source.solids())
        return tuple((i, key, body) for i, original in enumerate(solids)
                     for key, body in grouped.get(i, ((None, original),)))

    def commit(self, selected):
        grouped = self.selected_rows(selected)
        rows = self._render_rows(grouped)
        result = cad.Part([body for _, _, body in rows])
        if not result.is_valid or len(result.solids()) != len(rows):
            raise ValueError('The split did not preserve the separate reviewed solids.')
        used = tuple((index, key) for index, key, _ in rows if key is not None)
        return result, used

    def body_names(self, original, feature_id, selected):
        # A reordered target list must not relabel or transfer a retained
        # piece. Names are derived from body identity, never combo index.
        rows = self._render_rows(self.selected_rows(selected))
        tokens = {p.target: uuid5(NAMESPACE_OID, original[p.target]).hex for p in self.partitions}
        return tuple(original[i] if key is None else f'body:{feature_id}:target:{tokens[i]}:cell:{key}'
                     for i, key, _ in rows)


def _validate_targets(targets, stock, names):
    targets = tuple(targets)
    solids = tuple(stock.solids()) if stock is not None else ()
    if (not 2 <= len(targets) <= MAX_BATCH_TARGETS or len(names) != len(solids)
            or any(type(i) is not int or not 0 <= i < len(solids) for i in targets)
            or len(set(targets)) != len(targets)):
        raise ValueError(f'Choose 2–{MAX_BATCH_TARGETS} distinct target bodies.')
    if any(not isinstance(names[i], str) or not names[i] or names.count(names[i]) != 1 for i in targets):
        raise ValueError('Each target needs a unique saved body identity.')
    return tuple(sorted(targets))


def _check_size(used, partition):
    count = used + len(partition.cells)
    if count > MAX_BATCH_PIECES:
        raise ValueError(f'The reviewed split exceeds {MAX_BATCH_PIECES} pieces in total.')
    return count


def prepare_mixed_batch(stock, source_id, names, targets, rows, results, number):
    targets = _validate_targets(targets, stock, names)
    rows = _review_rows(rows, allow_single=True)
    partitions, used = [], 0
    for i in targets:
        try:
            partition = prepare_mixed_partition(stock, source_id, names, i, rows, results, number,
                                                allow_single=True)
        except ValueError as exc:
            raise ValueError(f'Body {i + 1}: {exc}') from exc
        used = _check_size(used, partition)
        partitions.append(partition)
    return MixedBatch(stock, tuple(partitions))


def pack_mixed_batch(batch, rows, names, kept):
    rows = _review_rows(rows, allow_single=True)
    selected = batch.selected_rows(kept)
    return {MIXED_BODY_SPLIT: {'tools': list(rows), 'targets': [
        {'target': solid_body_reference(batch.source.solids(), names, partition.target),
         'pieces': list(partition.signatures), 'keep': [key for key, _ in selected[partition.target]],
         'marks': [tool.mark() for tool in partition.tools]} for partition in batch.partitions]}}


def saved_batch_targets(stock, names, entry):
    targets = entry.get('targets')
    if (not isinstance(targets, list) or not 2 <= len(targets) <= MAX_BATCH_TARGETS
            or any(not isinstance(row, dict) or set(row) != {'target', 'pieces', 'keep', 'marks'}
                   for row in targets)):
        raise ValueError('Invalid reviewed multi-body split target records.')
    indices = [resolve_solid_body_reference(row['target'], stock.solids(), names) for row in targets]
    _validate_targets(indices, stock, names)
    return dict(zip(indices, targets, strict=True))


def rebuild_mixed_batch(stock, source_id, names, args, results, number):
    entry = args.get(MIXED_BODY_SPLIT)
    if set(args) != {MIXED_BODY_SPLIT} or not isinstance(entry, dict) or set(entry) != {'tools', 'targets'}:
        raise ValueError('Invalid reviewed multi-body Split Body settings.')
    rows = _review_rows(entry['tools'], allow_single=True)
    saved = saved_batch_targets(stock, names, entry)
    partitions, selected, used = [], [], 0
    for i, settings in sorted(saved.items()):
        try:
            partition, kept = review_saved_mixed_partition(stock, source_id, names, i, rows, settings, results, number,
                                                           allow_single=True)
        except ValueError as exc:
            raise ValueError(f'Body {i + 1}: {exc}') from exc
        used = _check_size(used, partition)
        partitions.append(partition)
        selected.extend((i, key) for key in kept)
    batch = MixedBatch(stock, tuple(partitions))
    result, retained = batch.commit(selected)
    return batch, result, retained
