"""Review one resident STEP and publish a separate native project, without mutating its source."""
from dataclasses import dataclass
from io import BytesIO

import build123d as cad
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.shared_external_revision import (
    SharedExternalReview, capture_shared_external, confirm_shared_external, publish_reviewed_external,
)
from UI.model.snapshot import save_snapshot


MAX_SHARED_STEP_BYTES = 32 * 1024 * 1024
MAX_SHARED_STEP_SOLIDS = 128
_STALE = 'The STEP source or shared folder changed. Review the import again.'


@dataclass(frozen=True)
class SharedStepReview(SharedExternalReview):
    body_count: int
    body_brep: str
    feature_title: str


def review_shared_step(source, folder):
    revision, raw = capture_shared_external(
        source, folder, suffixes=('.step', '.stp'), maximum=MAX_SHARED_STEP_BYTES,
        invalid='Choose a local STEP file.', stale=_STALE)
    # Read only the reviewed byte stream. Do not run the XCAF assembly-file
    # importer, which supports resolving separate referenced disk documents.
    reader = STEPControl_Reader()
    if reader.ReadStream('reviewed.step', BytesIO(raw)) != IFSelect_RetDone:
        raise ValueError('Unable to read the STEP file.')
    roots = reader.NbRootsForTransfer()
    if not 0 < roots <= MAX_SHARED_STEP_SOLIDS or reader.TransferRoots() != roots:
        raise ValueError('The STEP file does not contain valid solid geometry.')
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError('The STEP file does not contain valid solid geometry.')
    solid = cad.Compound.cast(shape)
    count = len(solid.solids())
    if not 1 <= count <= MAX_SHARED_STEP_SOLIDS or not solid.is_valid:
        raise ValueError('A shared STEP import supports up to 128 valid solid bodies.')
    feature_title = f'STEP: {revision.source.stem}'[:128]
    encoded = encode_body(solid)
    confirm_shared_external(revision, _STALE)
    return SharedStepReview(revision.source, revision.stamp, revision.digest, revision.folder, count, encoded, feature_title)


def publish_shared_step(review, name, current=lambda: True):
    if not isinstance(review, SharedStepReview):
        raise ValueError(_STALE)

    def write(staged):
        base = Feature.create(review.feature_title, 'frozen_body', {'brep': review.body_brep})
        graph = FeatureGraph([base])
        if len(graph.latest_solid.solids()) != review.body_count:
            raise ValueError('The imported STEP bodies did not survive the project conversion.')
        save_snapshot(staged, graph.latest_solid, [], [], feature_graph=graph, units='mm')

    return publish_reviewed_external(review, name, write, current, maximum=MAX_SHARED_STEP_BYTES, stale=_STALE)
