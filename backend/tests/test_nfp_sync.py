from datetime import UTC, date, datetime

import pytest


@pytest.mark.parametrize(
    ("today", "first"),
    [
        (date(2026, 11, 26), date(2026, 10, 26)),
        (date(2026, 3, 31), date(2026, 2, 28)),
        (date(2024, 3, 31), date(2024, 2, 29)),
        (date(2026, 1, 1), date(2025, 12, 1)),
    ],
)
def test_calendar_month_window_includes_both_boundaries(today, first):
    from app.nfp_sync import window_days

    days = window_days(today)
    assert days[0] == today
    assert days[-1] == first
    assert len(days) == (today - first).days + 1


def test_next_daily_run_uses_configured_timezone_and_never_repeats_same_instant():
    from app.nfp_sync import next_daily

    now = datetime(2026, 11, 26, 6, tzinfo=UTC)
    assert next_daily(now, "America/Manaus", "02:00") == datetime(
        2026, 11, 27, 6, tzinfo=UTC
    )
    assert next_daily(now, "America/Sao_Paulo", "04:00") == datetime(
        2026, 11, 26, 7, tzinfo=UTC
    )


def test_repeated_dst_hour_never_schedules_an_instant_already_in_the_past():
    from app.nfp_sync import next_daily

    assert next_daily(
        datetime(2026, 11, 1, 6, 15, tzinfo=UTC), "America/New_York", "01:30"
    ) == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)


def test_skipped_dst_hour_normalizes_forward_instead_of_skipping_a_day():
    from app.nfp_sync import next_daily

    assert next_daily(
        datetime(2026, 3, 8, 7, tzinfo=UTC), "America/New_York", "02:30"
    ) == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("zone", "hour"),
    [
        ("../../etc/passwd", "02:00"),
        ("No/Such_Zone", "02:00"),
        ("America/Manaus", "25:00"),
        ("America/Manaus", "2:00"),
    ],
)
def test_schedule_rejects_invalid_zone_and_hour(zone, hour):
    from app.nfp_sync import ScheduleInput

    with pytest.raises(ValueError):
        ScheduleInput(enabled=True, timezone=zone, daily_time=hour)
