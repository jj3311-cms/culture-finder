#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《전국 전시·공연 찾기》 파이프라인 보완 2순위 — 정적 HTML 전시관 10곳 수집기
==========================================================================
인증키·브라우저 없이 `python3` 표준 라이브러리(`urllib`)만으로 수집한다.
`fetch_extra_museums.py`(1순위: 호암·대림/디뮤지엄·뮤지엄산 JSON)와 **같은 스키마·같은 함수 이름**을
쓰므로, 두 파일을 같은 폴더에 두고 `EXTRA_SOURCES + TIER2_SOURCES`로 이어 붙이면 그대로 동작한다.

수집 대상 (2026-12-12 사전조사 `미수집_대표_전시관_사전조사_2026-12-12.md`의 ① 판정 기관 중
"완전 미수집 + 요청 1~2회로 수집 가능" 10곳)

  sid         기관                     방식                요청 수
  ----------  -----------------------  ------------------  -------------------------
  ilmin       일민미술관               정적 HTML(WordPress) 1
  artsonje    아트선재센터             목록 + 상세(N+1)     1 + 진행전시 수(현재 3)
  arko        아르코미술관             정적 HTML            1
  mow         국립세계문자박물관       정적 HTML            1
  aviation    국립항공박물관           정적 HTML            1
  nfm         국립민속박물관(본관·파주) 정적 HTML            2
  soma        소마미술관               정적 HTML            1
  njp         백남준아트센터           정적 HTML            1
  gmoma       경기도미술관             정적 HTML            1
  whanki      환기미술관               목록 + 상세(N+1)     1 + 진행전시 수(현재 2)

기본 사용법
    python3 fetch_extra_museums_tier2.py                 # 10곳 전부 → events_tier2.json
    python3 fetch_extra_museums_tier2.py --only ilmin,arko
    python3 fetch_extra_museums_tier2.py --dry-run       # 파일을 쓰지 않고 건수·필드만
    python3 fetch_extra_museums_tier2.py --verify        # 상세·포스터 URL HTTP 200까지 확인
    python3 fetch_extra_museums_tier2.py --merge events_cache.json --out merged.json

기존 파이프라인에 합치는 방법
    from fetch_extra_museums import EXTRA_SOURCES
    from fetch_extra_museums_tier2 import TIER2_SOURCES
    SOURCES = EXTRA_SOURCES + TIER2_SOURCES      # fn(days, verbose) -> (events, errors)
  또는
    from fetch_extra_museums_tier2 import collect_all
    tier2, errors = collect_all(days=120)

  같은 전시가 다른 출처(열린데이터·문화정보 등)에도 있을 때는 `dedupe()` **앞**에서
  `merge_tier2_duplicates(events)`를 부른다 — 공식 기록을 남기고 사본의 빈 칸만 옮긴 뒤 사본을 지운다.
  `fetch_culture_events.py`의 `main()`에 이미 들어가 있다(정리 내역은 캐시 `tier2_fix`).

설계 원칙 (1순위 모듈과 동일)
  · 실패한 출처는 예외를 올리지 않고 (빈 목록, 오류 메시지)로 돌려준다 → 파이프라인은 그 출처만 건너뛴다.
  · id는 `<sid>:<기관 내 고유키>` → 기존 출처와 겹치지 않고, 재수집해도 같은 id가 나온다(멱등).
  · 날짜는 모두 `YYYY-MM-DD`로 정규화하고, 시작>종료·센티널(상설)은 걸러 낸다.
  · 사이트당 요청 1~2회, 상세 요청은 진행 전시 수만큼만, 요청 사이 0.6초.
  · 4xx는 재시도하지 않는다(같은 답이 온다). 5xx·네트워크 오류만 2회 재시도.
  · 오늘 기준 `--days`(기본 120) 뒤 개막까지, 30일 전 종료까지 남긴다(_keep).

수집하지 않는 것
  · 성곡미술관(CUPID 봇 차단) · 국립해양박물관(사이트 잠정 중단 ~2026-12-28) · 송은(사이트에 2026년
    전시 미게시) → 사전조사 ③/데이터 부적합 판정. 재개 시 별도 모듈로 붙인다.
  · 한가람미술관(예술의전당) — 목록이 JS로 그려져 정적 HTML에 날짜가 없다(② 판정, 이 모듈 범위 밖).
  · 국립한글박물관 — 이미 API 3건을 받고 있고, 국립세계문자박물관과 같은 전시가 겹친다(중복 검토 대상).
