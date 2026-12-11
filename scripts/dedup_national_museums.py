#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《전국 전시·공연 찾기》 파이프라인 보완 — 지방 국립박물관 13곳 품질 보정
=========================================================================
문화공공데이터광장 `API_CCA_145`(전시정보)로 들어오는 지방 국립박물관 13곳 레코드를
실제 공식 홈페이지와 대조해 확인한 세 가지 문제를 데이터 단계에서 고친다.

  ① `(가제)` 제목과 정식 제목이 따로 등록된 중복 8쌍 → 한 건으로 병합
  ② 국립부여박물관 「상설전시실 재개관」 날짜 오류(API 2026-12-15 → 공식 2027-01-26)
     및 날짜 모순(start > end) 정규화
  ③ 국립전주박물관 등 API에 늦게/누락되는 신규 테마전 보정 가이드(선택 적용)

파이썬 3.8 이상 표준 라이브러리만 쓴다. 입력은 `events_cache.json` 같은
`{"events": [...]}` 또는 events 배열 JSON, 또는 v1.2 HTML의 내장 `EVENTS_EMB`.
출력은 같은 스키마의 events 배열이므로, 기존 파이프라인의 `dedupe()` 앞/뒤 어디에 두어도 된다
(권장: `dedupe()` **앞** — 원본 중복을 먼저 정리하면 `dedupe()`가 다른 출처 병합에 집중한다).

기본 사용법
    python3 dedup_national_museums.py --events events_cache.json                # dry-run(보고만)
    python3 dedup_national_museums.py --events events_cache.json --write fixed.json
    python3 dedup_national_museums.py --html 전국_전시_공연_검색기_v1.2_달력판.html --report r.json
    python3 dedup_national_museums.py --events events_cache.json --supplements  # 누락 테마전도 추가

최모석 님 측 파이프라인에 합치는 방법
    from dedup_national_museums import fix_national_museum_events
    events, report = fix_national_museum_events(events, apply_supplements=False)
    # report["counts"] 에 병합·보정 건수가, report["actions"] 에 건별 근거가 남는다.

── 왜 이렇게 하는가 (2026-12-12 사전 조사 결과) ─────────────────
· 13곳 모두 API_CCA_145로 **부분 수집 중**이다(합계 34건). 새 파서를 13개 붙이는 것보다
  중복 병합·날짜 보정이 먼저다. 공식 사이트 직수집은 API가 늦거나 틀린 곳의 보정 소스로 쓴다.
· `(가제)` 중복은 같은 전시가 두 번 들어온 것이다. 원인은 두 갈래다.
    (가) 전시장 기록(예: `culture:국립대구박물관:142`)과 주최 기관 사본
         (예: `culture:국립중앙박물관:3548268`)이 따로 들어옴
    (나) 기획 단계의 가제가 정식 제목으로 바뀌기 전후 행이 모두 남음
· 부여 「상설전시실 재개관」은 API가 2026-12-15로 주지만 공식 사이트는 **2027-01-26 개관**이다
  (`https://buyeo.museum.go.kr/speclExhibit/list.do?key=2301110005`).
· 전주 「[테마전] 백성을 위한 기록」 2026.12.15~2027.03.16은 공식 사이트에만 있고 API에 없다.
  (API 반영은 1~2주 늦을 수 있으므로 SUPPLEMENTS는 기본 OFF, 확인 후 켠다.)
· 같은 보정이 지금은 v1.2 HTML의 자바스크립트 상수(`DUP_DROP` 6건 · `OFFICIAL_TITLE` 6건)로
  화면에서만 이뤄진다. 이 모듈을 파이프라인에 넣으면 **데이터에서** 정리되어
  HTML·미니앱·API 어느 쪽으로 내보내도 중복이 남지 않는다.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

TZ = dt.timezone(dt.timedelta(hours=9))

