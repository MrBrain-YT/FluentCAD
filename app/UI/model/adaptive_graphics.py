"""Temporary navigation-only graphics relief driven by completed VTK renders."""
from time import perf_counter


class InteractiveGraphics:
    """Require sustained render pressure, then hold quality until gesture end.

    Three consecutive 28 ms frames avoid reacting to a single expensive frame.
    Reduce FXAA first when it is on. A second sustained slowdown may suspend
    the application's optional scene lighting. Keep depth peeling, geometry,
    and native selection intact. Each next gesture starts at full quality.
    """

    slow_seconds = .028
    slow_frames = 3

    def __init__(self, clock=perf_counter):
        self._clock = clock
        self.enabled = False
        self._slow = 0
        self._effect = None
        self._override = None
        self._lighting_override = None
        self._generation = 0
        self.lighting = None

    def _next_effect(self, renderer):
        if self._override is None and renderer.GetUseFXAA():
            return 'fxaa'
        if (self._lighting_override is None and self.lighting is not None
                and self.lighting.can_relieve_navigation(renderer)):
            return 'lighting'
        return None

    def draw(self, window, renderer, render):
        effect = self._next_effect(renderer) if self.enabled else None
        if effect != self._effect:
            self._effect, self._slow = effect, 0
        if effect is None:
            render()
            return
        # Instrument VTK, not the time Qt spent issuing a render signal.
        # A deferred or skipped call will not produce a synchronous sample.
        generation = self._generation
        started = elapsed = None

        def begin(_window, _event):
            nonlocal started
            started = self._clock()

        def finish(_window, _event):
            nonlocal elapsed
            if started is not None:
                elapsed = self._clock() - started

        observers = (window.AddObserver('StartEvent', begin), window.AddObserver('EndEvent', finish))
        try:
            render()
        finally:
            for observer in observers:
                window.RemoveObserver(observer)
        if elapsed is None or generation != self._generation:
            return
        if effect != self._next_effect(renderer):
            self._slow = 0
            return
        self._slow = self._slow + 1 if elapsed >= self.slow_seconds else 0
        if self._slow >= self.slow_frames:
            self._slow = 0
            if effect == 'fxaa':
                self._override = renderer, renderer.GetUseFXAA()
                renderer.SetUseFXAA(False)
            elif effect == 'lighting' and self.lighting.suspend_for_navigation(renderer):
                self._lighting_override = self.lighting

    def end(self):
        """Restore the exact effective renderer flag, without changing settings."""
        self._generation += 1
        self._effect, self._slow = None, 0
        override, self._override = self._override, None
        lighting, self._lighting_override = self._lighting_override, None
        if override is not None:
            renderer, original = override
            renderer.SetUseFXAA(original)
        if lighting is not None:
            lighting.resume_after_navigation()
        return override is not None or lighting is not None
