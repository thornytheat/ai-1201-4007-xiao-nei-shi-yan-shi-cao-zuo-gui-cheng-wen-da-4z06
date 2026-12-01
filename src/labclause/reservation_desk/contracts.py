from dataclasses import dataclass

from ..domain import InputError, integer, rows


# A whole reservation may not run longer than roughly a quarter. The bound only
# rejects structurally impossible windows; ordinary bookings stay well inside it.
MAX_RESERVATION_SPAN = 10_000_000


@dataclass(frozen=True)
class ReservationWindow:
    """Half-open operating interval [start, until) of a single booking."""

    start: int
    until: int

    @classmethod
    def parse(cls, submitted, label='reservation'):
        bounds = rows(submitted, label, 2)
        if len(bounds) != 2:
            raise InputError(f'{label}: provide both start and until timestamps')
        start = integer(bounds[0], f'{label} start')
        until = integer(bounds[1], f'{label} until')
        if until <= start:
            raise InputError(f'{label}: until must follow start')
        if until - start > MAX_RESERVATION_SPAN:
            raise InputError(f'{label}: reservation span exceeds allowed duration')
        return cls(start, until)

    @property
    def bounds(self):
        return [self.start, self.until]


@dataclass(frozen=True)
class ReservationSegment:
    """A slice of the booking governed by one immutable handbook release."""

    start: int
    until: int
    cursor: int
    generation: int

    def as_dict(self):
        return {'start': self.start, 'until': self.until,
                'cursor': self.cursor, 'generation': self.generation}


def slice_window(window, notices):
    """Split a reservation at every release that becomes effective inside it.

    The release timeline is the ordered list of publication/rollback notices.
    Intervals stay half-open, so a release activated exactly at a boundary owns
    the segment that begins on that boundary; two segments may touch but never
    overlap, matching the handbook's own [begin, until) convention.
    """
    boundaries = {window.start, window.until}
    active_cursor = 0
    active_generation = 0
    for notice in notices:
        opened = integer(notice['at'], 'notice time')
        cursor = integer(notice['cursor'], 'notice cursor', 1)
        generation = integer(notice['generation'], 'notice generation', 0)
        if opened <= window.start:
            if cursor > active_cursor:
                active_cursor, active_generation = cursor, generation
        elif opened < window.until:
            boundaries.add(opened)

    points = sorted(boundaries)
    segments = []
    cursor, generation = active_cursor, active_generation
    for left, right in zip(points, points[1:]):
        segments.append(ReservationSegment(left, right, cursor, generation))
        triggering = next((n for n in notices if integer(n['at'], 'at') == right), None)
        if triggering is not None:
            cursor = integer(triggering['cursor'], 'cursor', 1)
            generation = integer(triggering['generation'], 'generation', 0)
    return tuple(segments)


@dataclass(frozen=True)
class SegmentVerdict:
    """The decision reached for one segment against its own release."""

    start: int
    until: int
    cursor: int
    generation: int
    digest: str
    status: str
    reason: str
    items: tuple = ()

    @property
    def covered(self):
        return bool(self.items) and self.status == 'answer-with-current-procedure'

    def as_dict(self):
        return {'start': self.start, 'until': self.until, 'cursor': self.cursor,
                'generation': self.generation, 'edition_digest': self.digest,
                'status': self.status, 'reason': self.reason,
                'covered': self.covered, 'items': list(self.items)}