# ── 지방 국립박물관 13곳 ────────────────────────────────────────
# host: 공식 홈페이지 서브도메인(전시 레코드의 url로 관을 되찾을 때 쓴다)
# DB ID: 전국_문화시설_1500곳 DB의 시설 ID
NATIONAL_MUSEUMS = {
    "국립경주박물관": {"id": "MB-0711", "sido": "경상북도", "host": "gyeongju"},
    "국립광주박물관": {"id": "MB-0222", "sido": "전남광주통합특별시", "host": "gwangju"},
    "국립전주박물관": {"id": "MB-0601", "sido": "전북특별자치도", "host": "jeonju"},
    "국립대구박물관": {"id": "MB-0171", "sido": "대구광역시", "host": "daegu"},
    "국립부여박물관": {"id": "MB-0537", "sido": "충청남도", "host": "buyeo"},
    "국립공주박물관": {"id": "MB-0536", "sido": "충청남도", "host": "gongju"},
    "국립청주박물관": {"id": "MB-0496", "sido": "충청북도", "host": "cheongju"},
    "국립김해박물관": {"id": "MB-0786", "sido": "경상남도", "host": "gimhae"},
    "국립제주박물관": {"id": "MB-0862", "sido": "제주특별자치도", "host": "jeju"},
    "국립춘천박물관": {"id": "MB-0399", "sido": "강원특별자치도", "host": "chuncheon"},
    "국립나주박물관": {"id": "MB-0645", "sido": "전남광주통합특별시", "host": "naju"},
    "국립익산박물관": {"id": "MB-0600", "sido": "전북특별자치도", "host": "iksan"},
    "국립진주박물관": {"id": "MB-0787", "sido": "경상남도", "host": "jinju"},
}

HOST2MUSEUM = {m["host"]: name for name, m in NATIONAL_MUSEUMS.items()}

# ── ② 날짜 보정표 ──────────────────────────────────────────────
# 공식 홈페이지에서 직접 확인한 값만 넣는다. (추측 금지)
DATE_FIXES = [
    {
        "venue": "국립부여박물관",
        "title_contains": "상설전시실 재개관",
        # API는 2026-12-15(또는 2026-12-15~2026-12-15)로 준다. 공식 사이트는 2027-01-26 개관,
        # 종료일은 아직 게시되지 않았다("2027-01-26 ~").
        "start": "2027-01-26",
        "end": "2027-12-31",          # 미정 → 화면 계산용 잠정 종료일(공식 확정 아님)
        "note": "공식 홈페이지 기준 개관일 보정(2027-01-26), 종료일 미정",
        "evidence": "https://buyeo.museum.go.kr/speclExhibit/list.do?key=2301110005",
    },
    {
        # 국립익산박물관 「명명백백 제석사, 백제왕실 사찰을 밝히다」
        # API는 2026-11-10~2027-02-07(전시장 사본)과 2026-11-10~2027-02-09(주최 기관 사본)를
        # 둘 다 준다. 공식 홈페이지 표기는 2027-02-09 까지다.
        "venue": "국립익산박물관",
        "title_contains": "제석사",
        "start": "2026-11-10",
        "end": "2027-02-09",
        "until": "2027-02-09",         # 이 전시가 끝나면 규칙도 같이 끈다
        "note": "공식 홈페이지 기준 기간 보정(2027-02-09까지)",
        "evidence": "https://iksan.museum.go.kr/kor/html/sub02/0202.html",
    },
]

