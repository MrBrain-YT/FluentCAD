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


def _reversed(value):
    return [-value[0], '-(' + value[1] + ')' if value[1] else '']


def _support_face(root, frame):
    expected = frame['face']
    center = _point(*expected['center'])
    candidates = []
    for body in root.bRepBodies:
        for face in body.faces:
            surface = core.Plane.cast(face.geometry)
            if not surface or not isclose(face.area * 100, expected['area'], rel_tol=1e-5, abs_tol=1e-6):
                continue
            if face.centroid.distanceTo(center) > 0.0002:
                continue
            if abs(surface.normal.dotProduct(core.Vector3D.create(*frame['normal']))) > 1 - 1e-8:
                candidates.append(face)
    if len(candidates) != 1:
        raise ValueError('Missing or ambiguous planar sketch support')
    return candidates[0]


def _guide_point(root, xyz, name):
    plane = _plane(root, [xyz[2], ''], name)
    guide = root.sketches.add(plane)
    guide.name = name
    point = guide.sketchPoints.add(guide.modelToSketchSpace(_point(*xyz)))
    point.isFixed = True
    guide.isLightBulbOn = False
    return point


def _plane(root, length, name, frame=None):
    planes = root.constructionPlanes
    data = planes.createInput()
    if frame and 'face' in frame:
        valid = data.setByOffset(_support_face(root, frame), _value([0., '']))
    elif frame and 'axis' not in frame:
        # A parametric Fusion document needs actual construction inputs.
        origin = frame['origin']
        xyz = [origin] + [[x + 10*d for x, d in zip(origin, frame[k])] for k in ('u', 'v')]
        points = [_guide_point(root, p, f'{name} · {i+1}') for i, p in enumerate(xyz)]
        valid = data.setByThreePoints(*points)
    else:
        axis = frame['axis'] if frame else 2
        base = (root.yZConstructionPlane, root.xZConstructionPlane, root.xYConstructionPlane)[axis]
        n = base.geometry.normal
        if (n.x, n.y, n.z)[axis] < 0:
            length = _reversed(length)
        valid = data.setByOffset(base, _value(length))
    if not valid:
        raise ValueError('Cannot create construction plane')
    plane = planes.add(data)
    plane.name = name
    plane.isLightBulbOn = False
    return plane


def _coordinate(offset, a, b, xy):
    """Apply one row of the in-plane transform to lengths and their expressions."""
    if abs(offset) < 1e-9:
        offset = 0.
    total = offset
    terms = [f'{offset} mm'] if offset else []
    variable = False
    for coefficient, (value, expr) in zip((a, b), xy):
        if abs(coefficient) < 1e-9:
            continue
        if abs(abs(coefficient) - 1.) < 1e-9:
            coefficient = 1. if coefficient > 0 else -1.
        total += coefficient * value
        term = expr or f'{value} mm'
        terms.append(term if coefficient == 1 else f'({term}) * ({coefficient})')
        variable |= bool(expr)
    return [total, ' + '.join(terms) if variable else '']


def _map_sketch(sketch, frame, points):
    if not frame:
        return points, False

    def project(xyz):
        value = sketch.modelToSketchSpace(_point(*xyz))
        if abs(value.z) > 0.0002:
            raise ValueError('Sketch does not lie on the source plane.')
        return value.x * 10, value.y * 10

    origin = frame['origin']
    x0, y0 = project(origin)
    u, v = (project([a + b for a, b in zip(origin, frame[k])]) for k in ('u', 'v'))
    ux, uy, vx, vy = u[0]-x0, u[1]-y0, v[0]-x0, v[1]-y0
    determinant = ux*vy - uy*vx
    if not isclose(abs(determinant), 1., abs_tol=1e-7):
        raise ValueError('Invalid sketch coordinate system.')
    result = {key: [_coordinate(x0, ux, vx, pair), _coordinate(y0, uy, vy, pair)]
              for key, pair in points.items()}
    return result, determinant < 0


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


def _sketch(root, support, step):
    plane, frame = support
    sketch = root.sketches.add(plane)
    sketch.name = step['name']
    positions, flip = _map_sketch(sketch, frame, step['points'])
    points = {k: [c[0] for c in xy] for k, xy in positions.items()}
    linked = {}
    arcs = []

    def at(k):
        return linked.get(k) or _point(*points[k])

    for c in step['curves']:
        if c['type'] == 'circle':
            _circle(sketch, positions[c['center']], c['radius'])
            continue
        if c['type'] == 'ellipse':
            key = c['center']
            center = at(key)
            major, minor = (_point(*points[k]) for k in c['axes'])
            ellipse = sketch.sketchCurves.sketchEllipses.add(center, major, minor)
            if not ellipse:
                raise ValueError('Cannot create sketch ellipse.')
            linked[key] = ellipse.centerSketchPoint
            continue
        if c['type'] == 'spline':
            keys = c['points']
            # Four poles of a clamped, degree-three spline describe exactly
            # one cubic Bezier segment. Fit points would change its shape.
            spline = sketch.sketchCurves.sketchControlPointSplines.add(
                [at(k) for k in keys], fusion.SplineDegrees.SplineDegreeThree)
            if not spline or len(spline.controlPoints) != 4:
                raise ValueError('Cannot create an editable cubic control point spline.')
            for key, pole in zip(keys, spline.controlPoints):
                if pole.geometry.distanceTo(_point(*points[key])) > 1e-6:
                    raise ValueError('Fusion changed a spline control point.')
                linked[key] = pole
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
    return sketch, flip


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


