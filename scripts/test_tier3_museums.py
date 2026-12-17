#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3순위 수집기(`fetch_extra_museums_tier3.py`) 검증 — 오프라인 27건.
fixtures/tier3/*.html 은 2026-12-17 실제 페이지에서 전시 항목이 있는 구간만 잘라 낸 것이라
네트워크 없이 돌아간다. `--live`를 붙이면 14곳 실제 접속·건수까지 확인한다(약 40초).

    python3 scripts/test_tier3_museums.py
    python3 scripts/test_tier3_museums.py --live
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import fetch_extra_museums_tier3 as t3                     # noqa: E402
from fetch_extra_museums_tier3 import (                     # noqa: E402
    FACILITY, TIER3_IDS, TIER3_SOURCES, _keep, _period, _pick_period,
    make_event, merge_tier3_duplicates,
)

FIX = os.path.join(_HERE, "fixtures", "tier3")
LIVE = "--live" in sys.argv


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class TestParsers(unittest.TestCase):
    """기관별 목록 파서 — 2026-12-17 페이지 실측값."""

    def test_craft(self):
        rows = t3.parse_craft(fixture("craft.html"))
        self.assertGreaterEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual(r["start"], "2026-12-16")
        self.assertEqual(r["end"], "2027-01-31")
        self.assertIn("공예동행@쇼윈도", r["title"])
        self.assertEqual(r["place"], "전시3동 1층 쇼윈도 갤러리")
        self.assertTrue(r["url"].endswith("/exhibit/plan/view/207"))

    def test_ulsan(self):
        rows = t3.parse_ulsan_list(fixture("ulsan_list.html"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], "MUSM_000000000001245")
        period, place, poster = t3.parse_ulsan_detail(fixture("ulsan_detail.html"))
        self.assertEqual(period, "2026-10-13 ~ 2027-01-03")
        self.assertIn("울산박물관 1층 기획전시실", place)
        self.assertIn("getImage.do", poster)

    def test_i815(self):
        rows = t3.parse_i815(fixture("i815.html"))
        self.assertGreaterEqual(len(rows), 3)
        first = rows[0]
        self.assertEqual((first["start"], first["end"]), ("2026-09-15", "2026-11-29"))
        self.assertIn("특별기확전시실", first["place"])
        self.assertIn("no=997397", first["url"])
        for r in rows:                                   # jsessionid 는 주소에서 뺀다
            self.assertNotIn("jsessionid", r["url"])

    def test_korea(self):
        rows = t3.parse_korea(fixture("korea.html"))
        self.assertGreaterEqual(len(rows), 5)
        self.assertEqual((rows[0]["start"], rows[0]["end"]), ("2026-10-06", "2026-11-18"))
        self.assertIn("변시지", rows[0]["title"])
        self.assertTrue(rows[0]["poster"].startswith("http://museum.korea.ac.kr/"))

    def test_kookmin(self):
        rows = t3.parse_kookmin(fixture("kookmin.html"))
        self.assertGreaterEqual(len(rows), 4)
        r = rows[0]
        self.assertEqual((r["start"], r["end"]), ("2026-12-17", "2027-03-12"))
        self.assertIn("성곡 아카이브", r["title"])        # <…>로 쓴 제목은 alt에서 온전히 가져온다
        self.assertEqual(r["status"], "현재전시")
        self.assertTrue(r["url"].endswith("/exhibition/planning/26?sc=447"))

    def test_snu(self):
        rows = t3.parse_snu(fixture("snu.html"))
        self.assertGreaterEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual(r["key"], "1050")
        self.assertEqual(r["title"], "낯선 유물, 낯익은 삶")
        self.assertEqual((r["start"], r["end"]), ("2025-09-23", "2025-12-31"))
        self.assertIn("인류민속실", r["place"])
        self.assertTrue(r["ended"])

    def test_yonsei(self):
        rows = t3.parse_yonsei(fixture("yonsei.html"))
        cur = [r for r in rows if r["start"] == "2026-11-10"]
        self.assertEqual(len(cur), 1)
        self.assertEqual(cur[0]["end"], "2027-03-31")     # 1차가 아니라 2차(현재) 회차
        self.assertIn("우리말, 한글, 연세얼", cur[0]["title"])
        self.assertIn("한글날", cur[0]["title"])
        self.assertEqual(cur[0]["place"], "박물관 1층 기획전시실")

    def test_hanyang(self):
        rows = t3.parse_hanyang(fixture("hanyang_list.html"))
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual((rows[0]["start"], rows[0]["end"]), ("2026-09-10", "2026-11-30"))
        self.assertIn("사물의 이동", rows[0]["title"])
        title, place, period = t3.parse_hanyang_detail(fixture("hanyang_detail.html"))
        self.assertEqual(title, "사물의 이동 Things in Motion")
        self.assertIn("기획전시실", place)
        self.assertEqual(_period(period), ("2026-09-10", "2026-11-30"))

    def test_bnue(self):
        rows = t3.parse_bnue(fixture("bnue.html"))
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["start"], rows[0]["end"]), ("2026-12-16", "2026-12-22"))
        self.assertEqual(rows[0]["place"], "제 1전시실")
        self.assertTrue(rows[0]["url"].endswith("/board/detail/exhibition01/28966"))

    def test_kangwon(self):
        rows = t3.parse_kangwon(fixture("kangwon.html"))
        self.assertGreaterEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual((r["start"], r["end"]), ("2026-07-20", "2026-09-23"))   # 끝 연도 생략 표기
        self.assertIn("K-Museum", r["title"])
        self.assertIn("cmd=view", r["url"])

    def test_ywmuseum(self):
        rows = t3.parse_ywmuseum(fixture("ywmuseum.html"))
        self.assertGreaterEqual(len(rows), 2)
        r = rows[0]                                     # 회차가 둘이면 현재(뒤) 회차를 쓴다
        self.assertEqual((r["start"], r["end"]), ("2022-09-20", "2022-10-14"))
        self.assertIn("조선시대 문인들", r["title"])

    def test_chungbuk(self):
        rows = t3.parse_chungbuk(fixture("chungbuk.html"))
        self.assertEqual(len(rows), 2)
        r = rows[0]
        self.assertEqual((r["start"], r["end"]), ("2026-11-26", "2026-12-15"))
        self.assertIn("筆墨淸香", r["title"])
        self.assertTrue(r["url"].endswith("/post/2267"))

    def test_gnu(self):
        rows = t3.parse_gnu(fixture("gnu.html"))
        self.assertGreaterEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual((r["start"], r["end"]), ("2025-11-11", "2026-02-27"))
        self.assertIn("돌과 흙", r["title"])
        self.assertEqual(r["key"], "4399422")
        self.assertIn("nttSn=4399422", r["url"])

    def test_kunsan(self):
        rows = t3.parse_kunsan(fixture("kunsan.html"))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["start"], r["end"]), ("2026-12-14", "2026-12-31"))
        self.assertIn("<굿즈 나왔습니다.>", r["title"])   # title 속성의 &lt;…&gt;를 되살린다
        self.assertEqual(r["place"], "국립군산대학교 미술관")
        self.assertIn("dataSid=1390847", r["url"])


class TestDateRules(unittest.TestCase):
    """기간 표기·창 필터."""

    def test_korean_month_day_tail(self):
        self.assertEqual(_period("2026년 9월 10일(목)~ 11월 30일(월)"),
                         ("2026-09-10", "2026-11-30"))

    def test_year_rollover(self):
        self.assertEqual(_period("2026. 12. 20. ~ 1. 5."), ("2026-12-20", "2027-01-05"))

    def test_multiple_ranges(self):
        self.assertEqual(_pick_period("2022.08.30 ~ 09.07, 2022.09.20 ~ 10.14"),
                         ("2022-09-20", "2022-10-14"))

    def test_keep_window(self):
        stats = {}
        far = make_event("craft", "x", "먼 전시", "서울공예박물관", "2099-01-01", "2099-02-01")
        old = make_event("craft", "y", "지난 전시", "서울공예박물관", "2020-01-01", "2020-02-01")
        self.assertFalse(_keep(far, 120, False, stats))
        self.assertFalse(_keep(old, 120, False, stats))


class TestSchema(unittest.TestCase):
    def test_fields_and_facility(self):
        ev = make_event("craft", "207", "제목", "서울공예박물관", "2026-12-16", "2027-01-31",
                        place="", url="https://x")
        self.assertEqual(ev["id"], "craft:207")
        self.assertEqual(ev["kind"], "전시")
        self.assertEqual(ev["facility_id"], "MB-0022")
        self.assertEqual(ev["sido"], "서울특별시")
        self.assertEqual(ev["place"], FACILITY["서울공예박물관"][2])   # 장소가 비면 주소로 채운다
        for key in ("title", "venue_name", "start_date", "end_date", "source", "source_label",
                    "verified", "fetched_at"):
            self.assertIn(key, ev)

    def test_every_venue_has_facility(self):
        for _sid, name, _url, _fn in TIER3_SOURCES:
            self.assertIn(name, FACILITY, name)
            self.assertTrue(FACILITY[name][0], name)

    def test_ids_do_not_collide(self):
        ids = [sid for sid, _n, _u, _f in TIER3_SOURCES]
        self.assertEqual(len(ids), len(set(ids)))
        try:
            from fetch_extra_museums_tier2 import TIER2_IDS
        except ImportError:                              # 2순위 모듈이 없으면 이 검사만 건너뛴다
            return
        self.assertFalse(TIER3_IDS & TIER2_IDS)
        self.assertFalse({"kopis", "culture", "cultureinfo", "seoul"} & TIER3_IDS)


class TestMerge(unittest.TestCase):
    def test_merge_keeps_official(self):
        official = make_event("craft", "207", "공예동행@쇼윈도 #7. Souvenirs: 장소의 기억들",
                              "서울공예박물관", "2026-12-16", "2027-01-31",
                              place="전시3동 1층 쇼윈도 갤러리")
        api = make_event("culture", "1234", "공예동행@쇼윈도 #7. Souvenirs",
                         "서울공예박물관", "2026-12-16", "2027-01-31", fee="무료")
        out, rep = merge_tier3_duplicates([official, api], verbose=False)
        self.assertEqual(len(out), 1)
        kept = out[0]
        self.assertEqual(kept["source"], "craft")        # 기관 공식 기록이 남는다
        self.assertEqual(kept["fee"], "무료")            # 사본의 빈 칸만 옮겨 담는다
        self.assertEqual(rep["count"], 1)

    def test_merge_guards_different_round(self):
        a = make_event("craft", "1", "한국근현대미술 I", "서울공예박물관", "2026-12-16", "2027-01-31")
        b = make_event("culture", "2", "한국근현대미술 II", "서울공예박물관", "2026-12-16", "2027-01-31")
        out, rep = merge_tier3_duplicates([a, b], verbose=False)
        self.assertEqual(len(out), 2)
        self.assertEqual(rep["count"], 0)


class TestRobustness(unittest.TestCase):
    def test_failure_returns_error_not_raise(self):
        import fetch_extra_museums_tier3 as mod
        orig = mod.fetch_text

        def boom(*_a, **_k):
            raise RuntimeError("연결 실패(시험)")

        mod.fetch_text = boom
        try:
            for fn in (mod.collect_craft, mod.collect_snu, mod.collect_kunsan):
                events, errors = fn(120, False)
                self.assertEqual(events, [])
                self.assertEqual(len(errors), 1)
                self.assertIn("실패", errors[0])
        finally:
            mod.fetch_text = orig

    def test_idempotent_ids(self):
        ids = [r["key"] for r in t3.parse_kookmin(fixture("kookmin.html"))]
        ids2 = [r["key"] for r in t3.parse_kookmin(fixture("kookmin.html"))]
        self.assertEqual(ids, ids2)
        self.assertEqual(len(ids), len(set(ids)))


@unittest.skipUnless(LIVE, "--live 일 때만 실제 접속")
class TestLive(unittest.TestCase):
    def test_live_collect(self):
        events, errors = t3.collect_all(days=120, verbose=False)
        print("\n  [실제 수집] %d건 · 오류 %d건" % (len(events), len(errors)))
        for e in errors:
            print("   ! " + e)
        self.assertGreaterEqual(len(events), 10)
        self.assertEqual(errors, [])
        for ev in events:
            self.assertRegex(ev["id"], r"^[a-z0-9]+:")
            self.assertRegex(ev["start_date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertRegex(ev["end_date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertLessEqual(ev["start_date"], ev["end_date"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
