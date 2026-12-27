#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""손으로 확인해 넣는 일정(manual_events.json)을 수집 결과에 합치는 모듈 (2026-12-27 추가).

자동 수집(48개 출처)에 아직 잡히지 않았지만 보도·기관 안내로 확인한 전시·공연을
scripts/manual_events.json 에 적어 두면, 매일 새벽 fetch_culture_events.py 가
캐시를 새로 써도 이 일정은 빠지지 않는다.

규칙
  · 종료일이 지난 항목(keep_old_days 기준 cutoff 이전)은 넣지 않는다.
  · 시작일 > 종료일 같은 잘못된 날짜는 넣지 않는다(이유를 report 에 남긴다).
  · 같은 id 가 이미 있거나, 자동 수집분에 같은 일정(같은 유형·시작일·제목·기관)이
    이미 들어 있으면 넣지 않는다 — API 에 뒤늦게 잡혀도 두 번 보이지 않게.
  · 넣은 일정은 자동 수집분과 같은 필드 형식을 쓰고, source 는 "manual",
    source_label 은 파일에 적은 값(없으면 "손으로 확인해 추가")을 쓴다.
  · sigungu(시·군·구)·addr(주소)도 적으면 그대로 싣는다(값이 있을 때만 키가 생긴다).
    상세 창의 주소 줄·홍보 문구·‘무료 등록’ 이벤트와 같은 자리에 쓰인다.
  · 캐시 sources[] 에 "manual" 한 줄을 더해 화면 ‘출처별 반영·수집 건수’의 합계가 맞게 한다.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PATH = os.path.join(HERE, "manual_events.json")
# 시험·임시 실행에서 다른 파일을 쓰고 싶을 때: 환경변수 CULTURE_MANUAL_EVENTS=경로
ENV_PATH = "CULTURE_MANUAL_EVENTS"
SOURCE_ID = "manual"
SOURCE_NAME = "손으로 확인해 추가"
DEFAULT_LABEL = "손으로 확인해 추가"
KINDS = ("전시", "공연")
YMD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FIELDS = ("id", "kind", "title", "venue_name", "facility_id", "sido", "sigungu", "place",
          "addr", "start_date", "end_date", "time_text", "fee", "url", "source",
          "source_label", "verified", "fetched_at", "note", "poster")


def _now_iso():
    kst = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(kst).isoformat(timespec="seconds")


def _key(v):
    return re.sub(r"[\s\W_]+", "", str(v or "")).lower()


def _valid_ymd(s):
    s = str(s or "").strip()
    if not YMD_RE.match(s):
        return False
    try:
        dt.date.fromisoformat(s)
    except ValueError:
        return False
    return True


def manual_path(path=None):
    """manual_events.json 경로 — 인자 > 환경변수(CULTURE_MANUAL_EVENTS) > 스크립트 옆 기본 파일."""
    return path or os.environ.get(ENV_PATH) or DEFAULT_PATH


def load_manual_events(path=None):
    """manual_events.json → 일정 목록. 파일이 없으면 [] (환경변수 경로도 포함)."""
    path = manual_path(path)
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    items = doc.get("events") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise ValueError("manual_events.json 형식이 아닙니다(events 배열 없음): %s" % path)
    return [e for e in items if isinstance(e, dict)]


def _same_event(auto, manual):
    """자동 수집분에 같은 일정이 이미 있는가(같은 유형·시작일·제목·기관)."""
    if (auto.get("kind") or "전시") != manual.get("kind"):
        return False
    if str(auto.get("start_date") or "") != manual["start_date"]:
        return False
    at, mt = _key(auto.get("title")), _key(manual.get("title"))
    if not at or not mt:
        return False
    if at != mt and not (min(len(at), len(mt)) >= 4 and (at in mt or mt in at)):
        return False
    av, mv = _key(auto.get("venue_name")), _key(manual.get("venue_name"))
    if not av or not mv:
        return False
    return av == mv or (min(len(av), len(mv)) >= 4 and (av in mv or mv in av))


