#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""교차출처 중복 제거(scripts/dedupe_events.py · fetch_culture_events.py 연결) 검증 — 오프라인.

    python3 scripts/test_dedupe_events.py

확인하는 것
  1) 같은 장소·같은 기간·같은 분류(kind)에서 출처가 다른 같은 작품을 한 건으로 병합한다
     (대표 우선순위: 기관 공식 > KOPIS > 서울 > cultureinfo > 기타)
  2) 대표 건의 빈 칸(fee·note·poster 등)만 다른 출처 값으로 채우고, 이미 있는 값은 덮어쓰지 않는다
  3) 같은 장소·같은 날이라도 다른 작품(다른 연주자 등)은 합치지 않는다
  4) 기간이 다르면 합치지 않는다
  5) 같은 출처끼리는 엄격한 조건(세 토큰 영어 겹침·핵심 제목 완전 일치·토큰 집합 완전 일치)만 병합한다
  6) 병합 근거는 also_in(교차출처) · merged_from(같은 출처)로 남고, 최상위 키·순서는 그대로다
  7) totals 와 adjustments(dedupe_clusters·dedupe_removed)가 갱신되고, 두 번 돌려도 더 줄지 않는다(멱등)
  8) fetch_culture_events.main() 이 캐시를 만든 뒤 dedupe_events 를 실제로 거친다
  9) 저장소의 manual_events.json(남가람박물관) 일정은 dedupe 후에도 남는다