# ── ① 정식 제목 표 (공식 표기로 확인된 것만) ──────────────────
#  (a) 양쪽 모두 (가제)일 때 쓸 정식 제목, (b) API 표기가 잘려 오거나 기관명·따옴표가 섞였을 때 쓸 표기.
#  한쪽이라도 정식 제목이면 그 제목을 그대로 남기고, 아래 표에 걸리는 것만 바꾼다.
CANONICAL_TITLE = [
    # 국립공주박물관: '국립공주박물관 특별전 한국의 영산, 계룡산(가제)'와 '한국의 영산, 계룡산(가제)'
    #               두 행이 모두 (가제)로 들어온다.  공식 표기: 「한국의 영산, 계룡산」
    {"venue": "국립공주박물관", "title_contains": "계룡산",
     "title": "한국의 영산, 계룡산",
     "evidence": "https://gongju.museum.go.kr/prog/speclDspy/kor/sub02_02_01/list.do"},
    # 국립나주박물관: cultureinfo 표기가 '국립나주박물관 특별전 마한, 낯선 것을 만나다'로
    #               잘려 온다. 공식 사이트 표기는 부제까지 붙은 아래 제목이다.
    {"venue": "국립나주박물관", "title_contains": "마한, 낯선 것을 만나다",
     "title": "마한, 낯선 것을 만나다: 영산강 유역 마한의 성장과 수입 문물",
     "evidence": "https://naju.museum.go.kr/prog/spclexht/A/kor/sub02_02_01/list.do"},
    # 국립익산박물관: API 두 사본의 제목이 모두 잘려 있다(전시장 사본 '<백제 왕실 사찰, 제석사>',
    #               주최 기관 사본 '제석사 백제왕실 사찰을 밝히다'). 공식 표기는 아래 제목.
    {"venue": "국립익산박물관", "title_contains": "제석사",
     "title": "명명백백 제석사, 백제왕실 사찰을 밝히다",
     "until": "2027-02-09",
     "evidence": "https://iksan.museum.go.kr/kor/html/sub02/0202.html"},
    # 국립대구박물관: API 표기 '달구벌達句伐, 이어진 터전, 펼쳐진 세계'를 화면·HTML 표기
    #               '달구벌(達句伐): 이어진 터전, 펼쳐진 세계'로 통일한다(2026-12-12 초이·모이 합의).
    #               같은 기간의 (가제) 사본 '고대 왕국의 풍경 - 달구벌의 지배자(가제)'와 섞이지 않도록
    #               '달구벌'이 아니라 부제 '이어진 터전'으로 찾는다.
    {"venue": "국립대구박물관", "title_contains": "이어진 터전",
     "title": "달구벌(達句伐): 이어진 터전, 펼쳐진 세계",
     "until": "2027-03-07",
     "evidence": "https://daegu.museum.go.kr/prog/speclDspy/02/kor/sub03_02_02/view.do?mngNo=148"},
]

# ── ③ 누락·지연 전시 보정 가이드(선택 적용) ─────────────────────
#  사용법: --supplements 를 주면 아래 목록을 events에 더한다.
#  새 항목을 넣을 때 지켜야 할 것
#   1) 공식 홈페이지에서 제목·시작일·종료일을 **직접 확인**한 것만 넣는다(추측 금지).
#   2) id는 `official:<host>:<슬러그>` 형식 → API가 나중에 같은 전시를 넣어도 id가 겹치지 않는다.
#      (같은 전시가 API로도 들어오면 제목·기간이 같으므로 아래 병합 규칙이 알아서 합친다)
#   3) `until`(이 날짜까지 보충)을 적어 두면, API 반영이 확인된 뒤 이 항목을 지울 때 판단이 쉽다.
SUPPLEMENTS = [
    {
        # 2026-12-12 기준 API_CCA_145에 없는 신규 테마전(공식 사이트 확인).
        "id": "official:jeonju-theme-2026-record",
        "venue": "국립전주박물관",
        "title": "[테마전] 백성을 위한 기록",
        "start_date": "2026-12-15",
        "end_date": "2027-03-16",
        "url": "https://jeonju.museum.go.kr/special.es?mid=a10201010000",
        "note": "공식 홈페이지 확인 · API_CCA_145 미반영",
        "source": "official-nm",
        "source_label": "국립전주박물관 공식 홈페이지",
        "until": "2027-03-16",
        "evidence": "https://jeonju.museum.go.kr/special.es?mid=a10201010000",
    },
]

# ── 병합 임계값 ────────────────────────────────────────────────
#  bigram 포함률: 짧은 제목의 2글자 묶음이 긴 제목에 얼마나 들어 있는지(0~1).
#   · 익산 「<백제 왕실 사찰, 제석사>」 ↔ 「제석사 백제왕실 사찰을 밝히다」 = 1.00
#   · 김해 「가야의 무역항, 창원 현동(가제)」 ↔ 「창원 현동 사람들 이야기…」 = 0.44
#   · 대구 「고대 유물에 담긴 나무이야기(가제)」 ↔ 「보존과학자가 들려주는 고대 나무 이야기」 = 0.45
#   · 전혀 다른 전시(「강원의 고대」 ↔ 「강원의 통일신라」) = 0.33
BIGRAM_MIN_GAJE = 0.30        # 한쪽만 (가제)일 때: 기간이 겹치면 이 정도면 같은 전시로 본다
BIGRAM_MIN_PLAIN = 0.60       # 둘 다 정식 제목일 때: 제목이 거의 같아야 한다
TOKEN_MIN_PLAIN = 0.60        # 어순만 다른 제목(나주 「모던시대…」 2건) 보조 판정
DAY_TOLERANCE = 1             # 기간 겹침 판정 여유(김해 09-18 vs 09-19)

