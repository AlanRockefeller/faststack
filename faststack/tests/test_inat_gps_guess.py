"""Guessing where GPS-less photos were taken from the day's other fixes."""

from datetime import datetime

from faststack.inat import gps_guess as g


def _at(hh, mm=0, day=1):
    return datetime(2026, 11, day, hh, mm)


def test_between_two_fixes_is_interpolated_by_time():
    fixes = [
        g.Fix(_at(10), 45.0000, -122.0000, "A.ORF"),
        g.Fix(_at(11), 45.0040, -122.0000, "B.ORF"),  # ~445 m north
    ]
    guess = g.guess_location(_at(10, 15), fixes)
    assert abs(guess.lat - 45.0010) < 1e-6 and guess.lon == -122.0
    # 10 m + 0.3 m/s * 900 s from the nearer fix + a quarter of the 445 m.
    assert guess.accuracy_m == 400
    assert guess.confident
    assert "A.ORF" in guess.explanation and "B.ORF" in guess.explanation


def test_far_apart_fixes_widen_the_guess_between_them():
    fixes = [
        g.Fix(_at(10), 45.000, -122.0, "A.ORF"),
        g.Fix(_at(10, 40), 45.027, -122.0, "B.ORF"),  # 3 km: walkable in 40 min
    ]
    guess = g.guess_location(_at(10, 20), fixes)
    assert guess.accuracy_m > 1500 and not guess.confident


def test_one_side_only_uses_that_fix_less_precisely_with_time():
    fixes = [g.Fix(_at(9), 45.0, -122.0, "A.ORF")]
    near = g.guess_location(_at(9, 10), fixes)
    far = g.guess_location(_at(12), fixes)
    assert (near.lat, near.lon) == (45.0, -122.0)
    assert near.confident and near.accuracy_m < far.accuracy_m
    assert not far.confident  # three hours away


def test_fixes_far_apart_mean_a_drive_and_no_midpoint():
    fixes = [
        g.Fix(_at(10), 45.0, -122.0, "A.ORF"),
        g.Fix(_at(10, 40), 45.5, -122.0, "B.ORF"),  # 55 km in 40 min
    ]
    guess = g.guess_location(_at(10, 10), fixes)
    assert (guess.lat, guess.lon) == (45.0, -122.0)  # the nearer one
    assert not guess.confident
    assert guess.explanation.startswith("Travelled")


def test_other_days_and_distant_hours_are_not_used():
    fixes = [
        g.Fix(_at(10, day=2), 45.0, -122.0, "next day"),
        g.Fix(_at(1), 45.0, -122.0, "too early"),
    ]
    assert g.guess_location(_at(10), fixes) is None


def test_middle_time():
    assert g.middle_time([_at(10), _at(11), _at(10, 30)]) == _at(10, 30)
    assert g.middle_time([]) is None
