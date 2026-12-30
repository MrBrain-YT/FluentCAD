"""Run once from Autodesk Fusion's Scripts dialog. No add-in or cloud save."""

import json
from math import dist, isclose
import os
from pathlib import Path
import tempfile
import traceback
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion


def _value(length):
    mm, expression = length
    if expression:
        return core.ValueInput.createByString(expression)
    return core.ValueInput.createByReal(mm / 10)


def _point(x, y, z=0):
    return core.Point3D.create(x / 10, y / 10, z / 10)


def _plane(root, length, name):
    planes = root.constructionPlanes
    data = planes.createInput()
    if not data.setByOffset(root.xYConstructionPlane, _value(length)):
        raise ValueError('Cannot offset construction plane')
    plane = planes.add(data)
    plane.name = name
    plane.isLightBulbOn = False
    return plane


def _anchor(sketch, point, dimensions):
    """Drive the position from the original expressions, including off-axis circles."""
    orientations = fusion.DimensionOrientations
    x, y = (v[0] for v in dimensions)
    for index, (distance, expr) in enumerate(dimensions):
        if not expr or abs(distance) < 1e-8:
            continue
        orientation = (orientations.HorizontalDimensionOrientation if index == 0 else
                       orientations.VerticalDimensionOrientation)
        label = _point(x/2, y+1.5) if index == 0 else _point(x+1.5, y/2)
        # A horizontal/vertical constraint can already drive this coordinate
        # through the other endpoint. Do not add a redundant dimension.
        try:
            dim = sketch.sketchDimensions.addDistanceDimension(sketch.originPoint, point, orientation, label)
        except RuntimeError as exc:
            if 'VCS_SKETCH_OVER_CONSTRAINTS' not in str(exc):
                raise
            continue
        dim.parameter.expression = expr if distance > 0 else f'-({expr})'


def _circle(sketch, center, radius):
    x, y = (p[0] for p in center)
    circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(_point(x, y), radius[0] / 10)
    dimension = sketch.sketchDimensions.addRadialDimension(circle, _point(x+radius[0]*1.3, y+1))
    if radius[1]:
        dimension.parameter.expression = radius[1]
    _anchor(sketch, circle.centerSketchPoint, center)
    return circle


def _sketch(root, plane, step):
    sketch = root.sketches.add(plane)
    sketch.name = step['name']
    positions = step['points']
    points = {k: [c[0] for c in xy] for k, xy in positions.items()}
    linked = {}
    arcs = []

    def at(k):
        return linked.get(k) or _point(*points[k])

    for c in step['curves']:
        if c['type'] == 'circle':
            _circle(sketch, positions[c['center']], c['radius'])
            continue
        a, b, *through = c['points']
        if c['type'] == 'line':
            curve = sketch.sketchCurves.sketchLines.addByTwoPoints(at(a), at(b))
        elif c['type'] == 'arc':
            curve = sketch.sketchCurves.sketchArcs.addByThreePoints(at(a), _point(*points[through[0]]), at(b))
            arcs.append(curve)
        else:
            raise ValueError('Unsupported sketch curve')
        # Fusion can reverse a clockwise arc. Identify each endpoint by position.
        for point in (curve.startSketchPoint, curve.endSketchPoint):
            xy = [point.geometry.x * 10, point.geometry.y * 10]
            key = min((a, b), key=lambda k: dist(xy, points[k]))
            if dist(xy, points[key]) > 1e-5:
                raise ValueError('Sketch endpoint moved')
            linked[key] = point
    for key, point in linked.items():
        _anchor(sketch, point, positions[key])
    for arc in arcs:
        pos = arc.centerSketchPoint.geometry
        try:
            sketch.sketchDimensions.addRadialDimension(arc, _point(pos.x*10+1, pos.y*10+1))
        except RuntimeError as exc:
            if 'VCS_SKETCH_OVER_CONSTRAINTS' not in str(exc):
                raise
    return sketch