STOPWORDS = {"특별전", "테마전", "기획전", "전시", "국립", "박물관", "미술관", "및", "개최"}


# ── 문자열 유틸 ────────────────────────────────────────────────
def _today():
    return dt.datetime.now(TZ).date()


def now_iso():
    return dt.datetime.now(TZ).replace(microsecond=0).isoformat()


def has_gaje(title):
    return bool(re.search(r"\(\s*가제\s*\)", title or ""))


def strip_gaje(title):
    t = re.sub(r"\s*\(\s*가제\s*\)\s*", " ", title or "")
    return re.sub(r"\s+", " ", t).strip()


def core_title(title):
    """비교용 제목: (가제)·괄호·따옴표를 걷어낸다.

    〈…〉 《…》 <…> 는 전시명을 강조하는 표시라 **내용은 남기고** 괄호만 지운다.
    (예: '<백제 왕실 사찰, 제석사>'의 속을 지우면 제목이 통째로 사라진다)
    [ … ] · ( … ) 는 부제·주석이라 통째로 지운다.
    """
    t = strip_gaje(title)
    t = re.sub(r"[〈《<]\s*([^〉》>]*?)\s*[〉》>]", r" \1 ", t)
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", t)
    t = t.replace("‘", " ").replace("’", " ").replace("'", " ").replace('"', " ")
    return re.sub(r"\s+", " ", t).strip()


def norm_key(title):
    return re.sub(r"[^0-9a-z가-힣]+", "", core_title(title).lower())


def bigrams(title):
    s = norm_key(title)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def bigram_containment(a, b):
    A, B = bigrams(a), bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / min(len(A), len(B))


def tokens(title):
    return {w for w in re.split(r"[^0-9a-z가-힣]+", core_title(title).lower())
            if len(w) >= 2 and w not in STOPWORDS}


def token_containment(a, b):
    A, B = tokens(a), tokens(b)
    if not A or not B:
        return 0.0
    return len(A & B) / min(len(A), len(B))


def _d(v):
    try:
        return dt.date(*(int(x) for x in str(v).split("-")[:3]))
    except (TypeError, ValueError):
        return None


def periods_touch(a, b, tol=DAY_TOLERANCE):
    sa, ea, sb, eb = _d(a.get("start_date")), _d(a.get("end_date")), _d(b.get("start_date")), _d(b.get("end_date"))
    if not (sa and ea and sb and eb):
        return False
    t = dt.timedelta(days=tol)
    return not (ea + t < sb or eb + t < sa)


def same_period(a, b):
    return (a.get("start_date") == b.get("start_date")
            and a.get("end_date") == b.get("end_date"))


# ── 관 판별·정규화 ─────────────────────────────────────────────
def museum_of(e):
    """레코드가 어느 지방 국립박물관 것인지. venue_name 우선, 없으면 공식 홈페이지 host."""
    v = e.get("venue_name") or ""
    for name in NATIONAL_MUSEUMS:
        if name in v:
            return name
    m = re.search(r"https?://([a-z0-9-]+)\.museum\.go\.kr", e.get("url") or "", re.I)
    if m and m.group(1).lower() in HOST2MUSEUM:
        return HOST2MUSEUM[m.group(1).lower()]
    return None


def normalize_venue(e, museum):
    """관 이름·시도·시설ID를 13곳 기준으로 맞춘다.

    API가 전시장을 '국립중앙박물관'으로 주고 url만 지방관인 경우를 바로잡고,
    이미 관 이름이 맞아도 시도·시설ID가 비어 있으면 채운다.
    관 이름을 바로잡을 때는 **시도도 같이** 바로잡는다 — API가 '국립중앙박물관 + 서울특별시'로
    준 지방관 전시를 이름만 바꾸면 지역이 서울로 남아 지역 버튼에서 엉뚱한 곳에 묶인다.
    (v1.2 HTML도 같은 일을 normalizeEvents()에서 한다. 데이터 단계에서 하면 화면 코드가 필요 없다.)
    """
    meta = NATIONAL_MUSEUMS[museum]
    changed = False
    if e.get("venue_name") != museum:
        e["venue_name"] = museum
        e["sido"] = meta["sido"]
        changed = True
    if not e.get("sido"):
        e["sido"] = meta["sido"]
        changed = True
    if e.get("facility_id") in (None, "", "MB-0001"):
        e["facility_id"] = meta["id"]
        changed = True
    return changed


