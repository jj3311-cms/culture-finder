#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《전국 전시·공연 찾기》 v3 — 공식 출처 수집·캐시 생성기
==========================================================
파이썬 3.8 이상이면 됩니다. 추가로 설치할 프로그램(패키지)은 없습니다.
(윈도우: python, 맥·리눅스: python3 — 아래 예시는 python3 기준)

기본 사용법
    python3 fetch_culture_events.py                  # 전체 수집 → events_cache.json
    python3 fetch_culture_events.py --only mmca,nmk  # 일부 출처만 수집
    python3 fetch_culture_events.py --days 150       # 오늘부터 며칠 뒤까지 모을지(기본 120)
    python3 fetch_culture_events.py --dry-run        # 파일을 쓰지 않고 결과만 확인
    python3 fetch_culture_events.py --help           # 도움말

인증키 넣는 방법 (둘 중 하나, 자세한 절차는 '공공데이터_무료_인증키_2종_발급_안내서.md')
    1) 스크립트와 같은 폴더에 .env 파일을 만들고 두 줄을 적는다.
           KOPIS_API_KEY=공연예술통합전산망에서_받은_키
           CULTURE_API_KEY=문화공공데이터광장에서_받은_키
       (이 스크립트는 .env 파일을 자동으로 읽습니다. 이미 있는 환경변수는 건드리지 않습니다.)
    2) 환경변수로 직접 지정한다.
           윈도우 명령프롬프트 : set KOPIS_API_KEY=발급받은키
           윈도우 파워셸       : $env:KOPIS_API_KEY="발급받은키"
           맥·리눅스           : export KOPIS_API_KEY="발급받은키"

환경변수(선택)
    KOPIS_API_KEY    : 공연예술통합전산망(www.kopis.or.kr) OPEN API 인증키
                       → kopis.or.kr > OPEN API > 인증키 발급신청 (신청 직후 메일로 발급)
    CULTURE_API_KEY  : 문화공공데이터광장(culture.go.kr/data) '문화체육관광부_12개 기관 전시정보'
                       서비스키 → culture.go.kr/data 에서 API별 활용신청 후 메일로 발급
                       (data.go.kr 에서 받는 인증키와는 별개입니다. api.kcisa.kr 는 이 키만 받습니다.)

설계 원칙
  1) 키 없이도 동작한다. 키가 없으면 해당 출처는 status="skipped"로 기록만 하고 넘어간다.
  2) 한 출처가 실패해도 나머지는 살린다. 실패한 출처는 기존 캐시의 이전 수집분을 유지한다.
  3) 모든 레코드에 source/url/fetched_at을 남긴다. 화면은 이 값으로 출처를 표시한다.
  4) 캐시는 v3 HTML이 그대로 읽는 스키마(SCHEMA 참고)로 쓴다.

출처별 주의사항(2026-12 확인)
  · KOPIS  : 주소의 openApi 대소문자를 지켜야 한다. stdate~eddate는 최대 31일까지만 조회된다.
             그래서 수집 기간을 31일 이하 구간으로 잘라 여러 번 호출한다. 초당 20회 초과 시 차단.
  · 전시정보: 응답 필드 이름이 대문자(TITLE/PERIOD/EVENT_SITE/CHARGE …)라서 대소문자 모두 받는다.
             pageNo/numOfRows로 끝까지 넘겨 읽는다.
