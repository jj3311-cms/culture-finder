#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""파이프라인 보완 모듈 검증 — fetch_extra_museums·dedup_national_museums 통합 확인.

표준 라이브러리(unittest)만 쓴다. 실제 API를 부르지 않는 오프라인 시험이 기본이고,
`--live`를 주면 호암·대림/디뮤지엄·뮤지엄산을 실제로 한 번 불러 본다.

    python3 scripts/test_pipeline_fix.py           # 오프라인 21건
    python3 scripts/test_pipeline_fix.py --live    # 실제 API 3곳 확인 포함(22건)
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dedup_national_museums as DN          # noqa: E402
import fetch_extra_museums as FX             # noqa: E402
import fetch_culture_events as FC            # noqa: E402

REQUIRED = ("id", "kind", "title", "venue_name", "start_date", "end_date",
            "source", "source_label", "url", "fetched_at")
LIVE = "--live" in sys.argv                 # 실제 API 시험은 --live를 줄 때만 돈다


def ev(**kw):
    """검증용 최소 레코드."""
    base = {"id": "culture:x:1", "kind": "전시", "title": "제목", "venue_name": "국립대구박물관",
            "facility_id": None, "sido": "대구광역시", "place": "기획전시실",
            "start_date": "2026-11-24", "end_date": "2027-03-07", "time_text": "", "fee": "무료",
            "url": "https://daegu.museum.go.kr/x", "source": "culture",
            "source_label": "문화공공데이터광장 전시정보(12개 기관)",
            "verified": True, "fetched_at": "2026-12-12T05:00:00+09:00"}
    base.update(kw)
    return base


# ── 모듈 A: 인증키 불필요 JSON 수집기 ─────────────────────────────
class ExtraMuseumsTest(unittest.TestCase):
    def setUp(self):
        self._orig = FX.fetch_json

    def tearDown(self):
        FX.fetch_json = self._orig

    def test_hoam_permanent_gaje_and_scheduled(self):
        FX.fetch_json = lambda url, **kw: {"total": 3, "list": [
            {"title": "분청사기(가제)", "startDate": "2027-03-16", "endDate": "2027-06-13",
             "location": "전시실 1", "image": "a.jpg", "exhibitionSeq": 102, "state": 2},
            {"title": "이우환 <실렌티움(묵시암)>", "startDate": "1753-01-01",
             "endDate": "9999-12-31", "location": "", "image": "", "exhibitionSeq": 1, "state": 1},
            {"title": "지난 전시", "startDate": "2024-01-02", "endDate": "2024-02-03",
             "location": "", "image": "", "exhibitionSeq": 2, "state": 1},
        ]}
        events, errors = FX.collect_hoam(120)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 1)                       # 상설·지난 전시 제외
        e = events[0]
        self.assertEqual(e["title"], "분청사기")                 # (가제)는 떼고 note에 남긴다
        self.assertIn("가제", e["note"])
        self.assertIn("예정", e["note"])
        self.assertEqual(e["venue_name"], "호암미술관")
        self.assertEqual(e["facility_id"], "MB-0381")
        self.assertEqual(e["url"], "https://www.leeumhoam.org/hoam/exhibition/102")
        self.assertTrue(e["poster"].startswith("https://www.leeumhoam.org/upload/exhibition/"))
        for k in REQUIRED:
            self.assertTrue(e.get(k) not in (None, "", []), "필수 필드 비었음: %s" % k)

    def test_daelim_three_halls_and_missing_facility(self):
        FX.fetch_json = lambda url, **kw: {"resultCode": "10", "data": {"data": [
            {"prgIdx": "P1", "prgNm": "DCF COLLECTION", "prgPlcVal": "대림미술관",
             "prgStartDt": "2026-10-30", "prgEndDt": "2027-05-30", "prgPlcCd": "PG00702"},
            {"prgIdx": "P2", "prgNm": "PUBLIC ART SPACE: 김환기", "prgPlcVal": "D PUBLIC PROJECT",
             "prgStartDt": "2026-11-10", "prgEndDt": "2027-05-30"},
            {"prgIdx": "P3", "prgNm": "취향가옥 3", "prgPlcVal": "디뮤지엄",
             "prgStartDt": "2026-12-19", "prgEndDt": "2027-06-27"},
        ]}}
        events, errors = FX.collect_daelim(120)
        self.assertEqual(errors, [])
        self.assertEqual([e["venue_name"] for e in events],
                         ["대림미술관", "D PUBLIC PROJECT", "디뮤지엄"])
        self.assertEqual(events[0]["facility_id"], "MA-0012")   # 총람에 있는 관은 ID 연결
        for e in events[1:]:                                    # 없는 관은 facility_id 없이
            self.assertIsNone(e["facility_id"])
            self.assertEqual(e["sido"], "서울특별시")
            self.assertTrue(e["place"].startswith("서울특별시 성동구"))
        self.assertIn("예정", events[2].get("note", ""))
        self.assertEqual(events[0]["id"], "daelim:P1")

    def test_museumsan_empty_is_not_error(self):
        FX.fetch_json = lambda url, **kw: {"code": 200, "data": {"content": [], "page": {}}}
        events, errors = FX.collect_museumsan(120)
        self.assertEqual((events, errors), ([], []))

    def test_failure_returns_error_not_exception(self):
        def boom(url, **kw):
            raise OSError("network down")
        FX.fetch_json = boom
        for fn in (FX.collect_hoam, FX.collect_daelim, FX.collect_museumsan):
            events, errors = fn(120, False)
            self.assertEqual(events, [])
            self.assertTrue(errors and "실패" in errors[0])

    def test_collect_all_combines(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            if "leeumhoam" in url:
                return {"list": [{"title": "T1", "startDate": "2026-12-01",
                                  "endDate": "2027-01-31", "exhibitionSeq": 9, "state": 1}]}
            if "daelimmuseum" in url:
                return {"resultCode": "10", "data": {"data": [
                    {"prgIdx": "P1", "prgNm": "T2", "prgPlcVal": "대림미술관",
                     "prgStartDt": "2026-12-01", "prgEndDt": "2027-01-31"}]}}
            return {"code": 200, "data": {"content": []}}
        FX.fetch_json = fake
        events, errors = FX.collect_all(120, False)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 2)
        self.assertEqual({e["source"] for e in events}, {"hoam", "daelim"})

    def test_source_ids_and_signature(self):
        ids = [s[0] for s in FX.EXTRA_SOURCES]
        self.assertEqual(ids, ["hoam", "daelim", "museumsan"])
        for sid, name, url, fn in FX.EXTRA_SOURCES:
            self.assertTrue(callable(fn))
            self.assertTrue(url.startswith("https://"))
            # 기존 출처 수집기와 같은 호출 모양(fn(days, verbose) -> (events, errors))
            self.assertTrue(callable(fn))


