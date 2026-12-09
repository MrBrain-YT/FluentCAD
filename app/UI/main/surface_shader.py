"""VTK fragment shaders for inspect-only surfaces.

Each native pane runs the same shader with its own VTK camera matrices.
Outward mesh normals are not flipped for back faces or affected by scene lights.
"""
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


def _replace(actor, fragment):
    mapper = actor.GetMapper()
    mapper.MapDataArrayToVertexAttribute('inspectNormalMC', 'Normals',
                                         vtkDataObject.FIELD_ASSOCIATION_POINTS, -1)
    shader = actor.GetShaderProperty()
    shader.ClearAllShaderReplacements()
    shader.AddVertexShaderReplacement('//VTK::PositionVC::Dec', True,
                                      '//VTK::PositionVC::Dec\n' + _VERTEX_DECL, False)
    shader.AddVertexShaderReplacement('//VTK::PositionVC::Impl', True,
                                      '//VTK::PositionVC::Impl\n' + _VERTEX_IMPL, False)
    shader.AddFragmentShaderReplacement('//VTK::PositionVC::Dec', True,
                                        '//VTK::PositionVC::Dec\n' + _FRAGMENT_DECL, False)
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
    vec3 axis = inspectVertical == 1 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0);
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


def zebra_ink(actor, *, vertical=True, repeats=12, quality=True, locked=None, install=True):
    uniforms = actor.GetShaderProperty().GetFragmentCustomUniforms()
    if install:
        uniforms.RemoveAllUniforms()
        _replace(actor, _ZEBRA)
    pos, outward, right, up, parallel = locked or ((0., 0., 0.), (0., 0., 1.), (1., 0., 0.), (0., 1., 0.), True)
    for name, value in (('inspectVertical', vertical), ('inspectLocked', locked is not None),
                        ('inspectParallel', parallel), ('inspectQuality', quality)):
        uniforms.SetUniformi(name, int(value))
    uniforms.SetUniformf('inspectPeriods', repeats * 3.141592653589793)
    uniforms.SetUniform3f('inspectEye', pos)
    uniforms.SetUniform3f('inspectOutward', outward)
    uniforms.SetUniform3f('inspectAxis', right if vertical else up)
