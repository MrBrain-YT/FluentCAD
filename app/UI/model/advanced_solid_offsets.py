"""Normal offsets of pierced prisms and full native toroidal solids."""
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib
from OCP.Standard import Standard_Failure

from UI.model.dual_prismatic_caps import replace_both_prismatic_caps
from UI.model.heal_prismatic_openings import verified_uniform_prism
from UI.model.prismatic_face_offset import offset_prismatic_cap,_solid_boolean
from UI.model.prismatic_side_walls import WallTarget,replace_prismatic_side_walls
from UI.model.toroidal_surface_tools import toroidal_offset,toroidal_trim

ADVANCED_SOLID_OFFSETS = 'advanced_solid_offsets'
ADVANCED_SOLID_OFFSETS_VERSION = 305
PRISMATIC_OFFSET_PROFILE = 'prismatic_offset_profile'


def offset_closed_torus(body,face,distance):
    if (not isinstance(body,cad.Solid) or not body.is_valid or len(body.faces())!=1
            or not face.is_same(body.faces()[0]) or len(body.shells())!=1):
        raise ValueError('Select the complete toroidal face of a solid ring, not an interrupted blend or shell.')
    try:
        # Preserve UV support and orientation in the isolated native face.
        copied = BRepBuilderAPI_Copy(face.wrapped,True,False)
        if not copied.IsDone() or copied.Shape().IsNull():
            raise ValueError('Could not isolate the selected toroidal ring.')
        original = cad.Face(copied.Shape())
        trim = toroidal_trim(original)
        if not (trim.full_u and trim.full_v and trim.sense>0.):
            raise ValueError('Select one complete exterior solid torus without trimmed directions.')
        expected = 2.*math.pi**2*trim.major*trim.minor**2
        if not math.isclose(body.volume,expected,rel_tol=5.e-8,abs_tol=1.e-7):
            raise ValueError('The selected solid does not enclose one complete native torus.')
        modified = toroidal_offset(original,distance)
        raw = BRepBuilderAPI_MakeSolid(cad.Shell([modified]).wrapped).Solid()
        if raw.IsNull() or not BRepLib.OrientClosedSolid_s(raw):
            raise ValueError('Could not recover a closed solid from the offset ring.')
        result = cad.Solid(raw)
        radius = trim.minor+distance
        exact = 2.*math.pi**2*trim.major*radius**2
        if not result.is_valid or len(result.faces())!=1 or not math.isclose(result.volume,exact,rel_tol=5.e-8):
            raise ValueError('The offset did not form one valid solid torus at the requested radius.')
        stock_copy = BRepBuilderAPI_Copy(body.wrapped,True,False)
        if not stock_copy.IsDone() or stock_copy.Shape().IsNull():
            raise ValueError('Could not isolate the solid torus for the native nesting proof.')
        nested = _solid_boolean(BRepAlgoAPI_Common,cad.Solid(stock_copy.Shape()),result).volume
        if not math.isclose(nested,min(expected,exact),rel_tol=5.e-8,abs_tol=1.e-7):
            raise ValueError('Toroidal Offset changed the original axis or did not preserve the nested ring.')
        return result
    except (RuntimeError,Standard_Failure) as exc:
        raise ValueError('OpenCascade could not offset the complete solid torus.') from exc


def _cap_on(body,original,tolerance):
    normal = original.normal_at().normalized()
    candidates = [face for face in body.faces() if face.geom_type==cad.GeomType.PLANE and
                  face.normal_at().dot(normal)>1.-1.e-9 and
                  abs((face.center()-original.center()).dot(normal))<=tolerance]
    if len(candidates)!=1:
        raise ValueError('The prismatic side edits did not retain both original end supports.')
    return candidates[0]


def offset_prismatic_side_and_cap_sets(body,moves):
    """Apply independent signed offsets to one pierced prismatic stock."""
    try:
        # Identify the same opposite caps once from the original profiled
        # solid. Older face recipes never silently switch to this method.
        originals = tuple(body.faces())
        proof,_ = verified_uniform_prism(body,tuple(face for face,_ in moves))
        cap_moves = [(face,amount) for face,amount in moves
                     if any(face.is_same(originals[i]) for i in proof.cap_indices)]
        walls = [(face,amount) for face,amount in moves if not any(face.is_same(cap) for cap,_ in cap_moves)]
        if walls:
            edits = [WallTarget(face,cad.Plane(origin=face.center()+face.normal_at()*amount,z_dir=face.normal_at()))
                     for face,amount in walls]
            body = replace_prismatic_side_walls(body,edits)
        if cap_moves:
            tasks = []
            for index in proof.cap_indices:
                previous = originals[index]
                face = _cap_on(body,previous,proof.tolerance)
                amount = next((value for cap,value in cap_moves if cap.is_same(previous)),0.)
                normal = previous.normal_at().normalized()
                tasks.append((face,cad.Plane(origin=previous.center()+normal*amount,z_dir=normal),True))
            if len(cap_moves)==1:
                wanted,_ = cap_moves[0]
                face = _cap_on(body,wanted,proof.tolerance)
                body = offset_prismatic_cap(body,face,cap_moves[0][1])
            else:
                body = replace_both_prismatic_caps(body,tasks)
        return body
    except (RuntimeError,Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the simultaneous prismatic offsets.') from exc
