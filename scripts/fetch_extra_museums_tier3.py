#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《전국 전시·공연 찾기》 파이프라인 보완 3순위 — 국공립·대학박물관 14곳 수집기
==========================================================================
인증키·브라우저 없이 `python3` 표준 라이브러리(`urllib`)만으로 수집한다.
`fetch_extra_museums_tier2.py`의 공통 함수(요청·기간 해석·창 필터)를 그대로 가져다 쓰므로,
세 파일을 같은 `scripts/` 폴더에 두고 `EXTRA_SOURCES + TIER2_SOURCES + TIER3_SOURCES`로
이어 붙이면 그대로 동작한다(스키마·필드 이름은 기존 파이프라인과 같다).

수집 대상 (2026-12-17 조사 `museum_survey_20261217/survey.md`의 P1 판정 중
"목록에 기간이 문자로 있고 요청 1~2회로 끝나는 곳"만 골랐다)

  sid        기관                          지역        방식                  요청 수
  ---------  ----------------------------  ----------  --------------------  ------------------
  craft      서울공예박물관                서울 종로   정적 HTML(현재전시)   1
  ulsan      울산박물관                    울산 남구   목록 + 상세(N+1)      1 + 진행전시 수
  i815       독립기념관                    충남 천안   정적 HTML             1
  korea      고려대학교박물관              서울 성북   정적 HTML(이전전시)   1
  kookmin    국민대학교 명원박물관         서울 성북   정적 HTML             1
  snu        서울대학교박물관              서울 관악   정적 HTML             1
  yonsei     연세대학교박물관              서울 서대문 정적 HTML(한 페이지) 1
  hanyang    한양대학교박물관              서울 성동   목록(+제목 잘린 것만 상세) 1~2
  bnue       부산교육대학교 교육박물관     부산 연제   정적 HTML             1
  kangwon    강원대학교 중앙박물관         강원 춘천   정적 HTML             1
  ywmuseum   연세대학교 원주박물관         강원 원주   정적 HTML             1
  chungbuk   충북대학교박물관              충북 청주   정적 HTML(홈 특별전시) 1
  gnu        경상국립대학교박물관          경남 진주   정적 HTML             1
  kunsan     국립군산대학교미술관          전북 군산   정적 HTML(표)         1

기본 사용법
    python3 fetch_extra_museums_tier3.py                 # 14곳 전부 수집 → events_tier3.json
    python3 fetch_extra_museums_tier3.py --only craft,ulsan
    python3 fetch_extra_museums_tier3.py --dry-run       # 파일을 쓰지 않고 건수·필드만
    python3 fetch_extra_museums_tier3.py --verify        # 상세·포스터 URL HTTP 200까지 확인

기존 파이프라인에 합치는 방법
    from fetch_extra_museums_tier3 import TIER3_SOURCES, merge_tier3_duplicates
    SOURCES = ... + TIER3_SOURCES
    all_events, _ = merge_tier3_duplicates(all_events)     # dedupe() 앞
  `fetch_culture_events.py`의 main()에 이미 들어가 있다(정리 내역은 캐시 `tier3_fix`).

설계 원칙 (1·2순위 모듈과 동일)
  · 실패한 출처는 예외를 올리지 않고 (빈 목록, 오류 메시지)로 돌려준다 → 그 출처만 건너뛴다.
  · id는 `<sid>:<기관 내 고유키>` → 기존 출처와 겹치지 않고, 재수집해도 같은 id가 나온다(멱등).
  · 날짜는 모두 `YYYY-MM-DD`로 정규화하고, 시작>종료·센티널(상설)은 걸러 낸다.
  · 사이트당 요청 1~2회, 요청 사이 0.6초, 4xx는 재시도하지 않는다.

수집하지 않는 곳 (2026-12-17 판단 · 조사 문서 9절)
  · 국립고궁박물관 — 3회 요청 중 2회가 본문을 보내지 않고 끊겼다(타임아웃). 값은 좋지만
    (현재전시 2건) 붙들고 있으면 자동 갱신이 길어져 이번 판에서는 뺀다. 국내망에서 안정되면 붙인다.
  · 국립광주박물관 — 현재·예정 전시가 없다(빈 목록).
  · 나머지 대학박물관 — 목록에 기간이 없거나(P2) 스크립트로만 목록을 그려(P3) 등록일이
    전시 시작일로 들어갈 위험이 있다. '기간 없이 제목만' 방식은 달력에서 하루짜리 전시가 되므로 넣지 않는다.
