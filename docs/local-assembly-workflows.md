# Local assembly workflows

These operations use local native `.fcad` projects. They do not use a cloud
account, move source files, or establish a live Internet-backed reference.

## External components and named source versions

* The placement panel shows an exact component-only preview; Insert or Apply
  changes the active assembly. Cancel clears the preview.
* Get Latest, Choose Saved Revision, and Replace can preview the selected
  revision before it is applied. Replace still requires the supported terminal
  reference case. Undo restores the old assembly pin.
* Choose From Local Version History asks for the original source file to locate
  its sidecar versions. Select one named version, then review and apply it.
  The source bodies must match. This does not edit the source or a named copy.
* Break Link makes a local copy of the exact placed geometry. It does not write
  the source file.

## Edit in Place and assembly context

External Edit in Place supports a bounded standalone primitive workflow.
Surrounding geometry can be hidden from the preview without changing saved
assembly visibility. To edit a source from a shared folder, save a local copy
first; review and close any open source tab before writing the source.

To give the source reference geometry, add supported root datums in the
parent before inserting its external component. Use **Create Assembly Context
References** to choose up to eight distinct points, planes, or axes. Supported
native face and straight-edge datums must resolve to an earlier root primitive.
Preview shows where each reference will appear in source coordinates. Saving
commits the chosen source file and updates the assembly pin, while preserving
body identities and earlier unrelated assembly solids. After an assembly
position change, use **Refresh Assembly Context** to update the same references.
The source reopens with exact cached datums even without the parent project.
Assembly Undo restores the pin, not the source file. There is no live
cross-document propagation of geometry, automatic synchronization, or
arbitrary face-geometry import into Edit in Place.

## Native subassemblies

The Browser can add a child to an independent native component and displays
the native ownership tree. Parts List is a flat list of active component
definitions and counts, not a hierarchical manufacturing BOM. Selection
and visibility preserve the distinction between a child and its parent.

**Pin Component** stops subsequent authored moves of a supported independent
root component; it does not freeze parameter history or add a new solid.
**Ground To Parent** makes a native child follow the parent's authored rigid
placement. Deeper descendants follow only when every link in their chain is
grounded. Ungrounding does not reposition anything. **Rigid Group** can
explicitly include descendants, or include only the selected components'
own bodies and descendants grounded to them. These operations reject
ambiguous ownership and unsupported mixes of joint or linked occurrences.

## Joint Origin

The ViewCube panel offers exact snap points on a picked planar face. Hold
Ctrl to keep that face's candidates when the cursor moves. A cylindrical
wall can expose the centers of its circular rims while Ctrl is held. Markers
are not geometry and disappear on Cancel or Apply. More specialized origins
(Between Faces, Circular Center, Edge Intersection, and Planar Face Center)
remain available independently.

## Motion Link and Animate Model

Author the joints before adding motion links. One assembly can contain up to
16 independently supported native joints, including multiple Revolute and
Slider joints. Several scalar joints can reference one stationary component, but no moving
group can also serve as a support or moving group for a different joint.
Serial kinematic chains and a mix of scalar and multi-axis movable joints
are outside this workflow.

In **Assemble → Motion Link**, choose two solved joints and enter the positive
motion at each end. Both can rotate, both can slide, or one can rotate while
the other slides. Reverse changes the sign, not the saved pose. For example,
12° ↔ 36° with Reverse means +12° on the first joint moves the second by
−36° from the saved reference. Either joint can lead. Drives that would put
the follower beyond its limit are refused; the assembly is not partly
updated. Editing reviews the ratio at the current pose without moving bodies.

Different pairs can have different ratios. Each joint may belong to one
pair, even if the pair is temporarily suppressed. Suppression frees its
motion but keeps the pairing; if the saved positions no longer agree after
an independent drive, edit the suppressed link before restoring it.
Deleting a joint also proposes deleting its dependent Motion Link, not
unrelated pairs.

**Assemble → Animate Model** can show all active scalar mechanisms at once.
Each solved pair can be driven by either joint or held at the saved position;
an unpaired joint can move on its own. Display groups are prepared once
from the current body mesh. Playback changes display transforms only,
within the shared motion limits for each pair, and does not change the
Timeline, body visibility settings, saved geometry, or Undo history.
**Animate Linked Joints** is still available for an individual link.
Neither command is a physics or collision prediction. Animate Model
refuses enabled contact settings or Slider Tangency rather than silently
ignoring those constraints.

Projects with expanded scalar assemblies use archive version 237, including
when those assemblies are only present in Undo, Redo or a saved draft.
The original Revolute/Slider pair format is still supported.