# ── 병합 ───────────────────────────────────────────────────────
def _score(e):
    """남길 레코드 고르기: 현장 기록·정식 제목·링크가 있는 쪽을 남긴다."""
    s = 0
    if e.get("url"):
        s += 1
    if e.get("place"):
        s += 2
    if not has_gaje(e.get("title")):
        s += 2
    if not str(e.get("id", "")).startswith("culture:국립중앙박물관"):
        s += 1
    if e.get("source") == "culture":
        s += 1
    if e.get("poster"):
        s += 1
    return s


def _merge_reason(a, b):
    """두 레코드를 같은 전시로 볼 근거. 없으면 None."""
    if (a.get("kind") or "전시") != (b.get("kind") or "전시"):
        return None                                     # 전시와 공연은 합치지 않는다
    if not periods_touch(a, b):
        return None
    ga, gb = has_gaje(a.get("title")), has_gaje(b.get("title"))
    if ga != gb:
        if same_period(a, b):
            return "가제↔정식(같은 기간)"
        if bigram_containment(a.get("title"), b.get("title")) >= BIGRAM_MIN_GAJE:
            return "가제↔정식(제목 유사 %.2f)" % bigram_containment(a.get("title"), b.get("title"))
        return None
    if ga and gb:
        if same_period(a, b) or bigram_containment(a.get("title"), b.get("title")) >= BIGRAM_MIN_GAJE:
            return "가제↔가제(같은 전시 두 사본)"
        return None
    bc = bigram_containment(a.get("title"), b.get("title"))
    tc = token_containment(a.get("title"), b.get("title"))
    if bc >= BIGRAM_MIN_PLAIN or tc >= TOKEN_MIN_PLAIN:
        return "정식 제목 사본(제목 유사 %.2f/%.2f)" % (bc, tc)
    if norm_key(a.get("title")) and norm_key(a.get("title")) == norm_key(b.get("title")):
        return "같은 제목(기간만 다름)"
    return None


def _merge_two(keep, drop, reason):
    """keep에 drop의 빈 칸을 채우고 흔적을 남긴다. 반환: (keep, action)."""
    KEEP = ("source", "source_label", "id", "fetched_at")
    for k, v in drop.items():
        if k in KEEP or k == "merged_from":
            continue
        if keep.get(k) in (None, "", []):
            keep[k] = v
    merged = list(keep.get("merged_from") or []) + [drop.get("id")]
    merged += list(drop.get("merged_from") or [])
    keep["merged_from"] = sorted({x for x in merged if x and x != keep.get("id")})
    note = keep.get("note") or ""
    if "중복 정리" not in note:
        note = (note + " · " if note else "") + "중복 정리(%s)" % reason
    keep["note"] = note
    return keep, {
        "type": "merge",
        "venue": keep.get("venue_name"),
        "reason": reason,
        "kept": {"id": keep.get("id"), "title": keep.get("title"),
                 "start_date": keep.get("start_date"), "end_date": keep.get("end_date")},
        "dropped": {"id": drop.get("id"), "title": drop.get("title"),
                    "start_date": drop.get("start_date"), "end_date": drop.get("end_date")},
    }


def _rule_active(rule):
    """보정 규칙의 수명(until)이 지났으면 적용하지 않는다(같은 제목의 다음 전시를 잘못 고치지 않게)."""
    until = rule.get("until")
    return not until or _today().isoformat() <= until


def _add_note(e, text):
    """note에 표시를 한 번만 남긴다(같은 입력을 두 번 돌려도 note가 길어지지 않게)."""
    note = e.get("note") or ""
    if text in note:
        return
    e["note"] = (note + " · " if note else "") + text