"""

import argparse
import datetime as dt
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import unicodedata

SCHEMA_VERSION = "1.0"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TZ = dt.timezone(dt.timedelta(hours=9))                 # Asia/Seoul

REQUEST_GAP = 0.6                                        # 사이트 예절: 요청 사이 대기(초)

# ── 엔드포인트 (2026-12-12 실측, 모두 HTTP 200) ─────────────────
URLS = {
    "ilmin":     "https://ilmin.org/exhibitions/current/",
    "artsonje":  "https://artsonje.org/exhibition-program/exhibition/"
                 "?_exhibition_type=current_exhibition",
    "arko":      "https://www.arko.or.kr/artcenter/board/list/506?bid=266",
    "mow":       "https://www.mow.or.kr/prog/speclDspy/02/kor/sub02_02_02/list.do",
    "aviation":  "https://www.aviation.or.kr/board.do?boardno=51&menuno=75",
    "nfm_main":  "https://www.nfm.go.kr/user/planexhibition/home/20/"
                 "selectPlanExhibitionNList.do?planExhibitionGbn=HOME",
    "nfm_paju":  "https://www.nfm.go.kr/user/planexhibition/home/62/"
                 "selectPlanExhibitionNList.do?planExhibitionGbn=PAJU",
    "soma":      "https://soma.kspo.or.kr/dspy/display/curr/list",
    "njp":       "https://njp.ggcf.kr/exhibitions",
    "gmoma":     "https://gmoma.ggcf.kr/exhibitions",
    "whanki":    "https://whankimuseum.org/museum/exhibition/current/",
}

# 아트선재센터는 `&dateLocation=now` 같은 파라미터를 붙이면 목록이 JS로 비어 버린다 → 기본 URL만 쓴다.
VIEW_URL = {
    "mow": "https://www.mow.or.kr/prog/speclDspy/02/kor/sub02_02_02/view.do?mngNo={}",
}

# ── 시설 연결표 ────────────────────────────────────────────────
# 이름 → (전국_문화시설_1500곳 DB ID, 시도 표준명, 주소)
#   * 국립민속박물관 파주관은 총람에서 본관(MB-0002)의 '부속시설'로만 수록돼 자체 ID가 없다
#     → facility_id 없이 이름·주소로만 연결한다(주소를 본관으로 잘못 붙이지 않게).
FACILITY = {
    "일민미술관": ("MA-0029", "서울특별시", "서울특별시 종로구 세종대로 152"),
    "아트선재센터": ("MA-0026", "서울특별시", "서울특별시 종로구 율곡로 3길 87"),
    "아르코미술관": ("MA-0024", "서울특별시", "서울특별시 종로구 동숭길 3"),
    "국립세계문자박물관": ("MB-0190", "인천광역시", "인천광역시 연수구 센트럴로 217"),
    "국립항공박물관": ("MB-0015", "서울특별시", "서울특별시 강서구 하늘길 177"),
    "국립민속박물관": ("MB-0002", "서울특별시", "서울특별시 종로구 삼청로 37"),
    "국립민속박물관 파주관": (None, "경기도", "경기도 파주시 헤이리로 30"),
    "소마미술관": ("MA-0022", "서울특별시", "서울특별시 송파구 올림픽로 424"),
    "백남준아트센터": ("MA-0092", "경기도", "경기도 용인시 기흥구 백남준로 10"),
    "경기도미술관": ("MA-0087", "경기도", "경기도 안산시 단원구 동산로 268"),
    "환기미술관": ("MA-0039", "서울특별시", "서울특별시 종로구 자하문로40길 63"),
}

# ── 같은 전시를 다른 기관 이름으로 싣는 경우 (공식 상세로 확인한 짝만) ──────────
#   기관 A(이 모듈이 수집) → (A로도 실리는 다른 이름, …)
#   * 국립세계문자박물관 「점에서 세상으로 : 훈맹정음 100주년」(2026-10-07~2027-02-14)은
#     주관이 세계문자박물관·국립한글박물관·송암점자도서관 3곳이라, 한글박물관의 API 사본이
#     장소를 '국립한글박물관'으로 달고 들어온다(2026-12-12 확인). 공식 상세(mngNo=35)의
#     장소는 '국립세계문자박물관 1층 특별전시실'이므로 세계문자 기록으로 합치는 것이 맞다.
#   제목 유사도·기간 일치 조건은 그대로 적용되므로, 다른 전시가 우연히 합쳐지지는 않는다.
VENUE_ALIAS = {
    "국립세계문자박물관": ("국립한글박물관",),
}


# ── 공통 유틸 (fetch_extra_museums.py와 같은 이름·같은 규칙) ────
def now_iso():
    return dt.datetime.now(TZ).replace(microsecond=0).isoformat()


def today():
    return dt.datetime.now(TZ).date()


def log(msg, verbose=True):
    if verbose:
        print(msg, flush=True)


TIMEOUT = float(os.environ.get("CULTURE_FETCH_TIMEOUT", "40"))   # 2026-12-14: 25초 → 40초
BACKOFF_CAP = 8.0


def _backoff(attempt):
    """2·4·8초에 0~0.8초 지터를 더한다(같은 순간에 다시 몰리지 않게)."""
    return min(2.0 * (2 ** attempt), BACKOFF_CAP) + random.uniform(0, 0.8)


def fetch_text(url, timeout=None, retries=2):
    """GET 본문(문자열). 4xx는 재시도하지 않는다(같은 답이 온다)."""
    timeout = TIMEOUT if timeout is None or timeout < TIMEOUT else timeout
    hdrs = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"}
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                cs = r.headers.get_content_charset() or "utf-8"
                return raw.decode(cs, errors="replace")
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise
            last = e
            if attempt < retries:
                time.sleep(_backoff(attempt))
        except Exception as e:                            # noqa: BLE001 (네트워크 계열)
            last = e
            if attempt < retries:
                time.sleep(_backoff(attempt))
    raise last


def http_status(url, timeout=20):
    """URL이 실제로 열리는지 상태코드만 확인(포스터·상세 검증용). 본문은 첫 2KB만 읽는다."""
    hdrs = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9",
            "Accept": "text/html,image/*,*/*;q=0.8"}
    try:
        req = urllib.request.Request(url, headers=hdrs)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(2048)
            return r.status                                  # 200·201·206 등
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:                                # noqa: BLE001
        return "ERR:%s" % type(e).__name__


def strip_tags(s):
    s = re.sub(r"<br\s*/?>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", s).strip()


def abs_url(base, u):
    """상대경로 → 절대 URL. `//host/...` 보정, 이미 절대면 그대로."""
    u = html.unescape(str(u or "")).strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    if re.match(r"^https?://", u, re.I):
        return u
    return urllib.parse.urljoin(base, u)


_WEEKDAY = re.compile(r"\((?:월|화|수|목|금|토|일|MON|TUE|WED|THU|FRI|SAT|SUN)[^)]{0,12}\)",
                      re.I)
_DATE_TRIPLE = re.compile(r"(?<!\d)(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})"
                          r"\s*\.?\s*(?:일)?")
_DATE_TAIL = re.compile(r"[~\-–—]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})\s*\.?")
_SEP = re.compile(r"[~\-–—]")


def norm_date(v):
    """'2026-09-01', '2026.9.1', '2026. 10. 07.(수)' → 'YYYY-MM-DD'. 실패는 None.

    기간 해석은 `parse_period()`가 하나로 처리하므로 수집 경로에서는 쓰지 않는다.
    1순위 `fetch_extra_museums.py`와 이름·동작을 맞춰 두기 위해 남긴다(테스트 I-1에서 동일성 비교).
    """
    if v in (None, ""):
        return None
    m = re.search(r"(?<!\d)(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})", str(v))
    if not m:
        return None
    try:
        return dt.date(*(int(x) for x in m.groups())).isoformat()
    except ValueError:
        return None


def is_sentinel(start, end):
    """상설·미정 전시의 센티널 날짜(1753-01-01 ~ 9999-12-31, 1900-01-01 등)인지."""
    if start and start <= "1901-01-01":
        return True
    if end and end >= "2100-01-01":
        return True
    return False


def parse_period(text, assume_year=True):
    """전시 기간 문자열 → (start 'YYYY-MM-DD', end 'YYYY-MM-DD'|None).

    사이트마다 표기가 달라 5가지를 모두 받는다.
        '2026-10-16 ~ 2026-12-06'            (아르코·민속)
        '2026.11.25.(Wed) — 2027.1.24.(Sun)' (일민·요일 표기)
        '2026. 10. 27. – 12. 27.'            (아트선재·끝 연도 생략)
        '2026.8.11.~2027.7.31.'              (항공)
        '2026. 11. 12.—2027. 3. 19.'         (백남준)
        '2026. 07. 24 - 2026. 12. 31'        (환기)
    """
    if not text:
        return None, None
    t = strip_tags(text) if "<" in str(text) else str(text)
    t = _WEEKDAY.sub(" ", t)
    t = re.sub(r"\s+", " ", t).replace("\u00a0", " ").strip()
    ms = list(_DATE_TRIPLE.finditer(t))
    if not ms:
        return None, None

    def _mk(y, mo, d):
        try:
            return dt.date(int(y), int(mo), int(d))
        except ValueError:
            return None

    g = ms[0].groups()
    start = _mk(*g)
    if not start:
        return None, None
    end = None
    if len(ms) >= 2:
        end = _mk(*ms[1].groups())
    else:
        tail = t[ms[0].end():]                            # 끝 연도 생략 표기
        m2 = _DATE_TAIL.search(tail)
        if m2:
            mo, d = int(m2.group(1)), int(m2.group(2))
            y = start.year + (1 if mo < start.month else 0)   # 12월→1월은 다음 해
            end = _mk(y, mo, d)
    if end and end < start:                               # 연도 생략·오기 보정
        nxt = _mk(end.year + 1, end.month, end.day)
        if nxt and nxt >= start:
            end = nxt
    return start.isoformat(), (end.isoformat() if end else None)


def make_event(source, sid, title, venue_name, start, end, *, place="", url="",
               poster="", note="", time_text="", fee="", source_label="",
               verified=True, extra=None):
    """EVENTS_EMB와 같은 필드 구성(fetch_culture_events.make_event와 호환)."""
    fid, sido, addr = FACILITY.get(venue_name, (None, "", ""))
    ev = {
        "id": "%s:%s" % (source, sid),
        "kind": "전시",
        "title": strip_tags(title),
        "venue_name": venue_name,
        "facility_id": fid,
        "sido": sido,
        "place": place or addr,
        "start_date": start,
        "end_date": end,
        "time_text": time_text,
        "fee": fee,
        "url": url,
        "source": source,
        "source_label": source_label or source,
        "verified": bool(verified),
        "fetched_at": now_iso(),
    }
    if note:
        ev["note"] = note
    if poster:
        ev["poster"] = poster
    if extra:
        ev.update({k: v for k, v in extra.items() if v not in (None, "")})
    return ev


def _keep(event, days, verbose, stats, label=""):
    """기간 창 밖(너무 먼 예정·오래 끝남)은 버린다. 파이프라인의 --days와 같은 뜻."""
    t = today()
    start, end = event.get("start_date"), event.get("end_date")
    if not start or not end:
        stats["dropped_no_date"] = stats.get("dropped_no_date", 0) + 1
        return False
    if start > (t + dt.timedelta(days=days)).isoformat():
        stats["dropped_far_future"] = stats.get("dropped_far_future", 0) + 1
        return False
    if end < (t - dt.timedelta(days=30)).isoformat():
        stats["dropped_ended"] = stats.get("dropped_ended", 0) + 1
        return False
    return True


def _blocks(text, pattern, flags=re.S):
    """`pattern`에 걸린 곳마다 '다음 걸린 곳 직전까지'를 잘라 돌려준다(카드 단위 분해)."""
    marks = list(re.finditer(pattern, text, flags))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append(text[m.start():end])
    return out


def _notes(status="", start=None, title="", notes=None):
    notes = list(notes or [])
    if status:
        notes.append(status)
    if start and start > today().isoformat():
        notes.append("예정")
    if "가제" in (title or ""):
        notes.append("가제")
    seen, out = set(), []
    for n in notes:                                       # 중복 표기 제거(순서 유지)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return " · ".join(out)


# ── 출처 1. 일민미술관 (WordPress 정적 HTML) ────────────────────
def parse_ilmin(text):
    """목록 HTML → [{title,url,poster,start,end,place}]"""
    rows = []
    # `exhibition-loop-item__top` 같은 내부 클래스는 제외하고 카드(섹션) 단위로 자른다
    for blk in _blocks(text, r'exhibition-loop-item(?![-_\w])'):
        m = re.search(r'class="[^"]*exhibition_title\b[^"]*"[^>]*>.*?<a href="([^"]+)"[^>]*>'
                      r'(.*?)</a>', blk, re.S)
        if not m:
            continue
        href, title = m.group(1), strip_tags(m.group(2))
        dm = re.search(r'exhibition_date"[^>]*>.*?<div class="et_pb_code_inner">(.*?)</div>',
                       blk, re.S)
        start, end = parse_period(dm.group(1) if dm else "")
        pm = re.search(r'data-src="([^"]+)"', blk) or re.search(r'<img[^>]+src="(http[^"]+)"', blk)
        rows.append({
            "title": title,
            "url": abs_url("https://ilmin.org/", href),
            "poster": abs_url("https://ilmin.org/", pm.group(1) if pm else ""),
            "start": start, "end": end,
            "place": "",
            "key": (href.rstrip("/").rsplit("/", 1)[-1] or "")[:60],
        })
    return rows


def collect_ilmin(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_ilmin(fetch_text(URLS["ilmin"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 일민 실패: %s" % e, verbose)
        return [], ["일민(ilmin) 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("ilmin", r["key"] or r["start"], r["title"], "일민미술관",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"]),
                        source_label="일민미술관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  일민: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 2. 아트선재센터 (목록 + 상세 N+1) ──────────────────────
def parse_artsonje_list(text):
    """목록 HTML → [{title,url,poster,status}]  (목록 카드에는 날짜가 없다)"""
    rows = []
    for blk in _blocks(text, r'<div class="fwpl-result(?: [^"]*)?"'):
        hrefs = re.findall(r'<a href="([^"]+)">', blk)
        if not hrefs:
            continue
        href = hrefs[0]
        tm = re.search(r'<a href="%s">([^<]+)</a>' % re.escape(href), blk)
        title = strip_tags(tm.group(1)) if tm else ""
        pm = re.search(r'<img[^>]+src="([^"]+)"', blk)
        sm = re.search(r'fwpl-tax-exhibition_type">([^<]+)<', blk)
        rows.append({
            "title": title,
            "url": abs_url("https://artsonje.org/", href),
            "poster": abs_url("https://artsonje.org/", pm.group(1) if pm else ""),
            "status": strip_tags(sm.group(1)) if sm else "",
            "key": urllib.parse.unquote(href).rstrip("/").rsplit("/", 1)[-1][:60],
        })
    return rows


def parse_artsonje_detail(text):
    """상세 HTML → {title, start, end, place}"""
    title = ""
    m = re.search(r'<p class="title-name">(.*?)</p>', text, re.S)
    if m:
        title = strip_tags(m.group(1))
    tm = re.search(r'<p class="title-time">(.*?)</p>', text, re.S)
    start, end = parse_period(tm.group(1) if tm else "")
    pm = re.search(r'<p class="title-place">(.*?)</p>', text, re.S)
    return {"title": title, "start": start, "end": end,
            "place": strip_tags(pm.group(1)) if pm else ""}


def collect_artsonje(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_artsonje_list(fetch_text(URLS["artsonje"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 아트선재 목록 실패: %s" % e, verbose)
        return [], ["아트선재센터 목록 요청·파싱 실패: %s" % e]
    for r in rows:
        time.sleep(REQUEST_GAP)                           # 상세 N+1: 카드 수만큼만 요청
        try:
            d = parse_artsonje_detail(fetch_text(r["url"]))
        except Exception as e:                            # noqa: BLE001
            errors.append("아트선재 상세 실패(%s): %s" % (r["url"], e))
            log("  ! 아트선재 상세 실패: %s" % e, verbose)
            continue
        ev = make_event("artsonje", r["key"], d["title"] or r["title"], "아트선재센터",
                        d["start"], d["end"], place=d["place"], url=r["url"],
                        poster=r["poster"],
                        note=_notes(status=r["status"], start=d["start"],
                                    title=d["title"] or r["title"]),
                        source_label="아트선재센터 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  아트선재: 목록 %d행 → %d건 (상세 요청 %d회)"
        % (len(rows), len(events), len(rows)), verbose)
    return events, errors


# ── 출처 3. 아르코미술관 (정적 HTML `bid=266`) ─────────────────
def parse_arko(text):
    rows = []
    for blk in _blocks(text, r'<li>\s*<div class="thum">'):
        hm = re.search(r'href="([^"]*board/view[^"]*)"', blk)
        if not hm:
            continue
        href = html.unescape(hm.group(1))
        sm = re.search(r'class="subject">(.*?)</span>\s*</a>', blk, re.S)
        title = strip_tags(sm.group(1)) if sm else ""
        title = re.sub(r"^(전시중|전시예정|전시종료|종료)\s*", "", title)
        per = re.search(r'<dt>\s*전시기간\s*</dt>\s*<dd>(.*?)</dd>', blk, re.S)
        start, end = parse_period(per.group(1) if per else "")
        fee = re.search(r'<dt>\s*관람료\s*</dt>\s*<dd>(.*?)</dd>', blk, re.S)
        place = re.search(r'<dt>\s*장소\s*</dt>\s*<dd>(.*?)</dd>', blk, re.S)
        pm = re.search(r'<img src="([^"]+)"', blk)
        cm = re.search(r"cid=(\d+)", href)
        st = re.search(r'class="category">([^<]+)<', blk)
        rows.append({
            "title": title,
            "url": abs_url("https://www.arko.or.kr/", href),
            "poster": abs_url("https://www.arko.or.kr/", pm.group(1) if pm else ""),
            "start": start, "end": end,
            "fee": strip_tags(fee.group(1)) if fee else "",
            "place": strip_tags(place.group(1)) if place else "",
            "status": strip_tags(st.group(1)) if st else "",
            "key": cm.group(1) if cm else href[-24:],
        })
    return rows


def collect_arko(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_arko(fetch_text(URLS["arko"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 아르코 실패: %s" % e, verbose)
        return [], ["아르코미술관 요청·파싱 실패: %s" % e]
    for r in rows:
        # 목록의 '전시중'은 기간으로 이미 드러나므로 note에는 다른 상태(예: '전시예정')만 남긴다
        status = r["status"] if r["status"] not in ("전시중", "") else ""
        note = _notes(status=status, start=r["start"], title=r["title"])
        ev = make_event("arko", r["key"], r["title"], "아르코미술관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], fee=r["fee"], note=note,
                        source_label="아르코미술관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  아르코: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 4. 국립세계문자박물관 (정적 HTML, 대구·공주와 같은 CMS 계열) ──
def parse_mow(text):
    rows = []
    for blk in _blocks(text, r'<a class="speclDspyImg"'):
        mm = re.search(r"fn_search_detail\('(\d+)'\)", blk)
        if not mm:
            continue
        sm = re.search(r'<p class="subject">(.*?)</p>', blk, re.S)
        title = strip_tags(sm.group(1)) if sm else ""
        st = re.search(r'\[(진행|예정|지난)전시\]', title)
        status = (st.group(1) + "전시") if st else ""
        title = re.sub(r"^\s*\[(?:진행|예정|지난)전시\]\s*", "", title)
        rm = re.search(r'<p class="regDate">(.*?)</p>', blk, re.S)
        start, end = parse_period(rm.group(1) if rm else "")
        pm = re.search(r'class="card-img-top"\s+src="([^"]+)"', blk)
        if not pm:
            pm = re.search(r'<img[^>]+src="([^"]+)"', blk)
        rows.append({
            "title": title,
            "url": VIEW_URL["mow"].format(mm.group(1)),
            "poster": abs_url("https://www.mow.or.kr/", pm.group(1) if pm else ""),
            "start": start, "end": end, "place": "",
            "status": status,
            "key": mm.group(1),
        })
    return rows


def collect_mow(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_mow(fetch_text(URLS["mow"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 세계문자박물관 실패: %s" % e, verbose)
        return [], ["국립세계문자박물관 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("mow", r["key"], r["title"], "국립세계문자박물관",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"]),
                        source_label="국립세계문자박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  세계문자: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 5. 국립항공박물관 (정적 HTML `board.do`) ──────────────
def parse_aviation(text):
    rows = []
    region = text
    i = text.find('class="planEx"')
    if i >= 0:                                            # 현재전시 영역만(과거전시 목록 제외)
        j = text.find("</section>", i)
        region = text[i:j if j > i else len(text)]
    for blk in _blocks(region, r"<li>\s*<a href="):
        hm = re.search(r'<a href="([^"]+)"', blk)
        if not hm:
            continue
        dm = re.search(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", blk, re.S)
        if not dm:
            continue
        title = strip_tags(dm.group(1))
        start, end = parse_period(dm.group(2))
        pm = re.search(r'<div class="imgBox">\s*<img src="([^"]*)"', blk, re.S) or \
            re.search(r'<img[^>]+src="([^"]*)"', blk)
        sm = re.search(r"seq=(\d+)", hm.group(1))
        rows.append({
            "title": title,
            "url": abs_url("https://www.aviation.or.kr/", html.unescape(hm.group(1))),
            "poster": abs_url("https://www.aviation.or.kr/", pm.group(1) if pm else ""),
            "start": start, "end": end, "place": "",
            "key": sm.group(1) if sm else hm.group(1)[-20:],
        })
    return rows


def collect_aviation(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_aviation(fetch_text(URLS["aviation"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 항공박물관 실패: %s" % e, verbose)
        return [], ["국립항공박물관 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("aviation", r["key"], r["title"], "국립항공박물관",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"]),
                        source_label="국립항공박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  항공: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 6. 국립민속박물관 본관·파주관 (정적 HTML 2회) ──────────
def parse_nfm(text, venue_name):
    rows = []
    for blk in _blocks(text, r'<li class="thumb_item">'):
        hm = re.search(r'<a href="([^"]+)" class="d-exhibition__link"', blk)
        if not hm:
            continue
        tx = re.search(r'<div class="item_title wrap">(.*?)</div>', blk, re.S)
        title = strip_tags(tx.group(1)) if tx else ""
        dm = re.search(r'<div class="item_date wrap">(.*?)</div>', blk, re.S)
        start, end = parse_period(dm.group(1) if dm else "")
        lm = re.search(r'<div class="item_loca wrap">(.*?)</div>', blk, re.S)
        place = strip_tags(lm.group(1)) if lm else ""
        place = re.sub(r"^장소\s*:\s*", "", place)
        im = re.search(r"background-image:\s*url\(([^)]+)\)", blk)
        sm = re.search(r'item_info bg_sky">([^<]*)<', blk)
        idx = re.search(r"planExhibitionIdx=(\d+)", hm.group(1))
        rows.append({
            "title": title,
            "url": abs_url("https://www.nfm.go.kr/", html.unescape(hm.group(1))),
            "poster": abs_url("https://www.nfm.go.kr/",
                              im.group(1).strip("'\"") if im else ""),
            "start": start, "end": end, "place": place,
            "status": strip_tags(sm.group(1)) if sm else "",
            "venue": venue_name,
            "key": "%s-%s" % ("paju" if "파주" in venue_name else "main",
                              idx.group(1) if idx else title[:12]),
        })
    return rows


def collect_nfm(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    rows = []
    for key, venue in (("nfm_main", "국립민속박물관"), ("nfm_paju", "국립민속박물관 파주관")):
        try:
            rows.extend(parse_nfm(fetch_text(URLS[key]), venue))
        except Exception as e:                            # noqa: BLE001
            errors.append("국립민속박물관(%s) 요청·파싱 실패: %s" % (key, e))
            log("  ! 민속(%s) 실패: %s" % (key, e), verbose)
        time.sleep(REQUEST_GAP)
    for r in rows:
        # 상설(종료일 2028-12-31 등)은 _keep이 아니라 is_sentinel로는 걸리지 않는다 → note로만 표시
        note = _notes(start=r["start"], title=r["title"])
        if r["end"] and r["end"] >= "2028-01-01":                  # 2년 이상 장기 전시
            note = (note + " · 장기전시" if note else "장기전시")
        ev = make_event("nfm", r["key"], r["title"], r["venue"],
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"], note=note,
                        source_label="국립민속박물관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  민속: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 7. 소마미술관 (정적 HTML, 기간이 3줄로 쪼개져 내려온다) ──
def parse_soma(text):
    rows = []
    i = text.find('class="exh_list_current"')
    region = text[i:] if i >= 0 else text
    for blk in _blocks(region, r'<li>\s*<div class="exh_list_current_wrap"'):
        tm = re.search(r'<h3[^>]*>(.*?)</h3>', blk, re.S)
        title = strip_tags(tm.group(1)) if tm else ""
        pm = re.search(r'<div class="img">\s*<img src="([^"]+)"', blk, re.S) or \
            re.search(r'<img[^>]+src="([^"]+)"', blk)
        per = re.search(r"<strong>\s*기간\s*</strong>(.*?)(?=<li>|</ul>)", blk, re.S)
        start, end = parse_period(per.group(1) if per else "")
        place = re.search(r"<strong>\s*장소\s*</strong>(.*?)</li>", blk, re.S)
        hm = re.search(r'<a href="(/dspy/display/\d+)"', blk)
        g = re.search(r'class="info_label">(.*?)</div>', blk, re.S)
        rows.append({
            "title": title,
            "url": abs_url("https://soma.kspo.or.kr/", hm.group(1) if hm else ""),
            "poster": abs_url("https://soma.kspo.or.kr/", pm.group(1) if pm else ""),
            "start": start, "end": end,
            "place": strip_tags(place.group(1)) if place else "",
            "gallery": strip_tags(g.group(1)) if g else "",
            "key": (hm.group(1).rsplit("/", 1)[-1] if hm else title[:12]),
        })
    return rows


def collect_soma(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_soma(fetch_text(URLS["soma"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 소마 실패: %s" % e, verbose)
        return [], ["소마미술관 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("soma", r["key"], r["title"], "소마미술관",
                        r["start"], r["end"], place=r["place"], url=r["url"],
                        poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"]),
                        source_label="소마미술관 공식 홈페이지",
                        extra={"gallery": r["gallery"]})
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  소마: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 8. 백남준아트센터 (정적 HTML) ─────────────────────────
def parse_njp(text):
    rows = []
    i = text.find('class="exhibition-index"')
    region = text[i:] if i >= 0 else text
    for blk in _blocks(region, r"<li>\s*<a href=/exhibitions/"):
        hm = re.search(r'<a href=(/exhibitions/\d+)', blk)
        if not hm:
            continue
        tm = re.search(r'<a href="/exhibitions/\d+" class="title">(.*?)</a>', blk, re.S)
        dm = re.search(r'<div class="date">(.*?)</div>', blk, re.S)
        start, end = parse_period(dm.group(1) if dm else "")
        pm = re.search(r"background-image:\s*url\('([^']+)'\)", blk)
        rows.append({
            "title": strip_tags(tm.group(1)) if tm else "",
            "url": abs_url("https://njp.ggcf.kr/", hm.group(1)),
            "poster": abs_url("https://njp.ggcf.kr/", pm.group(1) if pm else ""),
            "start": start, "end": end, "place": "",
            "key": hm.group(1).rsplit("/", 1)[-1],
        })
    return rows


def collect_njp(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_njp(fetch_text(URLS["njp"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 백남준 실패: %s" % e, verbose)
        return [], ["백남준아트센터 요청·파싱 실패: %s" % e]
    for r in rows:
        ev = make_event("njp", r["key"], r["title"], "백남준아트센터",
                        r["start"], r["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"]),
                        source_label="백남준아트센터 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  백남준: %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 출처 9. 경기도미술관 (정적 HTML, 한 li에 전시 2건) ─────────
def parse_gmoma(text):
    rows = []
    for blk in _blocks(text, r'<li class="item-list">'):
        for m in re.finditer(r'<a href="(/exhibitions/\d+)">(.*?)</a>', blk, re.S):
            inner = m.group(2)
            dm = re.search(r'<p class="date">(.*?)</p>', inner, re.S)
            start, end = parse_period(dm.group(1) if dm else "")
            tm = re.search(r"<p>(.*?)</p>", inner, re.S)
            pm = re.search(r'<img[^>]+src="([^"]+)"', inner)
            title = strip_tags(tm.group(1)) if tm else ""
            rows.append({
                "title": title,
                "url": abs_url("https://gmoma.ggcf.kr/", m.group(1)),
                "poster": abs_url("https://gmoma.ggcf.kr/", pm.group(1) if pm else ""),
                "start": start, "end": end, "place": "",
                # 종료일이 비어 있는 상설(예: 《멈춰서서》)은 기본적으로 거른다
                "permanent": bool(start and not end and "상설" in title),
                "key": m.group(1).rsplit("/", 1)[-1],
            })
    return rows


def collect_gmoma(days=120, verbose=True, keep_permanent=False):
    events, errors = [], []
    stats = {"rows": 0, "permanent_skipped": 0}
    try:
        rows = parse_gmoma(fetch_text(URLS["gmoma"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 경기도미술관 실패: %s" % e, verbose)
        return [], ["경기도미술관 요청·파싱 실패: %s" % e]
    stats["rows"] = len(rows)
    for r in rows:
        notes, end = [], r["end"]
        if r["permanent"]:
            stats["permanent_skipped"] += 1
            if not keep_permanent:
                continue
            end = "2099-12-31"                                # 화면의 마감 D-n 계산 상한
            notes.append("상설(종료일 미정)")
        ev = make_event("gmoma", r["key"], r["title"], "경기도미술관",
                        r["start"], end, url=r["url"], poster=r["poster"],
                        note=_notes(start=r["start"], title=r["title"], notes=notes),
                        source_label="경기도미술관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  경기도: %d행 → %d건 (상설 %d건 제외)"
        % (len(rows), len(events),
           0 if keep_permanent else stats["permanent_skipped"]), verbose)
    return events, errors


# ── 출처 10. 환기미술관 (목록 + 상세 N+1) ──────────────────────
def parse_whanki_list(text):
    rows = []
    for blk in _blocks(text, r'<a class="wk-exhibition-item"'):
        hm = re.search(r'href="([^"]+)"', blk)
        if not hm:
            continue
        tm = re.search(r'class="wk-exhibition-title">(.*?)</p>', blk, re.S)
        pm = re.search(r'<img[^>]+src="([^"]+)"', blk)
        rows.append({
            "title": strip_tags(tm.group(1)) if tm else "",
            "url": abs_url("https://whankimuseum.org/", html.unescape(hm.group(1))),
            "poster": abs_url("https://whankimuseum.org/", pm.group(1) if pm else ""),
            "key": urllib.parse.unquote(hm.group(1)).rstrip("/").rsplit("/", 1)[-1][:60]
            .replace(" ", "_"),
        })
    return rows


def parse_whanki_detail(text):
    per = re.search(r'class="ep_data_title">\s*전시기간\s*</p>\s*<p[^>]*>(.*?)</p>', text, re.S)
    start, end = parse_period(per.group(1) if per else "")
    return {"start": start, "end": end}


def collect_whanki(days=120, verbose=True):
    events, errors = [], []
    stats = {}
    try:
        rows = parse_whanki_list(fetch_text(URLS["whanki"]))
    except Exception as e:                                # noqa: BLE001
        log("  ! 환기 목록 실패: %s" % e, verbose)
        return [], ["환기미술관 목록 요청·파싱 실패: %s" % e]
    for r in rows:
        time.sleep(REQUEST_GAP)
        try:
            d = parse_whanki_detail(fetch_text(r["url"]))
        except Exception as e:                            # noqa: BLE001
            errors.append("환기 상세 실패(%s): %s" % (r["url"], e))
            log("  ! 환기 상세 실패: %s" % e, verbose)
            continue
        ev = make_event("whanki", r["key"], r["title"], "환기미술관",
                        d["start"], d["end"], url=r["url"], poster=r["poster"],
                        note=_notes(start=d["start"], title=r["title"]),
                        source_label="환기미술관 공식 홈페이지")
        if _keep(ev, days, verbose, stats):
            events.append(ev)
    log("  환기: 목록 %d행 → %d건" % (len(rows), len(events)), verbose)
    return events, errors


# ── 통합 ───────────────────────────────────────────────────────
TIER2_SOURCES = [
    ("ilmin", "일민미술관", URLS["ilmin"], collect_ilmin),
    ("artsonje", "아트선재센터", URLS["artsonje"], collect_artsonje),
    ("arko", "아르코미술관", URLS["arko"], collect_arko),
    ("mow", "국립세계문자박물관", URLS["mow"], collect_mow),
    ("aviation", "국립항공박물관", URLS["aviation"], collect_aviation),
    ("nfm", "국립민속박물관", URLS["nfm_main"], collect_nfm),
    ("soma", "소마미술관", URLS["soma"], collect_soma),
    ("njp", "백남준아트센터", URLS["njp"], collect_njp),
    ("gmoma", "경기도미술관", URLS["gmoma"], collect_gmoma),
    ("whanki", "환기미술관", URLS["whanki"], collect_whanki),
]
SOURCES = TIER2_SOURCES
TIER2_IDS = {sid for sid, _name, _url, _fn in TIER2_SOURCES}      # 이 모듈이 수집한 출처 id


def collect_all(days=120, verbose=True):
    """10곳을 모두 수집해 하나의 events 목록으로. 반환: (events, errors)."""
    events, errors = [], []
    for _sid, _name, _url, fn in TIER2_SOURCES:
        ev, er = fn(days, verbose)
        events.extend(ev)
        errors.extend(er)
    return events, errors


# ── 검증 ───────────────────────────────────────────────────────
_FMT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_event(ev):
    """한 건의 날짜 형식·순서·필수 필드·URL 형식을 점검해 문제 목록을 돌려준다."""
    p = []
    for k in ("id", "title", "venue_name", "start_date", "end_date", "url", "source"):
        if not ev.get(k):
            p.append("%s 없음" % k)
    for k in ("start_date", "end_date"):
        v = ev.get(k) or ""
        if v and not _FMT.match(v):
            p.append("%s 형식 오류(%s)" % (k, v))
    s, e = ev.get("start_date") or "", ev.get("end_date") or ""
    if _FMT.match(s) and _FMT.match(e) and s > e:
        p.append("날짜 역전(%s > %s)" % (s, e))
    if ev.get("url") and not str(ev["url"]).startswith("https://"):
        p.append("상세 URL이 https가 아님(%s)" % ev["url"])
    if ev.get("poster") and not str(ev["poster"]).startswith("https://"):
        p.append("포스터 URL이 https가 아님(%s)" % ev["poster"])
    return p


def _title_key(s):
    """비교용 제목 키: NFKC·소문자·공백/문장부호 제거."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\s\u3000《》<>〈〉'\"“”‘’,.:;!?\-–—_/()\[\]·…~]+", "", s)
    return s


