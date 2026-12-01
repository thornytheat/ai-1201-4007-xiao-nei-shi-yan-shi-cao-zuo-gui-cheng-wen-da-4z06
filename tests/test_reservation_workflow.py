import json

from labclause.domain import BenchReader, InputError
from tests.test_reservation_slicing import ReservationCase


class TestCrossEditionReservation(ReservationCase):
    def test_fully_covered_reservation_is_issued_with_segment_provenance(self):
        result = self.desk.decide(self.request_with(10000, 10800), self.actor)
        self.assertEqual(result['status'], 'answer-with-current-procedure')
        self.assertEqual(result['reservation']['segment_count'], 1)
        self.assertTrue(result['items'])
        self.assertEqual(result['audit']['segments_covered'], 1)
        self.assertEqual(result['audit']['segments_uncovered'], 0)
        self.assertTrue(result['audit']['single_edition_per_segment'])

    def test_cross_edition_reservation_cites_each_segment_from_its_own_release(self):
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        result = self.desk.decide(self.request_with(10000, 12000), self.actor)
        self.assertEqual(result['status'], 'answer-with-current-procedure')
        segments = result['reservation']['segment_results']
        self.assertEqual(len(segments), 2)
        # Every segment is answered, and no segment mixes two editions.
        self.assertTrue(all(seg['covered'] for seg in segments))
        for segment in segments:
            editions = {item['edition'] for item in segment['items']}
            self.assertEqual(len(editions), 1)
            self.assertEqual(editions.pop(), segment['generation'])
        # The same record id is cited twice, but each citation is pinned to its
        # own release cursor: pre- and post-publication archives are not mixed.
        provenance = result['reservation']['source_provenance']
        self.assertEqual(sorted((p['cursor'], p['generation']) for p in provenance),
                         [(1, 1), (2, 2)])
        # The public item list stays id-unique; per-segment cursors are reported
        # in the reservation block and inside each segment result.
        self.assertEqual(len(result['items']), 1)
        segment_cursors = {seg['cursor'] for seg in segments}
        self.assertEqual(segment_cursors, {1, 2})
        self.assertTrue(result['audit']['single_edition_per_segment'])

    def test_missing_paragraph_in_any_segment_holds_the_whole_reservation(self):
        # The incident revokes coordinator access to scope-14 from 11000 on.
        self.desk.publish(self.demo['incident'])
        result = self.desk.decide(self.request_with(10000, 12000), self.actor)
        self.assertEqual(result['status'], 'manual-review')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['reason'], 'reservation-segment-without-citable-paragraph')
        uncovered = result['reservation']['uncovered_segments']
        self.assertEqual(len(uncovered), 1)
        self.assertEqual(uncovered[0]['start'], 11000)
        self.assertEqual(uncovered[0]['cursor'], 2)
        self.assertEqual(result['audit']['segments_covered'], 1)
        self.assertEqual(result['audit']['segments_uncovered'], 1)

    def test_opening_registration_gap_blocks_even_when_later_segments_are_covered(self):
        self.desk.publish(self.demo['incident'])  # opening segment has no citable clause
        result = self.desk.decide(self.request_with(11200, 12000), self.actor)
        self.assertEqual(result['status'], 'manual-review')
        self.assertEqual(result['reason'], 'opening-registration-cannot-be-reissued')
        self.assertTrue(result['reservation']['opening_locked'])
        self.assertEqual(result['reservation']['opening_status'], 'manual-review')
        self.assertEqual(result['items'], [])

    def test_retry_of_unchanged_reservation_returns_the_same_receipt_once(self):
        request = self.request_with(10000, 10800)
        first = self.desk.decide(request, self.actor)
        second = self.desk.decide(json.loads(json.dumps(request)), self.actor)
        self.assertEqual(first['receipt'], second['receipt'])
        self.assertEqual(first, second)
        with self.desk.store.connect() as db:
            count = db.execute('SELECT COUNT(*) FROM deliverables').fetchone()[0]
        self.assertEqual(count, 1)

    def test_timeline_change_makes_a_retry_recompute_its_receipt(self):
        request = self.request_with(10000, 13000)
        before = self.desk.decide(request, self.actor)
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        after = self.desk.decide(request, self.actor)
        self.assertNotEqual(before['receipt'], after['receipt'])
        self.assertEqual(after['reservation']['segment_count'], 2)

    def test_rollback_splits_the_window_and_restores_the_old_edition(self):
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        request = self.request_with(10000, 13000)
        self.desk.decide(request, self.actor)
        revision = self.desk.rollback({'expected_cursor': 2, 'effective': 12000,
                                       'generation': 1})
        result = self.desk.decide(request, self.actor)
        cursors = [segment['cursor'] for segment in result['reservation']['segments']]
        generations = [segment['generation'] for segment in result['reservation']['segments']]
        self.assertEqual(cursors, [1, 2, revision['cursor']])
        self.assertEqual(generations, [1, 2, 1])

    def test_reader_cannot_evaluate_a_reservation_beyond_the_current_clock(self):
        reader = self.coordinator_reader()
        future = self.request_with(11000, 12500)  # fixed clock is 12000
        with self.assertRaisesRegex(InputError, 'only operators'):
            self.desk.decide(future, reader)
        past = self.request_with(10000, 11000)
        issued = self.desk.decide(past, reader)
        self.assertEqual(issued['status'], 'answer-with-current-procedure')

    def test_session_turns_are_rejected_for_whole_reservations(self):
        request = self.request_with(10000, 10800) | {'session': 'desk-9', 'turn': 1}
        with self.assertRaisesRegex(InputError, 'session'):
            self.desk.decide(request, self.actor)

    def test_distinct_actors_hold_distinct_reservation_receipts(self):
        request = self.request_with(10000, 10800)
        first = self.desk.decide(request, self.actor)
        other = self.desk.decide(request, BenchReader('second-person', self.actor.roles, True))
        self.assertNotEqual(first['receipt'], other['receipt'])

    def test_reservation_receipt_survives_a_service_restart(self):
        request = self.request_with(10000, 10800)
        first = self.desk.decide(request, self.actor)
        from labclause.engine import BenchDesk
        restarted = BenchDesk(self.path, self.desk.clock)
        self.assertEqual(restarted.decide(request, self.actor), first)

    def test_batch_reconciles_reservation_replies_alongside_ordinary_ones(self):
        self.desk.publish(self.demo['incident'])
        cross = self.request_with(10000, 12000)       # manual-review (gap segment)
        whole = self.request_with(10000, 10800)       # fully covered
        summary = self.desk.batch([cross, whole], self.actor)
        self.assertEqual([row['status'] for row in summary['results']],
                         ['manual-review', 'answer-with-current-procedure'])
        reconciliation = summary['reconciliation']
        self.assertEqual(reconciliation['accepted'], 2)
        self.assertEqual(reconciliation['manual_decisions'], 1)
        self.assertEqual(reconciliation['excluded_rows'], 1)

    def test_reservation_receipt_carries_provenance_and_audit_fields(self):
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        result = self.desk.decide(self.request_with(10000, 12000), self.actor)
        self.assertEqual(len(result['edition_digests']), 2)
        self.assertTrue(result['receipt'])
        self.assertFalse(result['audit_state']['is_operational'] is None)
        self.assertEqual(result['audit_state']['segments_checked'], 2)
        self.assertTrue(result['audit_state']['has_whole_reservation_evidence'])
