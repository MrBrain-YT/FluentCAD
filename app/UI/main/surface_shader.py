"""VTK fragment shaders for inspect-only surfaces.

Each native pane runs the same shader with its own VTK camera matrices.
Outward mesh normals are not flipped for back faces or affected by scene lights.
"""
import math

from vtkmodules.vtkCommonDataModel import vtkDataObject

_VERTEX_DECL = """
in vec3 inspectNormalMC;
out vec3 inspectWorldNormal;
out vec3 inspectWorldPosition;
out vec3 inspectViewNormal;
out vec3 inspectViewPosition;
"""
_VERTEX_IMPL = """
inspectWorldNormal = inspectNormalMC;
inspectWorldPosition = vertexMC.xyz;
inspectViewNormal = mat3(MCVCMatrix) * inspectNormalMC;
inspectViewPosition = (MCVCMatrix * vertexMC).xyz;
"""
_FRAGMENT_DECL = """
in vec3 inspectWorldNormal;
in vec3 inspectWorldPosition;
in vec3 inspectViewNormal;
in vec3 inspectViewPosition;
"""


def _replace(actor, fragment, *, curvature=False, environment=False):
    mapper = actor.GetMapper()
    mapper.MapDataArrayToVertexAttribute('inspectNormalMC', 'Normals',
                                         vtkDataObject.FIELD_ASSOCIATION_POINTS, -1)
    mapper.RemoveVertexAttributeMapping('inspectCurvatureMC')
    shader = actor.GetShaderProperty()
    vertex_decl, vertex_impl, fragment_decl = _VERTEX_DECL, _VERTEX_IMPL, _FRAGMENT_DECL
    if curvature:
        mapper.MapDataArrayToVertexAttribute('inspectCurvatureMC', 'FluentCAD_Curvature',
                                             vtkDataObject.FIELD_ASSOCIATION_POINTS, -1)
        vertex_decl += 'in vec4 inspectCurvatureMC;\nout vec4 inspectCurvature;\n'
        vertex_impl += 'inspectCurvature = inspectCurvatureMC;\n'
        fragment_decl += 'in vec4 inspectCurvature;\n'
    if environment:
        vertex_decl += 'out mat3 inspectLocalFromView;\n'
        vertex_impl += 'inspectLocalFromView = inverse(mat3(MCVCMatrix));\n'
        fragment_decl += 'in mat3 inspectLocalFromView;\n'
    shader.ClearAllShaderReplacements()
    shader.AddVertexShaderReplacement('//VTK::PositionVC::Dec', True,
                                      '//VTK::PositionVC::Dec\n' + vertex_decl, False)
    shader.AddVertexShaderReplacement('//VTK::PositionVC::Impl', True,
                                      '//VTK::PositionVC::Impl\n' + vertex_impl, False)
    shader.AddFragmentShaderReplacement('//VTK::PositionVC::Dec', True,
                                        '//VTK::PositionVC::Dec\n' + fragment_decl, False)
    shader.AddFragmentShaderReplacement('//VTK::Light::Impl', True,
                                        '//VTK::Light::Impl\n' + fragment, False)


_DRAFT = """
    vec3 n = normalize(inspectWorldNormal);
    if (inspectQuality == 0) {
        vec3 facet = normalize(cross(dFdx(inspectWorldPosition), dFdy(inspectWorldPosition)));
        if (dot(facet, n) < 0.0) { facet = -facet; }
        if (dot(facet, facet) > 0.5) { n = facet; }
    }
    float angle = degrees(asin(clamp(dot(n, inspectPull), -1.0, 1.0)));
    float lo = inspectLow;
    float hi = inspectHigh;
    float tol = inspectTolerance;
    vec3 lowColor = vec3(159.0, 34.0, 66.0) / 255.0;
    vec3 highColor = vec3(21.0, 137.0, 92.0) / 255.0;
    vec3 zeroColor = vec3(250.0, 221.0, 130.0) / 255.0;
    vec3 negativeBand = vec3(255.0, 170.0, 88.0) / 255.0;
    vec3 positiveBand = vec3(158.0, 218.0, 145.0) / 255.0;
    vec3 c;
    if (tol <= 0.0) {
        c = angle < 0.0
            ? mix(lowColor, zeroColor, clamp((angle - lo) / -lo, 0.0, 1.0))
            : mix(zeroColor, highColor, clamp(angle / hi, 0.0, 1.0));
    } else if (angle < -tol) {
        c = mix(lowColor, negativeBand, clamp((angle - lo) / (-tol - lo), 0.0, 1.0));
    } else if (angle < 0.0) {
        c = mix(negativeBand, zeroColor, (angle + tol) / tol);
    } else if (angle < tol) {
        c = mix(zeroColor, positiveBand, angle / tol);
    } else {
        c = mix(positiveBand, highColor, clamp((angle - tol) / (hi - tol), 0.0, 1.0));
    }
    gl_FragData[0].rgb = c;
"""

