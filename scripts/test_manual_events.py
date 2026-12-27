#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""손으로 확인해 넣은 일정(scripts/manual_events.json · manual_events.py) 검증 — 오프라인.

    python3 scripts/test_manual_events.py

확인하는 것
  1) manual_events.json 을 수집 결과에 합치면 자동 수집분과 같은 필드로 들어간다(source=manual)
  2) 두 번 합쳐도 한 번만 들어간다(같은 id → 건너뜀)
  3) 종료일이 지난 항목(cutoff 이전)은 빠진다
  4) 자동 수집분에 같은 일정이 이미 있으면 넣지 않는다(API 에 뒤늦게 잡혀도 중복 없음)
  5) 잘못된 항목(시작>종료·잘못된 kind·빠진 값)은 errors 에 남기고 넣지 않는다
  6) 환경변수 CULTURE_MANUAL_EVENTS 로 다른 파일을 가리킬 수 있고, 파일이 없으면 그대로 통과한다
  7) fetch_culture_events.main() 이 실제로 합치고 sources[] 에 ‘manual’ 한 줄을 붙인다
  8) 저장소의 scripts/manual_events.json 은 형식이 맞고, culture_normalize.normalize() 를 지나도 그대로 남는다
"""
import datetime as dt
import importlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import manual_events as ME                                  # noqa: E402
from culture_normalize import normalize as normalize_events   # noqa: E402

PFX = ROOT.replace(os.sep, "/")


def _auto_event(i, **kw):
    e = {"id": "fake:%d" % i, "kind": "전시", "title": "가짜 전시 %d" % i,
         "venue_name": "가짜관 %d" % i, "facility_id": None, "sido": "서울특별시",
         "place": "제%d전시실" % i, "start_date": "2026-12-29", "end_date": "2027-01-05",
         "time_text": "", "fee": "무료", "url": "https://example.org/%d" % i,
         "source": "fake", "source_label": "가짜 출처", "verified": True,
         "fetched_at": "2026-12-27T09:00:00+09:00"}
    e.update(kw)
    return e


def _manual_event(**kw):
    e = {"id": "manual:테스트관:20261229-테스트전",
         "kind": "전시", "title": "테스트 전시", "venue_name": "테스트관",
         "facility_id": "MB-0001", "sido": "경상남도", "sigungu": "진주시", "place": "테스트관 제1전시실",
         "addr": "경남 진주시 내동면 칠봉산길 190",
         "start_date": "2026-12-29", "end_date": "2027-01-02", "time_text": "10:00-18:00",
         "fee": "무료", "url": "https://example.org/manual",
         "source": "manual", "source_label": "직접 확인", "verified": True,
         "fetched_at": "2026-12-27T21:30:00+09:00",
         "note": "테스트용 메모", "poster": "https://example.org/poster.jpg"}
    e.update(kw)
    return e


def _write(path, events):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema_version": "1.0", "events": events}, f, ensure_ascii=False)
    return path


class ManualMergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="culture-manual-")
        self.path = _write(os.path.join(self.tmp, "manual_events.json"), [_manual_event()])

    def tearDown(self):
        os.environ.pop(ME.ENV_PATH, None)

    def test_merge_adds_event_with_same_schema(self):
        auto = [_auto_event(1), _auto_event(2)]
        out, rep = ME.merge_manual_events(auto, path=self.path, cutoff="2026-12-13")
        self.assertEqual(len(rep["added"]), 1)
        self.assertEqual(rep["skipped"], [])
        self.assertEqual(rep["errors"], [])
        self.assertEqual(len(out), 3)
        self.assertEqual(len(auto), 2)                       # 원본은 그대로
        m = [e for e in out if e["source"] == "manual"][0]
        self.assertEqual(m["id"], "manual:테스트관:20261229-테스트전")
        self.assertEqual(m["source_label"], "직접 확인")
        self.assertEqual(m["fee"], "무료")
        self.assertIn("note", m)
        self.assertIn("poster", m)
        self.assertEqual(m["sigungu"], "진주시")                 # 시·군·구·주소도 그대로 싣는다
        self.assertEqual(m["addr"], "경남 진주시 내동면 칠봉산길 190")
        keys = [(e.get("start_date") or "", e.get("venue_name") or "", e.get("title") or "") for e in out]
        self.assertEqual(keys, sorted(keys))                 # fetch 와 같은 정렬

    def test_second_merge_is_skipped(self):
        out, _ = ME.merge_manual_events([_auto_event(1)], path=self.path)
        out2, rep2 = ME.merge_manual_events(out, path=self.path)
        self.assertEqual(rep2["added"], [])
        self.assertEqual(rep2["skipped"][0]["reason"], "같은 id 가 이미 있음")
        self.assertEqual(len(out2), len(out))

    def test_expired_is_skipped(self):
        out, rep = ME.merge_manual_events([_auto_event(1)], path=self.path, cutoff="2027-01-03")
        self.assertEqual(rep["added"], [])
        self.assertIn("종료일 지남", rep["skipped"][0]["reason"])
        self.assertEqual(len(out), 1)

    def test_duplicate_of_auto_collected_is_skipped(self):
        auto = [_auto_event(9, title="테스트 전시", venue_name="테스트관",
                            start_date="2026-12-29", end_date="2027-01-02")]
        out, rep = ME.merge_manual_events(auto, path=self.path)
        self.assertEqual(rep["added"], [])
        self.assertIn("자동 수집분에 같은 일정", rep["skipped"][0]["reason"])
        self.assertEqual(len(out), 1)

    def test_invalid_entries_go_to_errors(self):
        bad = [
            _manual_event(id="manual:1", start_date="2027-01-05", end_date="2026-12-29"),
            _manual_event(id="manual:2", kind="기타"),
            _manual_event(id="manual:3", start_date="2026/12/29"),
            _manual_event(id="manual:4", title=""),
        ]
        p = _write(os.path.join(self.tmp, "bad.json"), bad)
        out, rep = ME.merge_manual_events([_auto_event(1)], path=p)
        self.assertEqual(rep["added"], [])
        self.assertEqual(len(rep["errors"]), 4)
        self.assertEqual(len(out), 1)

    def test_env_override_and_missing_file(self):
        os.environ[ME.ENV_PATH] = os.path.join(self.tmp, "없는파일.json")
        out, rep = ME.merge_manual_events([_auto_event(1)])
        self.assertEqual(rep["total"], 0)
        self.assertEqual(len(out), 1)
        os.environ[ME.ENV_PATH] = self.path
        out, rep = ME.merge_manual_events([_auto_event(1)])
        self.assertEqual(len(rep["added"]), 1)

    def test_source_status_row(self):
        row = ME.source_status(1)
        self.assertEqual(row["id"], "manual")
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["count"], 1)


class RepoFileTest(unittest.TestCase):
    def test_repo_manual_events_json_is_valid(self):
        items = ME.load_manual_events(ME.DEFAULT_PATH)
        self.assertGreaterEqual(len(items), 1)
        for it in items:
            self.assertEqual(it.get("source"), "manual")
            self.assertIn(it.get("kind"), ("전시", "공연"))
            for k in ("id", "title", "venue_name", "start_date", "end_date", "url", "source_label"):
                self.assertTrue(it.get(k), "%s: %s 비었음" % (it.get("id"), k))
            self.assertLessEqual(it["start_date"], it["end_date"])
        out, rep = ME.merge_manual_events([], cutoff="2000-01-01")
        self.assertEqual(len(rep["added"]), len(items))
        for it in items:                                       # 시·군·구·주소(진주 검색·상세 주소 줄)
            self.assertTrue(it.get("sigungu"), "%s: sigungu 비었음" % it.get("id"))
            self.assertTrue(it.get("addr"), "%s: addr 비었음" % it.get("id"))
        ng = [e for e in ME.load_manual_events(ME.DEFAULT_PATH) if e["id"].startswith("manual:남가람박물관:")]
        self.assertEqual(len(ng), 1)
        self.assertIn("진주", ng[0]["sigungu"])
        self.assertIn("진주", ng[0]["addr"])
        kept, stats = normalize_events(out)                   # 임베더/수집기 공통 정규화를 지나도
        self.assertEqual(len(kept), len(out))                 # 그대로 남는다
        self.assertEqual(stats["date_dropped"], 0)


class FetchIntegrationTest(unittest.TestCase):
    """fetch_culture_events.main() 이 manual_events.json 을 실제로 합치는지."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="culture-manual-fetch-")
        self.manual = _write(os.path.join(self.tmp, "manual_events.json"), [_manual_event()])
        os.environ["CULTURE_SECOND_PASS"] = "0"
        os.environ["CULTURE_MANUAL_EVENTS"] = self.manual
        self.FC = importlib.import_module("fetch_culture_events")
        self.FC.SECOND_PASS = False
        self.FC.reset_host_guard()

    def tearDown(self):
        os.environ.pop(ME.ENV_PATH, None)
        os.environ.pop("CULTURE_SECOND_PASS", None)

    def test_main_merges_manual_and_adds_source_row(self):
        def collector(days, verbose=True):
            return [_auto_event(1), _auto_event(2)], []
        out = os.path.join(self.tmp, "cache.json")
        old_sources, old_argv = self.FC.SOURCES, sys.argv
        self.FC.SOURCES = [("fake", "가짜 출처", "https://example.org", collector)]
        sys.argv = ["fetch_culture_events.py", "--out", out, "--days", "120"]
        try:
            code = self.FC.main()
        finally:
            self.FC.SOURCES, sys.argv = old_sources, old_argv
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as f:
            cache = json.load(f)
        ids = [e["id"] for e in cache["events"]]
        self.assertIn("manual:테스트관:20261229-테스트전", ids)
        self.assertEqual(cache["totals"]["events"], 3)
        self.assertEqual(cache["manual_fix"]["added"][0]["id"], "manual:테스트관:20261229-테스트전")
        manual_rows = [s for s in cache["sources"] if s["id"] == "manual"]
        self.assertEqual(len(manual_rows), 1)
        self.assertEqual(manual_rows[0]["count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
