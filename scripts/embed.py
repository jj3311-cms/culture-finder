#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수집 캐시(events_cache.json)를 index.html의 EVENTS_EMB·EVENTS_META 블록에 심는다.

- 바꾸는 것은 `var EVENTS_EMB = [...];` 한 줄과 `var EVENTS_META = {...};` 한 줄뿐이다.
  나머지 HTML(화면·스크립트·스타일)은 한 글자도 건드리지 않는다.
- 심기 전에 cache 규칙(culture_normalize.py)을 한 번 더 적용한다:
  지방 국립박물관 기관·지역 정정, 교차출처 중복 병합, 시작일>종료일 제거,
  광주/전남 → 전남광주통합특별시 통일. 고친 것이 있으면 캐시 파일도 같이 고쳐
  index.html의 내장 데이터와 events_cache.json(외부 캐시)이 늘 같은 내용이 되게 한다.
- 심은 뒤 두 블록을 다시 꺼내 JSON으로 풀어 보고, 데이터 밖 글자가 그대로인지 확인한다.
  하나라도 어긋나면 파일을 쓰지 않고 실패한다(깨진 페이지를 올리지 않기 위해서).

사용: python3 scripts/embed.py [index.html] [events_cache.json]
"""
import json
import os
import sys

try:
    from culture_normalize import normalize as normalize_events, adjustments_of
except ImportError:                              # 스크립트 폴더가 sys.path에 없을 때
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from culture_normalize import normalize as normalize_events, adjustments_of

EMB_START = "var EVENTS_EMB = "
META_START = "var EVENTS_META = "
EMB_END = "\n  var EVENTS_META = "          # EVENTS_EMB 줄이 끝나고 EVENTS_META가 시작하는 자리


def fail(msg):
    print("임베드 실패: %s" % msg, file=sys.stderr)
    raise SystemExit(1)


def load_cache(path):
    with open(path, encoding="utf-8") as f:
        cache = json.load(f)
    if not isinstance(cache, dict) or not isinstance(cache.get("events"), list):
        fail("캐시 형식이 아닙니다: %s" % path)
    if not cache["events"]:
        fail("캐시에 일정이 하나도 없습니다: %s" % path)
    return cache


def meta_of(cache):
    meta = {k: cache[k] for k in ("schema_version", "generated_at", "window", "totals", "sources")
            if k in cache}
    for k in ("enrichment", "adjustments"):        # 화면 ‘자료 안내’가 보여 주는 보정 내역
        if k in cache:
            meta[k] = cache[k]
    return meta


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def split_source(src):
    """원본 HTML을 (앞, EMB 자리, META 자리, 뒤)로 나눈다. 자리를 못 찾으면 실패."""
    try:
        i = src.index(EMB_START)
        j = src.index(EMB_END, i)
        k = src.index(META_START, j)
        m = src.index("\n", k)
    except ValueError:
        fail("index.html에서 EVENTS_EMB·EVENTS_META 블록을 찾지 못했습니다")
    return i, j, k, m


def counts(events):
    venues = {e.get("venue_name") for e in events if e.get("venue_name")}
    return {"events": len(events),
            "exhibitions": sum(1 for e in events if e.get("kind") == "전시"),
            "performances": sum(1 for e in events if e.get("kind") == "공연"),
            "venues": len(venues),
            "sido_missing": sum(1 for e in events if not (e.get("sido") or "").strip())}


def sync_cache(path, cache, events, stats):
    """정규화로 내용이 달라졌으면 캐시 파일도 같은 내용으로 맞춘다."""
    if not stats or not (stats.get("dedupe_merged") or stats.get("museum_fixed") or
                         stats.get("sido_unified") or stats.get("date_dropped")):
        return False
    cache = dict(cache)
    cache["events"] = events
    cache["totals"] = counts(events)
    cache["adjustments"] = adjustments_of(stats)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return True


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    html_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "index.html")
    data_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, "events_cache.json")

    cache = load_cache(data_path)
    events, stats = normalize_events(cache["events"])
    if not events:
        fail("정규화 뒤 일정이 하나도 남지 않았습니다")
    if stats:
        print("정규화: %d건 → %d건 (국립박물관 %d · 지역 통일 %d · 기간 모순 %d · 중복 병합 %d)"
              % (stats.get("base_total", 0), len(events), stats.get("museum_fixed", 0),
                 stats.get("sido_unified", 0), stats.get("date_dropped", 0),
                 stats.get("dedupe_merged", 0)))
        if sync_cache(data_path, cache, events, stats):
            cache = dict(cache, events=events, totals=counts(events),
                         adjustments=adjustments_of(stats))
            print("· 캐시도 정규화 내용으로 맞춤: %s" % data_path)
    cache = dict(cache, totals=counts(events))

    src = open(html_path, encoding="utf-8").read()

    i, j, k, m = split_source(src)
    head, tail = src[:i], src[m + 1:]          # m번째 글자(\n)까지가 META 줄이다

    new_emb = EMB_START + dump(events) + ";"
    new_meta = META_START + dump(meta_of(cache)) + ";"
    out = head + new_emb + src[j:k] + new_meta + src[m:]

    # ── 검증 1: 데이터 밖 글자가 그대로인가 ───────────────────────────
    i2, j2, k2, m2 = split_source(out)
    if out[:i2] != head or out[m2 + 1:] != tail:
        fail("데이터 밖의 HTML이 달라졌습니다(중단)")

    # ── 검증 2: 심은 두 블록이 그대로 JSON으로 읽히는가 ───────────────
    try:
        got = json.loads(out[i2 + len(EMB_START):j2].rstrip().rstrip(";"))
        got_meta = json.loads(out[k2 + len(META_START):m2].rstrip().rstrip(";"))
    except ValueError as e:
        fail("심은 데이터를 다시 읽지 못했습니다: %s" % e)
    if len(got) != len(events) or got_meta.get("totals") != meta_of(cache).get("totals"):
        fail("심은 데이터가 원본과 다릅니다")

    tmp = html_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(out)
    os.replace(tmp, html_path)

    print("임베드 완료 · %s · %d건 · %.1f KB"
          % (html_path, len(events), os.path.getsize(html_path) / 1024))
    totals = cache.get("totals") or {}
    print("  전시 %s · 공연 %s · 기관 %s곳"
          % (totals.get("exhibitions", "?"), totals.get("performances", "?"), totals.get("venues", "?")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
