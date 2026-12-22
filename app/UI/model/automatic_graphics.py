"""Automatic graphics preference with render-driven, reversible hysteresis."""
from time import perf_counter
import math
import weakref


class AutomaticGraphics:
    """Observe completed native frames, reducing only optional visual effects.

    This controller owns only overrides it installed. It never schedules a
    render or modifies camera, depth peeling, geometry or picking. A scene
    or preference change immediately restores the requested settings.
    """

    slow_seconds=.032
    fast_seconds=.015
    slow_frames=4
    fast_frames=18
    max_retry_frames=96

    def __init__(self,window,renderer,eligible,*,lighting=None,clock=perf_counter):
        self.window=window
        self.renderer=renderer
        self.eligible=eligible
        self.lighting=lighting
        self.clock=clock
        self.enabled=False
        self.level=0
        self.slow=0
        self.fast=0
        self.retry_frames=self.fast_frames
        self.started=None
        self._active_key=None
        self._previous_fxaa=None
        self._lighting_owned=False
        self.observers=()
        self.closed=False

    def _attach(self):
        if self.observers or self.closed:
            return
        weak=weakref.ref(self)
        def start(_window,_event):
            if (controller:=weak()) is not None:controller._start()
        def end(_window,_event):
            if (controller:=weak()) is not None:controller._finish()
        self.observers=(self.window.AddObserver('StartEvent',start),
                        self.window.AddObserver('EndEvent',end))

    def configure(self,enabled):
        if self.closed:
            return
        self.restore()
        self.enabled=bool(enabled)
        if self.enabled:
            self._attach()
        else:
            self._detach()

    def _detach(self):
        for token in self.observers:
            self.window.RemoveObserver(token)
        self.observers=()

    def close(self):
        if self.closed:return
        self.configure(False)
        self.closed=True

    def _key(self):
        if not self.enabled or self.closed:return None
        return self.eligible()

    def _start(self):
        # A context key distinguishes documents, solid/result generations
        # and renderer ownership. Never carry render pressure into another
        # document or an unsupported multi-pane/analysis context.
        key=self._key()
        if key!=self._active_key:
            self.restore()
            self._active_key=key
        self.started=self.clock() if key is not None else None

    def _finish(self):
        started,self.started=self.started,None
        if started is None:return
        if self._key()!=self._active_key:
            self.restore()
            return
        elapsed=self.clock()-started
        if not math.isfinite(elapsed) or elapsed<0.:
            self.slow=self.fast=0
            return
        if elapsed>=self.slow_seconds:
            self.slow+=1
            self.fast=0
            if self.slow>=self.slow_frames:
                self.slow=0
                self._reduce()
        elif elapsed<=self.fast_seconds:
            self.fast+=1
            self.slow=0
            if self.fast>=self.retry_frames:
                self.fast=0
                self._recover()
        else:
            self.slow=self.fast=0

    def _reduce(self):
        # Disable optional FXAA first, then the application's optional
        # lighting only when it is actually active on this renderer.
        if self._previous_fxaa is None and self.renderer.GetUseFXAA():
            self._previous_fxaa=bool(self.renderer.GetUseFXAA())
            self.renderer.SetUseFXAA(False)
            self.level=self.level+1
        elif (not self._lighting_owned and self.lighting is not None and
              self.lighting.suspend_for_navigation(self.renderer)):
            self._lighting_owned=True
            self.level=self.level+1

    def _recover(self):
        restored=False
        if self._lighting_owned:
            self._lighting_owned=False
            self.lighting.resume_after_navigation()
            restored=True
        elif self._previous_fxaa is not None:
            self.renderer.SetUseFXAA(self._previous_fxaa)
            self._previous_fxaa=None
            restored=True
        if restored:
            self.level=max(0,self.level-1)
            # If pressure returns, the next recovery needs more fast frames.
            # A user switching scenes or presets resets this backoff.
            self.retry_frames=min(self.max_retry_frames,self.retry_frames*2)

    def restore(self):
        self.started=None
        self.slow=self.fast=0
        self.retry_frames=self.fast_frames
        self._active_key=None
        if self._previous_fxaa is not None:
            self.renderer.SetUseFXAA(self._previous_fxaa)
            self._previous_fxaa=None
        if self._lighting_owned:
            self.lighting.resume_after_navigation()
            self._lighting_owned=False
        self.level=0
