#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""전시·공연 누적 아카이브(archive/) — 매일 수집한 events_cache.json을 합쳐, 한 번이라도 본 일정은 계속 남긴다.

  archive/events_archive_all.json : 지금까지 수집된 모든 일정(중복 없이 1건당 1개)
  archive/events_YYYY.json        : 끝나는 해(마감 연도) 기준 연도별 파일. 마감일이 없으면 시작일 연도.
  archive/summary.json            : 연도·유형·지역·출처 등 요약 수치

각 일정에는 원래 필드(제목·유형·기간·지역·장소·출처 등)와 함께
  first_seen : 처음 수집된 날(한국 날짜, YYYY-MM-DD)
  last_seen  : 마지막으로 수집된 날(한국 날짜, YYYY-MM-DD)
  seen_count : 수집 스냅샷에 잡힌 횟수
가 붙는다.

일정 고유 키는 `id` 우선, `id`가 없으면 `title + place + start_date + end_date`.
같은 키는 한 건으로 합치고, 필드는 가장 최근 스냅샷 값으로 갱신한다.
아카이브 파일은 검색기 화면(index.html)에 절대 심지 않는다 — 화면 용량·속도를 그대로 두기 위해서.

사용:
  python3 scripts/archive_events.py [--cache events_cache.json] [--archive-dir archive]
      [--seen-date YYYY-MM-DD] [--force] [--quiet]
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SCHEMA_VERSION = "1.0"
ALL_FILE = "events_archive_all.json"
SUMMARY_FILE = "summary.json"
YEAR_FILE_RE = "events_%s.json"
KST = datetime.timezone(datetime.timedelta(hours=9))
KIND_FIELDS = ("kind",)
TOP_VENUES = 20
SEEN_EXTRA = ("first_seen", "last_seen", "seen_count")   # 캐시에 섞여 들어와도 덮어쓰지 않도록


# ---------------------------------------------------------------------------
# 날짜·키 도우미
# ---------------------------------------------------------------------------
def kst_now_iso():
    return datetime.datetime.now(KST).isoformat(timespec="seconds")


def parse_ymd(value):
    """"YYYY-MM-DD..." 문자열에서 앞 10글자만 날짜로 읽는다. 못 읽으면 None."""
    s = str(value or "").strip()
    if len(s) < 10:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        return None


def iso_to_kst_date(value):
    """generated_at 같은 ISO 시각을 한국 날짜(YYYY-MM-DD)로 바꾼다. 못 읽으면 None."""
    s = str(value or "").strip()
    if not s:
        return None
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).date().isoformat()


def snapshot_date(cache, fallback=None):
    """스냅샷이 수집된 한국 날짜 — generated_at 우선, 없으면 fallback, 그것도 없으면 오늘."""
    return (iso_to_kst_date((cache or {}).get("generated_at"))
            or (fallback.strip()[:10] if fallback else None)
            or datetime.datetime.now(KST).date().isoformat())


def _clean(value):
    return " ".join(str(value or "").split())


def event_key(event):
    """일정 고유 키 — id 우선, id가 없으면 title+place+start_date+end_date."""
    eid = _clean(event.get("id"))
    if eid:
        return eid
    return "fallback:" + "|".join(_clean(event.get(f)) for f in ("title", "place", "start_date", "end_date"))


def end_year_of(event):
    """연도별 파일에 넣을 해 — 마감 연도(없으면 시작 연도). 못 읽으면 'unknown'."""
    for f in ("end_date", "start_date"):
        d = parse_ymd(event.get(f))
        if d:
            return str(d.year)
    return "unknown"


def _event_sort_key(rec):
    return (str(rec.get("start_date") or "9999-99-99"), str(rec.get("end_date") or "9999-99-99"),
            str(rec.get("title") or ""), event_key(rec))


# ---------------------------------------------------------------------------
# 상태(누적) 읽기·합치기·쓰기
# ---------------------------------------------------------------------------
def empty_state():
    return {
        "events": {},
        "snapshots_merged": 0,
        "first_snapshot_date": None,
        "last_snapshot_date": None,
        "latest_cache_generated_at": None,
    }


def state_from_doc(doc):
    """events_archive_all.json 문서 → 상태. 문서가 조금 낡거나 손상돼도 예외 없이 최대한 읽는다."""
    state = empty_state()
    if not isinstance(doc, dict):
        return state
    src = doc.get("source") if isinstance(doc.get("source"), dict) else {}
    state["snapshots_merged"] = int(src.get("snapshots_merged") or 0)
    state["first_snapshot_date"] = src.get("first_snapshot_date")
    state["last_snapshot_date"] = src.get("last_snapshot_date")
    state["latest_cache_generated_at"] = src.get("latest_cache_generated_at")
    updated_day = str(doc.get("updated_at") or "")[:10] or None
    for rec in doc.get("events") or []:
        if not isinstance(rec, dict):
            continue
        rec = dict(rec)
        rec.setdefault("first_seen", updated_day)
        rec.setdefault("last_seen", updated_day)
        rec.setdefault("seen_count", 1)
        state["events"][event_key(rec)] = rec
    return state