def source_status(count):
    """캐시 sources[] 에 붙일 ‘손으로 확인해 추가’ 한 줄(화면 ‘출처별 반영’ 표용)."""
    return {"id": SOURCE_ID, "name": SOURCE_NAME, "url": "", "status": "ok",
            "count": count,
            "message": "scripts/manual_events.json — 손으로 확인해 넣은 일정(매일 자동 갱신에도 유지)",
            "fetched_at": None, "elapsed_s": 0.0}


def merge_manual_events(events, path=None, cutoff=None):
    """events(자동 수집·정규화된 목록)에 manual_events.json 을 합쳐 (새 목록, report).

    events 원본은 바꾸지 않는다(새 목록 반환). report 에 넣음·건너뜀 내역을 남긴다.
    """
    path = manual_path(path)
    out = list(events or [])
    report = {"file": os.path.relpath(path, os.path.dirname(HERE)).replace(os.sep, "/"),
              "total": 0, "added": [], "skipped": [], "errors": []}
    items = load_manual_events(path)
    report["total"] = len(items)
    if not items:
        return out, report
    ids = {str(e.get("id") or "") for e in out}
    for raw in items:
        m = {k: raw.get(k) for k in FIELDS if k in raw}
        eid = str(m.get("id") or "").strip()
        title = str(m.get("title") or "").strip()
        venue = str(m.get("venue_name") or "").strip()
        kind = str(m.get("kind") or "전시").strip()
        s, t = str(m.get("start_date") or "").strip(), str(m.get("end_date") or "").strip()
        if not eid or not title or not venue:
            report["errors"].append({"id": eid or "(없음)", "reason": "id·title·venue_name 중 빠진 값"})
            continue
        if kind not in KINDS:
            report["errors"].append({"id": eid, "reason": "kind 는 전시/공연만: %r" % kind})
            continue
        if not (_valid_ymd(s) and _valid_ymd(t)):
            report["errors"].append({"id": eid, "reason": "날짜 형식(YYYY-MM-DD) 아님: %s~%s" % (s, t)})
            continue
        if s > t:
            report["errors"].append({"id": eid, "reason": "시작일이 종료일보다 뒤: %s~%s" % (s, t)})
            continue
        if cutoff and t < str(cutoff):
            report["skipped"].append({"id": eid, "reason": "종료일 지남(%s < %s)" % (t, cutoff)})
            continue
        if eid in ids:
            report["skipped"].append({"id": eid, "reason": "같은 id 가 이미 있음"})
            continue
        dup = next((e for e in out if _same_event(e, {"kind": kind, "title": title,
                                                      "venue_name": venue, "start_date": s})), None)
        if dup is not None:
            report["skipped"].append({"id": eid, "reason": "자동 수집분에 같은 일정이 이미 있음(%s)"
                                                       % (dup.get("id") or "")})
            continue
        ev = {
            "id": eid, "kind": kind, "title": title, "venue_name": venue,
            "facility_id": m.get("facility_id"), "sido": str(m.get("sido") or "").strip(),
            "place": str(m.get("place") or "").strip(),
            "start_date": s, "end_date": t,
            "time_text": str(m.get("time_text") or "").strip(),
            "fee": str(m.get("fee") or "").strip(),
            "url": str(m.get("url") or "").strip(),
            "source": SOURCE_ID,
            "source_label": str(m.get("source_label") or DEFAULT_LABEL).strip(),
            "verified": m.get("verified") is not False,
            "fetched_at": str(m.get("fetched_at") or _now_iso()),
        }
        if m.get("note"):
            ev["note"] = str(m["note"]).strip()
        if m.get("poster"):
            ev["poster"] = str(m["poster"]).strip()
        if m.get("sigungu"):
            ev["sigungu"] = str(m["sigungu"]).strip()
        if m.get("addr"):
            ev["addr"] = str(m["addr"]).strip()
        out.append(ev)
        ids.add(eid)
        report["added"].append({"id": eid, "title": title, "venue_name": venue,
                                "start_date": s, "end_date": t})
    if report["added"]:
        out.sort(key=lambda e: (e.get("start_date") or "", e.get("venue_name") or "", e.get("title") or ""))
    return out, report