def _primitive(root, step):
    x, y, z = step['center']
    dims = step['dims']
    h = dims[-1]
    offset = [z[0] - h[0]/2, '']
    if z[1]:
        size = h[1] or f'{h[0]} mm'
        offset[1] = f'({z[1]}) - ({size}) / 2'
    name = step['name']
    plane = _plane(root, offset, name + ' · XY')
    sketch = root.sketches.add(plane)
    sketch.name = name + ' · профиль'
    if step['shape'] == 'cylinder':
        _circle(sketch, (x, y), dims[0])
    elif step['shape'] == 'box':
        dx, dy = dims[0][0]/2, dims[1][0]/2
        lines = sketch.sketchCurves.sketchLines.addTwoPointRectangle(
            _point(x[0]-dx, y[0]-dy), _point(x[0]+dx, y[0]+dy))
        start = lines.item(0).startSketchPoint
        corner = []
        for axis, center in enumerate((x, y)):
            position = (start.geometry.x, start.geometry.y)[axis]*10
            sign = '+' if position > center[0] else '-'
            expr = f'({center[1]}) {sign} {dims[axis][0]/2} mm' if center[1] else ''
            corner.append([position, expr])
        _anchor(sketch, start, corner)
    else:
        raise ValueError('Unsupported primitive')
    return sketch


def _extrude(root, sketch, step):
    profiles = [p for p in sketch.profiles if p.profileLoops.count == (2 if step.get('annulus') else 1)]
    if len(profiles) != 1:
        raise ValueError(f'Expected one matching sketch profile, got {len(profiles)}')
    operations = fusion.FeatureOperations
    op = {'new_body': operations.NewBodyFeatureOperation, 'cut': operations.CutFeatureOperation,
          'join': operations.JoinFeatureOperation, 'intersect': operations.IntersectFeatureOperation}
    extrudes = root.features.extrudeFeatures
    data = extrudes.createInput(profiles[0], op[step['op']])
    length = step['distance']
    directions = fusion.ExtentDirections
    direction = directions.PositiveExtentDirection
    if length[0] < 0:
        length = [-length[0], '-(' + length[1] + ')' if length[1] else '']
        direction = directions.NegativeExtentDirection
    extent = fusion.DistanceExtentDefinition.create(_value(length))
    if not data.setOneSideExtent(extent, direction):
        raise ValueError('Cannot set extrusion distance')
    feature = extrudes.add(data)
    sketch.isLightBulbOn = False
    return feature


def _fillet(root, step):
    edges = core.ObjectCollection.create()
    for a, b in step['edges']:
        matches = []
        for edge in root.bRepBodies.item(0).edges:
            if edge.startVertex is None or edge.endVertex is None:
                continue
            start = edge.startVertex.geometry
            end = edge.endVertex.geometry
            if any(start.distanceTo(_point(*p)) < 1e-5 and end.distanceTo(_point(*q)) < 1e-5
                   for p, q in ((a, b), (b, a))):
                matches.append(edge)
        if len(matches) != 1 or not edges.add(matches[0]):
            raise ValueError('Missing or ambiguous fillet edge')
    fillets = root.features.filletFeatures
    data = fillets.createInput()
    data.edgeSetInputs.addConstantRadiusEdgeSet(edges, _value(step['radius']), False)
    return fillets.add(data)


def _check_model(root, expected):
    remaining = list(expected)
    if root.bRepBodies.count != len(expected):
        raise ValueError(f'Expected {len(expected)} bodies, got {root.bRepBodies.count}')
    for body in root.bRepBodies:
        bounds = body.preciseBoundingBox
        coordinates = [v*10 for pt in (bounds.minPoint, bounds.maxPoint) for v in (pt.x, pt.y, pt.z)]
        props = body.getPhysicalProperties(fusion.CalculationAccuracy.VeryHighCalculationAccuracy)
        volume = props.volume * 1000
        for index, (target, *box) in enumerate(remaining):
            if (isclose(volume, target, rel_tol=2e-4, abs_tol=1e-5)
                    and all(abs(x-y) < 0.002 for x, y in zip(coordinates, box))):
                remaining.pop(index)
                break
        else:
            raise ValueError(f'Unexpected body {body.name}, volume {volume} mm³, bounds {coordinates}')


