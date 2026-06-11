"""
Script that computes how many hours was spent in a regex-specified "work" category for each day in a given month.

Also saves the matching work-events to a JSON file (for auditing purposes).
"""

import argparse
import calendar
import json
import logging
import os
import re
import socket
import sys
from datetime import datetime, time, timedelta
from typing import Dict, List, Tuple

import aw_client
from aw_client import queries
from aw_core import Event
from aw_transform import flood
from tabulate import tabulate

OUTPUT_HTML = os.environ.get("OUTPUT_HTML", "").lower() == "true"

td1d = timedelta(days=1)
day_offset = timedelta(hours=4)


def _pretty_timedelta(td: timedelta) -> str:
    s = str(td)
    s = re.sub(r"^(0+[:]?)+", "", s)
    s = s.rjust(len(str(td)), " ")
    s = re.sub(r"[.]\d+", "", s)
    return s


assert _pretty_timedelta(timedelta(seconds=120)) == "   2:00"
assert _pretty_timedelta(timedelta(hours=9, minutes=5)) == "9:05:00"


def generous_approx(events: List[dict], max_break: float) -> timedelta:
    """
    Returns a generous approximation of worked time by including non-categorized time when shorter than a specific duration

    max_break: Max time (in seconds) to flood when there's an empty slot between events
    """
    events_e: List[Event] = [Event(**e) for e in events]
    return sum(
        map(lambda e: e.duration, flood(events_e, max_break)),
        timedelta(),
    )


def query(regex: str, timeperiods, hostname: str):
    print("Querying events...")
    print(f"  Day offset: {day_offset}")
    print("")

    categories: List[Tuple[List[str], Dict]] = [
        (
            ["Work"],
            {
                "type": "regex",
                "regex": regex,
                "ignore_case": True,
            },
        )
    ]

    aw = aw_client.ActivityWatchClient(client_name="working_hours")

    canonicalQuery = queries.canonicalEvents(
        queries.DesktopQueryParams(
            bid_window=f"aw-watcher-window_{hostname}",
            bid_afk=f"aw-watcher-afk_{hostname}",
            classes=categories,
            filter_classes=[["Work"]],
        )
    )
    query = f"""
    {canonicalQuery}
    duration = sum_durations(events);
    RETURN = {{"events": events, "duration": duration}};
    """

    res = aw.query(query, timeperiods)

    return res


class _Tee:
    """Duplicates writes to multiple streams (like the tee command)."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            s.write(data)

    def flush(self):
        for s in self.streams:
            s.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regex", help="regex matching 'Work' category events")
    parser.add_argument("hostname", nargs="?", default=socket.gethostname())
    parser.add_argument(
        "--month",
        help="month to compute, as YYYY-MM (default: last month)",
    )
    parser.add_argument(
        "--label",
        help="machine label for the output filename (default: 'mac' on macOS, else hostname)",
    )
    args = parser.parse_args()

    regex = args.regex
    hostname = args.hostname

    if args.month:
        year, month = map(int, args.month.split("-"))
    else:
        # default to last month, since that's usually what we want shortly after month end
        last_month = datetime.now().replace(day=1) - td1d
        year, month = last_month.year, last_month.month

    today = datetime(year, month, 1).astimezone()
    last_day = calendar.monthrange(year, month)[1]
    end = datetime(year, month, last_day).astimezone()

    #timeperiods is every day from start to end inclusive
    timeperiods = [(today + i * td1d, today + (i + 1) * td1d) for i in range((end - today).days + 1)]

    label = args.label or ("mac" if sys.platform == "darwin" else hostname.split(".")[0].lower())
    mon = today.strftime("%b").lower()
    fn_base = f"working_hours_events_{mon}-1_{mon}-{last_day}_{year}-{label}"

    # tee all report output to the matching .txt file
    with open(fn_base + ".txt", "w") as f_txt:
        sys.stdout = _Tee(sys.__stdout__, f_txt)
        try:
            print(f"Using regex: {regex}")
            print(f"Using hostname: {hostname}")

            res = query(regex, timeperiods, hostname)

            for break_time in [0, 10* 60]:
                _print(timeperiods, res, break_time, {"regex": regex})
        finally:
            sys.stdout = sys.__stdout__

    print(f"Saved report to {fn_base}.txt")

    fn = fn_base + ".json"
    with open(fn, "w") as f:
        print(f"Saving to {fn}...")
        json.dump(res, f, indent=2)


def _print(timeperiods, res, break_time, params: dict):
    print("Using:")
    print(f"  break_time={break_time}")
    print("\n".join(f"  {key}={val}" for key, val in params.items()))
    print(
        tabulate(
            [
                [
                    start.date(),
                    # Without flooding:
                    # _pretty_timedelta(timedelta(seconds=res[i]["duration"])),
                    # With flooding:
                    _pretty_timedelta(generous_approx(res[i]["events"], break_time)),
                    len(res[i]["events"]),
                ]
                for i, (start, stop) in enumerate(timeperiods)
            ],
            headers=["Date", "Duration", "Events"],
            colalign=(
                "left",
                "right",
            ),
            tablefmt="html" if OUTPUT_HTML else "simple",
        )
    )

    total = sum(
        (generous_approx(res[i]["events"], break_time) for i in range(len(timeperiods))),
        timedelta(),
    )
    print(f"Total: {total} ({total.total_seconds() / 3600:.1f}h)")
    print("")


if __name__ == "__main__":
    # ignore log warnings in aw_transform
    logging.getLogger("aw_transform").setLevel(logging.ERROR)

    main()
