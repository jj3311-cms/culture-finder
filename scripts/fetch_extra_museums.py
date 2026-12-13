#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《전국 전시·공연 찾기》 파이프라인 보완 — 인증키 불필요 JSON API 3종 수집기
==========================================================================
호암미술관 · 대림미술관/디뮤지엄/D PUBLIC PROJECT · 뮤지엄산의 공개 JSON API를
읽어 `fetch_culture_events.py` 캐시(events_cache.json)와 같은 스키마의 전시 레코드로 만든다.

인증키가 필요 없고, 파이썬 3.8 이상 표준 라이브러리만 쓴다(추가 설치 없음).
(기존 `fetch_culture_events.py`와 같은 방침: 실패한 출처는 빈 목록 + 오류 메시지로 돌려주고
 파이프라인은 그 출처만 건너뛴다.)

기본 사용법
    python3 fetch_extra_museums.py                    # 3종 전부 수집 → events_extra.json
    python3 fetch_extra_museums.py --only hoam        # 호암미술관만
    python3 fetch_extra_museums.py --dry-run          # 파일을 쓰지 않고 결과만 확인
    python3 fetch_extra_museums.py --merge events_cache.json --out merged.json
                                                      # 기존 캐시에 합쳐서 저장(같은 id는 새 값 우선)

최모석 님 측 파이프라인(update-culture.yml)에 합치는 방법 — 두 가지 중 하나
  1) 함수로 직접 호출 (권장)
        from fetch_extra_museums import collect_all
        extra, errors = collect_all(days=120)         # 기존 파이프라인의 events 목록에 extend
     또는 출처 단위로
        from fetch_extra_museums import SOURCES       # [(sid, name, url, fn), ...] 4-튜플
        SOURCES = SOURCES + EXTRA_SOURCES             # fn(days, verbose) -> (events, errors)
  2) 스크립트로 먼저 만들어 둔 JSON을 읽어 합치기
        python3 fetch_extra_museums.py --merge events_cache.json --out events_cache.json
     (합친 뒤 기존 파이프라인의 dedupe()가 그대로 동작한다. id 접두사가 hoam:/daelim:/museumsan: 이라
      기존 출처와 id가 겹치지 않는다.)

API 확인 결과 (2026-12-12 실측)
  · 호암미술관  : https://www.leeumhoam.org/leeum/exhibition/list?page=1&view=grid&state[]=1&state[]=2&found=HA&limit=16
                  {"total":4,"list":[{state,title,startDate,endDate,location,image,exhibitionSeq,...}]}
                  state 1=현재전시, 2=예정전시.  상설전 «이우환 <실렌티움(묵시암)>» 은
                  startDate=1753-01-01 · endDate=9999-12-31 센티널로 온다 → 기본은 건너뛴다.
  · 대림미술관  : https://api.daelimmuseum.org/v1/program/exhibition/searchCurrentExhibition?pageNo=1&prgPlcCds=
                  {"resultCode":"10","data":{"data":[{prgIdx,prgNm,prgPlcVal,prgStartDt,prgEndDt,prgImgFileUrl,...}],"count":3,"totalCount":3}}
                  prgPlcVal 이 곧 전시장(대림미술관 / 디뮤지엄 / D PUBLIC PROJECT) → 1회 요청으로 3개관을 나눈다.
  · 뮤지엄산    : https://www.museumsan.org/api/v1/exhibition-plans/page?page=0&size=8&timeStatus=CURRENT
                  {"code":200,"data":{"content":[{id,gubun,title,timeStatus,planStartDate,planEndDate,imageUrl,...}],
                                     "page":{"totalElements":0,...}}}
                  현재 전시가 없는 기간에는 content=[] (0건) — 오류가 아니다.
                  timeStatus 는 CURRENT·PAST 만 정상. ALL/FUTURE/SCHEDULED 는 HTTP 500 이므로 쓰지 않는다.

수집하지 않는 것
  · 상설전(센티널 날짜) — 기본 제외. 필요하면 collect_hoam(..., keep_permanent=True)로 남기고
    end_date 를 2099-12-31 로 눌러 담는다(화면의 '마감 D-n' 계산이 9999년을 만나지 않게).
  · 리움미술관(found=LM) — 이미 HTML 파서(leeum 출처)가 수집 중이라 기본 제외.
    호암과 같은 엔드포인트이므로 collect_hoam(..., include_leeum=True)로 함께 받을 수 있다(중복 주의).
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