def _publish(design, target):
    with tempfile.TemporaryDirectory(prefix='.fcad-fusion-', dir=target.parent) as tmp:
        path = Path(tmp) / 'model.f3d'
        manager = design.exportManager
        options = manager.createFusionArchiveExportOptions(str(path))
        if not manager.execute(options) or not path.is_file():
            raise RuntimeError('Fusion could not export the document')
        with ZipFile(path) as archive:
            if 'Manifest.dat' not in archive.namelist():
                raise RuntimeError('Missing Fusion manifest')
        # Never overwrite another design, even if it appeared during replay.
        if os.name == 'nt':
            os.rename(path, target)
        else:
            os.link(path, target)


def run(context):
    here = Path(__file__).resolve().parent
    app = core.Application.get()
    status = here / 'result.json'
    report = {'completed': False, 'steps': []}

    def update():
        status.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    try:
        job = json.loads((here / 'history.json').read_text(encoding='utf-8'))
        target = Path(job['target'])
        if (job['version'] != 1 or not target.is_absolute() or target.suffix.lower() != '.f3d'
                or target.exists() or target.is_symlink() or not target.parent.is_dir()):
            raise ValueError('Choose a new local F3D destination.')
        if not app.isOffLine:
            raise RuntimeError('Switch Fusion to offline mode before running this script.')
        report['stage'] = 'New document'
        update()
        document = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
        design = fusion.Design.cast(app.activeProduct)
        if not document or not design or app.activeDocument != document:
            raise RuntimeError('Cannot create an independent design.')
        if design.designType != fusion.DesignTypes.ParametricDesignType:
            design.designType = fusion.DesignTypes.ParametricDesignType
        root = design.rootComponent
        for key, mm in job['parameters'].items():
            design.userParameters.add(key, _value([mm, '']), 'mm', 'FluentCAD')
        planes = {}
        sketches = {}
        expected = []
        for step in job['steps']:
            report['stage'] = step['name']
            update()
            kind = step['kind']
            if kind == 'datum_plane':
                planes[step['id']] = _plane(root, step['height'], step['name'])
            elif kind == 'planar_sketch':
                sketches[step['id']] = _sketch(root, planes[step['source']], step)
            else:
                if kind == 'fillet':
                    feature = _fillet(root, step)
                elif kind in ('primitive', 'extrude'):
                    sketch = _primitive(root, step) if kind == 'primitive' else sketches[step['source']]
                    feature = _extrude(root, sketch, step)
                else:
                    raise ValueError('Unknown history operation')
                feature.name = step['name']
                if feature.healthState == fusion.FeatureHealthStates.ErrorFeatureHealthState:
                    raise RuntimeError(feature.errorOrWarningMessage)
                if step.get('op') == 'new_body' and feature.bodies.count == 1:
                    feature.bodies.item(0).name = step['name']
                expected = step['expected']
                _check_model(root, expected)
            report['steps'].append(step['name'])
        report['stage'] = 'Recompute'
        if not design.computeAll():
            raise RuntimeError('Fusion could not recompute the model.')
        _check_model(root, expected)
        report.update(timeline=design.timeline.count, sketches=root.sketches.count,
                      extrudes=root.features.extrudeFeatures.count, fillets=root.features.filletFeatures.count,
                      bodies=root.bRepBodies.count, parameters=design.userParameters.count)
        if design.timeline.count < len(job['steps']):
            raise RuntimeError('Incomplete design timeline.')
        app.activeViewport.fit()
        report['stage'] = 'Export'
        _publish(design, target)
        report.update(completed=True, target=str(target))
        update()
        app.userInterface.messageBox(f'F3D · {design.timeline.count} операций / operations\n{target}', 'FluentCAD')
    except Exception:
        report['error'] = traceback.format_exc()
        update()
        app.userInterface.messageBox(report.get('stage', '') + '\n' + report['error'], 'FluentCAD')