def load_state(archive_dir):
    path = os.path.join(archive_dir, ALL_FILE)
    if not os.path.isfile(path):
        return empty_state()
    with open(path, encoding="utf-8") as f:
        return state_from_doc(json.load(f))


def merge_events(state, events, seen_date):
    """스냅샷의 일정 목록을 상태에 합친다(중복 키는 1건으로). 통계를 돌려준다."""
    added = updated = changed_fields = skipped = 0
    bucket = state["events"]
    for event in events or []:
        if not isinstance(event, dict):
            skipped += 1
            continue
        if not _clean(event.get("id")) and not _clean(event.get("title")):
            skipped += 1
            continue
        key = event_key(event)
        incoming = {k: v for k, v in event.items() if k not in SEEN_EXTRA}
        rec = bucket.get(key)
        if rec is None:
            rec = dict(incoming)
            rec["first_seen"] = seen_date
            rec["last_seen"] = seen_date
            rec["seen_count"] = 1
            bucket[key] = rec
            added += 1
            continue
        for k, v in incoming.items():
            if rec.get(k) != v:
                rec[k] = v
                changed_fields += 1
        first = rec.get("first_seen")
        last = rec.get("last_seen")
        rec["first_seen"] = seen_date if not first else min(str(first), seen_date)
        rec["last_seen"] = seen_date if not last else max(str(last), seen_date)
        rec["seen_count"] = int(rec.get("seen_count") or 1) + 1
        updated += 1
    return {"input": len(events or []), "added": added, "updated": updated,
            "changed_fields": changed_fields, "skipped": skipped}


def _write_if_changed(path, text):
    """기존 파일과 같으면 쓰지 않는다(불필요한 diff 방지). 바꿨으면 True."""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def _count_by(records, field, default=""):
    counts = {}
    for rec in records:
        k = _clean(rec.get(field)) or default
        counts[k] = counts.get(k, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _kind_summary(records):
    exhibitions = sum(1 for r in records if r.get("kind") == "전시")
    performances = sum(1 for r in records if r.get("kind") == "공연")
    return {"events": len(records), "exhibitions": exhibitions, "performances": performances}


def build_summary(records, state, updated_at, year_files):
    first_seen = [str(r.get("first_seen")) for r in records if r.get("first_seen")]
    last_seen = [str(r.get("last_seen")) for r in records if r.get("last_seen")]
    by_start_year, by_end_year = {}, {}
    for r in records:
        s = parse_ymd(r.get("start_date"))
        e = parse_ymd(r.get("end_date")) or s
        if s:
            d = by_start_year.setdefault(str(s.year), {"events": 0, "exhibitions": 0, "performances": 0})
            d["events"] += 1
            if r.get("kind") == "전시":
                d["exhibitions"] += 1
            elif r.get("kind") == "공연":
                d["performances"] += 1
        if e:
            d = by_end_year.setdefault(str(e.year), {"events": 0, "exhibitions": 0, "performances": 0})
            d["events"] += 1
            if r.get("kind") == "전시":
                d["exhibitions"] += 1
            elif r.get("kind") == "공연":
                d["performances"] += 1
    seen = [int(r.get("seen_count") or 1) for r in records]
    venues = _count_by([r for r in records if _clean(r.get("place"))], "place")
    top_venues = [{"place": k, "events": v} for k, v in list(venues.items())[:TOP_VENUES]]
    total_kinds = _kind_summary(records)
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "events_archive_summary",
        "updated_at": updated_at,
        "collection": {
            "snapshots_merged": state["snapshots_merged"],
            "first_snapshot_date": state["first_snapshot_date"],
            "last_snapshot_date": state["last_snapshot_date"],
            "latest_cache_generated_at": state["latest_cache_generated_at"],
        },
        "totals": dict(total_kinds, **{
            "first_seen_min": min(first_seen) if first_seen else None,
            "first_seen_max": max(first_seen) if first_seen else None,
            "last_seen_max": max(last_seen) if last_seen else None,
            "sido_missing": sum(1 for r in records if not _clean(r.get("sido"))),
            "sources": len({_clean(r.get("source")) for r in records if r.get("source")}),
            "seen_once": sum(1 for n in seen if n == 1),
            "seen_2_to_9": sum(1 for n in seen if 2 <= n <= 9),
            "seen_10plus": sum(1 for n in seen if n >= 10),
        }),
        "by_end_year": dict(sorted(by_end_year.items())),      # 연도별 파일(events_YYYY.json) 기준
        "by_start_year": dict(sorted(by_start_year.items())),
        "by_sido": _count_by(records, "sido", "(미표기)"),
        "by_source": _count_by(records, "source", "(미표기)"),
        "by_kind": _count_by(records, "kind", "(미표기)"),
        "top_venues": top_venues,
        "year_files": year_files,
    }


