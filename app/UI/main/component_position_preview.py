"""Transient display-only placement for the independent component command."""

import build123d as cad

from UI.main.joint_symbols import JOINT_SYMBOL_PREFIX
from UI.main.move_display_preview import MoveDisplayPreview, display_location_matrix


_PREFIX = 'fluent_component_position_'


class ComponentPositionPreview:
    """Keep the original B-rep, document, and history untouched until capture."""

    def __init__(self, manager, graph, indices):
        self.manager = manager
        self.graph = graph
        self.part = graph.latest_solid
        self.indices = tuple(indices)
        self.plotter = manager.plotter
        self.display = MoveDisplayPreview(manager, actor_prefix=_PREFIX)
        self.source = self.plotter.actors.get('main_part')
        self.camera = self.plotter.camera
        self.clip = tuple(self.camera.GetClippingRange())
        self.symbols = ()
        self.offset = None

    def current(self):
        return (self.manager.parametric_graph is self.graph and self.manager.current_part is self.part
                and self.manager.active_component_occurrence is None and self.plotter is self.manager.plotter
                and not getattr(self.plotter, '_closed', False)
                and self.plotter.actors.get('main_part') is self.source)

    def update(self, offset):
        if not self.current():
            self.restore()
            return False
        if not any(abs(value) > 1.e-8 for value in offset):
            self.restore()
            return True
        if offset == self.offset:
            return True
        if not self.display.prepare_display(self.source, self.indices):
            return False
        if self.offset is None:
            self.symbols = tuple((name, actor) for name, actor in self.plotter.actors.items()
                                 if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX)
                                 and actor.GetVisibility())
            for _, actor in self.symbols:
                actor.SetVisibility(False)
        if not self.display.apply_display_matrix(display_location_matrix(cad.Pos(*offset))):
            self.restore()
            return False
        self.offset = offset
        self.plotter.render()
        return True

    def restore(self):
        active = self.display.source is not None
        same = self.current()
        self.display.close(refresh_clipping=False)
        if not getattr(self.plotter, '_closed', False):
            for name, actor in self.symbols:
                if self.plotter.actors.get(name) is actor:
                    actor.SetVisibility(True)
            if active and same and self.plotter.camera is self.camera:
                was_adjusting = self.manager._adjusting_clipping
                self.manager._adjusting_clipping = True
                try:
                    self.camera.SetClippingRange(*self.clip)
                finally:
                    self.manager._adjusting_clipping = was_adjusting
            if active:
                self.plotter.render()
        self.offset, self.symbols = None, ()