# ── 모듈 B: 지방 국립박물관 보정 ──────────────────────────────────
class NationalMuseumFixTest(unittest.TestCase):
    def test_merge_gaje_with_formal_same_period(self):
        events = [
            ev(id="culture:국립대구박물관:149", title="보존과학자가 들려주는 고대 나무 이야기",
               start_date="2026-11-03", end_date="2027-10-04"),
            ev(id="culture:국립대구박물관:142", title="고대 유물에 담긴 나무이야기(가제)",
               start_date="2026-11-03", end_date="2027-10-04", poster="https://x/p.jpg"),
        ]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["title"], "보존과학자가 들려주는 고대 나무 이야기")
        self.assertEqual(out[0]["merged_from"], ["culture:국립대구박물관:142"])
        self.assertIn("중복 정리", out[0]["note"])
        self.assertEqual(out[0]["poster"], "https://x/p.jpg")     # 빈 칸은 사본에서 채운다
        self.assertEqual(report["counts"]["merged_pairs"], 1)

    def test_no_merge_between_exhibition_and_performance(self):
        events = [
            ev(id="a", title="달구벌의 지배자", kind="전시"),
            ev(id="b", title="달구벌의 지배자", kind="공연"),
        ]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual(len(out), 2)
        self.assertEqual(report["counts"]["merged_pairs"], 0)

    def test_no_merge_when_periods_differ(self):
        events = [
            ev(id="a", title="강원의 고대", start_date="2026-01-01", end_date="2026-06-30"),
            ev(id="b", title="강원의 통일신라", start_date="2027-02-02", end_date="2027-12-31"),
        ]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual(len(out), 2)
        self.assertEqual(report["counts"]["merged_pairs"], 0)

    def test_buyeo_date_fix(self):
        events = [ev(id="culture:국립부여박물관:2604070001", title="상설전시실 재개관",
                     venue_name="국립부여박물관", start_date="2026-12-15", end_date="2026-12-15",
                     url="https://buyeo.museum.go.kr/x")]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual((out[0]["start_date"], out[0]["end_date"]), ("2027-01-26", "2027-12-31"))
        self.assertIn("종료일 미정", out[0]["note"])
        self.assertEqual(report["counts"]["date_fixed"], 1)

    def test_iksan_end_date_fix(self):
        events = [ev(id="iksan", title="제석사 백제왕실 사찰을 밝히다", venue_name="국립익산박물관",
                     start_date="2026-11-10", end_date="2027-02-07", url="https://iksan.museum.go.kr/x")]
        out, _ = DN.fix_national_museum_events(events)
        self.assertEqual(out[0]["end_date"], "2027-02-09")
        self.assertEqual(out[0]["title"], "명명백백 제석사, 백제왕실 사찰을 밝히다")

    def test_daegu_dalgu_beol_title(self):
        events = [ev(id="culture:국립대구박물관:148", title="달구벌達句伐, 이어진 터전, 펼쳐진 세계",
                     start_date="2026-11-24", end_date="2027-03-07")]
        out, _ = DN.fix_national_museum_events(events)
        self.assertEqual(out[0]["title"], "달구벌(達句伐): 이어진 터전, 펼쳐진 세계")
        # 같은 관의 다른 전시(가제)가 같은 규칙에 걸려 제목이 바뀌면 안 된다.
        other = ev(id="culture:국립대구박물관:143", title="고대 왕국의 풍경 - 달구벌의 지배자(가제)",
                   start_date="2025-01-01", end_date="2025-02-01")
        out2, _ = DN.fix_national_museum_events([other])
        self.assertEqual(out2[0]["title"], "고대 왕국의 풍경 - 달구벌의 지배자")

    def test_start_after_end_swapped(self):
        events = [ev(id="x", title="테스트전", start_date="2027-02-01", end_date="2026-12-01")]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual((out[0]["start_date"], out[0]["end_date"]), ("2026-12-01", "2027-02-01"))
        self.assertEqual(report["counts"]["date_fixed"], 1)

    def test_museum_found_by_url_host(self):
        events = [ev(id="culture:국립중앙박물관:3460498", title="안녕, 마한! 우리 마을 이야기",
                     venue_name="국립중앙박물관", sido="서울특별시", facility_id="MB-0001",
                     url="https://naju.museum.go.kr/prog/x", start_date="2026-03-27",
                     end_date="2029-12-31")]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual(out[0]["venue_name"], "국립나주박물관")
        self.assertEqual(out[0]["sido"], "전남광주통합특별시")
        self.assertEqual(out[0]["facility_id"], "MB-0645")
        self.assertEqual(report["counts"]["venue_fixed"], 1)

    def test_fresh_api_pair_merges_with_correct_region(self):
        """새로 수집한 상태 그대로(주최 기관 사본은 '국립중앙박물관 + 서울특별시') 와도 합쳐지는지."""
        host_copy = ev(id="culture:국립중앙박물관:3548268", title="가야의 무역항, 창원 현동(가제)",
                      venue_name="국립중앙박물관", sido="서울특별시", facility_id="MB-0001",
                      url="https://gimhae.museum.go.kr/kr/html/sub02/020201.html?mode=V",
                      start_date="2026-09-19", end_date="2027-02-14")
        site_copy = ev(id="culture:국립김해박물관:183", title="창원 현동 사람들 이야기 : 가야, 바다, 무덤",
                       venue_name="국립김해박물관", sido="경상남도",
                       url="https://gimhae.museum.go.kr/kr/html/sub02/020201.html?mode=V",
                       start_date="2026-09-18", end_date="2027-02-14")
        out, report = DN.fix_national_museum_events([host_copy, site_copy])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["venue_name"], "국립김해박물관")
        self.assertEqual(out[0]["sido"], "경상남도")
        self.assertEqual(out[0]["facility_id"], "MB-0786")
        self.assertEqual(report["counts"]["merged_pairs"], 1)

    def test_other_venues_untouched(self):
        events = [
            ev(id="kopis:PF1", kind="공연", title="달구벌 토백이", venue_name="대덕문화전당",
               sido="대구광역시", start_date="2026-12-12", end_date="2026-12-12",
               url="https://www.kopis.or.kr/por/db/x"),
            ev(id="nmk:1", title="분청사기·백자실 주제전시", venue_name="국립중앙박물관",
               sido="서울특별시", start_date="2026-06-23", end_date="2027-01-31",
               url="https://www.museum.go.kr/x"),
        ]
        out, report = DN.fix_national_museum_events(events)
        self.assertEqual([e["venue_name"] for e in out], ["대덕문화전당", "국립중앙박물관"])
        self.assertEqual(out[0]["title"], "달구벌 토백이")

    def test_idempotent_same_order(self):
        events = [
            ev(id="a", title="상설전시실 재개관", venue_name="국립부여박물관",
               start_date="2026-12-15", end_date="2026-12-15", url="https://buyeo.museum.go.kr/x"),
            ev(id="k", title="공연", kind="공연", venue_name="어딘가"),
            ev(id="b", title="보존과학자가 들려주는 고대 나무 이야기",
               start_date="2026-11-03", end_date="2027-10-04"),
            ev(id="c", title="고대 유물에 담긴 나무이야기(가제)",
               start_date="2026-11-03", end_date="2027-10-04"),
        ]
        once, _ = DN.fix_national_museum_events(events)
        twice, report2 = DN.fix_national_museum_events(once)
        self.assertEqual(once, twice)                       # 내용·순서가 모두 같아야 한다
        self.assertEqual(report2["counts"]["merged_pairs"], 0)
        self.assertIsNot(events[0], once[0])                # 입력을 바꾸지 않는다
        self.assertEqual(events[0]["start_date"], "2026-12-15")

    def test_supplements_off_by_default(self):
        out, report = DN.fix_national_museum_events([])
        self.assertEqual(out, [])
        out2, report2 = DN.fix_national_museum_events([], apply_supplements=True)
        titles = [e["title"] for e in out2]
        self.assertIn("[테마전] 백성을 위한 기록", titles)
        self.assertEqual(report2["counts"]["supplemented"], 1)
        self.assertEqual(out2[0]["id"], "official:jeonju-theme-2026-record")


