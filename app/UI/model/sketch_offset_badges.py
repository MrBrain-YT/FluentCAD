"""Screen-space handles for an authored offset link, not ordinary constraints."""
from collections import defaultdict

import numpy as np

from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.sketch_offset import offset_curve_id, offset_source_name
from UI.model.sketch_offset_spans import rebuild_offset_spans
from UI.model.sketch_modify import TOLERANCE


class OffsetBadges(ConstraintBadges):
    def __init__(self, plotter):
        super().__init__(plotter)
        self.sources = {}
        self.outputs = {}

    def close(self):
        super().close()
        self.sources.clear()
        self.outputs.clear()

    def actors(self, identifier):
        return (*self.sources.get(identifier, ()), *self.outputs.get(identifier, ()))

    def offset_at(self, cursor):
        hit = self.hit(cursor)
        return hit[0] if hit is not None else None

    def style_offset(self, identifier, *, selected=False, hover=False):
        for key in self.labels:
            if key[0] == identifier:
                self.style(key, selected=selected, hover=hover)

    def update_selection(self, targets):
        for key in self.labels:
            self.style(key, selected=('offset', key[0]) in targets)

    def rebuild(self, entries, entities, segments, live_names, corner_names, plane, slots, targets):
        if not entries:
            return
        native, output = defaultdict(list), defaultdict(list)
        for actor, (index, token, edge, _) in segments.items():
            if not actor.GetVisibility():
                continue
            if index >= 0:
                name = offset_source_name(entities[index], token)
                if name is not None:
                    native[name].append((actor, edge))
            elif token in live_names and (identifier := offset_curve_id(token)) is not None:
                parts = token.split(':')
                side = parts[2] if len(parts) == 5 else 'output'
                output[identifier].append((side, int(parts[-2]), int(parts[-1]), actor, edge))
            elif token in corner_names:
                native[token].append((actor, edge))

        for entry in entries:
            identifier = entry['id']
            if identifier not in output:
                continue
            parent_actors = []
            spans = {item['key']: item['source'] for item in entry.get('spans', ())}
            parts = {}
            if spans:
                try:
                    parts = rebuild_offset_spans(plane, {name: records[0][1] for name, records in native.items()
                                                        if len(records) == 1}, entry['spans'], TOLERANCE)
                except (ValueError, RuntimeError):
                    pass  # a hidden support may prevent its source badge; the result stays pickable
            for index, chain in enumerate((entry['sources'], *entry.get('holes', ()))):
                parents = []
                for name, _ in chain:
                    matches = native.get(spans.get(name, name), ())
                    if len(matches) == 1:
                        actor, original = matches[0]
                        parents.append((actor, parts.get(name, original)))
                if not parents:
                    continue
                parent_actors.extend(actor for actor, _ in parents)
                # The representative comes from the ordered middle of the
                # visible authored chain, not a transient VTK actor number.
                role = 'source' if index == 0 else f'hole:{index}'
                self._on_curve(identifier, role, parents[len(parents) // 2][1], slots, targets)
            self.sources[identifier] = tuple(dict.fromkeys(parent_actors))
            self.outputs[identifier] = tuple(dict.fromkeys(actor for _, _, _, actor, _ in output[identifier]))
            sides = defaultdict(list)
            start, groups = 0, {}
            for loop, chain in enumerate((entry['sources'], *entry.get('holes', ()))):
                for number in range(start, start + len(chain)):
                    groups[number] = loop
                start += len(chain)
            for side, source, piece, _, edge in output[identifier]:
                if piece == 0 and source in groups:  # ignore synthetic round/bevel joins
                    sides[side, groups[source]].append(edge)
            for (side, loop), edges in sides.items():
                role = side if loop == 0 else f'{side}:hole:{loop}'
                self._on_curve(identifier, role, edges[len(edges) // 2], slots, targets)

    def _on_curve(self, identifier, role, edge, slots, targets):
        world = tuple(edge.position_at(.5))
        key = tuple(np.round(world, 7))
        slot = slots.get(key, 0)
        slots[key] = slot + 1
        self.add((identifier, role), world, 'offset', slot, ('offset', identifier) in targets)
