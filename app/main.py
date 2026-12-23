import sys

from UI.graphics_driver import PROBE_ARGUMENT


def smoke_test():
    """Check bundled CAD dependencies and resources without opening a window."""
    from pathlib import Path
    from build123d import Box
    from UI.main import content
    from UI.main.app_icon import render_app_icon
    from UI.main.slicer_icons import render_slicer_mark
    from UI.model.ModelConverter import b123d_to_pro_mesh

    if not (Path(content.__file__).resolve().parent.parent / 'images' / 'splash.png').is_file():
        raise RuntimeError('Bundled splash image is missing')
    if render_app_icon(32).pixelColor(16, 16).alpha() == 0:
        raise RuntimeError('Bundled FluentCAD icon did not render')
    for key in ('orca', 'bambu', 'anycubic'):
        if render_slicer_mark(key, 32).isNull():
            raise RuntimeError(f'Bundled slicer artwork did not render: {key}')
    mesh = b123d_to_pro_mesh(Box(1, 1, 1))
    if mesh.n_points == 0 or mesh.n_cells == 0:
        raise RuntimeError('CAD mesh smoke test failed')


if __name__ == '__main__':
    if sys.argv[1:] == ['--smoke-test']:
        smoke_test()
    elif sys.argv[1:] == [PROBE_ARGUMENT]:
        from UI.graphics_driver import probe_mesa_software_opengl
        raise SystemExit(probe_mesa_software_opengl())
    else:
        from UI.main import open_window
        open_window()