def _bigram_containment(a, b, drop_ascii=False):
    """2글자 묶음 포함률(0~1). 짧은 쪽 기준 → 한국어 제목 유사도 판정에 쓴다.

    drop_ascii=True면 영문·숫자를 지우고 비교한다(예: '군락: 여섯 개의 뜰 Cluster: Six Scenes'
    처럼 한 제목만 영문 부제를 달고 있는 경우).
    """
    a, b = _title_key(a), _title_key(b)
    if drop_ascii:
        a, b = re.sub(r"[a-z0-9]+", "", a), re.sub(r"[a-z0-9]+", "", b)
    if len(a) < 2 or len(b) < 2:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    small = min(len(ga), len(gb))
    return len(ga & gb) / small if small else 0.0


_NUM_TOKEN = re.compile(r"(?<![0-9a-z])(?:[0-9]+|[ivx]+)(?![0-9a-z])")


def _num_tokens(s):
    """제목 안의 숫자·로마숫자 토큰(‘하이라이트 I/II’, ‘제26회’, ‘2026’).

    같은 기관·같은 기간에 ‘하이라이트 I’과 ‘하이라이트 II’처럼 회차만 다른 전시를
    2글자 묶음 유사도(0.8 이상)로 같은 전시라 오인하지 않도록, 양쪽에 토큰이 있고
    서로 다르면 다른 전시로 본다.
    """
    return set(_NUM_TOKEN.findall(unicodedata.normalize("NFKC", s or "").lower()))


