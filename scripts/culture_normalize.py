#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수집 데이터 정규화 — 수집기(fetch)·임베더(embed)가 함께 쓰는 핵심 규칙 네 가지.

1) 지방 국립박물관 정정: 국립중앙박물관 목록에 섞여 들어오는 지방관 전시를
   링크 도메인(jinju·naju·jeonju·gimhae·gongju·jeju·cheongju·daegu·chuncheon·
   buyeo·gyeongju·iksan·gwangju.museum.go.kr)으로 보고 기관명·지역(sido)을 바로잡는다.
2) 교차출처 중복 병합: ID가 달라도 출처가 다르고 제목(‘(가제)’ 접두·접미 포함)·일정·
   기관이 사실상 같으면 한 건으로 합치고, 합쳐진 쪽은 `also_in`에 남긴다.
3) 시작일 > 종료일 모순 항목 제거.
4) 광주·전남 → ‘전남광주통합특별시’ 통일 (전남 소재 기관 포함).

merge/normalize는 원본을 바꾸지 않고 새 목록을 돌려준다.
"""
import difflib
import re

JEONNAM_GWANGJU = "전남광주통합특별시"

# 도메인 → (기관 정식 이름, 시·도)
MUSEUM_DOMAIN = {
    "jinju": ("국립진주박물관", "경상남도"),
    "naju": ("국립나주박물관", JEONNAM_GWANGJU),
    "jeonju": ("국립전주박물관", "전북특별자치도"),
    "gimhae": ("국립김해박물관", "경상남도"),
    "gongju": ("국립공주박물관", "충청남도"),
    "jeju": ("국립제주박물관", "제주특별자치도"),
    "cheongju": ("국립청주박물관", "충청북도"),
    "daegu": ("국립대구박물관", "대구광역시"),
    "chuncheon": ("국립춘천박물관", "강원특별자치도"),
    "buyeo": ("국립부여박물관", "충청남도"),
    "gyeongju": ("국립경주박물관", "경상북도"),
    "iksan": ("국립익산박물관", "전북특별자치도"),
    "gwangju": ("국립광주박물관", JEONNAM_GWANGJU),
}
MUSEUM_RE = re.compile(r"^https?://([a-z0-9-]+)\.museum\.go\.kr", re.I)

# 광주·전남 표기를 통합특별시 하나로 모은다.
SIDO_UNIFY = {
    "광주광역시": JEONNAM_GWANGJU,
    "광주": JEONNAM_GWANGJU,
    "전라남도": JEONNAM_GWANGJU,
    "전남": JEONNAM_GWANGJU,
    "전남광주": JEONNAM_GWANGJU,
    "광주전남": JEONNAM_GWANGJU,
    "전라남도광주시": JEONNAM_GWANGJU,
}

GAJE_RE = re.compile(r"[\(\[\{〈《<]\s*가?\s*제\s*[\)\]\}〉》>]")          # (가제) · [가제] · 〈가제〉 …
BRACKET_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]|〈[^〉]*〉|《[^》]*》|<[^>]*>")


def _title_key(t):
    """중복 판정용 제목: ‘(가제)’ 표기와 괄호 속 한자·설명을 지우고 글자만 남긴다."""
    t = GAJE_RE.sub("", str(t or ""))
    t = BRACKET_RE.sub("", t)
    return re.sub(r"[\s\W_]+", "", t).lower()


def _title_chars(t):
    """괄호를 지우지 않은 비교용 제목(괄호 안이 실제 작품명인 경우가 있다)."""
    t = GAJE_RE.sub("", str(t or ""))
    return re.sub(r"[^0-9a-z가-힣]+", "", t.lower())


def _cmp_key(t):
    """중복 판정에 실제로 쓰는 제목 키.
    ‘연극 <…>’처럼 괄호 밖이 종류 이름뿐이면 괄호를 지운 키가 ‘연극’만 남아
    다른 작품끼리 같아지므로, 그때는 괄호 안까지 살린 키를 쓴다."""
    v = _title_key(t)
    return v if len(v) >= 4 else _title_chars(t)


def _venue_key(v):
    return re.sub(r"[\s\W_]+", "", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", str(v or "")).lower())


def _title_same(a, b):
    x, y = _cmp_key(a), _cmp_key(b)
    if not x or not y or len(x) < 3 or len(y) < 3:
        return False
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if short in long_:
        extra = long_.replace(short, "", 1)
        # ‘…일반권’·‘…전회차’처럼 티켓 종류만 붙은 경우만 같은 작품으로 본다.
        # ‘청소년극 페스티벌’+‘만화의 이해’/‘목덜미’처럼 서로 다른 작품명이 붙은 것은 묶지 않는다.
        if len(short) >= 6 and len(extra) <= 3 and not re.search(r"[0-9]|시즌|플러스|part|2부", extra):
            return True
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.93


def _venue_same(a, b):
    x, y = _venue_key(a), _venue_key(b)
    if not x or not y:
        return True                      # 한쪽 기관명이 비어 있으면 제목·일정으로만 본다
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    return len(short) >= 4 and short in long_


def _period_ok(a, b):
    sa, ea = a.get("start_date") or "", a.get("end_date") or ""
    sb, eb = b.get("start_date") or "", b.get("end_date") or ""
    if not (sa and ea and sb and eb):
        return False
    if (sa, ea) == (sb, eb):
        return True
    return (sa <= sb and ea >= eb) or (sb <= sa and eb >= ea)


def fix_museum(e):
    """지방 국립박물관 링크면 기관명·지역을 바로잡는다. 고친 경우 True."""
    m = MUSEUM_RE.match(str(e.get("url") or ""))
    if not m or m.group(1) not in MUSEUM_DOMAIN:
        return False
    name, sido = MUSEUM_DOMAIN[m.group(1)]
    venue = str(e.get("venue_name") or "")
    if venue and not venue.startswith("국립중앙박물관") and venue != name:
        return False                      # 이미 다른 기관으로 적혀 있으면 손대지 않는다
    if venue == name and (e.get("sido") or "") == sido:
        return False
    e["venue_name"] = name
    e["sido"] = sido
    e["facility_id"] = None
    return True


def unify_sido(e):
    cur = str(e.get("sido") or "").strip()
    new = SIDO_UNIFY.get(cur)
    if new and cur != new:
        e["sido"] = new
        return True
    return False


def _score(e):
    """합칠 때 대표로 남길 기록 고르기: 공식 홈페이지 기록 > 링크·설명·포스터가 찬 기록."""
    s = 0
    if e.get("source") not in ("culture", "cultureinfo"):
        s += 2
    for k in ("url", "poster", "fee", "note", "place", "venue_name"):
        if e.get(k):
            s += 1
    return s


def merge_cross_source(events):
    """출처가 다른 같은 전시·공연을 하나로 합친다. (남긴 목록, 병합 건수, 묶음 수)"""
    kept, clusters, removed = [], 0, 0
    for e in events:
        hit = None
        for cand in kept:
            if cand.get("source") == e.get("source"):
                continue
            if (cand.get("kind") or "전시") != (e.get("kind") or "전시"):
                continue
            if not _period_ok(cand, e):
                continue
            if not _title_same(cand.get("title"), e.get("title")):
                continue
            if not _venue_same(cand.get("venue_name"), e.get("venue_name")):
                continue
            hit = cand
            break
        if hit is None:
            kept.append(e)
            continue
        clusters += 1
        removed += 1
        keep, drop = (hit, e) if _score(hit) >= _score(e) else (e, hit)
        if keep is not hit:                                  # 대표가 바뀌면 자리를 바꾼다
            kept[kept.index(hit)] = keep
        keep.setdefault("also_in", []).append({
            "source": drop.get("source"), "source_label": drop.get("source_label"),
            "id": drop.get("id"), "start_date": drop.get("start_date"),
            "end_date": drop.get("end_date"), "venue_name": drop.get("venue_name"),
        })
        for k, v in drop.items():
            if v not in ("", None, [], {}) and k != "also_in" and not keep.get(k):
                keep[k] = v
    return kept, removed, clusters


def normalize(events):
    """네 규칙을 차례로 적용한다. (정규화된 목록, 통계 dict)"""
    stats = {"museum_fixed": 0, "sido_unified": 0, "date_dropped": 0,
             "dedupe_merged": 0, "dedupe_clusters": 0, "base_total": len(events or [])}
    out = []
    for e in events or []:
        if not isinstance(e, dict):
            continue
        e = dict(e)
        if fix_museum(e):
            stats["museum_fixed"] += 1
        if unify_sido(e):
            stats["sido_unified"] += 1
        s, t = e.get("start_date"), e.get("end_date")
        if s and t and s > t:            # 3) 시작일이 종료일보다 뒤 → 모순 항목 제거
            stats["date_dropped"] += 1
            continue
        out.append(e)
    out, stats["dedupe_merged"], stats["dedupe_clusters"] = merge_cross_source(out)
    return out, stats


def adjustments_of(stats):
    """index.html ‘자료 안내’ 패널에 보여 줄 보정 내역."""
    return {
        "base_total": stats.get("base_total", 0),
        "dedupe_clusters": stats.get("dedupe_clusters", 0),
        "dedupe_removed": stats.get("dedupe_merged", 0),
        "museum_fixed": stats.get("museum_fixed", 0),
        "sido_normalized": stats.get("sido_unified", 0),
        "date_range_fixed": stats.get("date_dropped", 0),
        "note": "내용 규칙 반영: 지방 국립박물관 기관·지역 정정, 교차출처 중복 병합, "
                "시작>종료 제거, 광주/전남 통합",
    }
