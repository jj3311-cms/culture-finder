#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/archive_events.py 단위 테스트 — python3 -m unittest scripts/test_archive_events.py -v"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import archive_events as A  # noqa: E402


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dump(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def ev(eid, **kw):
    base = {"id": eid, "kind": "전시", "title": "제목 " + eid, "place": "장소", "sido": "서울특별시",
            "start_date": "2026-12-01", "end_date": "2026-12-31", "source": "mu", "url": "https://x/" + eid}
    base.update(kw)
    return base


class ArchiveTest(unittest.TestCase):
    def test_event_key_prefers_id(self):
        self.assertEqual(A.event_key(ev("a:1")), "a:1")
        self.assertEqual(A.event_key(ev("  a:1 ") ), "a:1")

    def test_event_key_fallback_without_id(self):
        e = {"title": " 공연  A ", "place": "극장", "start_date": "2026-12-01", "end_date": "2026-12-02"}
        self.assertEqual(A.event_key(e), "fallback:공연 A|극장|2026-12-01|2026-12-02")
        # 공백만 다른 같은 일정은 같은 키
        e2 = {"title": "공연  A", "place": "극장 ", "start_date": "2026-12-01", "end_date": "2026-12-02"}
        self.assertEqual(A.event_key(e), A.event_key(e2))

    def test_snapshot_date_kst(self):
        self.assertEqual(A.snapshot_date({"generated_at": "2026-12-25T09:15:28+09:00"}), "2026-12-25")
        # UTC 표기도 한국 날짜로 바꾼다 (00:15Z = 09:15 KST)
        self.assertEqual(A.snapshot_date({"generated_at": "2026-12-25T00:15:28+00:00"}), "2026-12-25")
        self.assertEqual(A.snapshot_date({"generated_at": "2026-12-25T16:00:00Z"}), "2026-12-26")
        self.assertEqual(A.snapshot_date({}, fallback="2026-12-10"), "2026-12-10")

    def test_merge_dedup_first_last_seen(self):
        state = A.empty_state()
        s1 = [ev("a:1"), ev("a:2"), ev("a:3", title="처음 제목")]
        r1 = A.merge_events(state, s1, "2026-12-10")
        self.assertEqual((r1["added"], r1["updated"]), (3, 0))
        self.assertEqual(len(state["events"]), 3)

        s2 = [ev("a:1"), ev("a:3", title="고친 제목", poster="https://p/1.jpg"), ev("a:4")]
        r2 = A.merge_events(state, s2, "2026-12-12")
        self.assertEqual((r2["added"], r2["updated"]), (1, 2))
        self.assertEqual(len(state["events"]), 4)                       # 중복 없음

        rec = state["events"]["a:3"]
        self.assertEqual(rec["first_seen"], "2026-12-10")
        self.assertEqual(rec["last_seen"], "2026-12-12")
        self.assertEqual(rec["seen_count"], 2)
        self.assertEqual(rec["title"], "고친 제목")                       # 최신 필드로 갱신
        self.assertEqual(rec["poster"], "https://p/1.jpg")
        # 두 번째 스냅샷에 없던 a:2 는 남아 있고 마지막 등장일은 첫 날
        self.assertEqual(state["events"]["a:2"]["last_seen"], "2026-12-10")
        # 스냅샷 간 중복 키 없음
        self.assertEqual(len(state["events"]), len({A.event_key(r) for r in state["events"].values()}))

    def test_merge_dates_not_in_order(self):
        state = A.empty_state()
        A.merge_events(state, [ev("x")], "2026-12-20")
        A.merge_events(state, [ev("x")], "2026-12-10")                  # 과거 스냅샷을 나중에 합쳐도
        rec = state["events"]["x"]
        self.assertEqual(rec["first_seen"], "2026-12-10")
        self.assertEqual(rec["last_seen"], "2026-12-20")

    def test_merge_fallback_key_for_records_without_id(self):
        state = A.empty_state()
        e1 = {"title": "가제 전시", "place": "국립진주박물관", "start_date": "2026-12-01", "end_date": "2027-01-31", "kind": "전시"}
        e2 = dict(e1, poster="https://p/2.jpg")
        A.merge_events(state, [e1], "2026-12-10")
        A.merge_events(state, [e2], "2026-12-11")
        self.assertEqual(len(state["events"]), 1)
        rec = list(state["events"].values())[0]
        self.assertEqual((rec["first_seen"], rec["last_seen"], rec["seen_count"]), ("2026-12-10", "2026-12-11", 2))
        self.assertEqual(rec["poster"], "https://p/2.jpg")

    def test_merge_skips_garbage(self):
        state = A.empty_state()
        r = A.merge_events(state, ["문자열", {}, {"title": "  "}, None, ev("ok:1")], "2026-12-10")
        self.assertEqual(r["added"], 1)
        self.assertEqual(r["skipped"], 4)

    def test_end_year_of(self):
        self.assertEqual(A.end_year_of(ev("a", end_date="2027-02-28")), "2027")
        self.assertEqual(A.end_year_of(ev("a", start_date="2026-05-01", end_date="")), "2026")
        self.assertEqual(A.end_year_of(ev("a", start_date="", end_date="")), "unknown")

    def test_write_archive_files_and_summary(self):
        state = A.empty_state()
        A.merge_events(state, [
            ev("e1", kind="전시", end_date="2026-12-31", sido="서울특별시"),
            ev("e2", kind="공연", end_date="2027-01-31", sido="부산광역시"),
            ev("e3", kind="공연", end_date="2026-12-15", sido="서울특별시"),
        ], "2026-12-10")
        A.merge_events(state, [ev("e2", kind="공연", end_date="2027-01-31", sido="부산광역시")], "2026-12-11")
        state["snapshots_merged"] = 2
        state["first_snapshot_date"] = "2026-12-10"
        state["last_snapshot_date"] = "2026-12-11"
        state["latest_cache_generated_at"] = "2026-12-11T06:00:00+09:00"

        with tempfile.TemporaryDirectory() as d:
            written, summary = A.write_archive(state, d, updated_at="2026-12-11T06:00:01+09:00")
            self.assertIn(A.ALL_FILE, written)
            self.assertIn("events_2026.json", written)
            self.assertIn("events_2027.json", written)
            self.assertIn(A.SUMMARY_FILE, written)

            all_doc = load(os.path.join(d, A.ALL_FILE))
            y26 = load(os.path.join(d, "events_2026.json"))
            y27 = load(os.path.join(d, "events_2027.json"))
            summ = load(os.path.join(d, A.SUMMARY_FILE))

            self.assertEqual(all_doc["totals"], {"events": 3, "exhibitions": 1, "performances": 2})
            self.assertEqual(len(all_doc["events"]), 3)
            self.assertEqual({r["id"] for r in all_doc["events"]}, {"e1", "e2", "e3"})
            for r in all_doc["events"]:
                self.assertIn("first_seen", r)
                self.assertIn("last_seen", r)
            self.assertEqual(len({A.event_key(r) for r in all_doc["events"]}), 3)
            self.assertEqual(y26["totals"]["events"], 2)
            self.assertEqual(y27["totals"]["events"], 1)
            self.assertEqual(y26["totals"]["events"] + y27["totals"]["events"], all_doc["totals"]["events"])   # 누락 0
            self.assertEqual(summ["totals"]["events"], 3)
            self.assertEqual(summ["by_sido"]["서울특별시"], 2)
            self.assertEqual(summ["by_sido"]["부산광역시"], 1)
            self.assertEqual(summ["by_kind"]["전시"], 1)
            self.assertEqual(summ["by_kind"]["공연"], 2)
            self.assertEqual(summ["by_end_year"]["2026"]["events"], 2)
            self.assertEqual(summ["by_start_year"]["2026"]["events"], 3)
            self.assertEqual(summ["totals"]["seen_once"], 2)
            self.assertEqual(summ["totals"]["seen_2_to_9"], 1)

            # 같은 상태를 다시 써도 바뀐 파일 없음
            written2, _ = A.write_archive(state, d, updated_at="2026-12-11T06:00:01+09:00")
            self.assertEqual(written2, [])

            # 다시 읽으면 같은 상태
            state2 = A.load_state(d)
            self.assertEqual(set(state2["events"]), set(state["events"]))
            self.assertEqual(state2["snapshots_merged"], 2)
            self.assertEqual(state2["events"]["e2"]["seen_count"], 2)

    def test_accumulate_from_cache_and_skip_same_snapshot(self):
        cache1 = {"generated_at": "2026-12-10T15:55:00+09:00",
                  "events": [ev("a:1"), ev("a:2", kind="공연")]}
        cache2 = {"generated_at": "2026-12-11T06:00:00+09:00",
                  "events": [ev("a:1"), ev("a:3", kind="공연")]}
        with tempfile.TemporaryDirectory() as d:
            cpath = os.path.join(d, "events_cache.json")
            adir = os.path.join(d, "archive")
            dump(cache1, cpath)
            r1 = A.accumulate(cpath, adir, quiet=True)
            self.assertEqual((r1["added"], r1["updated"], r1["total"]), (2, 0, 2))
            # 같은 스냅샷을 다시 돌리면 건너뜀(seen_count 부풀리지 않음)
            r_skip = A.accumulate(cpath, adir, quiet=True)
            self.assertTrue(r_skip["skipped"])
            self.assertEqual(A.load_state(adir)["events"]["a:1"]["seen_count"], 1)

            dump(cache2, cpath)
            r2 = A.accumulate(cpath, adir, quiet=True)
            self.assertEqual((r2["added"], r2["updated"], r2["total"]), (1, 1, 3))

            st = A.load_state(adir)
            self.assertEqual(st["events"]["a:1"]["first_seen"], "2026-12-10")
            self.assertEqual(st["events"]["a:1"]["last_seen"], "2026-12-11")
            self.assertEqual(st["events"]["a:2"]["last_seen"], "2026-12-10")   # 이번 스냅샷에 없어도 남음
            self.assertEqual(st["snapshots_merged"], 2)
            # 입력 2건이 모두 아카이브에 있음(누락 0)
            for e in cache2["events"]:
                self.assertIn(A.event_key(e), st["events"])

    def test_accumulate_rejects_empty_cache(self):
        with tempfile.TemporaryDirectory() as d:
            cpath = os.path.join(d, "events_cache.json")
            dump({"generated_at": "2026-12-10T15:55:00+09:00", "events": []}, cpath)
            with self.assertRaises(ValueError):
                A.accumulate(cpath, os.path.join(d, "archive"), quiet=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
