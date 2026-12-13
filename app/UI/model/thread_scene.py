"""Non-pickable cosmetic thread actors tied to native body visibility."""
import logging

import numpy as np
import pyvista as pv

from UI.model.cosmetic_thread import document_thread_traces


def thread_trace_mesh(lines):
    pieces = [pv.lines_from_points(np.asarray(line, dtype=float)) for line in lines if len(line) > 1]
    return pv.merge(pieces, merge_points=False) if pieces else None


class ThreadScene:
    def __init__(self, plotter):
        self.plotter = plotter
        self.entries = []
        self.parent = None
        self.observer = None
        self.hidden = frozenset()

    def clear(self):
        if self.parent is not None and self.observer is not None:
            self.parent.RemoveObserver(self.observer)
        self.parent = self.observer = None
        for _, name, _ in self.entries:
            self.plotter.remove_actor(name, render=False)
        self.entries.clear()

    def sync(self, graph, part):
        self.clear()
        if part is None:
            return False
        parent = self.plotter.actors.get('main_part')
        if parent is None:
            return False
        try:
            for identity, owner, lines in document_thread_traces(graph, part):
                mesh = thread_trace_mesh(lines)
                if mesh is None:
                    continue
                name = f'cosmetic_thread_{identity}'
                actor = self.plotter.add_mesh(mesh, name=name, color='#d5a95a', line_width=2., pickable=False,
                                              reset_camera=False, render=False)
                self.entries.append((owner, name, actor))
        except (ValueError, RuntimeError) as exc:
            logging.getLogger(__name__).debug('Could not draw cosmetic threads: %s', exc)
        if not self.entries:
            return False
        self.parent = parent
        self.observer = parent.AddObserver('ModifiedEvent', self._sync_visibility)
        self._sync_visibility()
        return True

    def _sync_visibility(self, *_):
        visible = self.parent is not None and self.parent.GetVisibility()
        for index, _, actor in self.entries:
            actor.SetVisibility(visible and index not in self.hidden)

    def set_hidden(self, bodies):
        self.hidden = frozenset(bodies)
        self._sync_visibility()
