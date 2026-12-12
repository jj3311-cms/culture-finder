#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
2순위 전시관 파서(`fetch_extra_museums_tier2.py`) 검증 스크립트
==============================================================
표준 라이브러리만 쓴다(unittest). 외부 설치는 없다.

    python3 test_tier2_museums.py            # 오프라인 검증(저장해 둔 HTML 조각 사용)
    python3 test_tier2_museums.py --live     # 실제 10곳에 접속해 수집·URL 200까지 검증

검증 항목
  P-1~P-10  기관별 파서: 제목·기간(yyyy-mm-dd)·상세 URL·포스터 URL 추출
  D-1~D-3   기간 표기 6종 파싱(요일 표기·끝 연도 생략·해 넘김·종료일 없음)
  C-1~C-6   수집 함수: 스키마 필수 필드 · N+1 요청 수 · 실패 시 예외 대신 오류 반환 ·
            두 번 돌려도 같은 id(멱등) · 기간 창 처리 · 상설 처리
  S-1~S-3   check_event(날짜 형식·역전), verify_urls(HTTP 200 판정), find_overlaps(중복 보고)
  I-1       `fetch_extra_museums.py`와 공통 함수(norm_date·make_event) 결과 동일성
  L-1       (--live) 10곳 실제 수집 건수 + 모든 상세·포스터 URL HTTP 200
