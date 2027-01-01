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
    from PySide6.QtSvg import QSvgRenderer
    controls = Path(content.__file__).resolve().parent.parent / 'images' / 'controls'
    for symbol in ('up', 'down'):
        if not QSvgRenderer(str(controls / (symbol + '.svg'))).isValid():
            raise RuntimeError(f'Bundled {symbol} indicator is missing or invalid')
    from PySide6.QtGui import QImage
    for symbol in ('sketch', 'extrude', 'fillet', 'spline', 'form_edit', 'ui_app_home'):
        image = QImage(str(controls.parent / 'tools' / (symbol + '.png')))
        if image.isNull() or not image.hasAlphaChannel():
            raise RuntimeError(f'Bundled tool image is missing or invalid: {symbol}')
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
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.f3d_history_writer import export_history_f3d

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
            plane = Feature.create('Plane', 'datum_plane', {'normal': [0, 0, 1]})
            sketch = Feature.create('Outline', 'rectangle_sketch', {'width': 9, 'height': 4}, plane.id)
            for h in (0, 5, -2):
                ops = [plane, sketch]
                if h:
                    ops.append(Feature.create('Pad', 'extrude', {'distance': h}, sketch.id))
                document = FeatureGraph(ops)
                export_history_f3d(document.latest_solid, Path(folder) / f'Pad{h}.f3d', graph=document)
            stock = Feature.create('Stock', 'primitive', dict(type='box', dimensions=[12, 10, 5]))
            hole = Feature.create('Hole', 'primitive',
                                  dict(type='cylinder', dimensions=[2, 8], operation='cut'), stock.id)
            document = FeatureGraph([stock, hole])
            export_history_f3d(document.latest_solid, Path(folder) / 'Cut.f3d', graph=document)
            rim = Feature.create('Rim', 'planar_sketch',
                                 dict(entities=[dict(type='circle', center=[9, 0], radius=2)]), plane.id)
            turn = Feature.create('Turn', 'revolve', dict(angle=270, sketch_axis='vertical'), rim.id)
            array = Feature.create('Array', 'rectangular_pattern',
                                   dict(count_x=2, count_y=1, spacing_x=30, spacing_y=10), turn.id)
            document = FeatureGraph([plane, rim, turn, array])
            export_history_f3d(document.latest_solid, Path(folder) / 'Array.f3d', graph=document)


def export_snapshot(source, destination):
    """Unattended local export. Never confirm a replacement on a user's behalf."""
    from pathlib import Path
    from UI.model.snapshot import load_snapshot
    from UI.model.f3d_history_writer import export_history_f3d

    def unused():
        if Path(destination).exists():
            raise FileExistsError(destination)

    unused()
    document = load_snapshot(Path(source), include_feature_graph=True)
    return export_history_f3d(document[0], destination, graph=document[-1], verify_source=unused)


if __name__ == '__main__':
    if sys.argv[1:] == ['--geometry-worker']:
        from UI.model.geometry_worker import serve
        serve()
    elif sys.argv[1:] == ['--step-source']:
        from UI.model.step_source import stage_source
        stage_source()
    elif sys.argv[1:] == ['--step-stream']:
        from UI.model.step_stream import stage_stream
        stage_stream()
    elif sys.argv[1:] == ['--step-visibility']:
        from UI.model.step_visibility import measure_step
        measure_step()
    elif len(sys.argv) == 3 and sys.argv[1] == '--heal-body':
        from UI.model.heal_worker import run_worker
        raise SystemExit(run_worker(sys.argv[2]))
    elif sys.argv[1:] == ['--smoke-test']:
        smoke_test()
    elif sys.argv[1:2] == ['--export-history']:
        if len(sys.argv) != 4:
            raise SystemExit('Usage: FluentCAD --export-history input.fcad output.f3d')
        try:
            export_snapshot(*sys.argv[2:])
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(str(exc)) from exc
    elif sys.argv[1:] == [PROBE_ARGUMENT]:
        from UI.graphics_driver import probe_mesa_software_opengl
        raise SystemExit(probe_mesa_software_opengl())
    else:
        from UI.main import open_window
        open_window()