def _apply_canonical_title(e, museum, actions):
    """제목을 공식 표기로 맞춘다(확인된 표만). (가제)가 남으면 떼고 표시를 남긴다."""
    for rule in CANONICAL_TITLE:
        if rule["venue"] != museum or not _rule_active(rule):
            continue
        if rule["title_contains"] not in (e.get("title") or ""):
            continue
        if e["title"] == rule["title"]:
            return
        before = e["title"]
        e["title"] = rule["title"]
        e["note"] = ((e.get("note") or "") + " · " if e.get("note") else "") + "정식 제목"
        actions.append({"type": "title_fixed", "venue": museum, "reason": "공식 표기",
                        "before": before, "after": e["title"],
                        "evidence": rule.get("evidence"), "id": e.get("id")})
        return
    # 대응하는 정식 제목을 모르면 (가제)만 떼고 표시를 남긴다(사용자에게 '가제'임을 알린다).
    if has_gaje(e.get("title")):
        before = e["title"]
        e["title"] = strip_gaje(e["title"])
        e["note"] = ((e.get("note") or "") + " · " if e.get("note") else "") + "가제"
        actions.append({"type": "gaje_stripped", "venue": museum, "before": before,
                        "after": e["title"], "id": e.get("id")})


def _apply_date_fixes(e, museum, actions):
    """② 날짜 보정표 + start > end 정규화."""
    for rule in DATE_FIXES:
        if rule["venue"] != museum or not _rule_active(rule):
            continue
        if rule["title_contains"] not in (e.get("title") or ""):
            continue
        before = (e.get("start_date"), e.get("end_date"))
        if e.get("start_date") != rule["start"]:
            e["start_date"] = rule["start"]
        end = e.get("end_date")
        if not end or not _d(end) or (rule.get("end") and _d(end) < _d(rule["end"])):
            e["end_date"] = rule["end"] or end
        if (e.get("start_date"), e.get("end_date")) != before:
            e["note"] = ((e.get("note") or "") + " · " if e.get("note") else "") + rule["note"]
            actions.append({"type": "date_fixed", "venue": museum, "reason": rule["note"],
                            "before": before, "after": (e.get("start_date"), e.get("end_date")),
                            "evidence": rule.get("evidence"), "id": e.get("id")})
    # 일반 규칙: 시작일이 종료일보다 뒤면 서로 바꾼다(날짜 모순 정규화).
    s, en = _d(e.get("start_date")), _d(e.get("end_date"))
    if s and en and s > en:
        e["start_date"], e["end_date"] = en.isoformat(), s.isoformat()
        e["note"] = ((e.get("note") or "") + " · " if e.get("note") else "") + "날짜 순서 보정"
        actions.append({"type": "date_swapped", "venue": museum,
                        "before": (s.isoformat(), en.isoformat()),
                        "after": (e["start_date"], e["end_date"]), "id": e.get("id")})
    # 상설·미정 센티널은 값은 두고 표시만 남긴다(화면의 마감 배지가 9999년을 만나지 않게 별도 처리).
    if en and en.year >= 2100:
        _add_note(e, "상설(종료일 미정)")


def _supplement_events(existing, venues=NATIONAL_MUSEUMS.keys(), until=None):
    """누락·지연 전시 보충 목록 → EVENTS_EMB 형식 레코드."""
    out, actions = [], []
    have = {(e.get("venue_name"), norm_key(e.get("title"))) for e in existing}
    limit = until or _today().isoformat()
    for s in SUPPLEMENTS:
        if s["venue"] not in venues:
            continue
        if s.get("until") and s["until"] < limit:
            continue
        if (s["venue"], norm_key(s["title"])) in have:
            continue
        meta = NATIONAL_MUSEUMS[s["venue"]]
        ev = {
            "id": s["id"],
            "kind": "전시",
            "title": s["title"],
            "venue_name": s["venue"],
            "facility_id": meta["id"],
            "sido": meta["sido"],
            "place": "",
            "start_date": s["start_date"],
            "end_date": s["end_date"],
            "time_text": "",
            "fee": "",
            "url": s["url"],
            "source": s["source"],
            "source_label": s["source_label"],
            "verified": True,
            "fetched_at": now_iso(),
            "note": s["note"],
        }
        out.append(ev)
        actions.append({"type": "supplement_added", "venue": s["venue"], "title": s["title"],
                        "period": "%s~%s" % (s["start_date"], s["end_date"]),
                        "evidence": s.get("evidence")})
    return out, actions