"""

import argparse
import importlib.util
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
LIVE = "--live" in sys.argv


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


T2 = load("fetch_extra_museums_tier2", "fetch_extra_museums_tier2.py")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8", errors="replace") as f:
        return f.read()


def fake_fetch(table):
    """URL 조각 → 본문 매핑. 매핑에 없으면 AssertionError(예상 밖 요청 감지)."""
    calls = []

    def _f(url, timeout=25, retries=2):
        calls.append(url)
        for key, value in table.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError("예상하지 못한 URL: %s" % url)

    _f.calls = calls
    return _f


class Base(unittest.TestCase):
    def setUp(self):
        self._sleep = T2.time.sleep
        T2.time.sleep = lambda *a, **k: None
        self._fetch = T2.fetch_text

    def tearDown(self):
        T2.time.sleep = self._sleep
        T2.fetch_text = self._fetch


# ── P. 기관별 파서 ─────────────────────────────────────────────
class TestParsers(Base):
    def test_p1_ilmin(self):
        rows = T2.parse_ilmin(fixture("ilmin.html"))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["title"], "《마나》")
        self.assertEqual((r["start"], r["end"]), ("2026-11-25", "2027-01-24"))  # (Wed)/(Sun) 제거
        self.assertTrue(r["url"].startswith("https://ilmin.org/exhibition/"))
        self.assertTrue(r["poster"].startswith("https://ilmin.org/wp-content/"))

    def test_p2_artsonje_list_and_detail(self):
        rows = T2.parse_artsonje_list(fixture("artsonje_list.html"))
        self.assertEqual(len(rows), 3)                           # 현재 전시 3건
        self.assertTrue(all(r["url"].startswith("https://artsonje.org/exhibition/") for r in rows))
        self.assertTrue(all(r["title"] for r in rows))
        d = T2.parse_artsonje_detail(fixture("artsonje_detail.html"))
        self.assertEqual(d["title"], "고이즈미 메이로: 불, 어느 아카이브")
        self.assertEqual((d["start"], d["end"]), ("2026-10-27", "2026-12-27"))  # 끝 연도 생략
        self.assertEqual(d["place"], "아트선재센터 스페이스2")

    def test_p3_arko(self):
        rows = T2.parse_arko(fixture("arko.html"))
        self.assertGreaterEqual(len(rows), 2)
        cur = [r for r in rows if "ARKO LEAP" in r["title"]]
        self.assertTrue(cur)
        r = cur[0]
        self.assertEqual((r["start"], r["end"]), ("2026-11-05", "2027-02-14"))
        self.assertTrue(r["url"].startswith("https://www.arko.or.kr/artcenter/board/view/"))
        self.assertIn("cid=", r["url"])
        self.assertTrue(r["poster"].startswith("https://www.arko.or.kr/artcenter/cwsattach/"))
        self.assertEqual(r["fee"], "무료")
        self.assertIn("아르코미술관", r["place"])

    def test_p4_mow(self):
        rows = T2.parse_mow(fixture("mow.html"))
        self.assertGreaterEqual(len(rows), 2)
        cur = [r for r in rows if "훈맹정음" in r["title"]]
        self.assertTrue(cur)
        r = cur[0]
        self.assertNotIn("[진행전시]", r["title"])               # 상태 라벨은 제목에서 분리
        self.assertEqual(r["status"], "진행전시")
        self.assertEqual((r["start"], r["end"]), ("2026-10-07", "2027-02-14"))
        self.assertIn("mngNo=", r["url"])
        self.assertTrue(r["poster"].startswith("https://"))

    def test_p5_aviation(self):
        rows = T2.parse_aviation(fixture("aviation.html"))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertIn("마지막 비행", r["title"])
        self.assertEqual((r["start"], r["end"]), ("2026-08-11", "2027-07-31"))  # 2026.8.11.~2027.7.31.
        self.assertIn("seq=2062", r["url"])
        self.assertTrue(r["poster"].startswith("https://www.aviation.or.kr/upload/board/"))

    def test_p6_nfm(self):
        rows = T2.parse_nfm(fixture("nfm.html"), "국립민속박물관")
        self.assertEqual(len(rows), 2)
        r = [x for x in rows if "함께해" in x["title"]][0]
        self.assertEqual((r["start"], r["end"]), ("2026-12-08", "2027-03-01"))  # 3줄로 쪼개진 기간
        self.assertEqual(r["place"], "국립민속박물관 기획전시실 2")            # '장소 : ' 제거
        self.assertTrue(r["poster"].startswith("https://www.nfm.go.kr/site/home/upload/"))
        self.assertEqual(r["venue"], "국립민속박물관")

    def test_p7_soma(self):
        rows = T2.parse_soma(fixture("soma.html"))
        self.assertGreaterEqual(len(rows), 2)
        r = [x for x in rows if x["title"] == "기념에서 풍경으로"][0]
        self.assertEqual((r["start"], r["end"]), ("2026-10-17", "2027-02-14"))
        self.assertEqual(r["gallery"], "1관")
        self.assertIn("/dspy/display/", r["url"])
        self.assertTrue(r["poster"].startswith("https://soma.kspo.or.kr/manage/upload_files/"))

    def test_p8_njp(self):
        rows = T2.parse_njp(fixture("njp.html"))
        self.assertEqual(len(rows), 3)
        r = [x for x in rows if "하지민" in x["title"]][0]
        self.assertEqual((r["start"], r["end"]), ("2026-11-12", "2027-03-19"))  # — 구분자
        self.assertTrue(r["url"].startswith("https://njp.ggcf.kr/exhibitions/"))
        self.assertTrue(r["poster"].startswith("https://njp.ggcf.kr/storage/upload/"))

    def test_p9_gmoma_permanent(self):
        rows = T2.parse_gmoma(fixture("gmoma.html"))
        self.assertEqual(len(rows), 2)
        r = [x for x in rows if "사랑노동" in x["title"]][0]
        self.assertEqual((r["start"], r["end"]), ("2026-10-29", "2027-02-14"))
        perm = [x for x in rows if "상설" in x["title"]][0]
        self.assertIsNone(T2.parse_period("2023. 09. 15. —")[1])              # 종료일 없음
        self.assertTrue(perm["permanent"])                                    # 상설 표시
        self.assertIsNone(perm["end"])

    def test_p10_whanki(self):
        rows = T2.parse_whanki_list(fixture("whanki_list.html"))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["title"] for r in rows))
        d = T2.parse_whanki_detail(fixture("whanki_detail.html"))
        self.assertEqual((d["start"], d["end"]), ("2026-07-24", "2026-12-31"))


# ── D. 기간 표기 ───────────────────────────────────────────────
class TestPeriod(unittest.TestCase):
    def test_d1_formats(self):
        cases = {
            "2026-10-16 ~ 2026-12-06": ("2026-10-16", "2026-12-06"),
            "2026.11.25.(Wed) — 2027.1.24.(Sun)": ("2026-11-25", "2027-01-24"),
            "2026. 10. 27. – 12. 27.": ("2026-10-27", "2026-12-27"),
            "2026.8.11.~2027.7.31.": ("2026-08-11", "2027-07-31"),
            "2026. 11. 12.—2027. 3. 19.": ("2026-11-12", "2027-03-19"),
            "2026.10.07.(수) ~ 2027.02.14.(일)": ("2026-10-07", "2027-02-14"),
            "기간 : 2026-12-08 - 2027-03-01": ("2026-12-08", "2027-03-01"),
            "2026. 07. 24 - 2026. 12. 31": ("2026-07-24", "2026-12-31"),
        }
        for text, want in cases.items():
            self.assertEqual(T2.parse_period(text), want, text)

    def test_d2_year_rollover(self):
        # 끝 연도가 생략된 12월 → 1월은 다음 해로 본다
        self.assertEqual(T2.parse_period("2026. 12. 20. – 1. 5."), ("2026-12-20", "2027-01-05"))

    def test_d3_missing(self):
        self.assertEqual(T2.parse_period("2023. 09. 15. —"), ("2023-09-15", None))
        self.assertEqual(T2.parse_period(""), (None, None))
        self.assertEqual(T2.parse_period("기간 미정"), (None, None))


# ── C. 수집 함수 ───────────────────────────────────────────────
class TestCollect(Base):
    def test_c1_schema(self):
        T2.fetch_text = fake_fetch({"ilmin.org": fixture("ilmin.html")})
        events, errors = T2.collect_ilmin(days=120, verbose=False)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 1)
        e = events[0]
        need = ("id", "kind", "title", "venue_name", "facility_id", "sido", "place",
                "start_date", "end_date", "url", "source", "source_label", "verified",
                "fetched_at")
        for k in need:
            self.assertIn(k, e)
        self.assertEqual(e["id"], "ilmin:exhibition-2026_mana")
        self.assertEqual(e["facility_id"], "MA-0029")            # 1,500곳 DB 연결
        self.assertEqual(e["sido"], "서울특별시")
        self.assertEqual(e["kind"], "전시")
        self.assertEqual(T2.check_event(e), [])

    def test_c2_artsonje_n_plus_one(self):
        f = fake_fetch({"exhibition-program": fixture("artsonje_list.html"),
                        "artsonje.org/exhibition/": fixture("artsonje_detail.html")})
        T2.fetch_text = f
        events, errors = T2.collect_artsonje(days=120, verbose=False)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 3)
        self.assertEqual(len(f.calls), 1 + 3)                     # 목록 1 + 상세 3
        e = events[0]
        self.assertEqual(e["start_date"], "2026-10-27")
        self.assertEqual(e["place"], "아트선재센터 스페이스2")
        self.assertIn("현재 전시", e["note"])

    def test_c3_failure_returns_error(self):
        T2.fetch_text = fake_fetch({"ilmin.org": RuntimeError("boom")})
        events, errors = T2.collect_ilmin(days=120, verbose=False)
        self.assertEqual(events, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("일민", errors[0])                          # 예외를 올리지 않는다

    def test_c4_idempotent(self):
        T2.fetch_text = fake_fetch({"gmoma": fixture("gmoma.html")})
        a, _ = T2.collect_gmoma(days=120, verbose=False)
        b, _ = T2.collect_gmoma(days=120, verbose=False)
        self.assertEqual([x["id"] for x in a], [x["id"] for x in b])
        self.assertEqual(len({x["id"] for x in a}), len(a))       # 기관 내 id 중복 없음

    def test_c4b_permanent_policy(self):
        T2.fetch_text = fake_fetch({"gmoma": fixture("gmoma.html")})
        default, _ = T2.collect_gmoma(days=120, verbose=False)     # 기본: 상설 제외
        self.assertEqual(len(default), 1)
        kept, _ = T2.collect_gmoma(days=120, verbose=False, keep_permanent=True)
        self.assertEqual(len(kept), 2)
        perm = [e for e in kept if "상설" in e["title"]][0]
        self.assertEqual(perm["end_date"], "2099-12-31")           # 화면 상한으로 눌러 담음
        self.assertIn("상설", perm["note"])

    def test_c5_window(self):
        stats = {}
        ended = {"start_date": "2020-01-01", "end_date": "2020-02-01"}
        far = {"start_date": "2099-01-01", "end_date": "2099-02-01"}
        self.assertFalse(T2._keep(ended, 120, False, stats))
        self.assertFalse(T2._keep(far, 120, False, stats))
        self.assertEqual(stats["dropped_ended"], 1)
        self.assertEqual(stats["dropped_far_future"], 1)

    def test_c6_nfm_two_pages(self):
        f = fake_fetch({"planExhibitionGbn=HOME": fixture("nfm.html"),
                        "planExhibitionGbn=PAJU": fixture("nfm.html")})
        T2.fetch_text = f
        events, errors = T2.collect_nfm(days=120, verbose=False)
        self.assertEqual(errors, [])
        self.assertEqual(len(f.calls), 2)
        venues = {e["venue_name"] for e in events}
        self.assertEqual(venues, {"국립민속박물관", "국립민속박물관 파주관"})
        # 파주관은 총람에 부속시설로만 있어 facility_id를 붙이지 않는다(주소 오배치 방지)
        self.assertIsNone([e for e in events if e["venue_name"].endswith("파주관")][0]["facility_id"])


# ── S. 검증 도구 ───────────────────────────────────────────────
class TestSelfCheck(Base):
    def test_s1_check_event(self):
        bad = {"id": "x:1", "title": "t", "venue_name": "v", "source": "x",
               "start_date": "2026-12-01", "end_date": "2026-11-01",
               "url": "http://a", "poster": "http://b"}
        p = T2.check_event(bad)
        self.assertTrue(any("역전" in x for x in p))
        self.assertTrue(any("https" in x for x in p))
        fmt = dict(bad, start_date="2026.12.01", end_date="2026-12-31",
                   url="https://a", poster="https://b")
        self.assertTrue(any("start_date 형식" in x for x in T2.check_event(fmt)))
        ok = dict(bad, start_date="2026-11-01", end_date="2026-12-01",
                  url="https://a", poster="https://b")
        self.assertEqual(T2.check_event(ok), [])

    def test_s2_verify_urls(self):
        orig = T2.http_status
        T2.http_status = lambda url, timeout=20: 200 if "ok" in url else 404
        try:
            rep = T2.verify_urls([{"id": "a", "url": "https://ok/1", "poster": "https://ok/2"},
                                  {"id": "b", "url": "https://bad/1", "poster": "https://ok/2"}],
                                 verbose=False)
        finally:
            T2.http_status = orig
        self.assertEqual(rep["checked"], 4)                       # 상세·포스터 4쌍
        self.assertEqual(rep["unique"], 3)                        # 같은 URL은 한 번만 요청
        self.assertEqual(rep["ok"], 3)
        self.assertEqual(rep["bad"], 1)

    def test_s3_find_overlaps(self):
        new = [{"id": "soma:239", "title": "기념에서 풍경으로", "venue_name": "소마미술관",
                "start_date": "2026-10-17", "end_date": "2027-02-14", "kind": "전시"}]
        old = [{"id": "seoul:x", "title": "한불수교 140주년 [기념에서 풍경으로 From Monument to Landscape]",
                "venue_name": "소마미술관", "start_date": "2026-10-17", "end_date": "2027-02-14",
                "kind": "전시"},
               {"id": "other:1", "title": "전혀 다른 전시", "venue_name": "소마미술관",
                "start_date": "2026-10-17", "end_date": "2027-02-14", "kind": "전시"}]
        ov = T2.find_overlaps(new, old)
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0]["existing"], "seoul:x")


# ── I. 1순위 모듈과의 호환성 ───────────────────────────────────
class TestIntegration(unittest.TestCase):
    def test_i1_shared_helpers(self):
        """fetch_extra_museums.py와 norm_date·make_event 결과가 같아야 통합이 안전하다."""
        cands = (os.path.join(HERE, "fetch_extra_museums.py"),
                 os.path.join(HERE, "..", "파이프라인_보완_초안", "fetch_extra_museums.py"))
        path = next((p for p in cands if os.path.isfile(p)), None)
        if not path:
            self.skipTest("1순위 모듈(fetch_extra_museums.py)이 같은 폴더에 없음")
        spec = importlib.util.spec_from_file_location("fem", path)
        A = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(A)
        for v in ("2026-09-01", "2026.9.1", "2027-01-26T00:00:00", "2026. 10. 07.(수)",
                  "1753-01-01", "9999-12-31", "", None, "기간 미정"):
            self.assertEqual(T2.norm_date(v), A.norm_date(v), repr(v))
        for s, e in (("1753-01-01", "9999-12-31"), ("2026-01-01", "2027-01-01")):
            self.assertEqual(T2.is_sentinel(s, e), A.is_sentinel(s, e))
        kw = dict(place="전시실", url="https://x/1", poster="https://x/p.jpg", note="예정")
        # FACILITY(시설 연결표)는 모듈마다 다르므로, 두 표에 없는 기관명으로 구조를 비교한다
        a = T2.make_event("ilmin", "k", "제목", "비교용없는관", "2026-11-25", "2027-01-24", **kw)
        b = A.make_event("ilmin", "k", "제목", "비교용없는관", "2026-11-25", "2027-01-24", **kw)
        a.pop("fetched_at"), b.pop("fetched_at")
        self.assertEqual(a, b)
        self.assertEqual(list(a.keys()), list(b.keys()))          # 필드 순서까지 동일
        for name in ("일민미술관", "아트선재센터", "아르코미술관", "국립세계문자박물관",
                     "국립항공박물관", "국립민속박물관", "소마미술관", "백남준아트센터",
                     "경기도미술관", "환기미술관"):
            fid, sido, addr = T2.FACILITY[name]
            self.assertRegex(fid, r"^(MB|MA)-\d{4}$", name)      # 총람 ID 형식
            self.assertTrue(sido and addr, name)


# ── M. 2순위 중복 정리(파이프라인 dedupe 앞단) ──────────────
def _mk(source, sid, title, venue, start, end, **kw):
    """테스트용 레코드 — 파이프라인 스키마와 같은 필드."""
    ev = {"id": "%s:%s" % (source, sid), "kind": "전시", "title": title,
          "venue_name": venue, "facility_id": None, "sido": "", "place": "",
          "start_date": start, "end_date": end, "time_text": "", "fee": "",
          "url": "https://official.example/1", "source": source, "source_label": source,
          "verified": True, "fetched_at": "2026-12-12T10:00:00+09:00",
          "poster": "https://official.example/p.jpg"}
    ev.update(kw)
    return ev


class TestTier2Merge(unittest.TestCase):
    """merge_tier2_duplicates: 공식 기록 유지 + API 사본은 빈 칸만 남기고 제거."""

    def test_m1_fills_blank_fields_and_drops_copy(self):
        new = _mk("soma", "239", "기념에서 풍경으로", "소마미술관", "2026-10-17", "2027-02-14",
                  place="소마미술관 1관 1~5전시실")
        old = _mk("cultureinfo", "400692", "[소마미술관] 기념에서 풍경으로", "소마미술관 1관",
                  "2026-10-17", "2027-02-14", fee="성인 5,000원", place="",
                  url="https://soma.kspo.or.kr/main")
        out, rep = T2.merge_tier2_duplicates([new, old], verbose=False)
        self.assertEqual(len(out), 1)
        kept = out[0]
        self.assertEqual(kept["id"], "soma:239")                 # 공식 기록 유지
        self.assertEqual(kept["fee"], "성인 5,000원")              # 빈 칸은 API 사본으로 채움
        self.assertEqual(kept["place"], "소마미술관 1관 1~5전시실")  # 기존 값은 덮지 않음
        self.assertEqual(kept["url"], "https://official.example/1")  # 공식 URL 유지
        self.assertEqual(kept["source"], "soma")
        self.assertEqual(rep["count"], 1)
        self.assertEqual(rep["removed"], ["cultureinfo:400692"])

    def test_m2_venue_alias_hangeul_museum(self):
        # 국립세계문자박물관 「훈맹정음 100주년」은 주관 3곳 중 한글박물관이 자기 이름으로도 올린다
        new = _mk("mow", "35", "점에서 세상으로 : 훈맹정음 100주년", "국립세계문자박물관",
                  "2026-10-07", "2027-02-14", facility_id="MB-0190")
        old = _mk("culture", "국립한글박물관:679", "점에서 세상으로 : 훈맹정음 100주년",
                  "국립한글박물관", "2026-10-07", "2027-02-14", fee="무료")
        out, rep = T2.merge_tier2_duplicates([new, old], verbose=False)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["venue_name"], "국립세계문자박물관")   # 공식 상세의 장소
        self.assertEqual(out[0]["fee"], "무료")
        self.assertEqual(rep["count"], 1)

    def test_m3_numbered_series_not_merged(self):
        new = _mk("whanki", "h2", "환기미술관 하이라이트 II", "환기미술관",
                  "2026-07-24", "2026-12-31")
        old = _mk("cultureinfo", "111", "환기미술관 하이라이트 I", "환기미술관",
                  "2026-07-24", "2026-12-31")
        self.assertEqual(T2.find_overlaps([new], [old]), [])        # 회차만 다른 다른 전시
        out, rep = T2.merge_tier2_duplicates([new, old], verbose=False)
        self.assertEqual(len(out), 2)
        self.assertEqual(rep["count"], 0)

    def test_m4_existing_absorbed_once(self):
        a = _mk("soma", "a", "군락: 여섯 개의 뜰", "소마미술관", "2026-10-09", "2027-05-30")
        b = _mk("soma", "b", "군락: 여섯 개의 뜰", "소마미술관 2관",
                "2026-10-09", "2027-05-30")
        old = _mk("seoul", "x", "[소마미술관] 군락: 여섯 개의 뜰", "소마미술관",
                  "2026-10-09", "2027-05-30", fee="무료")
        out, rep = T2.merge_tier2_duplicates([a, b, old], verbose=False)
        self.assertEqual(rep["count"], 1)                          # 한 사본은 한 번만 홉수
        self.assertEqual(sum(1 for e in out if e.get("fee") == "무료"), 1)
        self.assertEqual(len(out), 2)

    def test_m4b_main_and_paju_not_same_venue(self):
        # 국립민속박물관 본관(서울)과 파주관(경기)은 이름이 포함되지만 다른 곳이다
        self.assertFalse(T2._same_venue_name("국립민속박물관", "국립민속박물관 파주관"))
        self.assertTrue(T2._same_venue_name("소마미술관", "소마미술관 1관"))
        self.assertFalse(T2._same_venue_name("", "소마미술관"))       # 빈 이름은 어디에도 안 맞음

    def test_m5_no_tier2_is_noop(self):
        evs = [_mk("seoul", "x", "어떤 전시", "모처", "2026-12-05", "2026-12-31"),
               _mk("cultureinfo", "y", "어떤 전시", "모처", "2026-12-05", "2026-12-31")]
        out, rep = T2.merge_tier2_duplicates(evs, verbose=False)
        self.assertEqual(out, evs)
        self.assertEqual(rep, {"pairs": [], "count": 0, "removed": []})

    def test_m6_pipeline_dedupe_leaves_one(self):
        """merge → dedupe() 순서로 돌리면 같은 전시가 화면에 하나만 남고,
        소마미술관의 다른 전시(238/239/240)는 서로 합쳐지지 않는다."""
        path = os.path.join(HERE, "fetch_culture_events.py")
        if not os.path.isfile(path):
            self.skipTest("fetch_culture_events.py가 없음")
        F = load("fetch_culture_events", "fetch_culture_events.py")
        new = [_mk("soma", "238", "조각이 꿈+틀", "소마미술관", "2025-09-26", "2027-02-14",
                   facility_id="MA-0022"),
               _mk("soma", "239", "기념에서 풍경으로", "소마미술관", "2026-10-17", "2027-02-14",
                   facility_id="MA-0022"),
               _mk("soma", "240", "군락: 여섯 개의 뜰", "소마미술관", "2026-10-09", "2027-05-30",
                   facility_id="MA-0022")]
        old = [_mk("cultureinfo", "372673", "[소마미술관] 조각이 꿈+틀(상설전)", "소마미술관 2관",
                   "2026-04-17", "2027-02-14", fee="유료 3,000~5,000원"),
               _mk("seoul", "s1", "한불수교 140주년 [기념에서 풍경으로]", "소마미술관",
                   "2026-10-17", "2027-02-14"),
               _mk("cultureinfo", "400692", "[소마미술관] 기념에서 풍경으로", "소마미술관 1관",
                   "2026-10-17", "2027-02-14", fee="성인 5,000원")]
        merged, rep = T2.merge_tier2_duplicates(new + old, verbose=False)
        out = F.dedupe(merged)
        ids = sorted(e["id"] for e in out)
        self.assertEqual(ids, ["soma:238", "soma:239", "soma:240"], ids)
        self.assertEqual(rep["count"], 3)


# ── L. 라이브 ─────────────────────────────────────────────────
@unittest.skipUnless(LIVE, "--live 일 때만 실행")
class TestLive(unittest.TestCase):
    def test_l1_collect_all_and_urls(self):
        events, errors = T2.collect_all(days=120, verbose=True)
        print("\n[실제 수집] %d건 · 기관 %d곳 · 오류 %d건"
              % (len(events), len({e["source"] for e in events}), len(errors)))
        by = {}
        for e in events:
            by[e["source"]] = by.get(e["source"], 0) + 1
        for sid, name, _u, _f in T2.TIER2_SOURCES:
            print("   %-9s %-16s %d건" % (sid, name, by.get(sid, 0)))
        self.assertEqual(errors, [])
        self.assertGreaterEqual(len(events), 10)
        for e in events:                                          # 날짜 정규화·필드
            self.assertEqual(T2.check_event(e), [], e["id"])
            self.assertRegex(e["start_date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertRegex(e["end_date"], r"^\d{4}-\d{2}-\d{2}$")
        rep = T2.verify_urls(events, verbose=True)                 # 상세·포스터 HTTP 200
        print("[URL 검증] 확인 %(checked)d건 · 200 %(ok)d건 · 실패 %(bad)d건" % rep)
        self.assertEqual(rep["bad"], 0, [r for r in rep["rows"] if r["status"] != 200])


def main():
    argv = [a for a in sys.argv[1:] if a != "--live"]
    unittest.main(argv=[sys.argv[0]] + argv, exit=False, verbosity=2)


if __name__ == "__main__":
    main()
