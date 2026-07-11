"""Detection of consecutive identical temperature readings."""

from dataclasses import dataclass
from typing import Iterable, List, Optional

from django.utils import timezone


@dataclass(frozen=True)
class FlatlineRun:
    """A detected run and the database rows selected by its cleanup policy."""

    location: str
    start_timestamp: timezone.datetime
    end_timestamp: timezone.datetime
    count: int
    temperature: float
    humidity: Optional[float]
    delete_ids: List[int]


def find_flatline_runs(
    records: Iterable[dict],
    *,
    min_run_length: int = 5,
    tolerance: float = 0.0,
    delete_full_runs: bool = False,
) -> List[FlatlineRun]:
    """Return flatline runs from records ordered by location and timestamp.

    Each record must contain ``id``, ``location_name``, ``timestamp``,
    ``temperature``, and ``humidity``. By default, the first reading in a run is
    retained and only its duplicates are included in ``delete_ids``.
    """
    if min_run_length < 2:
        raise ValueError("min_run_length must be at least 2")
    if tolerance < 0:
        raise ValueError("tolerance must be greater than or equal to 0")

    runs: List[FlatlineRun] = []
    current_run: List[dict] = []
    current_group = None

    for record in records:
        record_group = record.get("device_id", record["location_name"])
        if current_group != record_group:
            _finalize_run(current_run, runs, min_run_length, delete_full_runs)
            current_run = [record]
            current_group = record_group
        elif _is_same_reading(current_run[-1], record, tolerance):
            current_run.append(record)
        else:
            _finalize_run(current_run, runs, min_run_length, delete_full_runs)
            current_run = [record]

    _finalize_run(current_run, runs, min_run_length, delete_full_runs)
    return runs


def _finalize_run(
    records: List[dict],
    runs: List[FlatlineRun],
    min_run_length: int,
    delete_full_runs: bool,
) -> None:
    if len(records) < min_run_length:
        return

    delete_records = records if delete_full_runs else records[1:]
    runs.append(
        FlatlineRun(
            location=records[0]["location_name"],
            start_timestamp=records[0]["timestamp"],
            end_timestamp=records[-1]["timestamp"],
            count=len(records),
            temperature=records[0]["temperature"],
            humidity=records[0]["humidity"],
            delete_ids=[record["id"] for record in delete_records],
        )
    )


def _is_same_reading(previous: dict, current: dict, tolerance: float) -> bool:
    previous_humidity = previous["humidity"]
    current_humidity = current["humidity"]
    if previous_humidity is None or current_humidity is None:
        humidity_matches = previous_humidity is None and current_humidity is None
    else:
        humidity_matches = abs(previous_humidity - current_humidity) <= tolerance

    return (
        abs(previous["temperature"] - current["temperature"]) <= tolerance
        and humidity_matches
    )