def _same_venue_name(a, b):
    """기관 이름이 같은 곳인가 — 같은 이름·한쪽이 다른 쪽을 포함(‘소마미술관’/‘소마미술관 1관’)·
    VENUE_ALIAS로 확인한 다른 이름. 빈 이름은 어디에도 맞지 않는다.

    ‘국립민속박물관’과 ‘국립민속박물관 파주관’은 이름이 포함되지만 **물리적으로 다른 곳**
    (서울 삼청동 / 경기 파주)이고 같은 이름의 전시가 동시에 열릴 수 있으므로 같은 곳으로 보지 않는다.
    """
    a = (a or "").strip()
    b = (b or "").strip()
    if not a or not b:
        return False
    if ("파주" in a) != ("파주" in b):          # 본관 ↔ 파주관
        return False
    if a == b or a in b or b in a:
        return True
    return b in VENUE_ALIAS.get(a, ()) or a in VENUE_ALIAS.get(b, ())


def find_overlaps(events, existing, threshold=0.45):
    """기존 데이터와 '같은 전시로 보이는' 쌍을 찾는다(보고용 — 데이터는 바꾸지 않는다).

    판정: ⑴ 같은 시설(facility_id 또는 venue_name이 같거나 한쪽이 다른 쪽을 포함) ⑵ 기간이 겹치거나
    시작일이 7일 이내 ⑶ 제목 2글자 묶음 포함률 ≥ threshold(기본 0.45) ⑷ 양쪽 제목의 숫자·로마숫자
    토큰이 서로 다르면 제외(‘하이라이트 I’ ↔ ‘하이라이트 II’).
    기존 `dedupe()`는 id가 같을 때만 합치므로, 출처가 다른 같은 전시는 이렇게 따로 잡아 준다.
    """
    out = []
    for e in events:
        for x in existing:
            if (x.get("kind") or "전시") != "전시":
                continue
            same_venue = ((e.get("facility_id") and e.get("facility_id") == x.get("facility_id"))
                          or _same_venue_name(e.get("venue_name"), x.get("venue_name")))
            if not same_venue:
                continue
            s1, e1 = e.get("start_date") or "", e.get("end_date") or ""
            s2, e2 = x.get("start_date") or "", x.get("end_date") or ""
            if not (s1 and e1 and s2 and e2):
                continue
            near = (s1 <= e2 and s2 <= e1) or abs(_days(s1, s2)) <= 7
            if not near:
                continue
            tn, tx = _num_tokens(e.get("title")), _num_tokens(x.get("title"))
            if tn and tx and tn != tx:
                continue
            sim = max(_bigram_containment(e.get("title"), x.get("title")),
                      _bigram_containment(e.get("title"), x.get("title"), drop_ascii=True))
            if sim >= threshold:
                out.append({"new": e["id"], "existing": x.get("id"), "similarity": round(sim, 2),
                            "new_title": e.get("title"), "existing_title": x.get("title"),
                            "dates": "%s~%s / %s~%s" % (s1, e1, s2, e2)})
    return out


