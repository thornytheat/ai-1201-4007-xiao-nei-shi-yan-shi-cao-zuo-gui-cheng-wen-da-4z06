from labclause.domain import BenchReader
from labclause.reservation_desk.contracts import ReservationWindow, slice_window
from tests.runtime_data import CaseData


class ReservationCase(CaseData):
    def request_with(self, start, until, text='microscope intake', **context):
        ctx = {'purpose': 'reservations', 'language': 'en',
               'reservation': [start, until], **context}
        return {'text': text, 'context': ctx, 'limit': 4}

    def publish_edition(self, expected, effective, recorded, roles=None,
                        text='Microscope intake now needs online registration and a badge scan at entry.'):
        """Publish a new edition of scope-14 that stays visible to the actor."""
        envelope = {
            'effective': effective, 'expected_cursor': expected,
            'patch': {'changes': [{
                'action': 'upsert', 'id': 'scope-14', 'at': recorded,
                'record': {
                    'id': 'scope-14', 'label': 'Microscope intake', 'group': 'imaging',
                    'text': text, 'tags': [],
                    'roles': roles or ['lab-coordinator'],
                    'begin': effective, 'until': 21600, 'updated': recorded,
                    'meta': {'section': 'IM-4', 'authority': 'booking-manager',
                             'permitted_use': ['reservations']}}}]}
        }
        return self.desk.publish(envelope)

    def coordinator_reader(self):
        return BenchReader('reader-1', frozenset(['lab-coordinator']), False)


class TestWindowSlicing(ReservationCase):
    def test_window_without_a_release_is_one_segment(self):
        window = ReservationWindow.parse([10000, 10800])
        segments = slice_window(window, self.desk.store.timeline())
        self.assertEqual(len(segments), 1)
        self.assertEqual((segments[0].start, segments[0].until), (10000, 10800))
        self.assertEqual(segments[0].cursor, 1)
        self.assertEqual(segments[0].generation, 1)

    def test_window_is_split_at_each_effective_release(self):
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        window = ReservationWindow.parse([10000, 12000])
        segments = slice_window(window, self.desk.store.timeline())
        self.assertEqual([(s.start, s.until) for s in segments],
                         [(10000, 11000), (11000, 12000)])
        self.assertEqual([s.cursor for s in segments], [1, 2])
        self.assertEqual([s.generation for s in segments], [1, 2])
        # Half-open: touching segments never overlap and cover the whole window.
        self.assertTrue(all(a.until == b.start for a, b in zip(segments, segments[1:])))
        self.assertEqual(segments[0].start, 10000)
        self.assertEqual(segments[-1].until, 12000)

    def test_release_exactly_at_window_start_owns_the_opening_segment(self):
        self.publish_edition(expected=1, effective=11000, recorded=10950)
        window = ReservationWindow.parse([11000, 12000])
        segments = slice_window(window, self.desk.store.timeline())
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].cursor, 2)

    def test_release_at_or_after_window_end_does_not_split(self):
        self.publish_edition(expected=1, effective=12000, recorded=11950)
        window = ReservationWindow.parse([10000, 12000])
        segments = slice_window(window, self.desk.store.timeline())
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].cursor, 1)

    def test_invalid_windows_are_rejected(self):
        for bad in ([12000, 11000], [11000, 11000], [11000]):
            with self.assertRaisesRegex(Exception, 'reservation'):
                ReservationWindow.parse(bad)
