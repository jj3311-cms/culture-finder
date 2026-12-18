#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수집 캐시(events_cache.json)를 index.html의 EVENTS_EMB·EVENTS_META 블록에 심고,
큐레이션한 핫토픽(scripts/hot_topics.json)을 HOT_TOPICS_EMB 한 줄로 심는다.

- 바꾸는 것은 `var EVENTS_EMB = [...];` `var EVENTS_META = {...};` `var HOT_TOPICS_EMB = {...};`
  세 줄뿐이다. 나머지 HTML(화면·스크립트·스타일)은 한 글자도 건드리지 않는다.
- 심기 전에 cache 규칙(culture_normalize.py)을 한 번 더 적용한다:
  지방 국립박물관 기관·지역 정정, 교차출처 중복 병합, 시작일>종료일 제거,
  광주/전남 → 전남광주통합특별시 통일. 고친 것이 있으면 캐시 파일도 같이 고쳐
  index.html의 내장 데이터와 events_cache.json(외부 캐시)이 늘 같은 내용이 되게 한다.
- 심은 뒤 .tmp 사본에서 세 블록을 다시 꺼내 JSON으로 풀어 보고, 데이터 밖 글자가
  그대로인지, 핫토픽 탭의 틀(#viewHot·#tabHot·#hotGrid)이 그대로인지 확인한다.
  하나라도 어긋나면 파일을 쓰지 않고 실패한다(깨진 페이지를 올리지 않기 위해서).
- hot_topics.json 이 없으면 HOT_TOPICS_EMB 는 손대지 않는다(화면에 있던 목록 유지).

대문 페이지(hub/index.html)의 1호(전시·공연 찾기) 숫자도 같이 맞춘다.
  시설 수는 index.html의 시설 DB(전국 시설 + DB에 없는 큐레이션 분관)를 화면과 같은
  방식으로 세고, 전시·공연 건수는 이번에 심은 일정 수를 쓴다. 자리(id)를 못 찾으면
  대문은 건드리지 않고 경고만 남긴다 — 대문 모양이 바뀌었다고 매일 갱신을 막지 않는다.
  GitHub Actions에서는 바뀐 대문 파일을 git add해, 워크플로가 index.html·events_cache.json을
  커밋할 때 대문도 같은 커밋에 실리게 한다(워크플로 파일은 App 권한상 건드리지 않는다).

사용: python3 scripts/embed.py [index.html] [events_cache.json] [hub/index.html]
"""
import datetime
import json
import os
import subprocess
import sys

HUB_IDS = ("hubFacilities", "hubEvents", "hubTagFacilities", "hubTagEvents", "hubBasis")   # 대문 1호 카드의 숫자 자리

try:
    from culture_normalize import normalize as normalize_events, adjustments_of
except ImportError:                              # 스크립트 폴더가 sys.path에 없을 때
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from culture_normalize import normalize as normalize_events, adjustments_of

EMB_START = "var EVENTS_EMB = "
META_START = "var EVENTS_META = "
EMB_END = "\n  var EVENTS_META = "          # EVENTS_EMB 줄이 끝나고 EVENTS_META가 시작하는 자리
HOT_START = "var HOT_TOPICS_EMB = "
HOT_MARKERS = ('id="viewHot"', 'id="tabHot"', 'id="hotGrid"', 'id="tabHotSub"')   # 핫토픽 탭의 틀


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


def load_hot(path):
    """핫토픽 원본. 없으면 None(= 내장 목록 유지)."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        hot = json.load(f)
    if not isinstance(hot, dict) or not isinstance(hot.get("items"), list):
        fail("핫토픽 형식이 아닙니다(items 배열 없음): %s" % path)
    for i, it in enumerate(hot["items"]):
        if not isinstance(it, dict) or not it.get("title"):
            fail("핫토픽 %d번째 항목에 title이 없습니다" % (i + 1))
        for key in ("start", "end"):
            try:
                datetime.date.fromisoformat(str(it.get(key)))
            except (ValueError, TypeError):
                fail("핫토픽 ‘%s’의 %s 날짜가 YYYY-MM-DD 형식이 아닙니다" % (it.get("title"), key))
    return hot


def meta_of(cache):
    meta = {k: cache[k] for k in ("schema_version", "generated_at", "window", "totals", "sources")
            if k in cache}
    for k in ("enrichment", "adjustments"):        # 화면 ‘자료 안내’가 보여 주는 보정 내역
        if k in cache:
            meta[k] = cache[k]
    return meta


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def blocks_of(src):
    """HTML을 데이터 세 블록 기준으로 나눠 돌려준다.
    (앞, EMB, 사이1, META, 사이2, HOT, 뒤) — 자리를 못 찾으면 실패."""
    try:
        i = src.index(EMB_START)
        j = src.index(EMB_END, i)
        k = src.index(META_START, j)
        m = src.index("\n", k)
        h = src.index(HOT_START, m)
        n = src.index("\n", h)
    except ValueError:
        fail("index.html에서 EVENTS_EMB·EVENTS_META·HOT_TOPICS_EMB 블록을 찾지 못했습니다")
    return {"pre": src[:i], "emb": src[i:j], "mid1": src[j:k], "meta": src[k:m],
            "mid2": src[m:h], "hot": src[h:n], "post": src[n:]}


def json_of(block, start):
    text = block[len(start):].rstrip()
    if text.endswith(";"):
        text = text[:-1]
    return json.loads(text)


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


def warn_hot_matches(hot, events):
    """핫토픽의 match.title이 이번 수집분에 없으면 알린다.
    실패로 멈추지는 않는다 — 화면은 그때 기관 안내로 대신 연다."""
    titles = [str(e.get("title") or "") for e in events]
    for it in hot.get("items", []):
        mt = str((it.get("match") or {}).get("title") or "")
        if mt and not any(mt in t for t in titles):
            print("· 주의: 핫토픽 ‘%s’의 일정 제목을 이번 수집분에서 찾지 못했습니다" % it.get("title"))


def verify(src, out, events, hot, expected_meta):
    """사본 검증 — ① 데이터 밖 글자 그대로 ② 세 블록 JSON 복원 ③ 핫토픽 탭 틀 유지."""
    before, after = blocks_of(src), blocks_of(out)
    for key in ("pre", "mid1", "mid2", "post"):
        if before[key] != after[key]:
            fail("데이터 밖의 HTML(%s)이 달라졌습니다(중단)" % key)
    try:
        got_events = json_of(after["emb"], EMB_START)
        got_meta = json_of(after["meta"], META_START)
    except ValueError as e:
        fail("심은 일정 데이터를 다시 읽지 못했습니다: %s" % e)
    if not isinstance(got_events, list) or len(got_events) != len(events):
        fail("심은 일정 데이터가 원본과 다릅니다(%s ≠ %d)"
             % (len(got_events) if isinstance(got_events, list) else "형식 오류", len(events)))
    if got_meta.get("totals") != expected_meta.get("totals"):
        fail("심은 자료 안내(totals)가 원본과 다릅니다")
    if hot is not None:
        try:
            got_hot = json_of(after["hot"], HOT_START)
        except ValueError as e:
            fail("심은 핫토픽을 다시 읽지 못했습니다: %s" % e)
        if len(got_hot.get("items", [])) != len(hot.get("items", [])):
            fail("심은 핫토픽 개수가 원본과 다릅니다")
    for mk in HOT_MARKERS:
        if src.count(mk) != out.count(mk):
            fail("핫토픽 탭 틀(%s)이 바뀌었습니다(중단)" % mk)


def in_comment(src, idx):
    """idx가 주석(<!-- … -->) 안인지."""
    start = src.rfind("<!--", 0, idx)
    return start != -1 and start > src.rfind("-->", 0, idx)


def set_element_text(src, element_id, value):
    """id가 붙은 요소의 안쪽 글자만 바꾼다(태그 밖 글자는 그대로). 요소가 없으면 KeyError.

    같은 글자가 주석이나 본문 글자 속에 먼저 나와도 그리로 쓰지 않는다 —
    id가 여는 태그(<…>) 안에 있을 때만 그 요소로 인정한다.
    """
    marker = 'id="%s"' % element_id
    pos = 0
    while True:
        i = src.find(marker, pos)
        if i < 0:
            raise KeyError(element_id)
        pos = i + 1
        if in_comment(src, i):
            continue
        lt = src.rfind("<", 0, i)                    # 여는 태그의 시작
        if lt < 0 or src.find(">", lt, i) != -1:      # 태그 밖 글자 속의 같은 글자
            continue
        gt = src.find(">", i)                        # 여는 태그의 끝
        lt2 = src.find("<", gt)
        if gt < 0 or lt2 < 0:
            raise ValueError("%s 요소의 끝을 찾지 못했습니다" % element_id)
        inner = src[gt + 1:lt2]
        if "<" in inner:
            raise ValueError("%s 안에 다른 태그가 있습니다" % element_id)
        return src[:gt + 1] + value + src[lt2:]


def js_json_after(html, marker):
    """`var X = <JSON>;` 줄에서 마커 바로 뒤의 JSON 값 하나만 읽는다.

    마커 다음에 다른 선언(예: `var DB_NOTES = {...};\n  var CUR = [...]`)이 이어져도
    raw_decode가 첫 값의 끝에서 멈추므로 영향받지 않는다.
    """
    i = html.find(marker)
    if i < 0:
        raise ValueError("'%s'를 찾지 못했습니다" % marker.strip())
    start = i + len(marker)
    while start < len(html) and html[start] in " \t\r\n":
        start += 1
    try:
        value, _ = json.JSONDecoder().raw_decode(html, start)
    except json.JSONDecodeError as e:
        raise ValueError("'%s' 값을 JSON으로 읽지 못했습니다: %s" % (marker.strip(), e))
    return value


def facilities_of(html):
    """index.html의 시설 수 — 화면이 세는 방식과 같다: 전국 시설 DB + DB에 없는 큐레이션 분관."""
    try:
        db = js_json_after(html, "var DB = ")
        cur = js_json_after(html, "var CUR = ")
    except ValueError as e:
        raise ValueError("시설 DB를 읽지 못했습니다: %s" % e)
    if not isinstance(db, list) or not isinstance(cur, list):
        raise ValueError("시설 DB 형식이 아닙니다")
    return len(db) + sum(1 for c in cur if isinstance(c, dict) and not c.get("db"))


def hub_values(index_html, events, meta):
    """대문 1호 카드에 넣을 숫자 글자들."""
    facilities = facilities_of(index_html)
    n = len(events)
    day = str(meta.get("generated_at") or "")[:10]
    basis = "매일 새벽 자동 갱신 — 오늘·이번 주·지역·유형별로"
    if len(day) == 10:
        basis = "매일 새벽 자동 갱신(자료 기준 %s) — 오늘·이번 주·지역·유형별로" % day.replace("-", ".")
    return {"hubFacilities": "{:,}곳".format(facilities),
            "hubEvents": "{:,}건".format(n),
            "hubTagFacilities": "시설 {:,}곳".format(facilities),
            "hubTagEvents": "전시·공연 {:,}건".format(n),
            "hubBasis": basis}, facilities, n, day if len(day) == 10 else "?"


def stage_for_actions(hub_path, root):
    """GitHub Actions에서는 대문 파일도 같은 커밋에 실리게 미리 stage한다.

    워크플로의 커밋 단계는 index.html·events_cache.json만 add하므로(워크플로 파일은
    GitHub App 권한상 손대지 않는다), 대문은 여기서 stage해 두면 그 커밋에 같이 올라간다.
    로컬 실행에서는 아무것도 하지 않는다.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    rel = os.path.relpath(hub_path, root)
    rc = subprocess.call(["git", "add", "--", rel], cwd=root)
    if rc == 0:
        print("· 대문 파일 stage함(Actions 커밋에 같이 올라감): %s" % rel)
    else:
        print("::warning::대문 파일을 stage하지 못했습니다(git add %s) — 다음 실행 때 다시 시도합니다" % rel)


def sync_hub(hub_path, index_html, events, meta, root=None):
    """대문 1호 카드 숫자를 이번 수집분에 맞춘다. 실패는 경고만 — index.html 갱신을 막지 않는다."""
    if not os.path.exists(hub_path):
        print("· 대문 없음 → 건너뜀: %s" % hub_path)
        return False
    try:
        values, facilities, n, day = hub_values(index_html, events, meta)
    except ValueError as e:
        print("::warning::대문 1호 숫자를 셀 수 없어 대문은 그대로 둡니다: %s" % e)
        return False
    src = open(hub_path, encoding="utf-8").read()
    try:
        out = src
        for key in HUB_IDS:
            out = set_element_text(out, key, values[key])
        same = set_element_text(src, HUB_IDS[0], "\x00")
        for key in HUB_IDS[1:]:
            same = set_element_text(same, key, "\x00")
        got = set_element_text(out, HUB_IDS[0], "\x00")
        for key in HUB_IDS[1:]:
            got = set_element_text(got, key, "\x00")
    except (KeyError, ValueError) as e:
        print("::warning::대문 1호 숫자 자리(%s)를 찾지 못해 대문은 그대로 둡니다" % e)
        return False
    if same != got:
        print("::warning::대문에서 숫자 자리 밖의 글자가 달라져 대문은 그대로 둡니다")
        return False
    summary = "시설 {:,}곳 · 전시·공연 {:,}건 · 자료 기준 {}".format(facilities, n, day)
    if out == src:
        print("· 대문 1호 숫자 그대로: %s" % summary)
        return False
    tmp = hub_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(out)
    if open(tmp, encoding="utf-8").read() != out:
        os.remove(tmp)
        print("::warning::대문 사본을 다시 읽었더니 내용이 달라졌습니다(중단)")
        return False
    os.replace(tmp, hub_path)
    print("· 대문 1호 숫자 갱신: %s" % summary)
    if root:
        stage_for_actions(hub_path, root)
    return True


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    html_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "index.html")
    data_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, "events_cache.json")
    hub_path = sys.argv[3] if len(sys.argv) > 3 else os.path.join(root, "hub", "index.html")
    hot_path = os.path.join(here, "hot_topics.json")

    cache = load_cache(data_path)
    events, stats = normalize_events(cache["events"])
    if not events:
        fail("정규화 뒤 일정이 하나도 남지 않았습니다")
    hot = load_hot(hot_path)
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
    meta = meta_of(cache)

    src = open(html_path, encoding="utf-8").read()
    parts = blocks_of(src)
    parts["emb"] = EMB_START + dump(events) + ";"
    parts["meta"] = META_START + dump(meta) + ";"
    if hot is not None:
        warn_hot_matches(hot, events)
        parts["hot"] = HOT_START + dump(hot) + ";"
    out = "".join(parts[k] for k in ("pre", "emb", "mid1", "meta", "mid2", "hot", "post"))

    verify(src, out, events, hot, meta)

    # ── 사본 테스트: 후보를 .tmp로 써 두고, 파일에서 다시 읽어 같은 검증을 한 번 더 ──
    tmp = html_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(out)
    try:
        with open(tmp, encoding="utf-8") as f:
            back = f.read()
        if back != out:
            fail("사본을 다시 읽었더니 내용이 달라졌습니다(중단)")
        verify(src, back, events, hot, meta)
    except SystemExit:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, html_path)

    sync_hub(hub_path, out, events, meta, root=root)

    print("임베드 완료 · %s · %d건 · %.1f KB"
          % (html_path, len(events), os.path.getsize(html_path) / 1024))
    totals = cache.get("totals") or {}
    print("  전시 %s · 공연 %s · 기관 %s곳"
          % (totals.get("exhibitions", "?"), totals.get("performances", "?"), totals.get("venues", "?")))
    if hot is not None:
        print("  핫토픽 %d건 · 기준 %s · 사본 테스트 통과"
              % (len(hot.get("items", [])), hot.get("updated_at", "?")))
    else:
        print("  핫토픽: hot_topics.json 없음 → 내장 목록 유지")
    return 0


if __name__ == "__main__":
    sys.exit(main())
