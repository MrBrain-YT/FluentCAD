"""Non-conflicting defaults for project copies and manual recovery."""

from PySide6 import QtGui


SAVE_AS = 'Save Project As'
RECOVERY_SAVE = 'Save Recovery Snapshot'
_RECOVERY = 'Ctrl+Shift+S'
_COPY = 'Ctrl+Alt+Shift+S'
FILE_SAVE_DEFAULTS = {SAVE_AS: _COPY, RECOVERY_SAVE: _RECOVERY}
FILE_SAVE_ACTIONS = {SAVE_AS: 'save_as', RECOVERY_SAVE: 'recovery_save'}
_SCHEMA_KEY = 'shortcuts/file_save_layout'
_LAYOUT_VERSION = 1


def _portable(value):
    sequence = QtGui.QKeySequence.fromString(value, QtGui.QKeySequence.PortableText)
    return sequence.toString(QtGui.QKeySequence.PortableText)


def file_save_bindings(settings):
    """Treat the old pair as shipped defaults, not user-defined deduced intent."""
    stored = {name: _portable(settings.value(f'shortcuts/{name}', '', type=str))
              for name in FILE_SAVE_DEFAULTS if settings.contains(f'shortcuts/{name}')}
    if settings.value(_SCHEMA_KEY, 0, type=int) < _LAYOUT_VERSION:
        if stored == {SAVE_AS: _RECOVERY, RECOVERY_SAVE: _COPY}:
            # Earlier Options dialogs persisted even untouched shortcut rows.
            # Migrate that exact legacy pair once and keep real overrides.
            for name in FILE_SAVE_DEFAULTS:
                settings.remove(f'shortcuts/{name}')
            stored = {}
        settings.setValue(_SCHEMA_KEY, _LAYOUT_VERSION)
    keys = FILE_SAVE_DEFAULTS | stored
    if keys[SAVE_AS] == keys[RECOVERY_SAVE] and keys[SAVE_AS]:
        if SAVE_AS not in stored:
            keys[SAVE_AS] = _RECOVERY
        elif RECOVERY_SAVE not in stored:
            keys[RECOVERY_SAVE] = _COPY
        else:
            # A hand-edited settings file may be inconsistent. Keep Save As
            # usable without writing a recovery file in response to that key.
            keys[RECOVERY_SAVE] = ''
    return keys