def fix_national_museum_events(events, apply_supplements=False, supplement_until=None,
                               verbose=False):
    """지방 국립박물관 13곳 레코드를 보정한다.

    반환: (events, report)
      report = {"generated_at", "counts": {...}, "actions": [...], "dropped_ids": [...]}
    """
    events = [dict(e) for e in events]           # 원본을 건드리지 않는다
    actions = []

    # 1) 관 판별 + venue 정규화
    venue_fixed = 0
    for e in events:
        m = museum_of(e)
        if not m:
            continue
        if normalize_venue(e, m):
            venue_fixed += 1
            actions.append({"type": "venue_fixed", "id": e.get("id"),
                            "venue": m, "url": e.get("url")})

    # 2) 관별 병합 (제목 유사 + 기간 겹침)
    by_venue = {}
    for e in events:
        m = museum_of(e)
        if m:
            by_venue.setdefault(m, []).append(e)
    dropped_ids = set()
    dropped_obj = set()                      # 병합으로 빠진 행(객체 동일성으로 센다)
    merged_pairs = 0
    for museum, rows in by_venue.items():
        rows.sort(key=lambda e: (-_score(e), e.get("id") or ""))     # 남길 후보를 앞으로
        alive = []
        for e in rows:
            hit = None
            for other in alive:
                reason = _merge_reason(other, e)
                if reason:
                    hit = (other, reason)
                    break
            if hit:
                other, reason = hit
                keep, drop = (other, e) if _score(other) >= _score(e) else (e, other)
                keep, action = _merge_two(keep, drop, reason)
                merged_pairs += 1
                actions.append(action)
                dropped_ids.add(drop.get("id"))
                dropped_obj.add(id(drop))
                if keep is not other:                 # 순서가 뒤집힌 경우 교체
                    alive.remove(other)
                    alive.append(keep)
                continue
            alive.append(e)
        by_venue[museum] = alive

    # 3) 제목·날짜 보정
    for museum, rows in by_venue.items():
        for e in rows:
            _apply_canonical_title(e, museum, actions)
            _apply_date_fixes(e, museum, actions)

    # 4) 병합 결과로 events 재구성 — **원래 순서를 지킨다**.
    #    (관별로 모아 뒤에 붙이면 두 번째 실행에서 순서가 달라져 '같은 입력 → 같은 출력'이 깨진다.
    #     파이프라인은 수집 순서를 그대로 두고 뒤에서 dedupe()·정렬을 하므로 이 순서를 지켜야 한다.)
    alive_obj = {id(e) for rows in by_venue.values() for e in rows}
    result, nm_out, kept = [], [], []
    for e in events:
        if id(e) in dropped_obj:
            continue
        if museum_of(e):
            if id(e) not in alive_obj:                    # 다른 행에 합쳐진 사본
                continue
            nm_out.append(e)
        else:
            kept.append(e)                                # 국립박물관이 아닌 레코드는 그대로 통과
        result.append(e)

    # 5) 누락·지연 전시 보충(선택)
    supplements = []
    if apply_supplements:
        supplements, sup_actions = _supplement_events(nm_out + kept,
                                                      until=supplement_until)
        actions.extend(sup_actions)

    result = result + supplements
    counts = {
        "input": len(events),
        "output": len(result),
        "national_museum_rows_in": sum(len(v) for v in _group_input(events).values()),
        "national_museum_rows_out": len(nm_out) + len(supplements),
        "merged_pairs": merged_pairs,
        "merged_rows_removed": len(dropped_ids),
        "venue_fixed": venue_fixed,
        "title_fixed": sum(1 for a in actions if a["type"] in ("title_fixed", "gaje_stripped")),
        "date_fixed": sum(1 for a in actions if a["type"] in ("date_fixed", "date_swapped")),
        "supplemented": len(supplements),
    }
    report = {"generated_at": now_iso(), "counts": counts, "actions": actions,
              "dropped_ids": sorted(x for x in dropped_ids if x)}
    if verbose:
        print_report(report)
    return result, report


def _group_input(events):
    g = {}
    for e in events:
        m = museum_of(e)
        if m:
            g.setdefault(m, []).append(e)
    return g


