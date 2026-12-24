"""Compare the vectors of the exact old and new linked drawing sheets."""

from dataclasses import dataclass
from xml.etree import ElementTree as ET

from UI.model.drawing_annotations import CHILD_VIEW_KINDS, annotations_at_sheet
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_dimensions import DRAWING_DIMENSIONS_KIND
from UI.model.drawing_svg import drawing_sheet_rows, drawing_svg


@dataclass(frozen=True)
class DrawingRevisionRow:
    key: str
    caption: str
    kind: str
    changed: bool | None
    before: str = ''
    after: str = ''


@dataclass(frozen=True)
class DrawingRevisionSheet:
    identity: str
    caption: str
    previous: bytes | None
    candidate: bytes | None
    rows: tuple[DrawingRevisionRow, ...]


def _active(graph, parent, kinds):
    steps = tuple(step for step in graph.features if step.kind in kinds
                  and not step.suppressed and step.input_id == parent)
    if any(step.id not in graph.results for step in steps):
        raise ValueError('Repair the blocked drawing views or dimensions before reviewing this update.')
    return steps


def _snapshot(graph, base_step):
    base = graph.results[base_step.id]
    children = _active(graph, base_step.id, CHILD_VIEW_KINDS)
    views = tuple(graph.results[step.id] for step in children)
    dimensions = _active(graph, base_step.id, (DRAWING_DIMENSIONS_KIND,))
    if len(dimensions) > 1:
        raise ValueError('Resolve the overall dimensions before reviewing the drawing.')
    overall = graph.results[dimensions[0].id] if dimensions else None
    note_step, annotations = annotations_at_sheet(graph, base_step.id)
    layout = drawing_sheet_rows(base, views, dimensions=overall, annotations=annotations)
    keys = tuple(row[0] for row in layout)
    specs = []
    for key, step in zip(keys, (base_step, *children), strict=True):
        extras = {'section': ('section-line', 'section-direction-arrows'),
                  'detail': ('detail-source', 'detail-rim')}.get(key, ())
        specs.append((step.id, step.name, key.split('-')[0], (key, *extras), ''))
    if overall is not None:
        identity = dimensions[0].id
        for item in overall.items:
            specs.append((f'{identity}:{item.side}', dimensions[0].name, 'dimension',
                          ('overall-' + item.side,), item.caption))
        if overall.center_marks:
            specs.append((identity + ':centers', dimensions[0].name, 'centers', ('drawing-center-marks',), ''))
    if annotations is not None:
        for item in annotations.items:
            role = {'table': 'table', 'title': 'title', 'note': 'note'}.get(item.mode, 'dimension')
            value = ', '.join(text.caption for text in item.texts[:3]) if role == 'dimension' else ''
            specs.append((f'{note_step.id}:{item.identity}', f'{note_step.name} / {item.identity}', role,
                          ('annotation-' + item.identity,), value))
    try:
        svg = drawing_svg(base, views, dimensions=overall, annotations=annotations)
    except ValueError:
        # Valid native sheets can contain geometry outside the SVG exporter’s
        # exact curve subset. Do not equate missing vector evidence with no change.
        return None, tuple(specs), {}
    root = ET.fromstring(svg)
    vectors = {node.attrib['id']: ET.tostring(node, encoding='utf-8')
               for node in root.iter() if 'id' in node.attrib}
    return svg, tuple(specs), vectors


def compare_linked_drawing_sheets(previous, candidate, derive_id):
    original = _active(previous, derive_id, (DRAWING_BASE_VIEW_KIND,))
    revised = _active(candidate, derive_id, (DRAWING_BASE_VIEW_KIND,))
    if tuple(step.id for step in original) != tuple(step.id for step in revised):
        raise ValueError('The update no longer has the same linked drawing sheets.')
    result = []
    for old_base, new_base in zip(original, revised, strict=True):
        old_svg, old_specs, old_groups = _snapshot(previous, old_base)
        new_svg, new_specs, new_groups = _snapshot(candidate, new_base)
        old = {key: (groups, value) for key, _, _, groups, value in old_specs}
        new = {key: (groups, value) for key, _, _, groups, value in new_specs}
        ordered = dict((item[0], item) for item in (*old_specs, *new_specs))
        rows = []
        for key, (_, caption, kind, _, _) in ordered.items():
            previous_ids, before = old.get(key, ((), ''))
            candidate_ids, after = new.get(key, ((), ''))
            changed = None
            if old_svg is not None and new_svg is not None:
                changes = tuple(old_groups.get(group_id) for group_id in previous_ids)
                updates = tuple(new_groups.get(group_id) for group_id in candidate_ids)
                if (not previous_ids or any(node is not None for node in changes)) and (
                        not candidate_ids or any(node is not None for node in updates)):
                    changed = changes != updates
            rows.append(DrawingRevisionRow(key, caption, kind, changed, before, after))
        result.append(DrawingRevisionSheet(old_base.id, old_base.name, old_svg, new_svg, tuple(rows)))
    return tuple(result)