SCHEMA_VERSION = "1.0"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TZ = dt.timezone(dt.timedelta(hours=9))                 # Asia/Seoul

HOAM_API = ("https://www.leeumhoam.org/leeum/exhibition/list"
            "?page=1&view=grid&state[]=1&state[]=2&found={found}&limit=16")
HOAM_IMG_BASE = "https://www.leeumhoam.org/upload/exhibition/"
HOAM_VIEW = "https://www.leeumhoam.org/hoam/exhibition/{}"

DAELIM_API = ("https://api.daelimmuseum.org/v1/program/exhibition/"
              "searchCurrentExhibition?pageNo=1&prgPlcCds=")
DAELIM_VIEW = "https://www.daelimmuseum.org/exhibition/current"

MUSEUMSAN_API = ("https://www.museumsan.org/api/v1/exhibition-plans/"
                 "page?page=0&size=20&timeStatus={status}")
MUSEUMSAN_VIEW = "https://www.museumsan.org/museum/gallery/exhibition/{}"

# ── 시설 연결표 ────────────────────────────────────────────────
# 이름 → (전국_문화시설_1500곳 DB ID, 시도 표준명, 주소)
#   * 호암미술관은 총람에 '박물관'으로 수록돼 ID가 MB-, 리움미술관은 MA-0014다.
#   * 디뮤지엄·D PUBLIC PROJECT는 총람 1,500곳에 없다 → facility_id 없이 이름으로만 연결된다.
#     (주소는 공식 홈페이지 확인값: 서울특별시 성동구 왕십리로 83-21.
#      D PUBLIC PROJECT는 디뮤지엄과 맞닿은 M1 오픈스페이스로 같은 주소다.)
FACILITY = {
    "호암미술관": ("MB-0381", "경기도", "경기도 용인시 처인구 포곡읍 에버랜드로 562번길 38"),
    "리움미술관": ("MA-0014", "서울특별시", "서울특별시 용산구 이태원로 55길 60-16"),
    "대림미술관": ("MA-0012", "서울특별시", "서울특별시 종로구 자하문로 4길 21"),
    "디뮤지엄": (None, "서울특별시", "서울특별시 성동구 왕십리로 83-21"),
    "D PUBLIC PROJECT": (None, "서울특별시", "서울특별시 성동구 왕십리로 83-21 (디뮤지엄 M1 오픈스페이스)"),
    "뮤지엄산": ("MB-0460", "강원특별자치도", "강원특별자치도 원주시 지정면 오크밸리2길 260"),
}


# ── 공통 유틸 (fetch_culture_events.py와 같은 규칙) ─────────────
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
            "Accept": "application/json, text/plain, */*"}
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


def fetch_json(url, timeout=25, retries=2):
    txt = fetch_text(url, timeout=timeout, retries=retries)
    try:
        return json.loads(txt)
    except ValueError:
        raise ValueError("JSON 응답이 아닙니다: %s" % txt[:120].replace("\n", " "))


