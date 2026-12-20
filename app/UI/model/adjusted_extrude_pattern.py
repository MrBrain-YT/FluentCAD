"""Review one-sided sketched Extrude To Object for per-slot planar recompute."""
from dataclasses import dataclass
import build123d as cad

from UI.model.adjusted_through_pattern import through_all_region, validate_adjusted_material
from UI.model.extrude_cut_scope import CUT_TARGETS
from UI.model.native_face_pattern import _FaceCoverage, _pieces, _touching
from UI.model.operation_geometry import extrusion_target
from UI.model.parametric_sketch import ParametricSketch
from UI.model.solid_operations import _extrude_to_object


@dataclass(frozen=True)
class AdjustedExtrude:
    profiles: tuple
    direction: cad.Vector
    limit: cad.Face | None

    def cutter(self, position, stock):
        tip = cad.Vertex(*self.direction).moved(position).center()
        direction = (tip - position.position).normalized()
        support = _FaceCoverage(face for face in stock.faces() if face.geom_type == cad.GeomType.PLANE)
        solids = []
        for original in self.profiles:
            profile = original.moved(position)
            if not support.covers(profile):
                raise ValueError('The full adjusted Extrude opening must lie on the destination body.')
            native = (_pieces(_extrude_to_object(profile, direction, self.limit)) if self.limit is not None
                      else (through_all_region(profile, direction, stock),))
            if len(native) != 1 or not native[0].is_valid or native[0].volume <= 1.e-8:
                raise ValueError('The adjusted Extrude does not create one exact solid per profile.')
            if any(_touching(native[0], previous) for previous in solids):
                raise ValueError('Adjusted Extrude regions may not overlap.')
            solids.append(native[0])
        return tuple(solids)


def _profiles(args, source):
    from UI.model.feature_graph import sketch_profile_index

    picks = args.get('profiles', [args])
    if (not isinstance(picks, list) or not 1 <= len(picks) <= 8
            or any(not isinstance(item, dict) or 'sketch_id' in item for item in picks)):
        raise ValueError('Adjust supports up to eight profiles of one saved planar sketch.')
    indices = [sketch_profile_index(source, pick) for pick in picks]
    if len(set(indices)) != len(indices):
        raise ValueError('Select different closed profiles for Adjust.')
    profiles = tuple(source.profiles[i] for i in indices)
    if any(face.geom_type != cad.GeomType.PLANE or not face.is_valid for face in profiles):
        raise ValueError('Adjust needs valid planar Extrude profiles.')
    return profiles


def prepare_adjusted_extrude(step, change, results, all_names, number, *, native_ends=False):
    args = step.parameters
    target_selection = args.get('target')
    allowed = {'extent', 'target', 'base_id', 'distance', 'offset', 'target_offset', 'taper', 'operation',
               'profiles', 'profile_index', 'profile_key', 'profile_count', 'profile_witness', 'symmetric', 'reverse', 'along_sketch_normal',
               'target_extend', 'directional_all', 'second_distance', 'distance_measurement', CUT_TARGETS}
    through = args.get('extent') == 'all'
    directional = args.get('directional_all', False)
    limit_ok = (native_ends and directional is True and change.kind == 'cut' and target_selection is None if through
                else args.get('extent') == 'to_object' and directional is False
                and isinstance(target_selection, dict) and target_selection.get('kind') == 'face')
    if (step.kind != 'extrude' or change.kind not in ('join', 'cut') or args.get('operation') != change.kind
            or set(args) - allowed or not limit_ok
            or args.get('target_extend', 'to_target') != 'to_target'
            or args.get('symmetric', False)
            or args.get('second_distance') is not None or args.get('distance_measurement', 'half') != 'half'
            or type(args.get('reverse', False)) is not bool
            or any(abs(number(args.get(key, 0))) > 1.e-9 for key in ('taper', 'offset', 'target_offset'))
            or CUT_TARGETS in args and args[CUT_TARGETS] != [change.solid_name]):
        raise ValueError('Adjust needs one-sided Extrude To Object or directed Through All, without taper or offsets.')
    sketch = results.get(step.input_id)
    baseline = results.get(change.baseline_id)
    names = tuple(all_names.get(change.baseline_id, ()))
    if (not isinstance(sketch, ParametricSketch) or baseline is None
            or names.count(change.solid_name) != 1 or len(names) != len(baseline.solids())):
        raise ValueError('The reviewed Extrude sketch or target body is unavailable.')
    target = None
    if not through:
        target = extrusion_target(target_selection, baseline, change.baseline_id, names, results)
        if not isinstance(target, cad.Face) or target.geom_type != cad.GeomType.PLANE:
            raise ValueError('Adjust needs a bounded planar depth face for Extrude.')
    profiles = _profiles(args, sketch)
    normal = sketch.plane.z_dir if 'profiles' in args or args.get('along_sketch_normal') else profiles[0].normal_at()
    recipe = AdjustedExtrude(profiles, normal * (-1. if args.get('reverse', False) else 1.), target)
    actual = recipe.cutter(cad.Location(), baseline.solids()[names.index(change.solid_name)])
    validate_adjusted_material(actual, change.regions, 'Extrude')
    return recipe
