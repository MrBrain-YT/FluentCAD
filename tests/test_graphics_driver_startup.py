"""Only a verified software OpenGL driver can affect a new application session."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore

from UI import graphics_driver as driver


_LINUX_X11 = {'DISPLAY': ':27', 'XDG_SESSION_TYPE': 'x11'}


class GraphicsDriverStartupTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = QtCore.QSettings(str(Path(directory.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        self.env = dict(_LINUX_X11)
        self.arguments = ['FluentCAD']

    def startup(self, platform='linux'):
        return driver.configure_startup_driver(self.settings, self.arguments, env=self.env, platform=platform)

    def test_default_and_corrupt_saved_ids_do_not_probe_or_configure_environment(self):
        with patch.object(driver, '_software_probe') as probe:
            self.assertEqual(self.startup().active_driver, driver.SYSTEM_DRIVER)
            self.settings.setValue(driver.DRIVER_SETTING, 'invalid-driver')
            self.assertEqual(self.startup().active_driver, driver.SYSTEM_DRIVER)
            probe.assert_not_called()
        self.assertEqual(self.env, _LINUX_X11)
        self.assertEqual(self.settings.value(driver.DRIVER_SETTING), 'invalid-driver')

    def test_saved_software_requires_verified_renderer_and_caches_capability(self):
        self.settings.setValue(driver.DRIVER_SETTING, driver.SOFTWARE_DRIVER)
        with patch.object(driver, '_software_probe', return_value=True) as probe:
            session = self.startup()
            self.assertEqual(session.active_driver, driver.SOFTWARE_DRIVER)
            self.assertEqual(session.available_drivers(), (driver.SYSTEM_DRIVER, driver.SOFTWARE_DRIVER))
            probe.assert_called_once_with(_LINUX_X11)
        self.assertEqual(self.env['LIBGL_ALWAYS_SOFTWARE'], '1')
        self.assertEqual(self.env['__GLX_VENDOR_LIBRARY_NAME'], 'mesa')
        self.assertEqual(session.original_environment, _LINUX_X11)
        self.assertNotIn('DISPLAY', repr(session))

    def test_failed_probe_uses_system_without_erasing_the_saved_request(self):
        self.settings.setValue(driver.DRIVER_SETTING, driver.SOFTWARE_DRIVER)
        with patch.object(driver, '_software_probe', return_value=False) as probe:
            session = self.startup()
            self.assertTrue(session.pending_unavailable)
            self.assertEqual(session.active_driver, driver.SYSTEM_DRIVER)
            self.assertEqual(session.available_drivers(), (driver.SYSTEM_DRIVER,))
            probe.assert_called_once_with(_LINUX_X11)
        self.assertEqual(self.env, _LINUX_X11)
        self.assertEqual(driver.driver_preference(self.settings), driver.SOFTWARE_DRIVER)

    def test_launch_overrides_are_never_overwritten_and_rescue_is_session_only(self):
        self.settings.setValue(driver.DRIVER_SETTING, driver.SOFTWARE_DRIVER)
        self.env['__GLX_VENDOR_LIBRARY_NAME'] = 'nvidia'
        self.env['LIBGL_ALWAYS_SOFTWARE'] = '0'
        with patch.object(driver, '_software_probe') as probe:
            self.assertTrue(self.startup().externally_configured)
            self.assertEqual(self.env['__GLX_VENDOR_LIBRARY_NAME'], 'nvidia')
            self.assertEqual(self.env['LIBGL_ALWAYS_SOFTWARE'], '0')
            self.env = dict(_LINUX_X11)
            self.arguments += [driver.RESCUE_ARGUMENT]
            session = self.startup()
            probe.assert_not_called()
        self.assertTrue(session.rescued)
        self.assertEqual(session.active_driver, driver.SYSTEM_DRIVER)
        self.assertEqual(self.arguments, ['FluentCAD'])
        self.assertEqual(self.env, _LINUX_X11)
        self.assertEqual(driver.driver_preference(self.settings), driver.SOFTWARE_DRIVER)

    def test_no_alternate_offered_for_non_x11_or_non_linux(self):
        cases = (
            ('darwin', _LINUX_X11),
            ('win32', _LINUX_X11),
            ('linux', {}),
            ('linux', {**_LINUX_X11, 'WAYLAND_DISPLAY': 'wayland-0'}),
            ('linux', {**_LINUX_X11, 'QT_QPA_PLATFORM': 'offscreen'}),
        )
        self.settings.setValue(driver.DRIVER_SETTING, driver.SOFTWARE_DRIVER)
        with patch.object(driver, '_software_probe') as probe:
            for platform, env in cases:
                with self.subTest(platform=platform, env=env):
                    self.env = dict(env)
                    session = self.startup(platform)
                    self.assertEqual(session.available_drivers(), (driver.SYSTEM_DRIVER,))
                    self.assertEqual(self.env, env)
            probe.assert_not_called()

    def test_explicit_xcb_in_wayland_requires_a_real_x11_probe(self):
        self.env.update(WAYLAND_DISPLAY='wayland-0', QT_QPA_PLATFORM='xcb')
        with patch.object(driver, '_software_probe', return_value=True) as probe:
            session = self.startup()
            probe.assert_not_called()
            self.assertEqual(session.available_drivers(), (driver.SYSTEM_DRIVER, driver.SOFTWARE_DRIVER))
            probe.assert_called_once_with(self.env)
        self.assertEqual(self.env['QT_QPA_PLATFORM'], 'xcb')
        self.assertNotIn('LIBGL_ALWAYS_SOFTWARE', self.env)

    def test_worker_must_report_exact_success_and_never_escapes_timeout_or_crash(self):
        cases = (
            (subprocess.CompletedProcess([], 0, stdout=driver._PROBE_OK.encode() + b'\n'), True),
            (subprocess.CompletedProcess([], 0, stdout=b'Mesa vendor only\n'), False),
            (subprocess.CompletedProcess([], -11, stdout=driver._PROBE_OK.encode() + b'\n'), False),
            (subprocess.TimeoutExpired('worker', 4), False),
            (OSError('not available'), False),
        )
        for result, expected in cases:
            with self.subTest(result=result), patch.object(driver.subprocess, 'run', Mock()) as run:
                if isinstance(result, Exception):
                    run.side_effect = result
                else:
                    run.return_value = result
                self.assertEqual(driver._software_probe(_LINUX_X11), expected)
                args, options = run.call_args
                self.assertEqual(args[0][-1], driver.PROBE_ARGUMENT)
                self.assertEqual(options['timeout'], 4)
                self.assertEqual(options['env']['LIBGL_ALWAYS_SOFTWARE'], '1')
                self.assertNotIn('LIBGL_ALWAYS_SOFTWARE', _LINUX_X11)

    def test_driver_identity_checks_renderer_not_vendor(self):
        self.assertFalse(driver._reported_cpu_opengl('OpenGL vendor string: Mesa\nOpenGL renderer string: NVIDIA\n'))
        self.assertFalse(driver._reported_cpu_opengl('OpenGL vendor string: llvmpipe\n'))
        for renderer in ('llvmpipe (LLVM 19, 256 bits)', 'softpipe'):
            self.assertTrue(driver._reported_cpu_opengl(f'OpenGL renderer string: {renderer}\n'))

    @unittest.skipUnless(sys.platform == 'linux' and os.environ.get('DISPLAY')
                         and (os.environ.get('CI') == 'true' or os.environ.get('FCAD_TEST_MESA_GLX') == '1'),
                         'Requires a CI or explicit test display with Mesa software GLX.')
    def test_real_startup_probe_certifies_a_rendered_mesa_context(self):
        self.settings.setValue(driver.DRIVER_SETTING, driver.SOFTWARE_DRIVER)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in driver._EXTERNAL and key not in ('QT_QPA_PLATFORM', 'WAYLAND_DISPLAY')}
        self.env['XDG_SESSION_TYPE'] = 'x11'
        session = self.startup()
        self.assertFalse(session.pending_unavailable)
        self.assertEqual(session.active_driver, driver.SOFTWARE_DRIVER)
        self.assertEqual(self.env['LIBGL_ALWAYS_SOFTWARE'], '1')