_ZEBRA = """
    vec3 axis = inspectViewAxis;
    vec3 n = normalize(inspectViewNormal);
    vec3 toward = cameraParallel == 1 ? vec3(0.0, 0.0, 1.0) : normalize(-inspectViewPosition);
    if (inspectLocked == 1) {
        n = normalize(inspectWorldNormal);
        axis = inspectAxis;
        toward = inspectParallel == 1 ? inspectOutward : normalize(inspectEye - inspectWorldPosition);
    }
    vec3 reflected = reflect(-toward, n);
    float stripe = clamp(dot(reflected, axis), -1.0, 1.0);
    float band = cos((stripe + 1.0) * inspectPeriods);
    float softness = clamp(fwidth(band), .025, .9);
    float white = inspectQuality == 1 ? smoothstep(-softness, softness, band) : step(0.0, band);
    gl_FragData[0].rgb = mix(vec3(.045), vec3(.96), white);
"""


def draft_ink(actor, scale, pull, *, quality=True, install=True):
    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    if install:
        uniforms.RemoveAllUniforms()
        _replace(actor, _DRAFT)
    for name, value in (('inspectLow', scale.low), ('inspectHigh', scale.high), ('inspectTolerance', scale.tolerance)):
        uniforms.SetUniformf(name, value)
    uniforms.SetUniform3f('inspectPull', pull)
    uniforms.SetUniformi('inspectQuality', int(quality))


def zebra_ink(actor, *, vertical=True, angle=None, repeats=12, quality=True, locked=None, install=True):
    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    if install:
        uniforms.RemoveAllUniforms()
        _replace(actor, _ZEBRA)
    pos, outward, right, up, parallel = locked or ((0., 0., 0.), (0., 0., 1.), (1., 0., 0.), (0., 1., 0.), True)
    for name, value in (('inspectLocked', locked is not None), ('inspectParallel', parallel),
                        ('inspectQuality', quality)):
        uniforms.SetUniformi(name, int(value))
    uniforms.SetUniformf('inspectPeriods', repeats * 3.141592653589793)
    uniforms.SetUniform3f('inspectEye', pos)
    uniforms.SetUniform3f('inspectOutward', outward)
    if angle is None:
        x, y = (1., 0.) if vertical else (0., 1.)
    elif angle == 0.:
        x, y = 1., 0.
    elif abs(angle) == 90.:
        x, y = 0., math.copysign(1., angle)
    else:
        radians = math.radians(angle)
        x, y = math.cos(radians), math.sin(radians)
    uniforms.SetUniform3f('inspectViewAxis', (x, y, 0.))
    # A locked angle rotates in the captured camera's orthonormal frame, not
    # the active pane. Unlocked angles are passed in each pane's view space.
    uniforms.SetUniform3f('inspectAxis', tuple(x * a + y * b for a, b in zip(right, up)))

_CURVATURE = """
    vec3 neutral = vec3(.20, .64, .37);
    vec3 result = vec3(.38, .41, .47);
    if (inspectCurvature.w >= .999) {
        float angle = inspectCurvature.z;
        if (inspectMode == 1) { angle = inspectCurvature.x; }
        if (inspectMode == 2) { angle = inspectCurvature.y; }
        if (inspectMode == 3) { angle = .5 * inspectCurvature.x + .5 * inspectCurvature.y; }
        if (inspectMode == 0 || inspectMode == 3) {
            float ratio = clamp(abs(angle) / inspectLimit, 0.0, 1.0);
            if (inspectBands == 1) { ratio = floor(ratio * 7.0 + .5) / 7.0; }
            vec3 cool = mix(vec3(.18, .63, .93), vec3(.30, .11, .65), ratio);
            vec3 warm = mix(vec3(1., .86, .20), vec3(.91, .21, .11), ratio);
            result = mix(neutral, angle < 0.0 ? cool : warm, ratio);
        } else {
            // Minimum checks its positive limit; Maximum flags the negative side.
            bool failing = inspectMode == 1 ? angle > inspectLimit : angle < inspectLimit;
            result = failing ? vec3(.87, .21, .19) : neutral;
        }
    }
    gl_FragData[0].rgb = result;
"""


