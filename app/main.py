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
    if getattr(sys, 'frozen', False):
        from tempfile import TemporaryDirectory
        from build123d import Compound, Cylinder, Pos, Sphere
        from UI.model.fusion_f3d import export_f3d
        from UI.model.snapshot import load_snapshot
        from UI.model.fusion_history import prepare_history

        with TemporaryDirectory() as folder:
            target = Path(folder) / 'Сборка FluentCAD.f3d'
            drilled = Box(50, 20, 6) - Cylinder(4, 10)
            part = Compound([drilled, Pos(37, -5, 6) * Sphere(5)])
            export_f3d(part, target)
            if list(Path(folder).iterdir()) != [target]:
                raise RuntimeError('The F3D export did not produce exactly one file')

            # Two touching components share an edge in this model. Their
            # desktop Fusion bodies must each have independent topology.
            sample = Path(sys._MEIPASS) / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
            graph = load_snapshot(sample, include_feature_graph=True)[-1]
            socket = graph.latest_solid
            if len(socket.solids()) != 15:
                raise RuntimeError('Incomplete socket model for the Fusion export check')
            export_f3d(socket, Path(folder) / 'Socket.f3d')
            job = prepare_history(graph, Path(folder) / 'Editable.f3d', folder)
            if not (job / 'history.json').is_file() or not (job / (job.name + '.py')).is_file():
                raise RuntimeError('Missing local Fusion feature replay resources')


if __name__ == '__main__':
    if sys.argv[1:] == ['--smoke-test']:
        smoke_test()
    elif sys.argv[1:] == [PROBE_ARGUMENT]:
        from UI.graphics_driver import probe_mesa_software_opengl
        raise SystemExit(probe_mesa_software_opengl())
    else:
        from UI.main import open_window
        open_window()