# ── 통합: 기존 수집기·정규화와 함께 도는지 ───────────────────────
class IntegrationTest(unittest.TestCase):
    def test_sources_order_and_shape(self):
        ids = [s[0] for s in FC.SOURCES]
        self.assertEqual(len(ids), len(set(ids)))                   # 출처 id 중복 없음
        for sid in ("hoam", "daelim", "museumsan"):
            self.assertIn(sid, ids)
        # 공식 사이트 수집기가 정부 API보다 앞(같은 전시는 공식 기록이 남는다)
        self.assertLess(ids.index("hoam"), ids.index("culture"))
        self.assertLess(ids.index("daelim"), ids.index("kopis"))
        self.assertTrue(callable(FC.fix_national_museum_events))

    def test_dedupe_and_normalize_still_run(self):
        events = [
            ev(id="culture:국립대구박물관:148", title="달구벌(達句伐): 이어진 터전, 펼쳐진 세계",
               start_date="2026-11-24", end_date="2027-03-07"),
            ev(id="daelim:P1", title="DCF COLLECTION", venue_name="대림미술관",
               facility_id="MA-0012", sido="서울특별시", start_date="2026-10-30",
               end_date="2027-05-30", source="daelim"),
        ]
        fixed, _ = DN.fix_national_museum_events(events)
        deduped = FC.dedupe(fixed)
        normalized, stats = FC.normalize_events(deduped)
        self.assertEqual(len(normalized), 2)
        self.assertEqual(stats["date_dropped"], 0)

    @unittest.skipUnless(os.path.isfile(os.path.join(ROOT, "events_cache.json")),
                         "events_cache.json 없음")
    def test_repo_cache_pipeline(self):
        """실제 캐시 사본으로 전 구간(보정 → dedupe → 정규화)을 오류 없이 통과하는지."""
        with open(os.path.join(ROOT, "events_cache.json"), encoding="utf-8") as f:
            events = json.load(f)["events"]
        fixed, report = DN.fix_national_museum_events(events)
        c = report["counts"]
        self.assertLessEqual(c["output"], c["input"])
        self.assertGreaterEqual(c["national_museum_rows_in"], c["national_museum_rows_out"])
        cleaned = FC.dedupe(fixed)
        cleaned, _ = FC.normalize_events(cleaned)
        self.assertGreater(len(cleaned), 1000)
        left = [e for e in cleaned
                if DN.museum_of(e) and DN.has_gaje(e.get("title"))]
        self.assertEqual(left, [])                     # 13곳에 (가제) 제목이 남지 않는다
        for e in cleaned:
            for k in ("id", "kind", "title", "start_date", "end_date"):
                self.assertTrue(e.get(k), "필드 비었음: %s / %s" % (k, e.get("id")))


# ── --live: 실제 API 3곳 ─────────────────────────────────────────
class LiveTest(unittest.TestCase):
    @unittest.skipUnless(LIVE, "실제 API 시험은 --live로 실행")
    def test_live_three_sources(self):
        events, errors = FX.collect_all(days=120, verbose=False)
        self.assertEqual(errors, [], "실제 API 오류: %s" % errors)
        for e in events:
            for k in REQUIRED:
                self.assertTrue(e.get(k) not in (None, "", []), "필수 필드 비었음: %s" % k)
            self.assertTrue(e["start_date"] <= e["end_date"])
            self.assertTrue(e["id"].split(":")[0] in ("hoam", "daelim", "museumsan"))
        print("  [실제 API] " + " · ".join(
            "%s %d건" % (sid, sum(1 for e in events if e["source"] == sid))
            for sid in ("hoam", "daelim", "museumsan")))


if __name__ == "__main__":
    sys.argv = [a for a in sys.argv if a != "--live"]
    result = unittest.main(argv=sys.argv[:1], exit=False, verbosity=2)
    sys.exit(0 if result.result.wasSuccessful() else 1)