# ── 입력/출력 ──────────────────────────────────────────────────
def load_events(path):
    """events 배열 JSON · {"events":[...]} JSON · HTML(EVENTS_EMB) 셋 다 읽는다."""
    txt = open(path, encoding="utf-8").read()
    if path.lower().endswith((".html", ".htm")) or "var EVENTS_EMB" in txt[:400000]:
        m = re.search(r"var\s+EVENTS_EMB\s*=\s*(\[.*?\]);\s*\n", txt, re.S)
        if not m:
            raise SystemExit("EVENTS_EMB를 찾지 못했습니다: %s" % path)
        return json.loads(m.group(1))
    data = json.loads(txt)
    if isinstance(data, dict):
        return data.get("events") or []
    return data


def write_events(events, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def print_report(report):
    c = report["counts"]
    print("\n지방 국립박물관 보정 결과")
    print("  입력 %d건 → 출력 %d건 (국립박물관 %d → %d건)"
          % (c["input"], c["output"], c["national_museum_rows_in"], c["national_museum_rows_out"]))
    print("  병합 %d쌍(%d행 제거) · venue 정규화 %d건 · 제목 %d건 · 날짜 %d건 · 보충 %d건"
          % (c["merged_pairs"], c["merged_rows_removed"], c["venue_fixed"],
             c["title_fixed"], c["date_fixed"], c["supplemented"]))
    for a in report["actions"]:
        if a["type"] == "merge":
            print("  [병합] %s" % a["venue"])
            print("      남김 : %s | %s | %s~%s" % (a["kept"]["id"], a["kept"]["title"],
                                                a["kept"]["start_date"], a["kept"]["end_date"]))
            print("      삭제 : %s | %s | %s~%s  (%s)" % (a["dropped"]["id"], a["dropped"]["title"],
                                                     a["dropped"]["start_date"], a["dropped"]["end_date"],
                                                     a["reason"]))
        elif a["type"] in ("title_fixed", "gaje_stripped"):
            print("  [제목] %s : %s → %s" % (a.get("venue"), a.get("before"), a.get("after")))
        elif a["type"] in ("date_fixed", "date_swapped"):
            print("  [날짜] %s : %s → %s (%s)" % (a.get("venue"), a.get("before"), a.get("after"),
                                               a.get("reason", "")))
        elif a["type"] == "supplement_added":
            print("  [보충] %s · %s · %s" % (a["venue"], a["title"], a["period"]))
        elif a["type"] == "venue_fixed":
            print("  [장소] %s → %s (%s)" % (a.get("id"), a.get("venue"), a.get("url", "")[:60]))


def main():
    ap = argparse.ArgumentParser(
        description="지방 국립박물관 13곳(API_CCA_145) 중복 병합·날짜 보정 (dry-run 기본)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""예시
  python3 dedup_national_museums.py --events events_cache.json
      보정 내역만 보고(파일을 쓰지 않는다)
  python3 dedup_national_museums.py --events events_cache.json --write events_fixed.json --report r.json
      보정한 events와 근거 보고서를 저장
  python3 dedup_national_museums.py --html 전국_전시_공연_검색기_v1.2_달력판.html
      v1.2 HTML의 내장 EVENTS_EMB로 같은 점검(화면은 건드리지 않는다)
  python3 dedup_national_museums.py --events events_cache.json --supplements
      API에 없는 전주 테마전까지 보충
""")
    ap.add_argument("--events", default="", help="events_cache.json / events 배열 JSON")
    ap.add_argument("--html", default="", help="EVENTS_EMB가 든 HTML(읽기 전용)")
    ap.add_argument("--write", default="", help="보정한 events JSON 저장 경로(--write 없으면 dry-run)")
    ap.add_argument("--report", default="", help="근거 보고서 JSON 저장 경로")
    ap.add_argument("--supplements", action="store_true", help="누락·지연 전시 보충 목록도 추가")
    ap.add_argument("--quiet", action="store_true", help="건별 내역을 출력하지 않는다")
    args = ap.parse_args()

    src = args.events or args.html
    if not src:
        ap.error("--events 또는 --html 중 하나가 필요합니다.")
    events = load_events(src)
    fixed, report = fix_national_museum_events(events, apply_supplements=args.supplements,
                                               verbose=not args.quiet)
    report["input_path"] = os.path.abspath(src)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        print("보고서: %s" % args.report)
    if args.write:
        write_events(fixed, args.write)
        print("저장: %s (%d건)" % (args.write, len(fixed)))
    else:
        print("(dry-run) 파일을 쓰지 않았습니다. --write 로 저장할 수 있습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
