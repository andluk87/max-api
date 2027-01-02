"""Read-only, account-local activity for the private dashboard."""
from collections import Counter
from contextlib import closing
from datetime import datetime, time, timedelta
import sqlite3
from threading import Lock
from zoneinfo import ZoneInfo


ZONE = ZoneInfo('Asia/Anadyr')


def _day(stamp):
    return datetime.fromtimestamp(stamp, ZONE).date()


class Overview:
    def __init__(self, directory):
        self.directory = directory
        self._lock = Lock()
        self._cursor = 0
        self._incoming = Counter()

    def _read(self, filename):
        # This runs in FastAPI's worker pool, independent of the senders' connections.
        uri = (self.directory / filename).resolve().as_uri() + '?mode=ro'
        return closing(sqlite3.connect(uri, uri=True))

    def _inbox(self, today):
        # events is an append-only, deduplicated inbox. Parse new timestamp fields only.
        # Releasing the read lock between batches allows live messages to arrive.
        earliest = today - timedelta(days=29)
        floor = datetime.combine(earliest, time.min, ZONE).timestamp()
        end = datetime.combine(today + timedelta(days=1), time.min, ZONE).timestamp()
        with self._lock, self._read('events.sqlite') as db:
            last = db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0]
            if last < self._cursor:
                self._cursor = 0
                self._incoming.clear()
            for day in list(self._incoming):
                if day < earliest:
                    del self._incoming[day]
            while self._cursor < last:
                rows = db.execute("""
                    SELECT seq, CASE WHEN json_valid(payload) THEN CAST(COALESCE(
                        NULLIF(json_extract(payload,'$.time'), 0),
                        json_extract(payload,'$.timestamp')) AS REAL) END
                    FROM events WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT 1024
                """, (self._cursor, last)).fetchall()
                if not rows:
                    break
                for _, stamp in rows:
                    if stamp:
                        if stamp >= 1e12:
                            stamp /= 1000
                        if floor <= stamp < end:
                            self._incoming[_day(stamp)] += 1
                self._cursor = rows[-1][0]
            return self._incoming.copy()

    def snapshot(self, days, now=None):
        today = (now or datetime.now(ZONE)).astimezone(ZONE).date()
        first = today - timedelta(days=days - 1)
        bounds = (datetime.combine(first, time.min, ZONE).timestamp(),
                  datetime.combine(today + timedelta(days=1), time.min, ZONE).timestamp())
        counts = {}
        with self._read('campaigns.sqlite') as db:
            counts['saved'], counts['scheduled'] = db.execute("""
                SELECT COUNT(*), COUNT(next_run) FROM drafts
            """).fetchone()
            counts['favorites'] = db.execute('SELECT COUNT(*) FROM favorite_chats').fetchone()[0]
            counts['pending'] = db.execute("""
                SELECT COUNT(*) FROM deliveries WHERE state IN ('pending','sending')
            """).fetchone()[0]
            delivered = Counter(_day(stamp) for stamp, in db.execute("""
                SELECT updated FROM deliveries WHERE state='sent' AND updated>=? AND updated<?
            """, bounds))
        with self._read('relays.sqlite') as db:
            counts['relays'], counts['active_relays'] = db.execute("""
                SELECT COUNT(*), COUNT(*) FILTER (WHERE json_extract(body,'$.enabled')=1)
                FROM auto_rules
            """).fetchone()
            # A relay records creation, not completion time. Each destination is one job.
            forwarded = Counter(_day(stamp) for stamp, in db.execute("""
                SELECT created FROM auto_jobs WHERE state='sent' AND created>=? AND created<?
            """, bounds))
        activity = dict(delivered=delivered, forwarded=forwarded, incoming=self._inbox(today))
        series = []
        for i in range(days):
            day = first + timedelta(days=i)
            series.append({'date': day.isoformat(), **{key: values[day] for key, values in activity.items()}})
        totals = {key: sum(row[key] for row in series) for key in activity}
        return dict(timezone=ZONE.key, counts=counts, series=series, totals=totals)