def _profile_input(sketch, step):
    """Match rebuilt regions independently of Fusion's iteration order."""
    if 'regions' not in step:
        profiles = [p for p in sketch.profiles if p.profileLoops.count == (2 if step.get('annulus') else 1)]
        if len(profiles) != 1:
            raise ValueError(f'Expected one matching sketch profile, got {len(profiles)}')
        return profiles[0]

    candidates = []
    for profile in sketch.profiles:
        props = profile.areaProperties(fusion.CalculationAccuracy.VeryHighCalculationAccuracy)
        center = sketch.sketchToModelSpace(props.centroid)
        candidates.append((profile, profile.profileLoops.count, props.area * 100, center))
    selected = core.ObjectCollection.create()
    for region in step['regions']:
        point = _point(*region['center'])
        matches = [p for p, loops, area, center in candidates
                   if loops == region['loops'] and center.distanceTo(point) < 0.0002
                   and isclose(area, region['area'], rel_tol=2e-4, abs_tol=1e-6)]
        if len(matches) != 1 or selected.contains(matches[0]) or not selected.add(matches[0]):
            raise ValueError(f'Missing or ambiguous extrusion region of area {region["area"]} mm²')
    return selected.item(0) if selected.count == 1 else selected


def _extrude(root, sketch, step, flip=False):
    operations = fusion.FeatureOperations
    op = {'new_body': operations.NewBodyFeatureOperation, 'cut': operations.CutFeatureOperation,
          'join': operations.JoinFeatureOperation, 'intersect': operations.IntersectFeatureOperation}
    extrudes = root.features.extrudeFeatures
    data = extrudes.createInput(_profile_input(sketch, step), op[step['op']])
    length = _reversed(step['distance']) if flip else step['distance']
    directions = fusion.ExtentDirections
    direction = directions.PositiveExtentDirection
    if length[0] < 0:
        length = _reversed(length)
        direction = directions.NegativeExtentDirection
    extent = fusion.DistanceExtentDefinition.create(_value(length))
    if not data.setOneSideExtent(extent, direction):
        raise ValueError('Cannot set extrusion distance')
    feature = extrudes.add(data)
    sketch.isLightBulbOn = False
    return feature


def _edge_matches(edge, descriptor):
    if 'circle' in descriptor:
        circle = core.Circle3D.cast(edge.geometry)
        return bool(circle and circle.center.distanceTo(_point(*descriptor['circle'])) < 1e-5
                    and abs(circle.radius * 10 - descriptor['radius']) < 1e-4
                    and abs(edge.length * 10 - descriptor['length']) < 1e-4
                    and abs(circle.normal.dotProduct(core.Vector3D.create(*descriptor['normal']))) > 1 - 1e-8)
    if edge.startVertex is None or edge.endVertex is None:
        return False
    a, b = descriptor['vertices']
    start = edge.startVertex.geometry
    end = edge.endVertex.geometry
    return (abs(edge.length * 10 - descriptor['length']) < 1e-4
            and any(start.distanceTo(_point(*p)) < 1e-5 and end.distanceTo(_point(*q)) < 1e-5
                    for p, q in ((a, b), (b, a))))


def _fillet(root, step):
    edges = core.ObjectCollection.create()
    for descriptor in step['edges']:
        matches = [edge for edge in root.bRepBodies.item(0).edges if _edge_matches(edge, descriptor)]
        if len(matches) != 1 or not edges.add(matches[0]):
            raise ValueError('Missing or ambiguous fillet edge')
    fillets = root.features.filletFeatures
    data = fillets.createInput()
    data.edgeSetInputs.addConstantRadiusEdgeSet(edges, _value(step['radius']), False)
    return fillets.add(data)


def _check_model(root, expected):
    differences = []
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
                if not isclose(volume, target, rel_tol=1e-5, abs_tol=1e-5):
                    differences.append(dict(body=body.name, original_mm3=target, fusion_mm3=volume))
                remaining.pop(index)
                break
        else:
            raise ValueError(f'Unexpected body {body.name}, volume {volume} mm³, bounds {coordinates}')
    return differences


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
                frame = step.get('frame')
                planes[step['id']] = _plane(root, step['height'], step['name'], frame), frame
            elif kind == 'planar_sketch':
                sketches[step['id']] = _sketch(root, planes[step['source']], step)
            else:
                if kind == 'fillet':
                    feature = _fillet(root, step)
                elif kind in ('primitive', 'extrude'):
                    sketch, flip = (_primitive(root, step), False) if kind == 'primitive' else sketches[step['source']]
                    feature = _extrude(root, sketch, step, flip)
                else:
                    raise ValueError('Unknown history operation')
                feature.name = step['name']
                if feature.healthState == fusion.FeatureHealthStates.ErrorFeatureHealthState:
                    raise RuntimeError(feature.errorOrWarningMessage)
                if step.get('op') == 'new_body' and feature.bodies.count == 1:
                    feature.bodies.item(0).name = step['name']
                expected = step['expected']
                if differences := _check_model(root, expected):
                    report.setdefault('differences', []).append(dict(step=step['name'], bodies=differences))
            report['steps'].append(step['name'])
        report['stage'] = 'Recompute'
        if not design.computeAll():
            raise RuntimeError('Fusion could not recompute the model.')
        if differences := _check_model(root, expected):
            report['final_differences'] = differences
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
        message = f'F3D · {design.timeline.count} операций / operations\n{target}'
        if report.get('final_differences') or report.get('differences'):
            message += ('\n\nЕсть различия в объёме. Сверьте форму с оригиналом, особенно скругления.'
                        '\nVolume differs. Check the shape, especially fillets.'
                        f'\n{status}')
        app.userInterface.messageBox(message, 'FluentCAD')
    except Exception:
        report['error'] = traceback.format_exc()
        update()
        app.userInterface.messageBox(report.get('stage', '') + '\n' + report['error'], 'FluentCAD')