# 중복 병합에서 2순위(기관 공식) 기록이 유지하는 값 — 기존 사본으로 덮어쓰지 않는다.
_MERGE_KEEP = ("id", "source", "source_label", "fetched_at", "verified", "kind", "title",
               "venue_name", "facility_id", "sido", "start_date", "end_date", "url", "poster")


def merge_tier2_duplicates(events, threshold=0.45, verbose=True):
    """2순위 공식 수집분과 다른 출처가 같은 전시를 두 번 보여 주지 않도록 하나로 합친다.

    `fetch_culture_events.py`의 `dedupe()` **앞**에서 호출한다(그 순서를 지켜야 한다):
      · 유지: 2순위(기관 공식) 기록 — 상세 URL·포스터가 기관 공식 페이지라 더 낫고,
        `SOURCES`에서 공식 홈페이지를 API보다 먼저 두는 기존 규칙과 같은 방향이다.
      · 흡수: 같은 전시로 판정된 다른 출처 기록은 지우고, 그 빈 칸(fee·place·gps_x·gps_y·addr·
        note 등)만 2순위 기록에 옮겨 담는다. 이미 값이 있는 칸은 기관 공식 값을 그대로 둔다.
      · 한 기존 기록이 여러 2순위 기록과 겹치면 유사도가 가장 높은 하나에만 붙인다(한 번만 흡수).
      · 가드: 전시↔전시, 기관 일치(VENUE_ALIAS 포함), 기간 겹침, 제목 유사도 ≥ threshold,
        숫자·로마숫자 토큰 불일치 제외 — `find_overlaps()`와 같은 판정.
    반환: (events, report) · report = {"pairs": [...], "count": n, "removed": [기존 id…]}
    """
    ids = {e.get("id") for e in events if e.get("source") in TIER2_IDS}
    if not ids:
        return events, {"pairs": [], "count": 0, "removed": []}
    new = [e for e in events if e.get("source") in TIER2_IDS]
    old = [e for e in events if e.get("source") not in TIER2_IDS]
    pairs = sorted(find_overlaps(new, old, threshold=threshold),
                   key=lambda p: (-p["similarity"], p["new"]))
    by_id = {e["id"]: e for e in new}
    taken, merged = set(), []
    for p in pairs:
        if p["existing"] in taken:                 # 이미 다른 2순위 기록에 흡수됨
            continue
        taken.add(p["existing"])
        merged.append(p)
    removed = set()
    for p in merged:
        src = next((e for e in old if e.get("id") == p["existing"]), None)
        kept = by_id.get(p["new"])
        if kept is None or src is None:
            continue
        for k, v in src.items():
            if k not in _MERGE_KEEP and v not in ("", None) and not kept.get(k):
                kept[k] = v
        removed.add(p["existing"])
    out = [e for e in events if e.get("id") not in removed]
    if merged and verbose:
        log("  2순위 중복 정리: %d쌍 병합(기존 %d건 흡수) · %d건 → %d건"
            % (len(merged), len(removed), len(events), len(out)))
        for p in merged[:20]:
            log("    · %s ← %s (%.2f)" % (p["new"], p["existing"], p["similarity"]))
    return out, {"pairs": merged, "count": len(removed), "removed": sorted(removed)}


