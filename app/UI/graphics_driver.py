"""FluentCAD's startup OpenGL choice, before any CAD render window exists."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys


SYSTEM_DRIVER = 'system'
SOFTWARE_DRIVER = 'mesa-software'
DRIVER_SETTING = 'preferences/graphics_driver'
DRIVER_LABELS = {
    SYSTEM_DRIVER: 'System OpenGL',
    SOFTWARE_DRIVER: 'Mesa software OpenGL',
}
PROBE_ARGUMENT = '--probe-mesa-software-opengl'
RESCUE_ARGUMENT = '--system-opengl'
_PROBE_OK = 'FluentCAD: software OpenGL verified'
_SOFTWARE_ENV = {'__GLX_VENDOR_LIBRARY_NAME': 'mesa', 'LIBGL_ALWAYS_SOFTWARE': '1'}
# Do not override launchers or explicitly selected vendor/platform workarounds.
_EXTERNAL = frozenset({*_SOFTWARE_ENV, 'LIBGL_ALWAYS_INDIRECT', 'MESA_LOADER_DRIVER_OVERRIDE',
                      'GALLIUM_DRIVER', 'MESA_GL_VERSION_OVERRIDE', 'MESA_GLSL_VERSION_OVERRIDE',
                      'DRI_PRIME', 'QT_OPENGL', 'QT_XCB_GL_INTEGRATION', 'VTK_DEFAULT_OPENGL_WINDOW',
                      '__EGL_VENDOR_LIBRARY_FILENAMES', '__EGL_VENDOR_LIBRARY_DIRS'})


def driver_preference(settings):
    value = settings.value(DRIVER_SETTING, SYSTEM_DRIVER, type=str)
    return value if value in DRIVER_LABELS else SYSTEM_DRIVER


def _launch_environment_is_supported(platform, env):
    if not platform.startswith('linux') or not env.get('DISPLAY'):
        return False
    qpa = env.get('QT_QPA_PLATFORM', '').split(':', 1)[0].strip()
    if qpa:
        return qpa == 'xcb'
    return not (env.get('WAYLAND_DISPLAY') or env.get('XDG_SESSION_TYPE', '').casefold() == 'wayland')


def _software_probe(env):
    command = [sys.executable]
    if not getattr(sys, 'frozen', False):
        command.append(str(Path(__file__).resolve().parents[1] / 'main.py'))
    command.append(PROBE_ARGUMENT)
    child_env = dict(env)
    child_env.update(_SOFTWARE_ENV)
    try:
        result = subprocess.run(command, env=child_env, capture_output=True, timeout=4, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and _PROBE_OK.encode() in result.stdout.splitlines()


@dataclass
class GraphicsDriverSession:
    """The active startup choice and a cached capability for Preferences."""
    platform: str
    original_environment: dict = field(repr=False)
    active_driver: str = SYSTEM_DRIVER
    externally_configured: bool = False
    rescued: bool = False
    pending_unavailable: bool = False
    _has_software: bool | None = field(default=None, repr=False)

    def supports_software(self):
        if self._has_software is None:
            self._has_software = (not self.externally_configured
                                  and _launch_environment_is_supported(self.platform, self.original_environment)
                                  and _software_probe(self.original_environment))
        return self._has_software

    def available_drivers(self):
        return (SYSTEM_DRIVER, SOFTWARE_DRIVER) if self.supports_software() else (SYSTEM_DRIVER,)

    def process_only_overrides(self):
        # A detached slicer inherits launch settings, not this viewport choice.
        return dict(_SOFTWARE_ENV) if self.active_driver == SOFTWARE_DRIVER else {}


def configure_startup_driver(settings, arguments, *, env=None, platform=None):
    """Apply a saved software choice or fail safely back to the system context."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    original = dict(env)
    rescued = RESCUE_ARGUMENT in arguments
    if rescued:
        arguments[:] = [arg for arg in arguments if arg != RESCUE_ARGUMENT]
    session = GraphicsDriverSession(platform, original, externally_configured=bool(_EXTERNAL & original.keys()),
                                    rescued=rescued)
    if rescued or driver_preference(settings) != SOFTWARE_DRIVER:
        return session
    if session.supports_software():
        env.update(_SOFTWARE_ENV)
        session.active_driver = SOFTWARE_DRIVER
    else:
        session.pending_unavailable = True
    return session


def _reported_cpu_opengl(report):
    """Check the actual renderer line, not the chosen env nor Mesa's vendor alone."""
    for line in (report or '').splitlines():
        key, separator, value = line.partition(':')
        if separator and key.strip().casefold() == 'opengl renderer string':
            return any(value.strip().casefold().startswith(renderer)
                       for renderer in ('llvmpipe', 'softpipe', 'swrast'))
    return False


def probe_mesa_software_opengl():
    """Run only as a short-lived diagnostic process; never load a project."""
    if sys.platform != 'linux' or not os.environ.get('DISPLAY'):
        return 2
    from vtkmodules.vtkRenderingOpenGL2 import vtkXOpenGLRenderWindow
    window = vtkXOpenGLRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(16, 16)
    try:
        window.Render()
        if not window.SupportsOpenGL() or not _reported_cpu_opengl(window.ReportCapabilities()):
            return 3
        print(_PROBE_OK, flush=True)
        return 0
    finally:
        window.Finalize()