def _counts(events):
    venues = {e.get("venue_name") for e in events if e.get("venue_name")}
    return {"events": len(events),
            "exhibitions": sum(1 for e in events if e.get("kind") == "전시"),
            "performances": sum(1 for e in events if e.get("kind") == "공연"),
            "venues": len(venues),
            "sido_missing": sum(1 for e in events if not (e.get("sido") or "").strip())}


def apply_to_cache(cache_path=None, cutoff=None, path=None):
    """events_cache.json 에 바로 합친다(합친 일정·totals·sources·manual_fix). embed.py 는 따로 실행.

    넣을 것이 없으면 파일을 쓰지 않는다. 반환: (report, changed)
    """
    cache_path = cache_path or os.path.join(os.path.dirname(HERE), "events_cache.json")
    with open(cache_path, encoding="utf-8") as f:
        cache = json.load(f)
    events, report = merge_manual_events(cache.get("events") or [], path=path, cutoff=cutoff)
    if not report["added"]:
        return report, False
    cache["events"] = events
    cache["totals"] = _counts(events)
    sources = [s for s in (cache.get("sources") or []) if s.get("id") != SOURCE_ID]
    sources.append(source_status(len(report["added"])))
    cache["sources"] = sources
    new = {}                             # fetch_culture_events.py 와 같은 자리(retry_pass 앞)에 manual_fix
    for k, v in cache.items():
        if k == "retry_pass":
            new["manual_fix"] = report
        new[k] = v
    new.setdefault("manual_fix", report)
    tmp = cache_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=1)
    os.replace(tmp, cache_path)
    return report, True


def _print_report(report, changed=None):
    print("손으로 확인한 일정: %d건 (넣음 %d · 건너뜀 %d · 오류 %d)"
          % (report["total"], len(report["added"]), len(report["skipped"]), len(report["errors"])))
    for it in report["added"]:
        print("  · 넣음 %s | %s (%s~%s)" % (it.get("title"), it.get("venue_name"),
                                        it.get("start_date"), it.get("end_date")))
    for it in report["skipped"]:
        print("  · 건너뜀 %s (%s)" % (it.get("id"), it.get("reason")))
    for it in report["errors"]:
        print("  · 오류 %s (%s)" % (it.get("id"), it.get("reason")))
    if changed is True:
        print("  → events_cache.json 에 합쳤습니다. 이제 python3 scripts/embed.py 를 실행하세요.")
    elif changed is False:
        print("  → 바뀐 것 없음(events_cache.json 그대로)")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="손으로 확인해 넣은 일정(scripts/manual_events.json)을 events_cache.json 에 바로 합치기")
    ap.add_argument("--apply", action="store_true", help="events_cache.json 에 실제로 합친다(없으면 내역만 본다)")
    ap.add_argument("--cache", default=os.path.join(os.path.dirname(HERE), "events_cache.json"))
    ap.add_argument("--cutoff", default=None,
                    help="이 날짜(YYYY-MM-DD)보다 먼저 끝난 일정은 넣지 않는다(기본: 오늘-14일)")
    ap.add_argument("--path", default=None, help="manual_events.json 경로(기본: 스크립트 옆 파일)")
    args = ap.parse_args(argv)
    cutoff = args.cutoff or (dt.date.today() - dt.timedelta(days=14)).isoformat()
    if args.apply:
        report, changed = apply_to_cache(args.cache, cutoff=cutoff, path=args.path)
        _print_report(report, changed)
    else:
        with open(args.cache, encoding="utf-8") as f:
            cache = json.load(f)
        _, report = merge_manual_events(cache.get("events") or [], path=args.path, cutoff=cutoff)
        _print_report(report)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
