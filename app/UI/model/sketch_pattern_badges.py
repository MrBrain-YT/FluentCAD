"""Screen-space handles for authored sketch patterns."""
from collections import defaultdict

import numpy as np

from UI.model.expressions import evaluate_expression
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.sketch_projection_curves import sketch_curve_name


class PatternBadges(ConstraintBadges):
    def __init__(self, plotter):
        super().__init__(plotter)
        self.related = {}

    def close(self):
        super().close()
        self.related.clear()

    def set_pattern_visible(self, identifier, visible):
        if identifier in self.labels:
            self.labels[identifier][0].SetVisibility(visible)
            self.backgrounds[identifier][0].SetVisibility(visible)

    def bounds(self, key):
        return super().bounds(key) if self.labels[key][0].GetVisibility() else None

    def pattern_at(self, cursor):
        return self.hit(cursor)

    def style_pattern(self, identifier, *, selected=False, hover=False):
        self.style(identifier, selected=selected, hover=hover)

    def update_selection(self, targets):
        for key in self.labels:
            self.style(key, selected=('pattern', key) in targets)

    def rebuild(self, entries, sketch, segments, points, variables, slots, targets):
        if not entries:
            return
        curves, anchors, copies = defaultdict(list), defaultdict(list), defaultdict(list)
        pattern_names = {name for name, _ in (*sketch.pattern_edges, *sketch.pattern_points)}
        for actor, (index, token, edge, _) in segments.items():
            name = sketch_curve_name(sketch.entities[index], token) if index >= 0 else token
            curves[name].append((actor, edge))
        for name, actor in points.items():
            if isinstance(name, str) and actor.GetVisibility():
                anchors[name].append((actor, actor.GetMapper().GetInput().GetPoint(0)))

        def curve(name):
            matches = curves.get(name, ())
            if len(matches) == 1 and matches[0][0].GetVisibility():
                actor, edge = matches[0]
                return actor, tuple(edge.position_at(.5))
            return None

        def point(name):
            matches = anchors.get(name, ())
            return matches[0] if len(matches) == 1 else None

        for name in sorted(pattern_names):
            actors = curves.get(name) or anchors.get(name)
            if actors and len(actors) == 1 and actors[0][0].GetVisibility():
                copies[name.split(':', 2)[1]].append(actors[0][0])
        for entry in entries:
            identifier = entry['id']
            sources = [item for name in entry.get('curves', ()) if (item := curve(name)) is not None]
            sources.extend(item for name in entry.get('points', ()) if (item := point(name)) is not None)
            reference = (curve(entry['direction']) if entry['kind'] == 'rectangular'
                         else point(entry['center']) if isinstance(entry['center'], str) else None)
            related = [actor for actor, _ in sources]
            if reference is not None:
                related.append(reference[0])
            if 'direction_y' in entry and (second := curve(entry['direction_y'])) is not None:
                related.append(second[0])
            self.related[identifier] = tuple(dict.fromkeys((*related, *copies.get(identifier, ()))))
            # The rectangular glyph belongs beside the original;
            # the circular glyph follows the actual rotation center.
            if entry['kind'] == 'rectangular':
                if not sources:
                    continue
                world = sources[0][1]
            elif reference is not None:
                world = reference[1]
            elif isinstance(entry['center'], list):
                local = [evaluate_expression(str(value), variables) for value in entry['center']]
                world = tuple(sketch.plane.from_local_coords((*local, 0.)))
            else:
                continue
            slot_key = tuple(np.round(world, 7))
            slot = slots.get(slot_key, 0)
            slots[slot_key] = slot + 1
            self.add(identifier, world, entry['kind'] + '_pattern', slot,
                     ('pattern', identifier) in targets)
