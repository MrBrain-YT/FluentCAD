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

## Native joint chains and Motion Links

Author the joint origins before the assembly block. One assembly can contain
up to 16 supported joints, including multiple Revolute and Slider joints.
Several scalar joints can reference one stationary component. A component
can have only one joint that drives it; the same moving component cannot be
selected as another mover.

To build an open chain, add a Revolute or Slider joint to a fixed support,
then open another joint. Select the moving origin on a new component and
the stationary origin on the preceding joint's moving component. Enable
**Follow an earlier moving support**. This option records the exact earlier
joint, not simply the nearest geometry. Body-Attached X, matching native
axes in the authored neutral configuration and the regular joint limits
still apply. Add each follower after its support. Multiple branches are
supported, with up to eight successive following joints on one path.
A root hinge can carry, for example, a rail perpendicular to its own axis.
All bodies owned by a moving component retain their relative placement.

The downstream reference frame is recomputed against the current exact
native geometry. Driving an upstream joint moves its followers even when
their own travel or angles are unchanged. Suppressing a parent blocks its
dependent motion instead of attaching the followers to a similar body.
Restore the parent or suppress the affected descendants; the Timeline's
deletion review includes all dependent joints and links. Closed chains,
multiple drives for one component, mixing these chains with multi-axis
movable joints, and collisions are not solved.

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

## Preview, capture, and recall a position

**Assemble → Animate Model** can show all active scalar mechanisms at once.
Each solved pair can be driven by either joint or held at the saved position;
an unpaired joint can move on its own. Holding a follower keeps its drive
coordinate, not its world position. A linked or individual animation within
an open chain opens the common preview focused on that mechanism. The
standalone animation commands are unchanged for unrelated mechanisms.

Display groups are prepared once from the current body mesh. Playback changes
display transforms, not the Timeline, native geometry or Undo history.
Pause and resume, or enter exact drive values and click **Preview Position**.
The preview uses the same motion ratios and limits as the CAD replay.
**Revert Position** restores the committed pose. **Capture Position** rebuilds
the chosen frame once, checks that the actual BREP poses match the reviewed
display, and records all drive changes as one Undo action.

For a reusable state, open **Assemble → Assembly Position Presets**, enter a
name and select **Save Current Position**. A preset records the current
coordinates, exact Joint Origins, ownership and Motion Links without moving
any body. Open the preset later from this panel or its Timeline entry.
**Preview Position** and **Apply Position Preset** are separate steps.
Up to 24 named positions are supported. A preset can't silently rebind its
joints, ignore a changed Motion Link, or clamp coordinates after a limit
change. Cancel restores the original display. Applying a preset is one
Undo action; the rest of the presets remain in the document.

These commands are not a physics or collision prediction. Animate Model and
position recall refuse enabled contact settings or Slider Tangency rather
than silently ignoring them.

Projects with expanded scalar pairs use archive version 237, following
joints use 239, and saved position presets use 240, including when those
features are present only in Undo, Redo or a saved draft. The original
Revolute/Slider pair format is still supported. Checklist #0793–0798 and
#0806–0808 are expanded within the limits above; this isn't general assembly
constraint parity.

### Contact drive for an independent Slider

Open **Assemble → Contact Settings** and select either the named contact sets or
all eligible components. A set's name and member list can be changed with
**Load Selected Set → Update Set**. Saving a policy does not move components or
rewrite earlier captured moves. The panel is available after creating joints.

Open **Drive Slider with Contacts…** from the solved Slider in the Browser or
Timeline. **Review Travel Range** reports the two independently reviewed
directions from the currently committed position, including the first blocker or
the applicable review/joint limit. Enter a target in document units and choose
**Preview Position**. A move whose path intersects a blocker previews the
position immediately before the first strict-volume overlap, even when the
target would lie beyond the blocker. Grazing and retreat from mere touching are
allowed; attempts from already overlapping geometry fail rather than teleporting.
**Capture Position** commits only the reached position in one undoable change.
The committed position is a native Slider coordinate, not a persistent collision
constraint; run a new review after changing geometry or contact settings.

The default mode handles rectangular boxes. The sphere policy also accepts
complete spheres; the cylinder policy instead accepts full capped circular
cylinders and rectangular boxes. A cylinder pair must have parallel axes, and a
cylinder paired with a box must be parallel to one of the box's edge directions.
For these pairs the solver intersects the strict axial overlap interval with
exact disk/disk or disk/rectangle distance in the transverse plane. It does not
use view meshes, bounding boxes around cylinders, or discrete motion samples.
Partial, hollow, drilled or chamfered cylinders and mixed sphere/cylinder pairs
are not certified. Incompatible eligible axes stop the review with an
explanation rather than silently dropping a participant.

Each participant is one independent root component with one to four certified
bodies. Contact drive intentionally excludes Motion Link endpoints, following
joints or their drivers, and assemblies with active Slider Tangency. It does
not add collision physics to Animate Model or rotation. The review is bounded
to one million millimeters of travel in either direction. Contact policies
after active joints use project format 241, and the cylinder policy uses 242
(including policies stored in project undo/redo history).