def curvature_ink(actor, settings, *, install=True):
    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    if install:
        uniforms.RemoveAllUniforms()
        _replace(actor, _CURVATURE, curvature=True)
    uniforms.SetUniformi('inspectMode', ('gaussian', 'minimum', 'maximum', 'mean').index(settings.mode))
    uniforms.SetUniformi('inspectBands', int(settings.bands))
    uniforms.SetUniformf('inspectLimit', settings.limit)


_ENVIRONMENT = """
    vec3 n = normalize(vec3(dot(inspectNormalX, inspectWorldNormal),
                            dot(inspectNormalY, inspectWorldNormal),
                            dot(inspectNormalZ, inspectWorldNormal)));
    vec3 toward = cameraParallel == 1 ? vec3(0., 0., 1.) : normalize(-inspectViewPosition);
    vec3 local = inspectLocalFromView * toward;
    vec3 dir = normalize(vec3(dot(inspectModelX, local), dot(inspectModelY, local), dot(inspectModelZ, local)));
    vec3 reflected = reflect(-dir, n);
    vec3 rotated = vec3(inspectEnvRotation.x * reflected.x + inspectEnvRotation.y * reflected.y,
                       -inspectEnvRotation.y * reflected.x + inspectEnvRotation.x * reflected.y, reflected.z);
    vec3 light = vec3(.11, .12, .14) + (rotated.z + 1.) * vec3(.15, .17, .20);
    light += exp((clamp(dot(inspectPanel0.xyz, rotated), -1., 1.) - 1.) * inspectPanel0.w) * inspectPanelRGB0;
    light += exp((clamp(dot(inspectPanel1.xyz, rotated), -1., 1.) - 1.) * inspectPanel1.w) * inspectPanelRGB1;
    light += exp((clamp(dot(inspectPanel2.xyz, rotated), -1., 1.) - 1.) * inspectPanel2.w) * inspectPanelRGB2;
    if (inspectMirror == 0) {
        light = vec3(.39, .41, .44) * (.76 + .24 * abs(dot(n, dir)));
    } else {
        light *= inspectExposure;
    }
    gl_FragData[0].rgb = pow(light / (vec3(1.) + light), vec3(1. / 2.2));
"""


def environment_ink(actor, settings, *, install=True):
    """Install the inspection-only reflection shader; update options in place."""
    from UI.model.reflection_environment import environment_panels

    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    if install:
        uniforms.RemoveAllUniforms()
        _replace(actor, _ENVIRONMENT, environment=True)
    angle = math.radians(settings.rotation)
    uniforms.SetUniform2f('inspectEnvRotation', (math.cos(angle), math.sin(angle)))
    uniforms.SetUniformi('inspectMirror', int(settings.mirror))
    uniforms.SetUniformf('inspectExposure', 2. ** settings.exposure)
    for i, (x, y, z, width, radiance) in enumerate(environment_panels(settings.preset)):
        uniforms.SetUniform4f(f'inspectPanel{i}', (x, y, z, 1. / width ** 2))
        uniforms.SetUniform3f(f'inspectPanelRGB{i}', radiance)


def environment_model_uniforms(actor):
    """World-space root environment; VTK supplies each view's camera matrix."""
    import numpy as np

    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    matrix = actor.GetMatrix()
    model = np.array([[matrix.GetElement(row, col) for col in range(3)] for row in range(3)])
    normal = np.linalg.inv(model).T
    for index, name in enumerate('XYZ'):
        uniforms.SetUniform3f('inspectModel' + name, model[index])
        uniforms.SetUniform3f('inspectNormal' + name, normal[index])
