"""Temporary navigation-only FXAA relief driven by completed VTK renders."""
from time import perf_counter


class InteractiveGraphics:
    """Require sustained render pressure, then hold quality until gesture end.

    Three consecutive 28 ms frames avoid reacting to a single expensive frame
    or a thread stall. Holding the reduced effect for the rest of that drag
    avoids oscillation (a fast reduced frame is not evidence full quality is
    affordable again). The next gesture always starts at exact full quality.
    """

    slow_seconds = .028
    slow_frames = 3

    def __init__(self, clock=perf_counter):
        self._clock = clock
        self.enabled = False
        self._slow = 0
        self._override = None
        self._generation = 0

    def draw(self, window, renderer, render):
        if not self.enabled or self._override is not None or not renderer.GetUseFXAA():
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
        self._slow = self._slow + 1 if elapsed >= self.slow_seconds else 0
        if self._slow >= self.slow_frames and renderer.GetUseFXAA():
            self._override = renderer, renderer.GetUseFXAA()
            renderer.SetUseFXAA(False)

    def end(self):
        """Restore the exact effective renderer flag, without changing settings."""
        self._generation += 1
        self._slow = 0
        override, self._override = self._override, None
        if override is None:
            return False
        renderer, original = override
        renderer.SetUseFXAA(original)
        return True