"""
import copy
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

import dedupe_events as D                                     # noqa: E402

PFX = ROOT.replace(os.sep, "/")


def _ev(i, source="kopis", title="테스트 공연", venue="롯데콘서트홀", kind="공연",
        start="2027-01-09", end="2027-01-09", **kw):
    e = {"id": "%s:%d" % (source, i), "kind": kind, "title": title, "venue_name": venue,
         "facility_id": None, "sido": "서울특별시", "place": "", "start_date": start,
         "end_date": end, "time_text": "", "fee": "", "url": "", "note": "",
         "source": source, "source_label": source + " 라벨", "verified": True,
         "fetched_at": "2026-12-27T09:00:00+09:00"}
    e.update(kw)
    return e


def _cache(events, **adj):
    a = {"base_total": 100, "dedupe_clusters": 16, "dedupe_removed": 16}
    a.update(adj)
    return {
        "schema_version": "1.0", "generated_at": "2026-12-27T09:19:05+09:00",
        "generator": "fetch_culture_events.py",
        "window": {"from": "2026-12-27", "to": "2027-04-26"},
        "totals": {"events": len(events),
                   "exhibitions": sum(1 for e in events if e["kind"] == "전시"),
                   "performances": sum(1 for e in events if e["kind"] == "공연"),
                   "venues": len({e["venue_name"] for e in events}), "sido_missing": 0},
        "sources": [], "adjustments": a, "events": events,
    }


class DedupeUnitTest(unittest.TestCase):
    def test_cross_source_merges_kopis_over_cultureinfo(self):
        k = _ev(1, "kopis", "서울시향 신년 음악회")
        c = _ev(2, "cultureinfo", "[서울시립교향악단] 2027 서울시향 신년 음악회",
                fee="R 120,000원", note="교향악")
        out, rep = D.dedupe_events(_cache([k, c]))
        self.assertEqual(rep["removed"], 1)
        self.assertEqual(len(out["events"]), 1)
        kept = out["events"][0]
        self.assertEqual(kept["id"], "kopis:1")
        self.assertEqual(kept["fee"], "R 120,000원")              # 빈 칸 보충
        self.assertEqual(kept["also_in"][0]["id"], "cultureinfo:2")
        self.assertEqual(out["totals"]["events"], 1)
        self.assertEqual(out["adjustments"]["dedupe_clusters"], 17)
        self.assertEqual(out["adjustments"]["dedupe_removed"], 17)

    def test_official_source_beats_kopis(self):
        k = _ev(1, "kopis", "국악관현악단 신년 음악회")
        o = _ev(2, "ulsan", "국악관현악단 신년 음악회", source_label="울산박물관 공식 홈페이지")
        out, rep = D.dedupe_events(_cache([k, o]))
        self.assertEqual(rep["removed"], 1)
        self.assertEqual(out["events"][0]["id"], "ulsan:2")
        self.assertEqual(out["events"][0]["also_in"][0]["id"], "kopis:1")

    def test_existing_values_are_not_overwritten(self):
        k = _ev(1, "kopis", "서울시향 신년 음악회", fee="S석 50,000원", url="https://a.example/1")
        c = _ev(2, "cultureinfo", "서울시향 신년 음악회", fee="R 120,000원",
                url="https://b.example/2", note="설명")
        out, rep = D.dedupe_events(_cache([k, c]))
        kept = out["events"][0]
        self.assertEqual(kept["fee"], "S석 50,000원")
        self.assertEqual(kept["url"], "https://a.example/1")
        self.assertEqual(kept["note"], "설명")                    # 빈 칸만 채운다
        self.assertEqual(out["adjustments"]["dedupe_removed"], 17)

    def test_same_venue_and_date_different_work_is_kept(self):
        a = _ev(1, "seoul", "박희연 귀국 피아노 독주회", source_label="서울 열린데이터광장")
        b = _ev(2, "kopis", "서혜민 귀국 피아노 독주회")
        out, rep = D.dedupe_events(_cache([a, b]))
        self.assertEqual(rep["removed"], 0)
        self.assertEqual(len(out["events"]), 2)

    def test_different_dates_are_not_merged(self):
        a = _ev(1, "kopis", "서울시향 신년 음악회", start="2027-01-09", end="2027-01-09")
        b = _ev(2, "cultureinfo", "서울시향 신년 음악회", start="2027-01-10", end="2027-01-10")
        out, rep = D.dedupe_events(_cache([a, b]))
        self.assertEqual(rep["removed"], 0)
        self.assertEqual(len(out["events"]), 2)

    def test_same_source_only_merges_strict_matches(self):
        a = _ev(1, "kopis", "Tiffany Day HALO WORLD TOUR")
        b = _ev(2, "kopis", "티파니 데이 첫 내한공연: HALO WORLD Tour in Seoul")
        out, rep = D.dedupe_events(_cache([a, b]))
        self.assertEqual(rep["removed"], 1)                       # latin3 — 영어 토큰 3개 겹침
        self.assertEqual(out["events"][0].get("merged_from"), ["kopis:2"])

        c = _ev(3, "kopis", "First Track #1 A팀")
        d = _ev(4, "kopis", "First Track #1 B팀")
        out2, rep2 = D.dedupe_events(_cache([c, d]))
        self.assertEqual(rep2["removed"], 0)                      # 같은 시리즈 다른 회차는 보존

    def test_schema_keys_and_order_preserved(self):
        k = _ev(1, "kopis", "서울시향 신년 음악회")
        c = _ev(2, "cultureinfo", "서울시향 신년 음악회")
        data = _cache([k, c])
        before_keys = list(data.keys())
        before_ev_keys = list(k.keys())
        out, _ = D.dedupe_events(data)
        self.assertEqual(list(out.keys()), before_keys)
        kept = out["events"][0]
        self.assertEqual([x for x in kept if x not in before_ev_keys], ["also_in"])
        self.assertEqual(data["events"][0].get("also_in"), None)  # 입력은 바뀌지 않는다

    def test_idempotent(self):
        k = _ev(1, "kopis", "서울시향 신년 음악회")
        c = _ev(2, "cultureinfo", "[서울시립교향악단] 2027 서울시향 신년 음악회")
        out, rep = D.dedupe_events(_cache([k, c]))
        out2, rep2 = D.dedupe_events(out)
        self.assertEqual(rep["removed"], 1)
        self.assertEqual(rep2["removed"], 0)
        self.assertEqual(out2["adjustments"], out["adjustments"])
        self.assertEqual(json.dumps(out2, ensure_ascii=False, sort_keys=True),
                         json.dumps(out, ensure_ascii=False, sort_keys=True))

    def test_manual_event_survives_dedupe(self):
        ev = json.load(open(os.path.join(HERE, "manual_events.json"), encoding="utf-8"))
        manual = copy.deepcopy(ev["events"])
        other = _ev(9, "kopis", "다른 전시", venue="남가람박물관", kind="전시",
                    start="2026-12-29", end="2027-01-02")
        out, rep = D.dedupe_events(_cache(manual + [other]))
        ids = [e["id"] for e in out["events"]]
        for m in manual:
            self.assertIn(m["id"], ids)
        self.assertEqual(rep["removed"], 0)


class DedupeV21Test(unittest.TestCase):
    """v2.1(2026-12-27) 보완 — 홀·별칭 정규화, note=='전시' kind 보정, R6 부제 생략형 부분 문자열."""

    def test_numberblocks_subtitle_containment_merge(self):
        c = _ev(410652, "cultureinfo", "넘버블록스", venue="국립중앙박물관 극장 용",
                kind="공연", start="2027-01-08", end="2027-03-01")
        k = _ev(1, "kopis", "넘버블록스 시즌2: 자이언트 랜드를 찾아서 [서울]",
                venue="국립중앙박물관 극장 용", kind="공연", start="2027-01-08", end="2027-03-01",
                id="kopis:PF305630")
        out, rep = D.dedupe_events(_cache([c, k]))
        self.assertEqual(rep["removed"], 1)
        self.assertEqual([e["id"] for e in out["events"]], ["kopis:PF305630"])
        self.assertEqual(out["events"][0]["also_in"][0]["id"], "cultureinfo:410652")

    def test_subtitle_containment_rules(self):
        self.assertTrue(D.subtitle_containment("넘버블록스", "넘버블록스 시즌2: 자이언트 랜드를 찾아서 [서울]")["match"])
        self.assertTrue(D.subtitle_containment("투명물고기", "[청주] 어린이가족뮤지컬 투명물고기")["match"])
        self.assertFalse(D.subtitle_containment("캣츠", "캣츠 오리지널 내한공연")["match"])       # 3자 이하
        self.assertFalse(D.subtitle_containment("시즌1", "시즌2")["match"])
        self.assertFalse(D.subtitle_containment("신년음악회", "서울시향 신년음악회")["match"])    # 일반어만

    def test_venue_alias_and_hall_mismatch_blocked(self):
        self.assertEqual(D.canonical_venue("예술의전당 [서울] IBK기업은행챔버홀"),
                         D.canonical_venue("예술의전당 [서울]"))
        self.assertEqual(D.venue_hall("예술의전당 [서울] IBK기업은행챔버홀"), "ibk기업은행챔버홀")
        self.assertTrue(D.venues_compatible("예술의전당 [서울] IBK기업은행챔버홀", "예술의전당 [서울]"))
        self.assertFalse(D.venues_compatible("예술의전당 [서울] IBK기업은행챔버홀", "예술의전당 [서울] 리사이틀홀"))
        self.assertFalse(D.venues_compatible("세종문화회관 세종대극장", "세종문화회관 세종체임버홀"))

    def test_kind_fix_from_note(self):
        exh = _ev(1, "cultureinfo", "이신영 展 《업(Karma)》", venue="슬도아트", kind="공연",
                  start="2026-11-13", end="2027-01-24", note="전시")
        perf = _ev(2, "cultureinfo", "서울시향 신년음악회", venue="예술의전당", kind="공연",
                   start="2027-01-09", end="2027-01-09", note="전시")
        out, rep = D.dedupe_events(_cache([exh, perf]))
        kinds = {e["id"]: e["kind"] for e in out["events"]}
        self.assertEqual(kinds["cultureinfo:1"], "전시")     # note=='전시' → 보정
        self.assertEqual(kinds["cultureinfo:2"], "공연")     # 제목에 공연 키워드 → 보류
        self.assertEqual((rep["kind_checked"], rep["kind_fixed"]), (2, 1))


class FetchPipelineTest(unittest.TestCase):
    """fetch_culture_events.main() 이 캐시를 만든 뒤 dedupe_events 를 거치는지."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="culture-dedupe-fetch-")
        os.environ["CULTURE_SECOND_PASS"] = "0"
        os.environ["CULTURE_MANUAL_EVENTS"] = os.path.join(self.tmp, "no-manual.json")
        self.FC = importlib.import_module("fetch_culture_events")
        self.FC.SECOND_PASS = False
        self.FC.reset_host_guard()

    def tearDown(self):
        os.environ.pop("CULTURE_MANUAL_EVENTS", None)
        os.environ.pop("CULTURE_SECOND_PASS", None)

    def test_main_runs_dedupe_after_cache(self):
        k = _ev(1, "kopis", "서울시향 신년 음악회", kind="공연")
        c = _ev(2, "cultureinfo", "[서울시립교향악단] 2027 서울시향 신년 음악회",
                kind="공연", fee="R 120,000원")

        out = os.path.join(self.tmp, "cache.json")
        old_sources, old_argv = self.FC.SOURCES, sys.argv
        # 두 가짜 출처가 서로 다른 일정을 내도록 collector 를 출처별로 둔다.
        self.FC.SOURCES = [
            ("kopis", "KOPIS", "https://example.org/k", lambda days, verbose=True: ([dict(k)], [])),
            ("cultureinfo", "문화정보", "https://example.org/c", lambda days, verbose=True: ([dict(c)], [])),
        ]
        sys.argv = ["fetch_culture_events.py", "--out", out, "--days", "120"]
        try:
            code = self.FC.main()
        finally:
            self.FC.SOURCES, sys.argv = old_sources, old_argv
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as f:
            cache = json.load(f)
        self.assertEqual(len(cache["events"]), 1)
        self.assertEqual(cache["events"][0]["id"], "kopis:1")
        self.assertEqual(cache["events"][0]["also_in"][0]["id"], "cultureinfo:2")
        self.assertEqual(cache["totals"]["events"], 1)
        self.assertGreaterEqual(cache["adjustments"]["dedupe_removed"], 1)
        self.assertEqual(cache["adjustments"]["dedupe_clusters"],
                         cache["adjustments"]["dedupe_removed"])


class RepoLiveCacheTest(unittest.TestCase):
    """저장소 events_cache.json 은 이미 정제된 상태(dedupe 재적용 시 0건)여야 한다."""

    def test_repo_cache_is_clean_and_has_manual_event(self):
        p = os.path.join(ROOT, "events_cache.json")
        if not os.path.isfile(p):
            self.skipTest("events_cache.json 없음")
        with open(p, encoding="utf-8") as f:
            cache = json.load(f)
        out, rep = D.dedupe_events(cache)
        self.assertEqual(rep["removed"], 0, "events_cache.json 에 아직 같은 행사가 남아 있음")
        ids = [e.get("id") for e in cache["events"]]
        self.assertTrue(any(str(x).startswith("manual:남가람박물관") for x in ids))


if __name__ == "__main__":
    unittest.main(verbosity=2)