def strip_tags(s):
    s = re.sub(r"<br\s*/?>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def norm_date(v):
    """'2026-09-01', '2026.9.1', '2027-01-26T00:00:00' → 'YYYY-MM-DD'. 실패는 None.

    상설 센티널(1753-01-01, 1900-01-01, 9999-12-31)도 연도 4자리면 받아 두고
    is_sentinel()에서 걸러 낸다(연도를 20xx로 좁히면 센티널이 '날짜 없음'으로 오인된다).
    """
    if v in (None, ""):
        return None
    m = re.search(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", str(v))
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


def poster_url(u, base=""):
    u = html.unescape(str(u or "")).strip()
    if not u:
        return ""
    if base and not re.match(r"^https?://", u):
        u = base + urllib.parse.quote(u)
    if u.startswith("//"):
        u = "https:" + u
    if u.startswith("http://"):
        u = "https://" + u[len("http://"):]
    return u if re.match(r"^https://[^\s]+", u) else ""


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


def _keep(event, days, verbose, stats, label):
    """기간 창 밖(너무 먼 예정·오래 끝남)은 버린다. 파이프라인의 --days와 같은 뜻."""
    t = today()
    start, end = event.get("start_date"), event.get("end_date")
    if not start or not end:
        stats["dropped_no_date"] += 1
        return False
    if start > (t + dt.timedelta(days=days)).isoformat():
        stats["dropped_far_future"] += 1
        return False
    if end < (t - dt.timedelta(days=30)).isoformat():
        stats["dropped_ended"] += 1
        return False
    return True


# ── 출처 1. 호암미술관 (leeumhoam.org 공개 JSON) ────────────────
def collect_hoam(days=120, verbose=True, include_leeum=False, keep_permanent=False):
    """호암미술관 현재·예정 전시. 반환: (events, errors) — 실패해도 예외를 올리지 않는다."""
    events, errors = [], []
    stats = {"rows": 0, "permanent_skipped": 0, "gaje": 0, "dropped_no_date": 0,
             "dropped_far_future": 0, "dropped_ended": 0, "seoul": 0}
    founds = [("HA", "호암미술관")]
    if include_leeum:
        founds.append(("LM", "리움미술관"))
    for found, venue in founds:
        url = HOAM_API.format(found=found)
        try:
            data = fetch_json(url)
        except Exception as e:                            # noqa: BLE001
            errors.append("호암(%s) 요청 실패: %s" % (found, e))
            log("  ! 호암(%s) 실패: %s" % (found, e), verbose)
            continue
        rows = data.get("list") or []
        stats["rows"] += len(rows)
        for r in rows:
            title = strip_tags(r.get("title"))
            start = norm_date(r.get("startDate"))
            end = norm_date(r.get("endDate"))
            if not title or not start or not end:
                stats["dropped_no_date"] += 1
                continue
            if is_sentinel(start, end):
                stats["permanent_skipped"] += 1
                if not keep_permanent:
                    continue
                end = "2099-12-31"                        # 상설: 화면 계산이 견디는 상한
                note_parts = ["상설전"]
            else:
                note_parts = []
            notes = []
            if "가제" in title:
                stats["gaje"] += 1
                title = re.sub(r"\s*\(\s*가제\s*\)\s*", " ", title).strip()
                notes.append("가제")
            if str(r.get("state")) == "2":
                notes.append("예정")
            if keep_permanent and note_parts:
                notes.append("상설전")
            ev = make_event(
                "hoam", str(r.get("exhibitionSeq") or start + "-" + title[:20]),
                title, venue, start, end,
                place=strip_tags(r.get("location")),
                url=HOAM_VIEW.format(r.get("exhibitionSeq") or ""),
                poster=poster_url(r.get("image"), HOAM_IMG_BASE),
                note=" · ".join(notes),
                source_label="호암미술관 공식 홈페이지",
            )
            if _keep(ev, days, verbose, stats, venue):
                events.append(ev)
        time.sleep(0.6)                                   # 사이트 예절(요청 간 0.6초)
    log("  호암: %d행 → %d건 (상설 %d건 제외, 가제 %d건 정리)"
        % (stats["rows"], len(events), stats["permanent_skipped"], stats["gaje"]), verbose)
    return events, errors


# ── 출처 2. 대림미술관 · 디뮤지엄 · D PUBLIC PROJECT (1개 API) ───
def collect_daelim(days=120, verbose=True):
    """대림문화재단 3개관 현재·예정 전시. 장소값(prgPlcVal)으로 관을 나눈다."""
    events, errors = [], []
    stats = {"rows": 0, "dropped_no_date": 0, "dropped_far_future": 0, "dropped_ended": 0,
             "by_place": {}}
    try:
        data = fetch_json(DAELIM_API)
    except Exception as e:                                # noqa: BLE001
        log("  ! 대림 실패: %s" % e, verbose)
        return [], ["대림(daelimmuseum) 요청 실패: %s" % e]
    if str(data.get("resultCode")) not in ("10", "0", ""):
        return [], ["대림 API resultCode=%s %s"
                    % (data.get("resultCode"), data.get("resultMessage"))]
    rows = ((data.get("data") or {}).get("data")) or []
    stats["rows"] = len(rows)
    for r in rows:
        title = strip_tags(r.get("prgNm"))
        start = norm_date(r.get("prgStartDt"))
        end = norm_date(r.get("prgEndDt"))
        place_name = strip_tags(r.get("prgPlcVal")) or "대림미술관"
        # API가 주는 전시장 이름이 곧 관 이름이다. FACILITY에 없는 이름이 오면 그대로 둔다.
        venue = place_name if place_name in FACILITY else place_name
        stats["by_place"][venue] = stats["by_place"].get(venue, 0) + 1
        if not title or not start or not end:
            stats["dropped_no_date"] += 1
            continue
        notes = []
        if "가제" in title:
            title = re.sub(r"\s*\(\s*가제\s*\)\s*", " ", title).strip()
            notes.append("가제")
        if start > today().isoformat():
            notes.append("예정")
        if r.get("viewLimitAgeVal"):
            pass                                          # 관람연령은 화면에 쓰지 않는다
        ev = make_event(
            "daelim", str(r.get("prgIdx") or start + "-" + title[:20]),
            title, venue, start, end,
            place="",
            url=DAELIM_VIEW,
            poster=poster_url(r.get("prgImgFileUrl") or r.get("prgImgFileUrlMobile")),
            note=" · ".join(notes),
            source_label="대림문화재단(대림미술관·디뮤지엄)",
            extra={"place_code": strip_tags(r.get("prgPlcCd"))},
        )
        if _keep(ev, days, verbose, stats, venue):
            events.append(ev)
    log("  대림: %d행 → %d건 %s" % (stats["rows"], len(events),
                                " ".join("%s %d" % (k, v) for k, v in stats["by_place"].items())), verbose)
    return events, errors


# ── 출처 3. 뮤지엄산 (공개 JSON, 현재 전시만) ────────────────────
def collect_museumsan(days=120, verbose=True, status="CURRENT"):
    """뮤지엄산 기획전. 현재 전시가 0건인 기간이 흔하다 → 빈 목록이 정상 응답이다."""
    events, errors = [], []
    stats = {"rows": 0, "dropped_no_date": 0, "dropped_far_future": 0, "dropped_ended": 0}
    url = MUSEUMSAN_API.format(status=status)
    try:
        data = fetch_json(url)
    except Exception as e:                                # noqa: BLE001
        log("  ! 뮤지엄산 실패: %s" % e, verbose)
        return [], ["뮤지엄산 요청 실패: %s" % e]
    # 응답 코드가 200이 아니어도 content가 비어 있으면 '전시 없음'으로 본다(예외 처리).
    payload = (data.get("data") or {}) if isinstance(data, dict) else {}
    rows = payload.get("content")
    if rows is None:
        rows = []
        if isinstance(data, dict) and data.get("code") not in (200, "200", None):
            errors.append("뮤지엄산 응답 code=%s %s" % (data.get("code"), data.get("message")))
    stats["rows"] = len(rows)
    for r in rows:
        title = strip_tags(r.get("title"))
        start = norm_date(r.get("planStartDate"))
        end = norm_date(r.get("planEndDate"))
        if not title or not start or not end:
            stats["dropped_no_date"] += 1
            continue
        if is_sentinel(start, end):
            continue
        v = unwrap_title(title)
        notes = []
        if "가제" in v:
            v = re.sub(r"\s*\(\s*가제\s*\)\s*", " ", v).strip()
            notes.append("가제")
        if start > today().isoformat():
            notes.append("예정")
        ev = make_event(
            "museumsan", str(r.get("id") or start + "-" + v[:20]),
            v, "뮤지엄산", start, end,
            url=MUSEUMSAN_VIEW.format(r.get("id") or ""),
            poster=poster_url(r.get("imageUrl")),
            note=" · ".join(notes),
            source_label="뮤지엄산 공식 홈페이지",
            extra={"gubun": r.get("gubun")},
        )
        if _keep(ev, days, verbose, stats, "뮤지엄산"):
            events.append(ev)
    log("  뮤지엄산: %d행 → %d건 (timeStatus=%s)" % (stats["rows"], len(events), status), verbose)
    return events, errors


def unwrap_title(t):
    """《…》로 감싼 제목은 그대로 두고, 앞뒤 공백만 정리한다(다른 출처와 표기를 맞춤)."""
    return re.sub(r"\s+", " ", strip_tags(t)).strip()


# ── 통합 ───────────────────────────────────────────────────────
def collect_all(days=120, verbose=True):
    """3종을 모두 수집해 하나의 events 목록으로. 반환: (events, errors)."""
    events, errors = [], []
    for fn in (collect_hoam, collect_daelim, collect_museumsan):
        ev, er = fn(days, verbose)
        events.extend(ev)
        errors.extend(er)
    return events, errors


# 기존 파이프라인의 SOURCES 목록에 그대로 이어 붙일 수 있는 형태
EXTRA_SOURCES = [
    ("hoam", "호암미술관", "https://www.leeumhoam.org/hoam/exhibition", collect_hoam),
    ("daelim", "대림미술관·디뮤지엄", "https://www.daelimmuseum.org/exhibition", collect_daelim),
    ("museumsan", "뮤지엄산", "https://www.museumsan.org/museum/gallery", collect_museumsan),
]
SOURCES = EXTRA_SOURCES


def merge_into(cache_path, events, out_path):
    """기존 캐시(events_cache.json)를 읽어 같은 id는 새 값으로 바꾸고, 새 id는 더한다."""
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
    merged.sort(key=lambda e: (e.get("start_date") or "", e.get("venue_name") or "", e.get("title") or ""))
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
        description="호암미술관·대림/디뮤지엄·뮤지엄산 공개 JSON API 수집기 (인증키 불필요)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""예시
  python3 fetch_extra_museums.py                    3종 전부 → events_extra.json
  python3 fetch_extra_museums.py --only hoam,daelim  일부만
  python3 fetch_extra_museums.py --days 60          60일 뒤 개막까지
  python3 fetch_extra_museums.py --merge events_cache.json --out events_cache.json
                                                    기존 캐시에 합치기(id 같으면 새 값)
  python3 fetch_extra_museums.py --dry-run           파일을 쓰지 않고 건수·필드만 확인
""")
    ap.add_argument("--only", default="", help="쉼표로 출처 지정 (hoam,daelim,museumsan)")
    ap.add_argument("--days", type=int, default=120, help="오늘부터 며칠 뒤 개막까지 수집 (기본 120)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                  "events_extra.json"), help="저장 경로")
    ap.add_argument("--merge", default="", help="합칠 기존 캐시(events_cache.json) 경로")
    ap.add_argument("--with-leeum", action="store_true", help="호암 API로 리움미술관(found=LM)도 함께")
    ap.add_argument("--keep-permanent", action="store_true", help="상설전(센티널 날짜)도 남기기")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만")
    ap.add_argument("--verbose", action="store_true", default=True)
    args = ap.parse_args()

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    started = now_iso()
    print("호암·대림/디뮤지엄·뮤지엄산 수집 — %s" % started)

    events, errors = [], []
    for sid, name, _url, fn in EXTRA_SOURCES:
        if only and sid not in only:
            continue
        print("[%s] %s" % (sid, name))
        if sid == "hoam":
            ev, er = fn(args.days, args.verbose, include_leeum=args.with_leeum,
                        keep_permanent=args.keep_permanent)
        else:
            ev, er = fn(args.days, args.verbose)
        events.extend(ev)
        errors.extend(er)

    print("\n합계 %d건" % len(events))
    for e in sorted(events, key=lambda x: (x["start_date"], x["venue_name"])):
        print("  %-9s %s ~ %s  %-12s %s"
              % (e["source"], e["start_date"], e["end_date"], e["venue_name"], e["title"][:48]))
    if errors:
        print("\n오류 %d건:" % len(errors))
        for m in errors:
            print("  - " + m)

    # 필드 점검: EVENTS_EMB가 요구하는 필수 필드가 모두 있는지
    need = ("id", "kind", "title", "venue_name", "start_date", "end_date",
            "source", "source_label", "url", "fetched_at")
    missing = [(e["id"], k) for e in events for k in need if not e.get(k) and k != "url"]
    if missing:
        print("\n필수 필드 누락: %s" % missing[:5])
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
            "generator": "fetch_extra_museums.py",
            "window": {"from": today().isoformat(),
                       "to": (today() + dt.timedelta(days=args.days)).isoformat()},
            "totals": {"events": len(events),
                       "exhibitions": len(events),
                       "performances": 0,
                       "venues": len({e["venue_name"] for e in events})},
            "sources": [{"id": sid, "name": name, "url": url,
                         "count": sum(1 for e in events if e["source"] == sid),
                         "status": "ok"}
                        for sid, name, url, _fn in EXTRA_SOURCES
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