"""

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from fetch_extra_museums_tier2 import (                       # noqa: E402
    _blocks, _keep, _MERGE_KEEP, _notes, abs_url, fetch_text, find_overlaps,
    http_status, log, now_iso, parse_period, strip_tags, today,
)

SCHEMA_VERSION = "1.0"

# ── 엔드포인트 (2026-12-17 실측, 모두 HTTP 200) ─────────────────
URLS = {
    "craft":     "https://craftmuseum.seoul.go.kr/exhibit/plan/list/1",
    "ulsan":     "https://www.ulsan.go.kr/s/museum/event/siList.do?mId=001003002001000000",
    "i815":      "https://i815.or.kr/2018/exhibit/special.do",
    "korea":     "http://museum.korea.ac.kr/2018/html/previous_exhibit_list.html",
    "kookmin":   "https://museum.kookmin.ac.kr/exhibition/planning/",
    "snu":       "https://museum.snu.ac.kr/v2/exhibition/plan/",
    "yonsei":    "http://museum.yonsei.ac.kr/museum/exhibit/room_etc.do",
    "hanyang":   "https://museumuf.hanyang.ac.kr/front/exhibit/special",
    "bnue":      "http://museum.bnue.ac.kr/board/exhibition01",
    "kangwon":   "http://museum.kangwon.ac.kr/index.php?mp=2_2",
    "ywmuseum":  "http://ywmuseum.yonsei.ac.kr/ywmuseum/exhibit/exhibit.do",
    "chungbuk":  "https://museum.chungbuk.ac.kr/",
    "gnu":       "https://www.gnu.ac.kr/museum/na/ntt/selectNttList.do?mi=6534&bbsId=2562",
    "kunsan":    "https://www.kunsan.ac.kr/gallery/board/list.kunsan?boardId=BBS_0000546"
                 "&menuCd=DOM_000004202001000000&contentsSid=1476&cpath=%2Fgallery",
}

# ── 시설 연결표 ────────────────────────────────────────────────
# 이름 → (전국_문화시설_1500곳 DB ID, 시도 표준명, 주소)
FACILITY = {
    "서울공예박물관": ("MB-0022", "서울특별시", "서울특별시 종로구 율곡로 3길 4"),
    "울산박물관": ("MB-0254", "울산광역시", "울산광역시 남구 두왕로 277"),
    "독립기념관": ("MB-0578", "충청남도", "충청남도 천안시 동남구 목천읍 독립기념관로 1"),
    "고려대학교박물관": ("MB-0115", "서울특별시", "서울특별시 성북구 안암로 145"),
    "국민대학교 명원박물관": ("MB-0116", "서울특별시", "서울특별시 성북구 정릉로 9길 68"),
    "서울대학교박물관": ("MB-0123", "서울특별시", "서울특별시 관악구 관악로 1"),
    "연세대학교박물관": ("MB-0134", "서울특별시",
                "서울특별시 서대문구 연세로 50 연세대학교 백주년기념관 내"),
    "한양대학교박물관": ("MB-0137", "서울특별시", "서울특별시 성동구 왕십리로 222"),
    "부산교육대학교 교육박물관": ("MB-0166", "부산광역시", "부산광역시 연제구 교대로 24"),
    "강원대학교 중앙박물관": ("MB-0493", "강원특별자치도", "강원특별자치도 춘천시 강원대학길 1"),
    "연세대학교 원주박물관": ("MB-0494", "강원특별자치도", "강원특별자치도 원주시 연세대길 1"),
    "충북대학교박물관": ("MB-0533", "충청북도", "충청북도 청주시 서원구 충대로 1"),
    "경상국립대학교박물관": ("MB-0857", "경상남도", "경상남도 진주시 진주대로 501"),
    "국립군산대학교미술관": ("MA-0207", "전북특별자치도", "전북특별자치도 군산시 대학로 558"),
}


# ── 공통 유틸 ─────────────────────────────────────────────────
def make_event(source, sid, title, venue_name, start, end, *, place="", url="",
               poster="", note="", time_text="", fee="", source_label="", extra=None):
    """EVENTS_EMB와 같은 필드 구성(fetch_culture_events.make_event와 호환)."""
    fid, sido, addr = FACILITY.get(venue_name, (None, "", ""))
    ev = {
        "id": "%s:%s" % (source, sid),
        "kind": "전시",
        "title": _clean(title),
        "venue_name": venue_name,
        "facility_id": fid,
        "sido": sido,
        "place": strip_tags(place) or addr,
        "start_date": start,
        "end_date": end,
        "time_text": time_text,
        "fee": fee,
        "url": url,
        "source": source,
        "source_label": source_label or source,
        "verified": True,
        "fetched_at": now_iso(),
    }
    if note:
        ev["note"] = note
    if poster:
        ev["poster"] = poster
    if extra:
        ev.update({k: v for k, v in extra.items() if v not in (None, "")})
    return ev


_KOR_DATE = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")


def _period(text):
    """기간 문자열 → (start, end). '2026년 9월 10일(목)~ 11월 30일(월)'처럼
    두 번째 날짜에 연도가 없는 '월·일' 표기도 마저 읽는다(tier2 parse_period 보완)."""
    start, end = parse_period(text)
    if not start:
        return None, None
    if end:
        return start, end
    ms = list(_KOR_DATE.finditer(str(text)))
    if len(ms) >= 2:
        mo, d = int(ms[-1].group(1)), int(ms[-1].group(2))
        y = int(start[:4]) + (1 if mo < int(start[5:7]) else 0)
        try:
            end = dt.date(y, mo, d).isoformat()
        except ValueError:
            end = None
    return start, end


_DATE_TRIPLE = re.compile(r"(?<!\d)(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")


def _pick_period(text):
    """한 문자열에 기간이 여러 개(회차·장소별)일 때 → 오늘과 겹치는 것, 없으면 가장 늦은 것.

    원주박물관의 '2022.08.30 ~ 09.07, 2022.09.20 ~ 10.14'처럼 쉼표로 나뉜 표기를 다룬다.
    """
    t = strip_tags(text)
    cands = []
    for part in re.split(r",\s*|/\s*", t):
        s, e = _period(part)
        if s:
            cands.append((s, e or s))
    if not cands:
        return None, None
    now = today().isoformat()
    for s, e in cands:
        if s <= now <= e:
            return s, e
    return cands[-1]


_TAG = re.compile(r"</?(?:strong|b|em|i|span|a|br|p|div|img|ul|li|h[1-6])\b[^>]*>", re.I)


def _clean(s):
    """제목·장소 정리 — 태그만 지우고 `<성곡 아카이브>`처럼 괄호로 쓴 글자는 살린다."""
    s = _TAG.sub(" ", str(s or ""))
    s = html.unescape(s).replace("\u00a0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", s).strip()


def _num(v):
    return re.sub(r"\s+", "", str(v or ""))


def _url_quote(url):
    """주소에 한글이 그대로 들어 있는 경우(국민대 포스터 등) 퍼센트 인코딩으로 바꾼다.

    브라우저는 알아서 인코딩하지만, 파이썬으로 상태를 확인하거나 다른 프로그램이 읽을 때는
    인코딩된 주소여야 열린다.
    """
    if not url:
        return url
    parts = urllib.parse.urlsplit(url)
    if not parts.netloc:
        return url
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~")
    query = urllib.parse.quote(parts.query, safe="=&%:@!$'()*+,;/?~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


# ── 1. 서울공예박물관 ─────────────────────────────────────────
def parse_craft(text):
    """현재전시 목록 → [{key,title,url,poster,period,place}]"""
    rows = []
    for blk in _blocks(text, r'<a href="/exhibit/plan/view/\d+"'):
        key = re.search(r'href="/exhibit/plan/view/(\d+)"', blk)
        title = re.search(r'<p class="title[^"]*">(.*?)</p>', blk, re.S)
        info = re.search(r'<span class="info">(.*?)</span>', blk, re.S)
        poster = re.search(r'<div class="img-wrap">\s*<img src="([^"]+)"', blk, re.S)
        if not (key and title):
            continue
        body = strip_tags(info.group(1)) if info else ""
        start, end = parse_period(body)
        place = body.split(",", 1)[1].strip() if "," in body else ""
        rows.append({
            "key": key.group(1), "title": strip_tags(title.group(1)),
            "url": abs_url("https://craftmuseum.seoul.go.kr/",
                           "/exhibit/plan/view/%s" % key.group(1)),
            "poster": abs_url("https://craftmuseum.seoul.go.kr/", poster.group(1) if poster else ""),
            "start": start, "end": end, "place": place,
        })
    return rows


def collect_craft(days=120, verbose=True):
    try:
        rows = parse_craft(fetch_text(URLS["craft"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 서울공예 실패: %s" % e, verbose)
        return [], ["서울공예박물관(craft) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("craft", r["key"], r["title"], "서울공예박물관", r["start"], r["end"],
                        place=r["place"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"]),
                        source_label="서울공예박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  서울공예: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 2. 울산박물관 (진행중인 전시 목록 + 상세) ─────────────────
def parse_ulsan_list(text):
    rows = []
    for blk in _blocks(text, r'<td class="info">'):
        key = re.search(r'unqId=([A-Z0-9_]+)', blk)
        title = re.search(r'<p class="subject">\s*<a[^>]*>(.*?)</a>', blk, re.S)
        if not (key and title):
            continue
        rows.append({"key": key.group(1), "title": strip_tags(title.group(1))})
    return rows


def parse_ulsan_detail(text):
    """상세 → (기간 문자열, 장소, 포스터)"""
    flat = re.sub(r"\s+", " ", strip_tags(text))
    period = ""
    m = re.search(r"기간\s*[:：]\s*(\d{4}[-.]\d{1,2}[-.]\d{1,2}\s*[~-]\s*\d{4}[-.]\d{1,2}[-.]\d{1,2})", flat)
    if m:
        period = m.group(1)
    place = ""
    pm = re.search(r"전시위치\s*[:：]\s*(.{2,80}?)(?=\s*기간\s*[:：]|\s*운영대상|\s*전시유물|$)", flat)
    if pm:
        place = pm.group(1).strip()
    poster = re.search(r'<img\s+src="(/s/storyCms2/getImage[^"]+)"', text)
    if not poster:
        poster = re.search(r'<meta property="og:image" content="([^"]+)"', text)
    return period, place, abs_url("https://www.ulsan.go.kr/", poster.group(1) if poster else "")


def collect_ulsan(days=120, verbose=True):
    events, stats = [], {}
    try:
        rows = parse_ulsan_list(fetch_text(URLS["ulsan"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 울산박물관 실패: %s" % e, verbose)
        return [], ["울산박물관(ulsan) 목록 요청·파싱 실패: %s" % e]
    title_by_key = {r["key"]: r["title"] for r in rows}
    for r in rows:
        detail_url = ("https://www.ulsan.go.kr/s/museum/event/siView.do"
                      "?mId=001003002001000000&unqId=%s" % r["key"])
        try:
            period, place, poster = parse_ulsan_detail(fetch_text(detail_url))
        except Exception as e:                            # noqa: BLE001
            log("    · 울산 상세 실패(%s): %s" % (r["key"], e), verbose)
            continue
        start, end = _period(period)
        ev = make_event("ulsan", r["key"], title_by_key[r["key"]], "울산박물관", start, end,
                        place=place, url=detail_url, poster=poster,
                        note=_notes(start=start), source_label="울산박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  울산박물관: 목록 %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 3. 독립기념관 ─────────────────────────────────────────────
def _strip_jsession(url):
    return re.sub(r";jsessionid=[0-9A-Fa-f]+", "", url or "")


def parse_i815(text):
    rows = []
    for blk in _blocks(text, r'<div class="in-box">'):
        href = re.search(r'<strong class="font-size-19">\s*<a href="([^"]+)"', blk)
        title = re.search(r'<strong class="font-size-19">\s*<a[^>]*>(.*?)</a>', blk, re.S)
        date = re.search(r"<p>\s*날짜\s*:\s*(.*?)</p>", blk, re.S)
        place = re.search(r"<p>\s*장소\s*:\s*(.*?)</p>", blk, re.S)
        poster = re.search(r'<div class="img-area">\s*<img src="([^"]+)"', blk, re.S)
        alt = re.search(r'<div class="img-area">\s*<img[^>]+alt="([^"]*)"', blk, re.S)
        if not (href and title):
            continue
        full = strip_tags(title.group(1))
        if alt and len(strip_tags(alt.group(1))) > len(full):     # 목록에서 잘린 제목은 alt가 온전하다
            full = strip_tags(alt.group(1))
        key = re.search(r"[?&]no=(\d+)", href.group(1))
        start, end = _period(date.group(1) if date else "")
        rows.append({
            "key": key.group(1) if key else re.sub(r"\W+", "", full)[:40],
            "title": full, "start": start, "end": end,
            "place": strip_tags(place.group(1)) if place else "",
            "url": abs_url("https://i815.or.kr/", _strip_jsession(href.group(1))),
            "poster": abs_url("https://i815.or.kr/", _strip_jsession(poster.group(1)) if poster else ""),
        })
    return rows


def collect_i815(days=120, verbose=True):
    try:
        rows = parse_i815(fetch_text(URLS["i815"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 독립기념관 실패: %s" % e, verbose)
        return [], ["독립기념관(i815) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("i815", r["key"], r["title"], "독립기념관", r["start"], r["end"],
                        place=r["place"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"]), source_label="독립기념관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  독립기념관: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 4. 고려대학교박물관 (이전 전시 목록) ──────────────────────
def parse_korea(text):
    rows = []
    for blk in _blocks(text, r'<div class="img">'):
        title = re.search(r"<strong>(.*?)</strong>", blk, re.S)
        date = re.search(r"<p>(.*?)</p>", blk, re.S)
        poster = re.search(r'<img src="([^"]+)"', blk)
        if not (title and date):
            continue
        start, end = parse_period(date.group(1))
        if not start:
            continue
        rows.append({
            "key": start + "-" + re.sub(r"\W+", "", strip_tags(title.group(1)))[:24],
            "title": strip_tags(title.group(1)), "start": start, "end": end or start,
            "poster": abs_url("http://museum.korea.ac.kr/2018/html/",
                              poster.group(1) if poster else ""),
        })
    return rows


def collect_korea(days=120, verbose=True):
    try:
        rows = parse_korea(fetch_text(URLS["korea"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 고려대 실패: %s" % e, verbose)
        return [], ["고려대학교박물관(korea) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("korea", r["key"], r["title"], "고려대학교박물관", r["start"], r["end"],
                        url=URLS["korea"], poster=r["poster"],
                        note=_notes(start=r["start"]), source_label="고려대학교박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  고려대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 5. 국민대학교 명원박물관 ─────────────────────────────────
def parse_kookmin(text):
    rows = []
    for blk in _blocks(text, r'<li class="board-list-type2">'):
        href = re.search(r'<a href="([^"]+)"', blk)
        label = re.search(r'<span class="label[^"]*">\s*(.*?)\s*</span>', blk, re.S)
        title = re.search(r"<strong>(.*?)</strong>", blk, re.S)
        alt = re.search(r'<img src="[^"]+" alt="([^"]*)"', blk)
        date = re.search(r"<p>\s*(20\d{2}.*?)</p>", blk, re.S)
        poster = re.search(r'<img src="([^"]+)"', blk)
        if not (href and title and date):
            continue
        start, end = _period(date.group(1))
        if not start:
            continue
        name = _clean(title.group(1))
        if alt:                     # '<성곡 아카이브-…>'처럼 괄호를 태그로 쓴 제목은 alt가 온전하다
            alt_t = _clean(alt.group(1))
            if len(alt_t) > len(name):
                name = alt_t
        rows.append({
            "key": (re.search(r"/?(\d+)\?", href.group(1)).group(1)
                    if re.search(r"/?(\d+)\?", href.group(1)) else start),
            "title": name, "start": start, "end": end or start,
            "status": strip_tags(label.group(1)) if label else "",
            "url": abs_url(URLS["kookmin"], href.group(1)),
            "poster": _url_quote(abs_url(URLS["kookmin"], poster.group(1) if poster else "")),
        })
    return rows


def collect_kookmin(days=120, verbose=True):
    try:
        rows = parse_kookmin(fetch_text(URLS["kookmin"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 국민대 실패: %s" % e, verbose)
        return [], ["국민대학교 명원박물관(kookmin) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        note = _notes(start=r["start"], notes=["예정"] if r["status"] == "예정전시" else None)
        ev = make_event("kookmin", r["key"], r["title"], "국민대학교 명원박물관",
                        r["start"], r["end"], place="명원박물관", url=r["url"],
                        poster=r["poster"], note=note,
                        source_label="국민대학교 명원박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  국민대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 6. 서울대학교박물관 ──────────────────────────────────────
def parse_snu(text):
    rows = []
    for blk in _blocks(text, r'<li class="kboard-list-item'):
        uid = re.search(r"mod=document&uid=(\d+)", blk)
        title_box = re.search(r'<div class="kboard-list-title1">(.*?)</div>\s*'
                              r'<div class="kboard-list-content', blk, re.S)
        date = re.search(r'<div class="kboard-list-date[^"]*">(.*?)</div>', blk, re.S)
        place = re.search(r'<div class="kboard-list-content[^"]*">(.*?)</div>', blk, re.S)
        poster = re.search(r"background-image:url\(([^)]+)\)", blk)
        if not (uid and title_box and date):
            continue
        spans = [strip_tags(s) for s in re.findall(r"<span[^>]*>(.*?)</span>", title_box.group(1), re.S)]
        labels = {"종료", "진행", "예정", "전시종료"}
        title = " ".join(s for s in spans if s and s not in labels)
        start, end = parse_period(date.group(1))
        if not (title and start):
            continue
        rows.append({
            "key": uid.group(1), "title": title, "start": start, "end": end or start,
            "ended": "전시종료" in blk or "eventend" in blk,
            "place": strip_tags(place.group(1)) if place else "",
            "url": abs_url(URLS["snu"], "/v2/exhibition/plan/?mod=document&uid=%s" % uid.group(1)),
            "poster": abs_url(URLS["snu"], poster.group(1).strip("'\"") if poster else ""),
        })
    return rows


def collect_snu(days=120, verbose=True):
    try:
        rows = parse_snu(fetch_text(URLS["snu"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 서울대 실패: %s" % e, verbose)
        return [], ["서울대학교박물관(snu) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("snu", r["key"], r["title"], "서울대학교박물관", r["start"], r["end"],
                        place=r["place"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], notes=["전시종료"] if r["ended"] else None),
                        source_label="서울대학교박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  서울대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 7. 연세대학교박물관 (기획전 한 페이지에 전시가 이어짐) ────
def parse_yonsei(text):
    """`<hr>`로 나뉜 전시 블록마다 제목(h1)·기간·장소를 읽는다."""
    rows = []
    parts = re.split(r"<hr\s*/?>", text)
    for i, blk in enumerate(parts):
        periods = re.findall(r"전시\s*기간\s*:\s*([^<]+)", blk)
        if not periods:
            continue
        titles = [_clean(x) for x in re.findall(r"<h1[^>]*>(.*?)</h1>", blk, re.S)]
        titles = [x for x in titles if x]
        if not titles:
            continue
        main = max(titles, key=len)
        prefix = ""
        for p in re.findall(r"<p[^>]*>(.*?)</p>", blk, re.S):
            t = _clean(p)
            t = re.sub(r"^[-–·\s]+", "", t).strip()
            last = re.split(r"\s*[-–]\s*", t)[-1]
            if last and len(last) <= 40 and last.endswith("전") and "(" not in last:
                prefix = last              # '-연세대학교 창립 140주년 특별전'처럼 끝이 '전'인 머리말만
        full = (prefix + " 《" + main + "》") if prefix else main
        flat = re.sub(r"\s+", "", full)
        start, end = _period(periods[-1])          # 1차·2차가 있으면 마지막(현재) 회차
        place = re.search(r"장소\s*:\s*([^<]{2,60})", blk)
        poster = re.search(r'<img[^>]+src="([^"]+)"', blk)
        if not (start and main):
            continue
        rows.append({
            "key": re.sub(r"\W+", "", flat)[:40] or start,
            "title": full, "start": start, "end": end or start,
            "place": _clean(place.group(1)).strip(" -") if place else "",
            "poster": abs_url("http://museum.yonsei.ac.kr/", poster.group(1) if poster else ""),
        })
    return rows


def collect_yonsei(days=120, verbose=True):
    try:
        rows = parse_yonsei(fetch_text(URLS["yonsei"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 연세대 실패: %s" % e, verbose)
        return [], ["연세대학교박물관(yonsei) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("yonsei", r["key"], r["title"], "연세대학교박물관", r["start"], r["end"],
                        place=r["place"], url=URLS["yonsei"], poster=r["poster"],
                        note=_notes(start=r["start"]),
                        source_label="연세대학교박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  연세대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 8. 한양대학교박물관 ─────────────────────────────────────
def parse_hanyang(text):
    rows = []
    for blk in _blocks(text, r'<li class="board-item">'):
        href = re.search(r'<a class="board-item__link" href="([^"]+)"', blk)
        title = re.search(r'<div class="board-item__title">\s*<p>\s*(.*?)\s*</p>', blk, re.S)
        date = re.search(r'<div class="board-item__info">\s*<p>\s*(.*?)\s*</p>', blk, re.S)
        poster = re.search(r'<img class="board-item__img" src="([^"]+)"', blk)
        if not (href and title and date):
            continue
        start, end = _period(date.group(1))
        if not start:
            continue
        rows.append({
            "key": (re.search(r"[?&]id=([A-Za-z0-9_\-]+)", href.group(1)).group(1)
                    if re.search(r"[?&]id=([A-Za-z0-9_\-]+)", href.group(1)) else start),
            "title": strip_tags(title.group(1)), "start": start, "end": end or start,
            "url": abs_url(URLS["hanyang"], href.group(1)),
            "poster": abs_url(URLS["hanyang"], poster.group(1) if poster else ""),
        })
    return rows


def parse_hanyang_detail(text):
    """상세 → (온전한 제목, 장소, 기간)  — 목록에서 제목이 '…'로 잘린 것만 부른다."""
    title = re.search(r'<div class="board-read__title">\s*<p>\s*(.*?)\s*</p>', text, re.S)
    place = ""
    period = ""
    for item in re.findall(r'<li class="content-list__item[^"]*">(.*?)</li>', text, re.S):
        label = re.search(r'<p class="content-list__title">\s*(.*?)\s*</p>', item, re.S)
        value = re.search(r'<p class="content-list__desc">\s*(.*?)\s*</p>', item, re.S)
        if not (label and value):
            continue
        lab = strip_tags(label.group(1))
        if "기간" in lab:
            period = strip_tags(value.group(1))
        elif "장소" in lab:
            place = strip_tags(value.group(1))
    return (strip_tags(title.group(1)) if title else ""), place, period


def collect_hanyang(days=120, verbose=True):
    events, stats = [], {}
    try:
        rows = parse_hanyang(fetch_text(URLS["hanyang"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 한양대 실패: %s" % e, verbose)
        return [], ["한양대학교박물관(hanyang) 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("hanyang", r["key"], r["title"], "한양대학교박물관",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"]),
                        source_label="한양대학교박물관 공식 홈페이지")
        if not _keep(ev, days, verbose, stats):
            continue
        if r["title"].endswith("...") or r["title"].endswith("…"):
            try:                                     # 제목이 잘린 것만 상세에서 온전히 받는다
                title, place, period = parse_hanyang_detail(fetch_text(r["url"]))
                if title:
                    ev["title"] = title
                if place:
                    ev["place"] = place
                if period and not ev["end_date"]:
                    ev["start_date"], ev["end_date"] = _period(period)
            except Exception as e:                   # noqa: BLE001
                log("    · 한양대 상세 실패(%s): %s" % (r["key"], e), verbose)
                ev["note"] = " · ".join(x for x in (ev.get("note"), "제목 일부만 표기") if x)
        events.append(ev)
    log("  한양대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 9. 부산교육대학교 교육박물관 ─────────────────────────────
def parse_bnue(text):
    rows = []
    for blk in _blocks(text, r'<div class="col" data-status='):
        idx = re.search(r'data-idx="(\d+)"', blk)
        title = re.search(r'<p class="title">(.*?)</p>', blk, re.S)
        period = re.search(r"전시기간\s*:\s*(.*?)</li>", blk, re.S)
        place = re.search(r"전시공간\s*:\s*(.*?)</li>", blk, re.S)
        poster = re.search(r'<img src="([^"]+)"', blk)
        if not (idx and title and period):
            continue
        start, end = _period(period.group(1))
        if not start:
            continue
        rows.append({
            "key": idx.group(1), "title": strip_tags(title.group(1)),
            "start": start, "end": end or start,
            "place": strip_tags(place.group(1)) if place else "",
            "url": "http://museum.bnue.ac.kr/board/detail/exhibition01/%s" % idx.group(1),
            "poster": abs_url("http://museum.bnue.ac.kr/", poster.group(1) if poster else ""),
        })
    return rows


def collect_bnue(days=120, verbose=True):
    try:
        rows = parse_bnue(fetch_text(URLS["bnue"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 부산교대 실패: %s" % e, verbose)
        return [], ["부산교육대학교 교육박물관(bnue) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("bnue", r["key"], r["title"], "부산교육대학교 교육박물관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], note=_notes(start=r["start"]),
                        source_label="부산교육대학교 교육박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  부산교대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 10. 강원대학교 중앙박물관 ────────────────────────────────
def parse_kangwon(text):
    rows = []
    for blk in _blocks(text, r'<span class="pht">'):
        href = re.search(r'href="([^"]*cmd=view[^"]*)"', blk)
        title = re.search(r'class="tit">\s*<a[^>]*title="([^"]*)"', blk)
        period = re.search(r"전시기간\s*:\s*(.*?)</p>", blk, re.S)
        place = re.search(r"장소\s*:\s*(.*?)</p>", blk, re.S)
        poster = re.search(r'<img[^>]+src="([^"]+)"', blk)
        if not (href and title and period):
            continue
        start, end = _period(period.group(1))
        if not start:
            continue
        q = re.search(r"[?&]BID=(\d+)", href.group(1))
        rows.append({
            "key": q.group(1) if q else start,
            "title": html.unescape(title.group(1)), "start": start, "end": end or start,
            "place": strip_tags(place.group(1)) if place else "",
            "url": abs_url(URLS["kangwon"], html.unescape(href.group(1))),
            "poster": abs_url("http://museum.kangwon.ac.kr/", poster.group(1) if poster else ""),
        })
    return rows


def collect_kangwon(days=120, verbose=True):
    try:
        rows = parse_kangwon(fetch_text(URLS["kangwon"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 강원대 실패: %s" % e, verbose)
        return [], ["강원대학교 중앙박물관(kangwon) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("kangwon", r["key"], r["title"], "강원대학교 중앙박물관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], note=_notes(start=r["start"]),
                        source_label="강원대학교 중앙박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  강원대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 11. 연세대학교 원주박물관 ────────────────────────────────
def parse_ywmuseum(text):
    rows = []
    for blk in _blocks(text, r'<p class="con-p">')[:40]:
        blk = blk[:4000]
        prefix = re.search(r'<p class="con-p">\s*(.*?)\s*</p>', blk, re.S)
        title = re.search(r'<h4 class="h4-tit01">\s*(.*?)\s*</h4>', blk, re.S)
        period = re.search(r"전시\s*기간\s*:\s*(.*?)</li>", blk, re.S)
        place = re.search(r"장소\s*:\s*(.*?)</li>", blk, re.S)
        poster = re.search(r'<div class="possess-img-box">\s*<img[^>]+src="([^"]+)"', blk, re.S)
        if not (title and period):
            continue
        pre = strip_tags(prefix.group(1)) if prefix else ""
        main = strip_tags(title.group(1))
        full = (pre + " 《" + main + "》") if pre and len(pre) <= 60 else main
        start, end = _pick_period(period.group(1))
        if not start:
            continue
        rows.append({
            "key": re.sub(r"\W+", "", full)[:40] or start,
            "title": full, "start": start, "end": end or start,
            "place": strip_tags(place.group(1)) if place else "",
            "url": URLS["ywmuseum"],
            "poster": abs_url("http://ywmuseum.yonsei.ac.kr/", poster.group(1) if poster else ""),
        })
    return rows


def collect_ywmuseum(days=120, verbose=True):
    try:
        rows = parse_ywmuseum(fetch_text(URLS["ywmuseum"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 연세 원주 실패: %s" % e, verbose)
        return [], ["연세대학교 원주박물관(ywmuseum) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("ywmuseum", r["key"], r["title"], "연세대학교 원주박물관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], note=_notes(start=r["start"]),
                        source_label="연세대학교 원주박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  연세 원주: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 12. 충북대학교박물관 (홈 특별전시 칸) ────────────────────
def parse_chungbuk(text):
    rows = []
    for blk in _blocks(text, r'<div class="main_exhibit_img">'):
        blk = blk[:2000]
        period = re.search(r"<p><span>전시기간</span>(.*?)</p>", blk, re.S)
        title = re.search(r'<p><span>전시제목</span>\s*<a href="([^"]+)"[^>]*title="([^"]*)"', blk)
        poster = re.search(r'<img src="([^"]+)"', blk)
        if not (period and title):
            continue
        start, end = _period(period.group(1))
        if not start:
            continue
        rows.append({
            "key": (re.search(r"/post/(\d+)", title.group(1)).group(1)
                    if re.search(r"/post/(\d+)", title.group(1)) else start),
            "title": html.unescape(title.group(2)), "start": start, "end": end or start,
            "url": title.group(1),
            "poster": abs_url("https://museum.chungbuk.ac.kr/", poster.group(1) if poster else ""),
        })
    return rows


def collect_chungbuk(days=120, verbose=True):
    try:
        rows = parse_chungbuk(fetch_text(URLS["chungbuk"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 충북대 실패: %s" % e, verbose)
        return [], ["충북대학교박물관(chungbuk) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("chungbuk", r["key"], r["title"], "충북대학교박물관",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"]),
                        source_label="충북대학교박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  충북대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 13. 경상국립대학교박물관 ─────────────────────────────────
def parse_gnu(text):
    rows = []
    for blk in _blocks(text, r'<p class="img">'):
        blk = blk[:3000]
        ntt = re.search(r'data-param="(\d+)"', blk)
        title = re.search(r"<dt>\s*(.*?)\s*</dt>", blk, re.S)
        period = re.search(r"<span>기간\s*:\s*</span>\s*<em>(.*?)</em>", blk, re.S)
        place = re.search(r"<span>장소\s*:\s*</span>\s*<em>(.*?)</em>", blk, re.S)
        poster = re.search(r"background-image:url\(([^)]+)\)", blk)
        if not (ntt and title and period):
            continue
        start, end = parse_period(period.group(1))
        if not start:
            continue
        rows.append({
            "key": ntt.group(1), "title": strip_tags(title.group(1)),
            "start": start, "end": end or start,
            "place": strip_tags(place.group(1)) if place else "",
            "url": ("https://www.gnu.ac.kr/museum/na/ntt/selectNttInfo.do"
                    "?mi=6534&bbsId=2562&nttSn=%s" % ntt.group(1)),
            "poster": abs_url("https://www.gnu.ac.kr/", (poster.group(1) if poster else "").strip("'\"")),
        })
    return rows


def collect_gnu(days=120, verbose=True):
    try:
        rows = parse_gnu(fetch_text(URLS["gnu"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 경상국립대 실패: %s" % e, verbose)
        return [], ["경상국립대학교박물관(gnu) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("gnu", r["key"], r["title"], "경상국립대학교박물관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], note=_notes(start=r["start"]),
                        source_label="경상국립대학교박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  경상국립대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 14. 국립군산대학교미술관 ─────────────────────────────────
def parse_kunsan(text):
    rows = []
    for blk in _blocks(text, r'<td class="tit">'):
        blk = blk[:1500]
        href = re.search(r'<a href="([^"]+)"\s+title="([^"]*)"', blk)
        date = re.search(r"<td>(\d{4}-\d{2}-\d{2}\s*~\s*\d{4}-\d{2}-\d{2})</td>", blk)
        cells = re.findall(r'<td class="pcv_moh_768">(.*?)</td>', blk, re.S)
        if not (href and date):
            continue
        start, end = parse_period(date.group(1))
        if not start:
            continue
        dsid = re.search(r"dataSid=(\d+)", href.group(1))
        rows.append({
            "key": dsid.group(1) if dsid else start,
            "title": html.unescape(href.group(2)), "start": start, "end": end or start,
            "time_text": strip_tags(cells[0]) if len(cells) >= 2 else "",
            "place": strip_tags(cells[1]) if len(cells) >= 2 else "",
            "url": abs_url("https://www.kunsan.ac.kr/", html.unescape(href.group(1))),
        })
    return rows


def collect_kunsan(days=120, verbose=True):
    try:
        rows = parse_kunsan(fetch_text(URLS["kunsan"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 군산대 실패: %s" % e, verbose)
        return [], ["국립군산대학교미술관(kunsan) 요청·파싱 실패: %s" % e]
    events, stats = [], {}
    for r in rows:
        ev = make_event("kunsan", r["key"], r["title"], "국립군산대학교미술관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        time_text=r["time_text"], note=_notes(start=r["start"]),
                        source_label="국립군산대학교미술관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  군산대: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, []


# ── 출처 목록 ─────────────────────────────────────────────────
TIER3_SOURCES = [
    ("craft", "서울공예박물관", URLS["craft"], collect_craft),
    ("ulsan", "울산박물관", URLS["ulsan"], collect_ulsan),
    ("i815", "독립기념관", URLS["i815"], collect_i815),
    ("korea", "고려대학교박물관", URLS["korea"], collect_korea),
    ("kookmin", "국민대학교 명원박물관", URLS["kookmin"], collect_kookmin),
    ("snu", "서울대학교박물관", URLS["snu"], collect_snu),
    ("yonsei", "연세대학교박물관", URLS["yonsei"], collect_yonsei),
    ("hanyang", "한양대학교박물관", URLS["hanyang"], collect_hanyang),
    ("bnue", "부산교육대학교 교육박물관", URLS["bnue"], collect_bnue),
    ("kangwon", "강원대학교 중앙박물관", URLS["kangwon"], collect_kangwon),
    ("ywmuseum", "연세대학교 원주박물관", URLS["ywmuseum"], collect_ywmuseum),
    ("chungbuk", "충북대학교박물관", URLS["chungbuk"], collect_chungbuk),
    ("gnu", "경상국립대학교박물관", URLS["gnu"], collect_gnu),
    ("kunsan", "국립군산대학교미술관", URLS["kunsan"], collect_kunsan),
]
SOURCES = TIER3_SOURCES
TIER3_IDS = {sid for sid, _name, _url, _fn in TIER3_SOURCES}      # 이 모듈이 수집한 출처 id


def collect_all(days=120, verbose=True, only=None):
    events, errors = [], []
    for sid, name, _url, fn in TIER3_SOURCES:
        if only and sid not in only:
            continue
        try:
            ev, er = fn(days, verbose)
        except Exception as e:                            # noqa: BLE001
            ev, er = [], ["%s(%s) 예외: %s" % (name, sid, e)]
        events.extend(ev)
        errors.extend(er)
    return events, errors


def merge_tier3_duplicates(events, threshold=0.45, verbose=True):
    """3순위(국공립·대학박물관 공식) 수집분과 다른 출처가 같은 전시를 두 번 보여 주지 않도록 합친다.

    `fetch_culture_events.py`의 `dedupe()` **앞**에서 부른다(2순위 병합과 같은 규칙):
      · 유지: 이 모듈의 공식 기록(상세·포스터가 기관 페이지)
      · 흡수: 같은 전시로 판정된 다른 출처 기록은 지우고 빈 칸만 옮긴다
      · 가드: 기관 일치·기간 겹침·제목 유사도·숫자 토큰은 `find_overlaps()` 판정을 그대로 쓴다
    """
    new = [e for e in events if e.get("source") in TIER3_IDS]
    if not new:
        return events, {"pairs": [], "count": 0, "removed": []}
    old = [e for e in events if e.get("source") not in TIER3_IDS]
    pairs = sorted(find_overlaps(new, old, threshold=threshold),
                   key=lambda p: (-p["similarity"], p["new"]))
    by_id = {e["id"]: e for e in new}
    taken, removed, merged = set(), set(), []
    for p in pairs:
        if p["existing"] in taken:
            continue
        taken.add(p["existing"])
        kept, src = by_id.get(p["new"]), next((e for e in old if e.get("id") == p["existing"]), None)
        if kept is None or src is None:
            continue
        for k, v in src.items():
            if k not in _MERGE_KEEP and v not in ("", None) and not kept.get(k):
                kept[k] = v
        removed.add(p["existing"])
        merged.append(p)
    out = [e for e in events if e.get("id") not in removed]
    if merged and verbose:
        log("  3순위 중복 정리: %d쌍 병합(기존 %d건 흡수) · %d건 → %d건"
            % (len(merged), len(removed), len(events), len(out)))
        for p in merged[:20]:
            log("    · %s ← %s (%.2f)" % (p["new"], p["existing"], p["similarity"]))
    return out, {"pairs": merged, "count": len(removed), "removed": sorted(removed)}


def verify_urls(events, verbose=True, timeout=20, want_poster=True):
    """상세·포스터 URL을 실제로 요청해 상태코드를 확인한다(같은 URL은 한 번만)."""
    seen, rows = {}, []
    for ev in events:
        for kind, url in (("상세", ev.get("url")), ("포스터", ev.get("poster"))):
            if not url or (kind == "포스터" and not want_poster):
                continue
            if url not in seen:
                seen[url] = http_status(url, timeout=timeout)
            rows.append({"id": ev["id"], "kind": kind, "url": url, "status": seen[url]})
    ok = sum(1 for r in rows if r["status"] == 200)
    if verbose:
        log("[URL 검증] 확인 %d건 · 200 %d건 · 실패 %d건" % (len(rows), ok, len(rows) - ok))
        for r in rows:
            if r["status"] != 200:
                log("  ! %s %s %s → %s" % (r["id"], r["kind"], r["url"], r["status"]))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="국공립·대학박물관 14곳 전시 수집기")
    ap.add_argument("--days", type=int, default=120, help="오늘부터 며칠 뒤 개막까지 (기본 120)")
    ap.add_argument("--only", default="", help="쉼표로 구분한 sid (예: craft,ulsan)")
    ap.add_argument("--out", default="events_tier3.json", help="결과 JSON 경로")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 건수만")
    ap.add_argument("--verify", action="store_true", help="상세·포스터 URL 상태 확인")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    only = {s.strip() for s in args.only.split(",") if s.strip()} or None
    events, errors = collect_all(days=args.days, verbose=not args.quiet, only=only)
    if args.verify:
        verify_urls(events, verbose=not args.quiet)
    if not args.dry_run:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"schema_version": SCHEMA_VERSION, "fetched_at": now_iso(),
                       "totals": {"events": len(events)}, "errors": errors,
                       "events": events}, f, ensure_ascii=False, indent=1)
    if not args.quiet:
        log("합계: %d건 · 오류 %d건" % (len(events), len(errors)))
        for e in errors:
            log("  ! " + e)
    return 0 if events or not errors else 1


if __name__ == "__main__":
    sys.exit(main())
