"""Review one resident STEP and publish a separate native project, without mutating its source."""
from base64 import b64encode
from dataclasses import dataclass

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.shared_external_revision import (
    SharedExternalReview, capture_shared_external, confirm_shared_external, publish_reviewed_external,
)
from UI.model.snapshot import MAX_ENTRY_BYTES, save_snapshot
from UI.model.step_stream import MAX_SHARED_STEP_BYTES, MAX_SHARED_STEP_SOLIDS, reviewed_brep


_STALE = 'The STEP source or shared folder changed. Review the import again.'


@dataclass(frozen=True)
class SharedStepReview(SharedExternalReview):
    body_count: int
    body_brep: str
    feature_title: str


def capture_step(source, folder):
    return capture_shared_external(
        source, folder, suffixes=('.step', '.stp'), maximum=MAX_SHARED_STEP_BYTES,
        invalid='Choose a local STEP file.', stale=_STALE)


def confirm_step(revision):
    confirm_shared_external(revision, _STALE)


def checked_stream_body(data, count):
    if not 1 <= count <= MAX_SHARED_STEP_SOLIDS:
        raise ValueError('A shared STEP import supports up to 128 valid solid bodies.')
    if len(data) > MAX_ENTRY_BYTES:
        raise ValueError('Body is too large to convert.')
    return b64encode(data).decode('ascii'), count


def load_staged_stream(path):
    with path.open('rb') as stream:
        count = int.from_bytes(stream.read(1))
        return checked_stream_body(stream.read(MAX_ENTRY_BYTES + 1), count)


def review_shared_step(source, folder):
    revision, raw = capture_step(source, folder)
    encoded, count = checked_stream_body(*reviewed_brep(raw))
    feature_title = f'STEP: {revision.source.stem}'[:128]
    confirm_step(revision)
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