"""

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

SCHEMA_VERSION = "1.0"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
TZ = dt.timezone(dt.timedelta(hours=9))          # Asia/Seoul
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "events_cache.json")

# ── 시설 연결표 ────────────────────────────────────────────────
# 기관 이름 → 전국_문화시설_1500곳 DB/큐레이션 키.
#   DB 키 예: MB-0001(국립중앙박물관), MA-0001(국립현대미술관 과천), MC-0021(세종문화회관)
#   큐레이션 키 예: C:mmca-seoul, C:acc  (v3 HTML의 카드 key 형식과 같다)
VENUE_MAP = {
    "국립중앙박물관": "MB-0001",
    "국립현대미술관 서울": "SUB-5",
    "국립현대미술관 과천": "MA-0001",
    "국립현대미술관 덕수궁": "SUB-6",
    "국립현대미술관 청주": "SUB-7",
    "국립아시아문화전당": "C:acc",
    "국립아시아문화전당(ACC)": "C:acc",
    "세종문화회관": "MC-0021",
    "예술의전당": "C:sac",
    "국립극장": None,
}

# MMCA 전시장 코드/이름 → 기관
MMCA_PLACES = {
    "서울": ("국립현대미술관 서울", "SUB-5", "서울"),
    "과천": ("국립현대미술관 과천", "MA-0001", "경기"),
    "덕수궁": ("국립현대미술관 덕수궁", "SUB-6", "서울"),
    "청주": ("국립현대미술관 청주", "SUB-7", "충북"),
    "어린이미술관": ("국립현대미술관 어린이미술관", None, "서울"),
    "레지던시": ("국립현대미술관 창동레지던시", None, "서울"),
}

# 세종문화회관 공연장
SEJONG_HALLS = ("세종대극장", "세종M씨어터", "세종S씨어터", "세종체임버홀", "세종문화회관")


# ── 공통 유틸 ─────────────────────────────────────────────────
def now_iso():
    return dt.datetime.now(TZ).replace(microsecond=0).isoformat()


def log(msg, verbose=True):
    if verbose:
        print(msg, flush=True)


def load_env_file(verbose=True):
    """스크립트 옆(또는 실행 위치)의 .env 파일을 읽어 환경변수로 올린다.

    형식: 한 줄에 KEY=VALUE, '#'으로 시작하는 줄은 주석.
    이미 환경변수에 값이 있으면 덮어쓰지 않는다(터미널에서 준 값이 우선).
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(here, ".env"), os.path.join(os.getcwd(), ".env")]
    loaded = []
    for path in candidates:
        if not os.path.isfile(path) or path in loaded:
            continue
        try:
            with open(path, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    name, value = line.split("=", 1)
                    name = name.strip()
                    if name.lower().startswith("export "):
                        name = name[7:].strip()
                    value = value.strip().strip('"').strip("'")
                    if name and name not in os.environ:
                        os.environ[name] = value
            loaded.append(path)
        except OSError:
            continue
    if loaded:
        log("· .env 불러옴: %s" % ", ".join(loaded), verbose)
    return loaded


def fetch(url, data=None, headers=None, timeout=25, retries=2, encoding=None):
    """GET/POST 본문을 문자열로 돌려준다. 실패하면 마지막 예외를 올린다.

    인증키 오류처럼 4xx로 곧바로 돌아오는 응답은 재시도하지 않는다(같은 답이 온다).
    """
    hdrs = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    if headers:
        hdrs.update(headers)
    body = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                cs = r.headers.get_content_charset() or encoding or "utf-8"
                return raw.decode(cs, errors="replace")
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:                # 인증·요청 오류는 재시도 무의미
                raise
            last = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
        except Exception as e:                     # noqa: BLE001 (네트워크 계열 모두 재시도)
            last = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
    raise last


def fetch_bytes(url, data=None, headers=None, timeout=40, retries=2):
    hdrs = {"User-Agent": UA}
    if headers:
        hdrs.update(headers)
    body = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise
            last = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
        except Exception as e:                     # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
    raise last


def strip_tags(s):
    s = re.sub(r"<br\s*/?>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)                       # &apos; &#039; &#39; 등 모든 엔티티를 한 번에
    return re.sub(r"\s+", " ", s).strip()


def clean_text(s):
    """설명문 정리: <style>/<script> 블록·HTML 태그를 지우고 엔티티를 글자로 되돌린다.

    두 번 인코딩된(&amp;lt;p …) 응답도 풀리도록 태그 제거·언이스케이프를 3회 반복한다.
    """
    t = str(s or "")
    for _ in range(3):
        t = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", t)
        t = re.sub(r"(?is)</?(script|style)\b[^>]*>", " ", t)
        t = re.sub(r"(?i)<br\s*/?>", " ", t)
        t = re.sub(r"(?i)</(p|div|li|tr|h[1-6])\s*>", " ", t)
        t = re.sub(r"<[^>]{0,2000}>", " ", t)
        t = html.unescape(t)
    t = t.replace("\u00a0", " ").replace("\u200b", "")
    t = re.sub(r"다\s*운\s*로\s*드", " ", t)
    t = re.sub(r"클릭!\s*☞\s*\[[^\]]{0,40}\]", " ", t)
    t = re.sub(r"<[^<>]*$", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def short_note(s, n=160):
    t = clean_text(s)
    if len(t) <= n:
        return t
    cut = t[:n]
    sp = cut.rfind(" ")
    if sp >= n * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,·-—") + "…"


def poster_url(u):
    """포스터 URL을 HTTPS 절대 주소로 맞춘다.

    KOPIS는 http://www.kopis.or.kr/upload/… 로 주는데, GitHub Pages(HTTPS)에서는
    혼합 콘텐츠로 차단되므로 https://kopis.or.kr/upload/… 로 바꾼다(실제 200 확인).
    """
    u = html.unescape(str(u or "")).strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    u = u.replace("http://www.kopis.or.kr/", "https://kopis.or.kr/")
    if u.startswith("http://"):
        u = "https://" + u[len("http://"):]
    return u if re.match(r"^https://[^\s]+", u) else ""


def norm_date(s):
    """'2026-11-27', '2026.11.27', '26.12.02(수)', '2026년 11월 27일' → 'YYYY-MM-DD'"""
    if not s:
        return None
    s = str(s).strip()
    m = re.search(r"(20\d{2})\s*[-.\u00b7/년]\s*(\d{1,2})\s*[-.\u00b7/월]\s*(\d{1,2})", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return dt.date(y, mo, d).isoformat()
        except ValueError:
            return None
    m = re.search(r"\b(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", s)   # 26.12.02
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return dt.date(2000 + y, mo, d).isoformat()
        except ValueError:
            return None
    return None


def parse_period(text, ref_year=None):
    """'2026-11-27~2027-04-18', '26.12.02(수) ~ 26.12.27(일)', '2026-12-12' 등 → (start, end)"""
    if not text:
        return None, None
    t = str(text)
    # 날짜 안의 '-'는 구분자가 아니므로 '~', '～', '–', '—', 공백으로 둘러싸인 '-'만 범위로 본다.
    parts = [p for p in re.split(r"\s*(?:~|～|–|—|\s-\s|\bto\b|부터|까지)\s*", t) if p.strip()]
    if len(parts) >= 2:
        return norm_date(parts[0]), norm_date(parts[-1])
    d = norm_date(t)
    return d, d


def norm_fee(s):
    """관람료 문자열을 화면에 쓸 수 있는 짧은 형태로 정리한다."""
    if s is None:
        return ""
    t = strip_tags(str(s))
    t = re.sub(r"\s*원", "원", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.split(r"\s*※|\s*<|\s*\*\s*", t)[0].strip()
    if t in ("", "0", "0 원", "무료", "무료입장"):
        return "무료" if t else ""
    m = re.fullmatch(r"([\d,]+)\s*원", t)
    if m:
        return "무료" if int(m.group(1).replace(",", "") or 0) == 0 else m.group(1) + "원"
    return t[:40]


def _to_int(v, default=0):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def make_event(source, sid, kind, title, venue_name, facility_id, sido, place,
               start, end, fee="", url="", time_text="", note="", extra=None,
               source_label="", verified=True, fetched_at=None, poster=""):
    ev = {
        "id": "%s:%s" % (source, sid),
        "kind": kind,                     # "전시" | "공연"
        "title": (title or "").strip(),
        "venue_name": (venue_name or "").strip(),
        "facility_id": facility_id,
        "sido": sido or "",
        "place": (place or "").strip(),
        "start_date": start,
        "end_date": end,
        "time_text": (time_text or "").strip(),
        "fee": norm_fee(fee),
        "url": url or "",
        "source": source,
        "source_label": source_label or source,
        "verified": bool(verified),
        "fetched_at": fetched_at or now_iso(),
    }
    if note:
        ev["note"] = note
    if poster:
        ev["poster"] = poster
    if extra:
        ev.update({k: v for k, v in extra.items() if v not in (None, "")})
    return ev


# ── 출처 1. 국립현대미술관 (공개 JSON, 키 불필요) ─────────────────
def collect_mmca(days, verbose=True):
    base = "https://www.mmca.go.kr/exhibitions/AjaxExhibitionList.do"
    out, errors = [], []
    for flag, label in ((1, "현재전시"), (2, "예정전시")):
        page, total = 1, 1
        while page <= total and page <= 12:
            q = urllib.parse.urlencode({"exhFlag": flag, "searchExhPlaCd": "", "searchExhCd": "",
                                        "sort": 1, "pageIndex": page})
            raw = fetch(base + "?" + q, headers={"X-Requested-With": "XMLHttpRequest"}, encoding="utf-8")
            data = json.loads(raw)
            total = int(data.get("paginationInfo", {}).get("totalPageCount") or 1)
            items = data.get("exhibitionsList") or []
            if not items:
                break
            for x in items:
                place = (x.get("exhPlaNm") or "").strip()
                vname, fid, sido = MMCA_PLACES.get(place, ("국립현대미술관 %s" % place, None, ""))
                start = norm_date(x.get("exhStDt"))
                end = norm_date(x.get("exhEdDt"))
                if not start or not end:
                    continue
                m_img = x.get("exhThumbImg") or x.get("exhDidImg") or ""
                if m_img.startswith("/"):
                    m_img = "https://www.mmca.go.kr" + m_img
                out.append(make_event(
                    "mmca", x.get("exhId") or re.sub(r"\W+", "", x.get("exhTitle", ""))[:40],
                    "전시", x.get("exhTitle"), vname, fid, sido,
                    x.get("exhPlaDtl") or "", start, end,
                    fee=(x.get("exhAdm") or "").strip(),
                    url="https://www.mmca.go.kr/exhibitions/exhibitionsDetail.do?exhFlag=%d&exhId=%s"
                        % (flag, x.get("exhId")),
                    note=short_note(x.get("exhContents") or x.get("exhContentsSumm") or ""),
                    poster=poster_url(m_img),
                    source_label="국립현대미술관 공식 홈페이지",
                ))
            page += 1
            time.sleep(0.4)
    log("  · 국립현대미술관: %d건" % len(out), verbose)
    return out, errors


# ── 출처 2. 국립중앙박물관 (공개 HTML, 키 불필요) ─────────────────
def collect_nmk(days, verbose=True):
    list_url = "https://www.museum.go.kr/MUSEUM/contents/M0202010000.do?menuId=current"
    html = fetch(list_url, encoding="utf-8")
    events, errors = [], []
    blocks = re.split(r"<li>\s*<div class=\"img-box\"", html)
    for blk in blocks[1:]:
        m_title = re.search(r"<strong>(.*?)</strong>", blk, re.S)
        m_period = re.search(r"<strong>기간</strong>\s*<p>(.*?)</p>", blk, re.S)
        m_place = re.search(r"<strong>장소</strong>\s*<p>(.*?)</p>", blk, re.S)
        m_id = re.search(r"exhiSpThemId=(\d+)", blk)
        if not (m_title and m_period and m_id):
            continue
        m_img = ""
        for cand in re.findall(r'<img src="([^"]+)"', blk):
            if "previewThumbnail" in cand or "/afile/" in cand:
                m_img = cand
                break
        start, end = parse_period(strip_tags(m_period.group(1)))
        if not start:
            continue
        title = strip_tags(m_title.group(1))
        details = {"전시품": "", "전시요약": "", "관람료": ""}
        detail_url = ("https://www.museum.go.kr/MUSEUM/contents/M0202010000.do?schM=view"
                      "&menuId=current&exhiSpThemId=%s&listType=list" % m_id.group(1))
        try:                                  # 상세에서 관람료·전시품·요약 보강
            d = fetch(detail_url, encoding="utf-8")
            for key in ("전시품", "전시요약"):
                mm = re.search(r"<strong>%s</strong>\s*<p>(.*?)</p>" % key, d, re.S)
                if mm:
                    details[key] = strip_tags(mm.group(1))[:140]
            fi = d.find("전시 관람료")
            if fi > 0:
                fj = d.find("</table>", fi)
                txt = strip_tags(d[fi:fj if fj > 0 else fi + 8000])
                bits = []
                for label in ("성인", "청소년", "어린이", "경로"):
                    m2 = re.search(label + r".{0,60}?([\d,]{3,})\s*원", txt)
                    if m2:
                        bits.append("%s %s원" % (label, m2.group(1)))
                if bits:
                    details["관람료"] = " · ".join(bits)[:60]
                elif "개인" in txt and "무료" in txt:
                    details["관람료"] = "무료"
            time.sleep(0.3)
        except Exception as e:                 # noqa: BLE001
            errors.append("상세 실패 %s: %s" % (m_id.group(1), e))
        events.append(make_event(
            "nmk", m_id.group(1), "전시", title, "국립중앙박물관", "MB-0001", "서울",
            strip_tags(m_place.group(1)) if m_place else "", start, end,
            fee=details["관람료"], url=detail_url,
            note=details["전시요약"] or details["전시품"],
            poster=poster_url(("https://www.museum.go.kr" + m_img) if m_img.startswith("/") else m_img),
            source_label="국립중앙박물관 공식 홈페이지",
        ))
    log("  · 국립중앙박물관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 3. 국립아시아문화전당 (공개 HTML, 키 불필요) ─────────────
def collect_acc(days, verbose=True):
    events, errors = [], []
    pages = (("https://www.acc.go.kr/main/exhibition.do?PID=0202", "전시", "국립아시아문화전당"),
             ("https://www.acc.go.kr/main/performance.do?PID=0102", "공연", "국립아시아문화전당"))
    for url, kind, vname in pages:
        try:
            html = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("%s 수집 실패: %s" % (url, e))
            continue
        for li in re.split(r"</li>", html):
            m_link = re.search(r"action=Read&bnkey=(EM_\d+)", li)
            m_tit = re.search(r'class="tit">(.*?)</p>', li, re.S)
            m_term = re.search(r'class="term">(.*?)</p>', li, re.S)
            m_price = re.search(r'class="price">(.*?)</p>', li, re.S)
            if not (m_link and m_tit and m_term):
                continue
            term = strip_tags(m_term.group(1)).replace("일자", " ").strip()
            start, end = parse_period(term)
            if not start:
                continue
            m_img = ""
            for cand in re.findall(r'<img[^>]+src="([^"]+)"', li):
                if "/resources/upload/" in cand:
                    m_img = cand
                    break
            events.append(make_event(
                "acc", m_link.group(1), kind, strip_tags(m_tit.group(1)), vname, "C:acc", "광주",
                "", start, end,
                fee=strip_tags(m_price.group(1)).replace("가격", " ").strip() if m_price else "",
                url="https://www.acc.go.kr/main/%s.do?PID=%s&action=Read&bnkey=%s"
                    % ("performance" if kind == "공연" else "exhibition",
                       "0102" if kind == "공연" else "0202", m_link.group(1)),
                poster=poster_url(("https://www.acc.go.kr" + m_img) if m_img.startswith("/") else m_img),
                source_label="국립아시아문화전당 공식 홈페이지",
            ))
    log("  · 국립아시아문화전당: %d건" % len(events), verbose)
    return events, errors


# ── 출처 4. 세종문화회관 (공식 공연목록 엑셀, 키 불필요) ───────────
def _xlsx_rows(raw):
    """표준 라이브러리만으로 xlsx의 첫 시트를 (행,열) 문자열 표로 읽는다."""
    zf = zipfile.ZipFile(io.BytesIO(raw))
    shared = []
    if "xl/sharedStrings.xml" in zf.namelist():
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        for si in root.findall(ns + "si"):
            shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
    sheets = [n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
    if not sheets:
        return []
    root = ET.fromstring(zf.read(sorted(sheets)[0]))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rows = []
    for row in root.iter(ns + "row"):
        cells = {}
        for c in row.findall(ns + "c"):
            ref = c.get("r") or ""
            col = re.sub(r"\d+", "", ref)
            v = c.find(ns + "v")
            t = c.get("t")
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(ns + "t"))
            elif v is None:
                val = ""
            elif t == "s":
                val = shared[int(v.text)] if v.text and int(v.text) < len(shared) else ""
            else:
                val = v.text or ""
            cells[col] = val
        if cells:
            rows.append(cells)
    width = 0
    for r in rows:
        for col in r:
            width = max(width, _col_index(col))
    table = []
    for r in rows:
        table.append([r.get(_col_name(i), "") for i in range(width + 1)])
    return table


def _col_index(ref):
    n = 0
    for ch in ref:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def collect_sejong(days, verbose=True):
    today = dt.date.today()
    edate = today + dt.timedelta(days=max(days, 30))
    url = "https://www.sejongpac.or.kr/portal/performance/performance/performanceExcelDown.uxls"
    payload = {
        "menuNo": "200320", "pageIndex": "", "searchSort": "1", "nowCheck": today.isoformat(),
        "listType": "1", "sdate": today.isoformat(), "edate": edate.isoformat(), "searchCnd": "1",
    }
    raw = fetch_bytes(url, data=payload,
                      headers={"Referer": "https://www.sejongpac.or.kr/portal/performance/performance/performList.do?menuNo=200320"})
    table = _xlsx_rows(raw)
    events, errors = [], []
    header = None
    for row in table:
        if header is None and any("공연명" in (c or "") for c in row):
            header = row
            continue
        if header is None or not row or not (row[0] or "").strip():
            continue
        idx = {name: i for i, name in enumerate(header)}
        title = (row[idx.get("공연명", 0)] or "").strip()
        hall = (row[idx.get("장소", 1)] or "").strip()
        period = (row[idx.get("기간", 2)] or "").strip()
        genre = (row[idx.get("장르", 3)] or "").strip()
        start, end = parse_period(period)
        if not (title and start):
            continue
        events.append(make_event(
            "sejong", re.sub(r"\W+", "", title)[:40] + (start or ""), "공연", title,
            "세종문화회관 " + hall if hall and hall != "세종문화회관" else "세종문화회관",
            "MC-0021", "서울", hall, start, end,
            fee="공연별 상이", url="https://www.sejongpac.or.kr/portal/performance/performance/performList.do?menuNo=200320",
            note=genre and ("장르 · " + genre) or "",
            source_label="세종문화회관 공식 공연일정",
        ))
    log("  · 세종문화회관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 5. KOPIS 공연예술통합전산망 (키 발급 시 자동 가동) ─────────
# 주의 1) 주소의 openApi 는 대소문자를 지켜야 한다. openapi(소문자)로 부르면 API가 아니라
#          홈페이지 HTML이 돌아와 XML 해석에서 실패한다.
# 주의 2) stdate~eddate 는 최대 31일까지만 조회된다(초과 시 returncode 05).
#          그래서 수집 기간을 31일 이하 구간으로 잘라 여러 번 호출한다.
KOPIS_URL = "http://www.kopis.or.kr/openApi/restful/pblprfr"
KOPIS_STATES = (("01", "공연예정"), ("02", "공연중"))
KOPIS_MAX_DAYS = 31


def _date_windows(start, end, max_days=KOPIS_MAX_DAYS):
    """start~end(포함)를 max_days 이하 구간으로 자른다."""
    cur = start
    while cur <= end:
        w_end = min(cur + dt.timedelta(days=max_days - 1), end)
        yield cur, w_end
        cur = w_end + dt.timedelta(days=1)


def collect_kopis(days, verbose=True):
    key = os.environ.get("KOPIS_API_KEY", "").strip()
    if not key:
        return None, "KOPIS_API_KEY 없음 — 건너뜀(키 발급 후 자동 수집)"
    today = dt.date.today()
    last_day = today + dt.timedelta(days=max(days, 30))
    events, errors, seen = [], [], set()
    fatal = False
    for state, state_name in KOPIS_STATES:
        if fatal:
            break
        for w_start, w_end in _date_windows(today, last_day):
            if fatal:
                break
            page = 1
            while page <= 20:
                q = urllib.parse.urlencode({
                    "service": key,
                    "stdate": w_start.strftime("%Y%m%d"),
                    "eddate": w_end.strftime("%Y%m%d"),
                    "cpage": page, "rows": 100,
                    "prfstate": state,
                })
                try:
                    xml = fetch(KOPIS_URL + "?" + q, encoding="utf-8")
                    root = ET.fromstring(xml)
                except ET.ParseError as e:          # 키 오류 등으로 XML이 아닌 응답이 온 경우
                    errors.append("KOPIS 응답 해석 실패(%s %s~%s): %s"
                                  % (state_name, w_start, w_end, e))
                    break
                except urllib.error.HTTPError as e:
                    body = ""
                    try:
                        body = e.read().decode("utf-8", "replace")[:120]
                    except Exception:              # noqa: BLE001
                        pass
                    errors.append("KOPIS HTTP %s(%s %s~%s) %s"
                                  % (e.code, state_name, w_start, w_end, body))
                    fatal = e.code in (401, 403)
                    break
                except Exception as e:              # noqa: BLE001
                    errors.append("KOPIS 호출 실패(%s %s~%s): %s"
                                  % (state_name, w_start, w_end, e))
                    break
                code = (root.findtext(".//returncode") or "").strip()
                if code and code != "00":
                    msg = (root.findtext(".//errmsg") or "").strip()
                    errors.append("KOPIS 오류 %s %s" % (code, msg))
                    fatal = code in ("01", "02")   # 인증키·파라미터 오류는 다른 구간도 같다
                    break
                items = root.findall("db")
                if not items:
                    break
                for d in items:
                    def g(tag, _d=d):
                        return (_d.findtext(tag) or "").strip()
                    mid = g("mt20id")
                    start, end = norm_date(g("prfpdfrom")), norm_date(g("prfpdto"))
                    if not (mid and start) or mid in seen:
                        continue
                    seen.add(mid)
                    fclty = g("fcltynm")
                    events.append(make_event(
                        "kopis", mid, "공연", g("prfnm"),
                        fclty, VENUE_MAP.get(fclty), g("area"), fclty,
                        start, end, fee="공연별 상이",
                        url="https://www.kopis.or.kr/por/db/pblprfr/pblprfrView.do?menuId=MNU_00020&mt20id=%s" % mid,
                        note=" · ".join([x for x in (g("genrenm"), g("prfcast")) if x])[:120],
                        poster=poster_url(g("poster")),
                        source_label="KOPIS 공연예술통합전산망",
                    ))
                page += 1
                time.sleep(0.3)
    log("  · KOPIS: %d건" % len(events), verbose)
    return events, list(dict.fromkeys(errors))


# ── 출처 6. 문화공공데이터광장 전시정보 (키 발급 시 자동 가동) ───────
# '문화체육관광부_12개 기관 전시정보'(API_CCA_145).
#   · 키는 culture.go.kr/data(문화공공데이터광장)에서 API별 활용신청 후 메일로 받는다.
#     data.go.kr 에서 받은 인증키로는 이 주소가 열리지 않는다(HTTP 403).
#   · 응답 필드는 대문자(TITLE·PERIOD·EVENT_SITE·CHARGE·URL·LOCAL_ID …)라서
#     대소문자를 구분하지 않고 읽는다.
CULTURE_URL = "https://api.kcisa.kr/openapi/API_CCA_145/request"
CULTURE_ROWS = 100
CULTURE_MAX_PAGES = 120


def _upper_item(item):
    out = {}
    for k, v in item.items():
        if isinstance(v, (dict, list)) or v is None:
            continue
        out[str(k).strip().upper()] = str(v).strip()
    return out


def collect_culture(days, verbose=True):
    key = os.environ.get("CULTURE_API_KEY", "").strip()
    if not key:
        return None, "CULTURE_API_KEY 없음 — 건너뜀(키 발급 후 자동 수집)"
    events, errors = [], []
    for page in range(1, CULTURE_MAX_PAGES + 1):
        q = urllib.parse.urlencode({"serviceKey": key, "numOfRows": CULTURE_ROWS, "pageNo": page})
        try:
            raw = fetch(CULTURE_URL + "?" + q, encoding="utf-8")
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:160]
            except Exception:                      # noqa: BLE001
                pass
            hint = ""
            if e.code in (401, 403):
                hint = (" — 인증키가 거부되었습니다. culture.go.kr/data 에서 발급한 서비스키인지, "
                        "data.go.kr 에서 받은 키를 넣지 않았는지 확인하세요.")
            raise RuntimeError("전시정보 API HTTP %s%s %s" % (e.code, hint, body))
        except Exception as e:                     # noqa: BLE001
            raise RuntimeError("전시정보 API 호출 실패: %s" % e)

        items, total = [], 0
        try:
            if raw.lstrip().startswith("{"):
                data = json.loads(raw)
                body = (data.get("response") or {}).get("body", data)
                total = _to_int(body.get("totalCount"))
                lst = body.get("items") or []
                if isinstance(lst, dict):
                    lst = lst.get("item") or lst.get("items") or []
                if isinstance(lst, dict):
                    lst = [lst]
                items = [_upper_item(x) for x in lst if isinstance(x, dict)]
            else:
                root = ET.fromstring(raw)
                total = _to_int(root.findtext(".//totalCount"))
                for it in root.iter():
                    if it.tag.lower() in ("item", "record") and len(it) >= 1:
                        items.append(_upper_item({c.tag: (c.text or "") for c in it}))
        except Exception as e:                     # noqa: BLE001
            raise RuntimeError("전시정보 응답 해석 실패: %s / %s" % (e, raw[:120]))

        if not items:
            break
        for it in items:
            title = strip_tags(it.get("TITLE") or it.get("NAME") or "")
            start, end = parse_period(it.get("PERIOD") or "")
            if not start:                          # PERIOD가 비어 있으면 EVENT_PERIOD로 보완
                start, end = parse_period(it.get("EVENT_PERIOD") or "")
            if not (title and start):
                continue
            # 기관(CNTC_INSTT_NM)은 기관명, EVENT_SITE는 관 내 장소·지점이라 둘을 나눠 쓴다.
            inst = strip_tags(it.get("CNTC_INSTT_NM") or "")
            site = strip_tags(it.get("EVENT_SITE") or it.get("PLACE") or "")
            venue_name, facility = (inst or site), None
            if inst == "국립중앙박물관":
                facility = "MB-0001"
            elif inst == "국립현대미술관":
                for pname, (vname, fid, _sd) in MMCA_PLACES.items():
                    if site and pname in site:
                        venue_name, facility = vname, fid
                        break
            elif inst == "국립아시아문화전당":
                facility = "C:acc"
            elif inst == "세종문화회관":
                facility = "MC-0021"
            facility = facility or VENUE_MAP.get(site) or VENUE_MAP.get(venue_name)
            # LOCAL_ID는 기관 안에서만 고유한 짧은 일련번호(예: 157)라 기관명을 앞에 붙여야
            # 다른 기관의 같은 번호와 섞이지 않는다.
            lid = (it.get("LOCAL_ID") or it.get("ID") or "").strip()
            sid = (re.sub(r"\W+", "", inst)[:16] + ":" + lid) if lid else (re.sub(r"\W+", "", title)[:40] + (start or ""))
            events.append(make_event(
                "culture", sid, "전시", title, venue_name, facility, it.get("AREA") or "", site,
                start, end, fee=it.get("CHARGE") or it.get("FEE") or "",
                url=it.get("URL") or it.get("LINK") or "",
                note=short_note(it.get("DESCRIPTION") or ""),
                poster=poster_url(it.get("IMAGE_OBJECT") or it.get("IMAGE") or ""),
                source_label="문화공공데이터광장 전시정보(12개 기관)",
            ))
        if total and page * CULTURE_ROWS >= total:
            break
        time.sleep(0.3)
    log("  · 전시정보(문화공공데이터광장): %d건" % len(events), verbose)
    return events, errors


SOURCES = [
    ("mmca", "국립현대미술관", "https://www.mmca.go.kr/exhibitions/progressList.do", collect_mmca),
    ("nmk", "국립중앙박물관", "https://www.museum.go.kr/MUSEUM/contents/M0202010000.do?menuId=current", collect_nmk),
    ("acc", "국립아시아문화전당", "https://www.acc.go.kr/main/exhibition.do?PID=0202", collect_acc),
    ("sejong", "세종문화회관", "https://www.sejongpac.or.kr/portal/performance/performance/performList.do?menuNo=200320", collect_sejong),
    ("kopis", "KOPIS 공연예술통합전산망", "http://www.kopis.or.kr/", collect_kopis),
    ("culture", "문화공공데이터광장 전시정보", "https://www.culture.go.kr/data/", collect_culture),
]


def load_previous(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                          # noqa: BLE001
        return None


def _dup_title(t):
    """중복 판정용 제목: 괄호 안 한자·설명(예: 파리(巴里))을 빼고 공백·기호를 지운다.

    «한국근현대미술 I»과 «… II»처럼 로마숫자만 다른 다른 전시는 그대로 구분된다.
    """
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]|〈[^〉]*〉|《[^》]*》|<[^>]*>", "", t or "")
    return re.sub(r"[\s\W_]+", "", t).lower()


def _dup_tokens(t):
    """같은 전시인데 어순만 다른 제목 판정용(예: '2026 ACC 미래상' / 'ACC 미래상 2026')."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]|〈[^〉]*〉|《[^》]*》|<[^>]*>", "", t or "").lower()
    return tuple(sorted(x for x in re.split(r"[^0-9a-z가-힣]+", t) if x))


def _host_score(e):
    """문화공공데이터광장의 같은 전시 두 건 중 현장 기록을 고르기 위한 점수."""
    s = 0
    if e.get("place"):
        s += 2
    if "국립중앙박물관" not in (e.get("venue_name") or ""):   # 주최 기관 사본보다 전시장 기록
        s += 1
    if e.get("url"):
        s += 1
    if e.get("fee"):
        s += 1
    return s


def dedupe(events):
    """같은 전시를 하나로 모은다.

    1) id가 같으면 하나로 본다.
    2) 출처가 달라도 같은 기관·같은 제목·같은 기간이면(어순만 다르면) 하나로 본다.
       국립현대미술관·국립중앙박물관 등은 공식 홈페이지와 문화공공데이터광장 양쪽에서
       같은 전시가 들어오므로, 먼저 들어온 홈페이지 기록을 남기고 설명·링크만 보강한다.
    3) 문화공공데이터광장 안에서 제목·기간이 같으면 순회전(주최 기관 사본 + 전시장 기록)으로
       보고 현장 기록(place가 있는 쪽)만 남긴다.
    """
    KEEP = ("source", "source_label", "id", "fetched_at")   # 병합해도 바꾸지 않는 값
    seen, twin, tok, out = {}, {}, {}, []
    for e in events:
        key = e["id"]
        sig = (_dup_title(e.get("title")), e.get("start_date"), e.get("end_date"),
               e.get("facility_id") or _dup_title(e.get("venue_name")))
        tsig = (_dup_tokens(e.get("title")), e.get("start_date"), e.get("end_date"), e.get("facility_id"))
        old = seen.get(key) or twin.get(sig) or (tok.get(tsig) if tsig[3] else None)
        if old is not None:
            old.update({k: v for k, v in e.items() if v not in ("", None) and k not in KEEP})
            seen[key] = old
            continue
        seen[key] = e
        twin[sig] = e
        if tsig[3]:
            tok[tsig] = e
        out.append(e)

    # 3) 문화공공데이터광장 안의 순회전 중복 정리
    #    남길 기록의 제목·장소는 그대로 두고, 빈 칸만 다른 기록으로 채운다.
    KEEP_FIX = KEEP + ("title", "venue_name", "place", "facility_id", "start_date", "end_date")
    groups, dropped = {}, set()
    for e in out:
        if e.get("source") != "culture":
            continue
        gkey = (_dup_title(e.get("title")), e.get("start_date"), e.get("end_date"))
        keep = groups.get(gkey)
        if keep is None:
            groups[gkey] = e
            continue
        if _host_score(e) > _host_score(keep):
            keep, e = e, keep
            groups[gkey] = keep
        keep.update({k: v for k, v in e.items() if v not in ("", None) and k not in KEEP_FIX})
        dropped.add(id(e))

    # 4) 같은 기관·같은 기간에 제목만 길고 짧은 사본(예: '…특별전' / '…특별전 <나의 인생 박물관>')은
    #    긴 제목 하나만 남긴다.
    groups, alive = {}, []
    for e in out:
        if id(e) in dropped:
            continue
        if e.get("source") != "culture":
            alive.append(e)
            continue
        vkey = e.get("facility_id") or _dup_title(e.get("venue_name"))
        gkey = (e.get("start_date"), e.get("end_date"), vkey)
        t = _dup_title(e.get("title"))
        hit = None
        for other in groups.get(gkey, []):
            ot = _dup_title(other.get("title"))
            if len(min(t, ot, key=len)) >= 8 and (t in ot or ot in t):
                hit = other
                break
        if hit is None:
            groups.setdefault(gkey, []).append(e)
            alive.append(e)
            continue
        if len(t) > len(_dup_title(hit.get("title"))):     # 제목이 긴 쪽을 남긴다
            hit, e = e, hit
            groups[gkey].remove(e)
            groups[gkey].append(hit)
            alive.remove(e)
            alive.append(hit)
        hit.update({k: v for k, v in e.items() if v not in ("", None) and k not in KEEP_FIX})
    return alive


def main():
    ap = argparse.ArgumentParser(
        description="전시·공연 공식 출처 수집 → events_cache.json "
                    "(파이썬 3.8+ 표준 라이브러리만 사용, 추가 설치 없음)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""예시
  python3 fetch_culture_events.py                    전체 수집(키 없으면 되는 출처만)
  python3 fetch_culture_events.py --only mmca,nmk     국립현대미술관·국립중앙박물관만
  python3 fetch_culture_events.py --dry-run           파일을 쓰지 않고 결과만 확인
  python3 fetch_culture_events.py --out ./x.json      저장 위치 바꾸기

인증키(선택, 있으면 수집 범위가 넓어짐)
  KOPIS_API_KEY    kopis.or.kr > OPEN API > 인증키 발급신청 (신청 직후 메일 발급)
  CULTURE_API_KEY  culture.go.kr/data > '전시정보' 활용신청 (메일 발급, data.go.kr 키와 별개)
  스크립트와 같은 폴더의 .env 파일에 한 줄씩 적어 두면 자동으로 읽습니다.
      KOPIS_API_KEY=발급받은키
      CULTURE_API_KEY=발급받은키

자세한 절차: 같은 폴더의 '공공데이터_무료_인증키_2종_발급_안내서.md'""")
    ap.add_argument("--out", default=DEFAULT_OUT, help="캐시 파일 경로 (기본: 이 스크립트 옆 events_cache.json)")
    ap.add_argument("--only", default="", help="쉼표로 출처 지정 (mmca,nmk,acc,sejong,kopis,culture)")
    ap.add_argument("--days", type=int, default=120, help="오늘부터 며칠 뒤까지 수집할지 (기본 120)")
    ap.add_argument("--keep-old-days", type=int, default=14, help="끝난 지 며칠 지난 항목까지 남길지 (기본 14)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 요약")
    ap.add_argument("--verbose", action="store_true", default=True)
    args = ap.parse_args()

    load_env_file(args.verbose)

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    prev = load_previous(args.out)
    prev_events = (prev or {}).get("events", []) if isinstance(prev, dict) else []
    prev_by_source = {}
    for e in prev_events:
        prev_by_source.setdefault(e.get("source"), []).append(e)

    started = now_iso()
    print("《전국 전시·공연 찾기》 캐시 생성 — %s" % started)

    all_events, status, failures = [], [], []
    for sid, name, url, fn in SOURCES:
        if only and sid not in only:
            continue
        print("[%s] %s" % (sid, name))
        t0 = time.time()
        try:
            events, errors = fn(args.days, args.verbose)
            if events is None:                 # 키 없음 → 이전 수집분 유지
                status.append({"id": sid, "name": name, "url": url, "status": "skipped",
                               "count": len(prev_by_source.get(sid, [])), "message": str(errors),
                               "fetched_at": None, "elapsed_s": round(time.time() - t0, 1)})
                all_events.extend(prev_by_source.get(sid, []))
                continue
            if not events and errors:          # 전부 실패 → 이전 수집분 유지
                raise RuntimeError("; ".join(errors)[:300])
            all_events.extend(events)
            status.append({"id": sid, "name": name, "url": url, "status": "ok" if events else "empty",
                           "count": len(events), "message": "; ".join(errors)[:300],
                           "fetched_at": now_iso(), "elapsed_s": round(time.time() - t0, 1)})
        except Exception as e:                 # noqa: BLE001
            failures.append((sid, str(e)))
            print("  ! 실패: %s" % e)
            all_events.extend(prev_by_source.get(sid, []))
            status.append({"id": sid, "name": name, "url": url, "status": "failed",
                           "count": len(prev_by_source.get(sid, [])), "message": str(e)[:300],
                           "fetched_at": None, "elapsed_s": round(time.time() - t0, 1)})

    # 정리: 기간 없는 항목 제외, 오래 끝난 항목 제거, 중복 병합
    cutoff = (dt.date.today() - dt.timedelta(days=args.keep_old_days)).isoformat()
    cleaned = [e for e in dedupe(all_events)
               if e.get("start_date") and e.get("end_date") and e["end_date"] >= cutoff]
    cleaned.sort(key=lambda e: (e.get("start_date") or "", e.get("venue_name") or "", e.get("title") or ""))

    venues = {}
    for e in cleaned:
        venues.setdefault(e.get("venue_name") or "기타", 0)
        venues[e.get("venue_name") or "기타"] += 1

    cache = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "generator": "fetch_culture_events.py",
        "window": {"from": dt.date.today().isoformat(),
                   "to": (dt.date.today() + dt.timedelta(days=args.days)).isoformat()},
        "totals": {"events": len(cleaned),
                   "exhibitions": sum(1 for e in cleaned if e["kind"] == "전시"),
                   "performances": sum(1 for e in cleaned if e["kind"] == "공연"),
                   "venues": len(venues)},
        "sources": status,
        "events": cleaned,
    }

    print("\n합계: 전시 %d · 공연 %d · 기관 %d곳"
          % (cache["totals"]["exhibitions"], cache["totals"]["performances"], cache["totals"]["venues"]))
    for s in status:
        print("  - %-8s %-7s %3d건 %s" % (s["id"], s["status"], s["count"], (s.get("message") or "")[:60]))
    if args.dry_run:
        print("(dry-run) 파일을 쓰지 않았습니다.")
        return 0 if not failures else 1
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    os.replace(tmp, args.out)
    print("저장: %s (%.1f KB)" % (args.out, os.path.getsize(args.out) / 1024))
    return 0 if not failures else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
