from ..domain import fingerprint, integer
from ..lab_followup import service as intake
from ..handbook_revisions import service as sources
from ..bench_roles import service as gate
from ..clause_windows import service as recall
from ..answer_sources import service as order
from ..cited_response import service as dispatch
from ..cited_response.outcome import checks_for, ops_check
from .contracts import SegmentVerdict


WHOLE_REVIEW_REASONS = {
    'missing': 'reservation-segment-without-citable-paragraph',
    'opening': 'opening-registration-cannot-be-reissued',
}


def _segment_envelope(raw, at):
    """A point-in-time envelope reusing the original text, context and limit."""
    envelope = dict(raw)
    envelope['at'] = at
    # Reservation bookings are evaluated independently; follow-up dialogues do
    # not apply across a whole reservation.
    envelope.pop('session', None)
    envelope.pop('turn', None)
    return envelope


def evaluate_segment(store, actor, raw, segment):
    """Run the full M1-M6 pipeline for one segment under its fixed release."""
    frame, _ = store.frame(segment.start)
    if frame.manual_release.cursor != segment.cursor:
        raise RuntimeError('segment release no longer matches the publication timeline')
    envelope = _segment_envelope(raw, segment.start)
    prepared = intake.preflight(envelope, actor, frame, segment.start, '')
    entry = sources.resolve(frame, prepared)
    admitted, denials = gate.filter_records(prepared, entry, frame)
    offers = recall.retrieve(prepared, entry, admitted, frame)
    choice = order.rank(prepared, offers, entry, frame)
    overview = recall.compare_recall(prepared, offers)
    overview['index_digest'] = recall.index_identity(entry, admitted)
    payload, _ = dispatch.finalize(prepared, choice, entry, frame, overview, denials)
    return _verdict(segment, frame, payload)


def _verdict(segment, frame, payload):
    # Guard: citations attached to this segment must all come from the release
    # that governs it, never from an archive published before or after.
    for item in payload.get('items', ()):
        if integer(item.get('edition', 0), 'cited edition', 1) != frame.manual_release.generation:
            raise RuntimeError('citation crossed a release boundary inside a segment')
    covered = payload['status'] == 'answer-with-current-procedure' and bool(payload['items'])
    return SegmentVerdict(
        start=segment.start, until=segment.until,
        cursor=frame.manual_release.cursor, generation=frame.manual_release.generation,
        digest=frame.manual_release.digest,
        status=payload['status'] if covered else 'manual-review',
        reason=payload.get('reason', '') if covered else _missing_reason(payload),
        items=tuple(payload['items']) if covered else (),
    )


def _missing_reason(payload):
    cause = payload.get('reason', '')
    checks = payload.get('checks', ())
    return cause or (checks[0] if checks else WHOLE_REVIEW_REASONS['missing'])


class _Instruction:
    def __init__(self, items):
        self.items = tuple(items)


def assemble_reservation(query, window, segments, verdicts):
    """Aggregate per-segment decisions into one whole-reservation answer."""
    opening = verdicts[0]
    # Opening registration is immutable: once the first segment cannot be
    # answered under its own release, the whole booking cannot be issued.
    opening_blocked = not opening.covered
    gap_segments = [verdict.as_dict() for verdict in verdicts if not verdict.covered]

    all_items = []
    provenance = []
    for verdict in verdicts:
        if not verdict.covered:
            continue
        for item in verdict.items:
            provenance.append((item['id'], verdict.cursor, verdict.generation))
            # Keep the public item list compatible with the standard receipt
            # contract (unique ids); per-segment provenance lives in the
            # reservation block and segment_results.
            annotated = dict(item)
            annotated['segment_start'] = verdict.start
            annotated['segment_until'] = verdict.until
            annotated['source_cursor'] = verdict.cursor
            annotated['source_generation'] = verdict.generation
            if not any(existing['id'] == item['id'] for existing in all_items):
                all_items.append(annotated)

    unique_provenance = tuple(sorted(set(provenance)))
    needs_review = opening_blocked or bool(gap_segments)
    if needs_review:
        reason = (WHOLE_REVIEW_REASONS['opening'] if opening_blocked
                  else WHOLE_REVIEW_REASONS['missing'])
        status = 'manual-review'
        checks = (reason,)
        items = ()
    else:
        reason = 'reservation-covered-by-single-edition-segments'
        status = 'answer-with-current-procedure'
        checks = ('confirm-bench-signoff', 'whole-reservation-coverage')
        items = tuple(all_items)

    segment_report = [verdict.as_dict() for verdict in verdicts]
    operational = checks_for(_Instruction(items)) if items else {
        'document_count': 0, 'cited_characters': 0, 'checked_ranges': 0}
    readiness = ops_check(query.question_scope, items)
    # Exclusions at the whole-reservation granularity: each uncovered segment
    # contributes one recorded reason so batch reconciliation stays meaningful.
    exclusion_reasons = {}
    for verdict in verdicts:
        if not verdict.covered:
            exclusion_reasons[verdict.reason] = exclusion_reasons.get(verdict.reason, 0) + 1
    edition_digests = tuple(sorted({verdict.digest for verdict in verdicts}))
    return {
        'status': status,
        'reason': reason,
        'checks': checks,
        'items': list(items),
        # Standard receipt compatibility fields used by batch reconciliation.
        'exclusions': exclusion_reasons,
        'edition_digest': edition_digests[0] if len(edition_digests) == 1 else '',
        'edition_digests': list(edition_digests),
        'reservation': {'start': window.start, 'until': window.until,
                        'segment_count': len(segments),
                        'segments': [segment.as_dict() for segment in segments],
                        'segment_results': segment_report,
                        'uncovered_segments': gap_segments,
                        'opening_locked': True,
                        'opening_status': opening.status,
                        'source_provenance': [{'id': ident, 'cursor': cursor, 'generation': generation}
                                              for ident, cursor, generation in unique_provenance]},
        'operational_checks': operational,
        'shift_readiness': readiness,
        'audit': {
            'manual': status == 'manual-review',
            'unique_references': len({entry['id'] for entry in items}),
            'segments_total': len(segments),
            'segments_covered': sum(verdict.covered for verdict in verdicts),
            'segments_uncovered': len(gap_segments),
            'single_edition_per_segment': _each_segment_one_edition(verdicts),
            'whole_reservation': True,
        },
    }


def _each_segment_one_edition(verdicts):
    for verdict in verdicts:
        editions = {integer(item.get('edition', 0), 'edition', 1) for item in verdict.items}
        if len(editions) > 1:
            return False
    return True


def reservation_identity(raw, query, window, segments):
    """Stable token: same booking request against the same release timeline."""
    scope = fingerprint(sorted(query.actor.roles))
    timeline = tuple((segment.start, segment.until, segment.cursor, segment.generation)
                     for segment in segments)
    return fingerprint((query.actor.key, scope, query.actor.operator,
                        fingerprint(raw), window.start, window.until, timeline))


def seal_reservation(payload, request_id):
    audit = payload['audit']
    return {**payload, 'receipt': request_id,
            'audit_state': {'is_operational': not audit['manual'],
                            'segments_checked': audit['segments_total'],
                            'has_whole_reservation_evidence': audit['segments_covered'] > 0}}