def _days(a, b):
    try:
        return (dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days
    except ValueError:
        return 999


def verify_urls(events, verbose=True, timeout=20, want_poster=True):
    """상세 URL·포스터 URL을 실제로 요청해 HTTP 200인지 확인한다(캐시로 중복 요청 방지)."""
    seen, rows = {}, []
    for ev in events:
        for kind, url in (("상세", ev.get("url")), ("포스터", ev.get("poster"))):
            if not url or (kind == "포스터" and not want_poster):
                continue
            if url not in seen:
                seen[url] = http_status(url, timeout=timeout)
                time.sleep(0.3)
            code = seen[url]
            rows.append({"id": ev["id"], "kind": kind, "url": url, "status": code})
            if code != 200:
                log("  ! %s %s → %s" % (kind, url, code), verbose)
    ok = sum(1 for r in rows if r["status"] == 200)
    return {"checked": len(rows), "unique": len(seen), "ok": ok,
            "bad": len(rows) - ok, "rows": rows}


def merge_into(cache_path, events, out_path):
    """기존 캐시(events_cache.json)를 읽어 같은 id는 새 값으로, 새 id는 더한다."""
    cache = {}
    if cache_path and os.path.isfile(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    old = cache.get("events") if isinstance(cache, dict) else None
    if old is None:
        old = cache if isinstance(cache, list) else []
    by_id = {e.get("id"): e for e in old if isinstance(e, dict)}
    added = replaced = 0
    for e in events:
        if e["id"] in by_id:
            replaced += 1
        else:
            added += 1
        by_id[e["id"]] = e
    merged = list(by_id.values())
    merged.sort(key=lambda e: (e.get("start_date") or "", e.get("venue_name") or "",
                               e.get("title") or ""))
    if isinstance(cache, dict):
        cache["events"] = merged
        cache["totals"] = {
            "events": len(merged),
            "exhibitions": sum(1 for e in merged if e.get("kind") == "전시"),
            "performances": sum(1 for e in merged if e.get("kind") == "공연"),
            "venues": len({e.get("venue_name") or "기타" for e in merged}),
        }
        payload = cache
    else:
        payload = merged
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return {"total": len(merged), "added": added, "replaced": replaced, "path": out_path}


def main():
    ap = argparse.ArgumentParser(
        description="2순위 미수집 전시관 10곳 정적 HTML 수집기 (표준 라이브러리만)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""예시
  python3 fetch_extra_museums_tier2.py                     10곳 전부 → events_tier2.json
  python3 fetch_extra_museums_tier2.py --only ilmin,arko    일부만
  python3 fetch_extra_museums_tier2.py --days 60            60일 뒤 개막까지
  python3 fetch_extra_museums_tier2.py --verify             상세·포스터 URL HTTP 200 확인
  python3 fetch_extra_museums_tier2.py --merge events_cache.json --out events_cache.json
  python3 fetch_extra_museums_tier2.py --dry-run            파일을 쓰지 않고 결과만
""")
    ap.add_argument("--only", default="", help="쉼표로 출처 지정 (" +
                    ",".join(s[0] for s in TIER2_SOURCES) + ")")
    ap.add_argument("--days", type=int, default=120, help="오늘부터 며칠 뒤 개막까지 (기본 120)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                  "events_tier2.json"), help="저장 경로")
    ap.add_argument("--merge", default="", help="합칠 기존 캐시(events_cache.json) 경로")
    ap.add_argument("--verify", action="store_true", help="상세·포스터 URL을 실제로 열어 200 확인")
    ap.add_argument("--keep-permanent", action="store_true",
                    help="상설전(경기도미술관 《멈춰서서》 등)도 남기기(end_date=2099-12-31)")
    ap.add_argument("--compare", default="", help="기존 캐시(events_cache.json 등)와 겹치는 전시를 보고")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만")
    ap.add_argument("--save-html", default="", help="디버깅용: 받은 HTML을 이 폴더에 저장")
    ap.add_argument("--verbose", action="store_true", default=True)
    args = ap.parse_args()

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    started = now_iso()
    print("2순위 전시관 수집 — %s (기준일 %s)" % (started, today().isoformat()))

    if args.save_html:
        os.makedirs(args.save_html, exist_ok=True)
        global fetch_text
        _orig = fetch_text

        def fetch_text(url, timeout=25, retries=2):       # noqa: F811
            body = _orig(url, timeout=timeout, retries=retries)
            name = re.sub(r"[^A-Za-z0-9]+", "_", url)[:80] + ".html"
            try:
                with open(os.path.join(args.save_html, name), "w", encoding="utf-8") as f:
                    f.write(body)
            except OSError:
                pass
            return body

    events, errors = [], []
    empty = []
    for sid, name, _url, fn in TIER2_SOURCES:
        if only and sid not in only:
            continue
        print("[%s] %s" % (sid, name))
        if sid == "gmoma":
            ev, er = fn(args.days, args.verbose, keep_permanent=args.keep_permanent)
        else:
            ev, er = fn(args.days, args.verbose)
        events.extend(ev)
        errors.extend(er)
        if not ev and not er:
            empty.append(sid)
            print("  ※ %s 수집 0건 — 기간 창 밖이거나 페이지 구조가 바뀌었을 수 있다(선택자 점검)" % name)

    print("\n합계 %d건 (기관 %d곳)"
          % (len(events), len({e["source"] for e in events})))
    for e in sorted(events, key=lambda x: (x["start_date"], x["source"])):
        print("  %-9s %s ~ %s  %-14s %s"
              % (e["source"], e["start_date"], e["end_date"], e["venue_name"],
                 e["title"][:44]))

    problems = [(e["id"], p) for e in events for p in check_event(e)]
    if problems:
        print("\n필드·날짜 점검 문제 %d건:" % len(problems))
        for pid, p in problems[:10]:
            print("  - %s: %s" % (pid, p))
    else:
        print("\n필드·날짜 점검: 문제 없음 (YYYY-MM-DD 정규화 · start≤end · 필수 필드)")

    if args.compare and os.path.isfile(args.compare):
        with open(args.compare, encoding="utf-8") as f:
            ex = json.load(f)
        ex = ex.get("events", []) if isinstance(ex, dict) else ex
        ov = find_overlaps(events, ex)
        print("\n기존 데이터와 겹침 의심 %d건 (제목 유사도 0.45 이상 · 기관·기간 일치):" % len(ov))
        for o in ov:
            print("  - %s ↔ %s (%.2f)  %s"
                  % (o["new"], o["existing"], o["similarity"], o["new_title"][:40]))

    if args.verify:
        print("\nURL 검증(HTTP 200)…")
        rep = verify_urls(events, args.verbose)
        print("  확인 %(checked)d건 → 200 %(ok)d건 · 실패 %(bad)d건" % rep)

    if errors:
        print("\n오류 %d건:" % len(errors))
        for m in errors:
            print("  - " + m)
    if args.dry_run:
        print("(dry-run) 파일을 쓰지 않았습니다.")
        return 0 if not errors else 1

    if args.merge:
        info = merge_into(args.merge, events, args.out)
        print("\n합침: %(total)d건 (새 %(added)d · 교체 %(replaced)d) → %(path)s" % info)
    else:
        cache = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": now_iso(),
            "generator": "fetch_extra_museums_tier2.py",
            "window": {"from": today().isoformat(),
                       "to": (today() + dt.timedelta(days=args.days)).isoformat()},
            "totals": {"events": len(events),
                       "exhibitions": len(events),
                       "performances": 0,
                       "venues": len({e["venue_name"] for e in events})},
            "sources": [{"id": sid, "name": name, "url": url,
                         "count": sum(1 for e in events if e["source"] == sid),
                         "status": "empty" if sid in empty else "ok"}
                        for sid, name, url, _fn in TIER2_SOURCES
                        if not only or sid in only],
            "events": events,
        }
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
        os.replace(tmp, args.out)
        print("\n저장: %s (%.1f KB)" % (args.out, os.path.getsize(args.out) / 1024))
    return 0 if not errors else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