def write_archive(state, archive_dir, updated_at=None, quiet=False):
    """상태를 archive/ 파일들로 쓴다. 바뀐 파일 목록을 돌려준다."""
    os.makedirs(archive_dir, exist_ok=True)
    updated_at = updated_at or kst_now_iso()
    records = sorted(state["events"].values(), key=_event_sort_key)
    source_block = {
        "snapshots_merged": state["snapshots_merged"],
        "first_snapshot_date": state["first_snapshot_date"],
        "last_snapshot_date": state["last_snapshot_date"],
        "latest_cache_generated_at": state["latest_cache_generated_at"],
    }
    written = []

    all_doc = {
        "schema_version": SCHEMA_VERSION,
        "kind": "events_archive_all",
        "updated_at": updated_at,
        "source": source_block,
        "totals": _kind_summary(records),
        "events": records,
    }
    if _write_if_changed(os.path.join(archive_dir, ALL_FILE),
                         json.dumps(all_doc, ensure_ascii=False, indent=1)):
        written.append(ALL_FILE)

    buckets = {}
    for rec in records:
        buckets.setdefault(end_year_of(rec), []).append(rec)
    year_files = {}
    for year in sorted(buckets):
        name = YEAR_FILE_RE % year
        recs = buckets[year]
        doc = {
            "schema_version": SCHEMA_VERSION,
            "kind": "events_archive_year",
            "year": year,
            "year_field": "end_date(없으면 start_date)",
            "updated_at": updated_at,
            "source": source_block,
            "totals": _kind_summary(recs),
            "events": recs,
        }
        if _write_if_changed(os.path.join(archive_dir, name),
                             json.dumps(doc, ensure_ascii=False, indent=1)):
            written.append(name)
        year_files[name] = _kind_summary(recs)

    summary = build_summary(records, state, updated_at, year_files)
    if _write_if_changed(os.path.join(archive_dir, SUMMARY_FILE),
                         json.dumps(summary, ensure_ascii=False, indent=1)):
        written.append(SUMMARY_FILE)
    if not quiet:
        print("· 누적 아카이브 파일 %d개 갱신%s"
              % (len(written), (": " + ", ".join(written)) if written else " (바뀐 것 없음)"))
    return written, summary


def accumulate(cache_path, archive_dir, seen_date=None, force=False, quiet=False):
    """events_cache.json → archive/ 누적. 반환: 결과 요약 dict."""
    with open(cache_path, encoding="utf-8") as f:
        cache = json.load(f)
    events = cache.get("events") or []
    if not isinstance(events, list) or not events:
        raise ValueError("캐시에 일정이 없습니다: %s" % cache_path)

    state = load_state(archive_dir)
    gen = cache.get("generated_at")
    if (not force) and gen and state.get("latest_cache_generated_at") == gen:
        summary_existing = None
        spath = os.path.join(archive_dir, SUMMARY_FILE)
        if os.path.isfile(spath):
            with open(spath, encoding="utf-8") as f:
                summary_existing = json.load(f)
        if not quiet:
            print("· 누적 아카이브: 이미 반영한 스냅샷(%s)입니다 — 건너뜁니다." % gen)
        return {"skipped": True, "reason": "already_merged", "generated_at": gen,
                "added": 0, "updated": 0, "input": len(events),
                "total": len(state["events"]), "summary": summary_existing}

    day = seen_date or snapshot_date(cache)
    stats = merge_events(state, events, day)
    state["snapshots_merged"] += 1
    state["first_snapshot_date"] = day if not state["first_snapshot_date"] else min(state["first_snapshot_date"], day)
    state["last_snapshot_date"] = day if not state["last_snapshot_date"] else max(state["last_snapshot_date"], day)
    state["latest_cache_generated_at"] = gen or state["latest_cache_generated_at"]
    updated_at = kst_now_iso()
    written, summary = write_archive(state, archive_dir, updated_at, quiet=quiet)
    result = dict(stats)
    result.update({"skipped": False, "seen_date": day, "total": len(state["events"]),
                   "exhibitions": summary["totals"]["exhibitions"],
                   "performances": summary["totals"]["performances"],
                   "written": written, "summary": summary, "updated_at": updated_at})
    if not quiet:
        print("· 누적 아카이브 누적: 입력 %d건 → 새 일정 %d건 · 다시 본 일정 %d건 (전체 %d건 · 전시 %d · 공연 %d)"
              % (stats["input"], stats["added"], stats["updated"],
                 result["total"], result["exhibitions"], result["performances"]))
    return result


def main():
    ap = argparse.ArgumentParser(description="events_cache.json을 archive/ 누적 아카이브에 합치기")
    ap.add_argument("--cache", default=os.path.join(ROOT, "events_cache.json"))
    ap.add_argument("--archive-dir", default=os.path.join(ROOT, "archive"))
    ap.add_argument("--seen-date", default="", help="수집 날짜(YYYY-MM-DD). 기본은 캐시의 generated_at")
    ap.add_argument("--force", action="store_true", help="이미 반영한 스냅샷이어도 다시 합치기")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    res = accumulate(args.cache, args.archive_dir, seen_date=args.seen_date or None,
                     force=args.force, quiet=args.quiet)
    if not args.quiet and not res.get("skipped"):
        print("· 연도별: " + " · ".join("%s %d건" % (k, v["events"]) for k, v in res["summary"]["year_files"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
