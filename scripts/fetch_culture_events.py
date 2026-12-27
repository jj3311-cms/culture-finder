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
    KOPIS_API_KEY        : 공연예술통합전산망(www.kopis.or.kr) OPEN API 인증키
                           → kopis.or.kr > OPEN API > 인증키 발급신청 (신청 직후 메일로 발급)
    CULTURE_API_KEY      : 문화공공데이터광장(culture.go.kr/data) '문화체육관광부_12개 기관 전시정보'
                           서비스키 → culture.go.kr/data 에서 API별 활용신청 후 메일로 발급
                           (data.go.kr 에서 받는 인증키와는 별개입니다. api.kcisa.kr 는 이 키만 받습니다.)
    DATA_GO_KR_API_KEY   : 공공데이터포털(data.go.kr 15138937) '한눈에 보는 문화정보' 서비스키 (자동승인)
    SEOUL_API_KEY        : 서울 열린데이터광장(data.seoul.go.kr OA-15486) '서울시 문화행사 정보' 인증키
                           (즉시 발급 · 8088 포트를 쓰므로 막힌 환경에서는 이 출처만 건너뜁니다)

설계 원칙
  1) 키 없이도 동작한다. 키가 없으면 해당 출처는 status="skipped"로 기록만 하고 넘어간다.
  2) 한 출처가 실패해도 나머지는 살린다. 실패한 출처는 기존 캐시의 이전 수집분을 유지한다.
  3) 모든 레코드에 source/url/fetched_at을 남긴다. 화면은 이 값으로 출처를 표시한다.
  4) 캐시는 v3 HTML이 그대로 읽는 스키마(SCHEMA 참고)로 쓴다.
  5) (2026-12-14) 한 출처가 예외·0건·급감이면 직전 수집분을 살리고, 1차가 끝난 뒤
     실패한 출처만 한 번 더 시도한다(2차 수집). 응답이 없는 호스트는 이번 실행에서 건너뛴다.
     조정값은 환경변수 CULTURE_FETCH_TIMEOUT(기본 40초)·CULTURE_FETCH_RETRIES(2)·
     CULTURE_SECOND_PASS(1)·CULTURE_SECOND_PASS_WAIT(20초)로 바꿀 수 있다.

출처별 주의사항(2026-12 확인)
  · KOPIS  : 주소의 openApi 대소문자를 지켜야 한다. stdate~eddate는 최대 31일까지만 조회된다.
             그래서 수집 기간을 31일 이하 구간으로 잘라 여러 번 호출한다. 초당 20회 초과 시 차단.
  · 전시정보: 응답 필드 이름이 대문자(TITLE/PERIOD/EVENT_SITE/CHARGE …)라서 대소문자 모두 받는다.
             pageNo/numOfRows로 끝까지 넘겨 읽는다.
"""

import argparse
import datetime as dt
import difflib
import html
import io
import json
import os
import random
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

# 수집기와 임베더가 함께 쓰는 정규화 규칙(지방 국립박물관 정정·교차출처 중복 병합·
# 시작>종료 제거·광주/전남 통일)은 같은 폴더의 culture_normalize.py에 있다.
try:
    from culture_normalize import normalize as normalize_events, adjustments_of
except ImportError:                              # 스크립트 폴더가 sys.path에 없을 때
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from culture_normalize import normalize as normalize_events, adjustments_of

# 2026-12-12 추가 — 같은 폴더의 두 모듈
#   fetch_extra_museums : 인증키 불필요 공개 JSON 3곳(호암미술관·대림미술관/디뮤지엄/D PUBLIC PROJECT·뮤지엄산)
#   dedup_national_museums : 지방 국립박물관 13곳의 (가제) 사본 병합·공식 날짜 보정
#   두 모듈 모두 파이썬 표준 라이브러리만 쓰고, 캐시 스키마(필드 이름·형식)를 바꾸지 않는다.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
try:
    from fetch_extra_museums import EXTRA_SOURCES as _EXTRA_SOURCES    # noqa: E402
except ImportError:                              # 새 모듈이 없어도 기존 수집은 계속된다
    _EXTRA_SOURCES = []
try:
    from fetch_extra_museums_tier2 import (                        # noqa: E402
        TIER2_SOURCES as _TIER2_SOURCES, merge_tier2_duplicates as _merge_tier2_duplicates)
except ImportError:                              # 2순위 모듈이 없어도 기존 수집은 계속된다
    _TIER2_SOURCES, _merge_tier2_duplicates = [], None
try:
    from fetch_extra_museums_tier3 import (                        # noqa: E402
        TIER3_SOURCES as _TIER3_SOURCES, merge_tier3_duplicates as _merge_tier3_duplicates)
except ImportError:                              # 3순위 모듈이 없어도 기존 수집은 계속된다
    _TIER3_SOURCES, _merge_tier3_duplicates = [], None
try:
    from dedup_national_museums import fix_national_museum_events     # noqa: E402
except ImportError:                              # 보정 모듈을 빼고 돌려도 수집은 계속되게
    fix_national_museum_events = None
try:
    from manual_events import merge_manual_events as _merge_manual_events   # noqa: E402
except ImportError:                              # 2026-12-27 추가 — 손으로 확인해 넣은 일정 합치기
    _merge_manual_events = None
try:
    from dedupe_events import dedupe_events as _dedupe_events_extra   # noqa: E402
except ImportError:                              # 2026-12-27 추가 — 교차출처 중복 제거(장소·기간·분류 묶음 + 제목 유사도)
    _dedupe_events_extra = None

SCHEMA_VERSION = "1.0"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# ── 수집 견고성 (2026-12-14 보강) ─────────────────────────────────────
#  2026-12-14 06:12 자동 갱신에서 9개 출처가 한꺼번에 "<urlopen error timed out>"로 실패하며
#  실행이 20분까지 늘었다. 원인은 그 시각 우리 러너에서 해당 기관 서버로 가는 연결이
#  막힌 것(같은 날 같은 주소가 다른 환경에서는 1초 안에 응답)이고, 코드 쪽 문제는
#   ① 요청 한 번에 25초를 주고 재시도 간격이 1.2·2.4초로 짧았던 것
#   ② 응답이 아예 없는 호스트에도 매 요청마다 3번씩 기다려 시간을 다 쓴 것
#   ③ 1차에서 실패하면 그날은 끝이었던 것
#  이다. 그래서 아래 네 가지를 둔다.
#   1) 한 요청에 40초(CULTURE_FETCH_TIMEOUT), 재시도 간격 2·4·8초(지터 포함)
#   2) 같은 호스트가 연속 3번 응답하지 않으면 이번 실행에서는 그 호스트를 건너뛴다
#      (HOST_FAIL_STREAK · HOST_COOLDOWN) — 실패한 사이트를 붙들고 20분을 쓰지 않는다
#   3) 1차 수집이 끝난 뒤 실패한 출처만 한 번 더 시도한다(2차 수집, SECOND_PASS)
#   4) 한 출처가 0건이거나 직전보다 절반 넘게 줄면 직전 수집분을 살린다(KEEP_PREV_MIN)
FETCH_TIMEOUT = float(os.environ.get("CULTURE_FETCH_TIMEOUT", "40"))
FETCH_RETRIES = int(os.environ.get("CULTURE_FETCH_RETRIES", "2"))
BACKOFF_BASE = float(os.environ.get("CULTURE_BACKOFF_BASE", "2.0"))
BACKOFF_CAP = 8.0
HOST_FAIL_STREAK = int(os.environ.get("CULTURE_HOST_FAIL_STREAK", "3"))
HOST_COOLDOWN = float(os.environ.get("CULTURE_HOST_COOLDOWN", "300"))
SECOND_PASS = os.environ.get("CULTURE_SECOND_PASS", "1") != "0"
SECOND_PASS_WAIT = float(os.environ.get("CULTURE_SECOND_PASS_WAIT", "20"))
KEEP_PREV_MIN = 3          # 직전 수집분이 이만큼 있으면 '0건·급감'을 실패로 본다

_HOST_STATE = {}           # 호스트별 연속 실패 수·건너뛰기 만료 시각


def _host_of(url):
    try:
        return urllib.parse.urlsplit(url).netloc.lower()
    except Exception:                             # noqa: BLE001
        return ""


def _is_cert_error(e):
    """인증서 오류인지 — 서버는 응답했는데 체인만 깨진 경우다(먹통이 아니다)."""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, (ssl.SSLError, ssl.CertificateError)):
            return True
        nxt = getattr(e, "reason", None)
        if not isinstance(nxt, BaseException):
            nxt = e.__cause__ or e.__context__
        e = nxt
    return False


def host_guard(url):
    """연속 실패한 호스트는 이번 실행에서 기다리지 않고 바로 실패시킨다."""
    st = _HOST_STATE.get(_host_of(url))
    if st and st["fails"] >= HOST_FAIL_STREAK and time.time() < st["until"]:
        raise TimeoutError("%s 응답 없음 — 이번 실행에서는 건너뜁니다" % _host_of(url))


def host_ok(url):
    st = _HOST_STATE.get(_host_of(url))
    if st:
        st["fails"], st["until"] = 0, 0.0


def host_fail(url):
    st = _HOST_STATE.setdefault(_host_of(url), {"fails": 0, "until": 0.0})
    st["fails"] += 1
    if st["fails"] >= HOST_FAIL_STREAK:
        st["until"] = time.time() + HOST_COOLDOWN


def reset_host_guard():
    """2차 수집 전에 호스트 건너뛰기 기록을 지운다(다시 정상으로 시도)."""
    _HOST_STATE.clear()


def _backoff(attempt, base=BACKOFF_BASE):
    """2·4·8초에 0~0.8초 지터를 더해 기다린다(같은 순간에 다시 몰리지 않게)."""
    return min(base * (2 ** attempt), BACKOFF_CAP) + random.uniform(0, 0.8)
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
    # ── 2026-12-10 추가: 시·도립·사립 미술관·예술관 ───────────────────────
    # 값은 index.html의 전국 시설 DB 키(DB id 또는 CUR 키 C:…). 화면에서
    # 기관 카드 안에 그 기관 전시가 붙어 보이고, 지역 버튼으로도 찾을 수 있다.
    "서울시립미술관": "MA-0004",
    "서울시립미술관 서소문본관": "MA-0004",
    "서울시립 북서울미술관": "MA-0004",
    "서울시립 남서울미술관": "MA-0004",
    "서울시립 서서울미술관": "MA-0004",
    "한가람미술관": "MA-0036",
    "한가람디자인미술관": "MA-0035",
    "서울서예박물관": "MA-0018",
    "리움미술관": "MA-0014",
    "아모레퍼시픽미술관": "MA-0025",
    "대구미술관": "MA-0055",
    "부산광역시립미술관": "MA-0045",
    "부산시립미술관": "MA-0045",
    "부산현대미술관": "MA-0046",
    "제주도립미술관": "MA-0275",
    "대전시립미술관": "MA-0081",
    "광주시립미술관": "MA-0067",
    "전북도립미술관": "MA-0192",
    "전북특별자치도립미술관": "MA-0192",
    "대구간송미술관": "MA-0056",
    "간송미술관": "MB-0043",
    "서울간송미술관": "MB-0043",
    "보화각": "MB-0043",
    "경남도립미술관": "MA-0261",
    "전남도립미술관": "MA-0216",
}

# 같은 기관의 여러 전시장(예: 예술의전당 한가람·디자인·서예)을 한 묶음으로 볼 때 쓰는 표.
#  · dedupe(): 다른 출처가 다른 전시장 이름으로 같은 전시를 올려도 하나로 합치기 위해
#  · sido 보완: 전시장 이름으로 지역을 추정할 때
FACILITY_GROUP = {
    "C:sac": "sac", "MA-0036": "sac", "MA-0035": "sac", "MA-0018": "sac",
}

# 기관 이름으로 지역(sido)을 바로 알 수 있는 표 — 기관명 키워드 매핑의 첫 단계.
VENUE_SIDO = {
    "MMCA": "서울특별시",
    "서울시립": "서울특별시", "한가람": "서울특별시", "서예박물관": "서울특별시",
    "예술의전당": "서울특별시", "리움": "서울특별시", "아모레퍼시픽": "서울특별시",
    "세종문화회관": "서울특별시", "세종대극장": "서울특별시", "세종M씨어터": "서울특별시",
    "세종S씨어터": "서울특별시", "세종체임버홀": "서울특별시",
    "광주시문화예술의전당": "경기도", "광주시문화재단": "경기도",
    "국립중앙박물관": "서울특별시", "국립민속박물관": "서울특별시", "국립한글박물관": "서울특별시",
    "대한민국역사박물관": "서울특별시", "서울공예박물관": "서울특별시", "서울역사박물관": "서울특별시",
    "국립현대미술관 서울": "서울특별시", "국립현대미술관 덕수궁": "서울특별시",
    "국립현대미술관 과천": "경기도", "국립현대미술관 청주": "충청북도",
    "대구미술관": "대구광역시", "대구간송": "대구광역시", "간송": "서울특별시",
    "부산광역시립미술관": "부산광역시", "부산시립미술관": "부산광역시", "부산현대미술관": "부산광역시",
    "제주도립": "제주특별자치도", "대전시립": "대전광역시", "광주시립": "광주광역시",
    "전북도립": "전북특별자치도", "전북특별자치도립": "전북특별자치도",
    "경남도립": "경상남도", "전남도립": "전라남도",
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


def fetch(url, data=None, headers=None, timeout=None, retries=None, encoding=None, context=None):
    """GET/POST 본문을 문자열로 돌려준다. 실패하면 마지막 예외를 올린다.

    인증키 오류처럼 4xx로 곧바로 돌아오는 응답은 재시도하지 않는다(같은 답이 온다).
    context: HTTPS 검증 설정(기본 None=시스템 기본). 인증서 체인이 깨진 사이트에만 쓴다.
    한 요청에 40초(FETCH_TIMEOUT)를 주고, 재시도는 2·4·8초 간격으로 벌린다.
    같은 호스트가 연속 3번 응답하지 않으면 그 호스트는 이번 실행에서 건너뛴다.
    """
    timeout = FETCH_TIMEOUT if timeout is None or timeout < FETCH_TIMEOUT else timeout
    retries = FETCH_RETRIES if retries is None else retries
    hdrs = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    if headers:
        hdrs.update(headers)
    body = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
    last = None
    for attempt in range(retries + 1):
        host_guard(url)                            # 연속 실패한 호스트는 기다리지 않고 바로 실패
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
                raw = r.read()
                cs = r.headers.get_content_charset() or encoding or "utf-8"
                host_ok(url)
                return raw.decode(cs, errors="replace")
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:                # 인증·요청 오류는 재시도 무의미
                raise
            last = e
            host_fail(url)
            if attempt < retries:
                time.sleep(_backoff(attempt))
        except Exception as e:                     # noqa: BLE001 (네트워크 계열 모두 재시도)
            last = e
            if not _is_cert_error(e):              # 인증서 오류는 '먹통'으로 세지 않는다
                host_fail(url)
            if attempt < retries:
                time.sleep(_backoff(attempt))
    raise last


def fetch_bytes(url, data=None, headers=None, timeout=40, retries=None):
    retries = FETCH_RETRIES if retries is None else retries
    hdrs = {"User-Agent": UA}
    if headers:
        hdrs.update(headers)
    body = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
    last = None
    for attempt in range(retries + 1):
        host_guard(url)
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=max(timeout, FETCH_TIMEOUT)) as r:
                raw = r.read()
                host_ok(url)
                return raw
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise
            last = e
            host_fail(url)
            if attempt < retries:
                time.sleep(_backoff(attempt))
        except Exception as e:                     # noqa: BLE001
            last = e
            if not _is_cert_error(e):
                host_fail(url)
            if attempt < retries:
                time.sleep(_backoff(attempt))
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
CULTURE_ROWS = 500        # 100건씩 67번 받으면 4분 가까이 걸린다 — 500건이면 14번으로 줄어든다(실측)
CULTURE_MAX_PAGES = 40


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


# ── 시·도립·사립 미술관 공통 도우미 (2026-12-10 추가) ────────────────
def _window(days):
    today = dt.date.today()
    return today, today + dt.timedelta(days=max(days, 30))


def _in_window(start, end, days):
    """오늘~수집창 끝과 겹치는가(이미 끝난 것·창 밖에 열리는 것은 넣지 않는다).
    start·end는 'YYYY-MM-DD' 문자열이다(문자열끼리 비교해야 날짜와 섞이지 않는다)."""
    t, w = _window(days)
    return bool(start and end and end >= t.isoformat() and start <= w.isoformat())


def _open_end(start, end, days):
    """상설·야외 작품의 자리표시자 종료일(1900-01-01, 2099-12-31, 9999-12-31 …)과
    아주 이른 시작일을 수집창 기준으로 다듬는다. 바꿔 놓은 항목이면 True를 돌려준다."""
    changed = False
    t, w = _window(days)
    if not end or end[:4] < "2020" or end[:4] > "2035":
        end = w.isoformat()
        changed = True
    if not start or start[:4] < "2020":
        start = t.isoformat()
        changed = True
    if end < start:              # 창 끝보다 늦게 열리는 ‘상설’ 표기 보호
        end = start
    return start, end, changed


def _abs_href(href, base=""):
    """사이트가 주는 상대 경로를 절대 HTTPS 주소로 바꾼다."""
    href = html.unescape(str(href or "")).strip()
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return base + href
    return href


# 기관 이름 앞에 붙는 다른 지역 이름. ‘천안예술의전당’을 서울 ‘예술의전당’으로 묶지 않기 위해 쓴다.
CITY_WORDS = (
    "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남",
    "전북", "전남", "경북", "경남", "제주",
    "천안", "경주", "의정부", "군산", "제천", "안동", "계룡", "익산", "청주", "서귀포", "진천", "안산",
    "완도", "화성", "영광", "남원", "김해", "춘천", "원주", "강릉", "목포", "여수", "순천", "포항", "구미",
    "창원", "진주", "김천", "양산", "거제", "통영", "사천", "밀양", "파주", "고양", "성남", "수원", "용인",
    "부천", "안양", "남양주", "구리", "하남", "평택", "시흥", "군포", "과천", "광명", "오산", "여주",
    "양평", "가평", "포천", "동두천", "철원", "화천", "양구", "인제", "홍천", "횡성", "평창", "정선",
    "영월", "태백", "삼척", "속초", "고성", "양양", "보령", "아산", "서산", "논산", "공주", "부여",
    "서천", "청양", "홍성", "예산", "태안", "당진", "금산", "무주", "진안", "장수", "임실", "순창",
    "고창", "부안", "김제", "정읍", "곡성", "구례", "고흥", "보성", "화순", "장흥", "강진", "해남",
    "영암", "무안", "함평", "장성", "진도", "신안", "담양", "영동", "옥천", "보은", "괴산", "음성",
    "증평", "단양", "청도", "고령", "성주", "칠곡", "예천", "봉화", "울진", "울릉", "의성", "청송",
    "영덕", "군위", "합천", "거창", "함양", "산청", "하동", "남해", "의령", "함안", "창녕",
)
_HEAD_OK = re.compile(r"^(?:국립|공립|사립|재단법인|\(재\)|\(사\)|\(주\))?$")


def _other_place_in(head):
    """기관 이름 앞부분에 다른 지역 이름이 있는가."""
    h = re.sub(r"[\s()\[\]·,.]", "", head or "")
    if not h:
        return False
    return any(w in h for w in CITY_WORDS)


def _facility_of(venue, place=""):
    """기관명·장소 문자열로 전국 시설 DB 키를 찾는다.

    이름이 그대로 같으면 바로 쓰고, 부분 일치를 쓸 때는 **일치하는 이름이 앞에서부터**
    시작할 때만 쓴다. ‘천안예술의전당’·‘경주예술의전당’·‘광주시문화예술의전당’처럼
    앞에 지역 이름이 붙은 다른 시설이 서울 ‘예술의전당’으로 묶이던 문제를 막는다.
    """
    names = [(venue or "").strip(), (place or "").strip()]
    for name in names:
        if not name:
            continue
        if name in VENUE_MAP:
            return VENUE_MAP[name]
        for key in sorted((k for k in VENUE_MAP if k), key=len, reverse=True):
            i = name.find(key)
            if i < 0:
                continue
            head = name[:i]
            if head and not _HEAD_OK.match(head.strip()):
                continue                     # 앞에 다른 지역·시설 이름이 있으면 다른 곳으로 본다
            return VENUE_MAP[key]
    return None


def _soft_fetch(url, data=None, headers=None, timeout=25, encoding="utf-8"):
    """인증서 체인이 깨진 사이트(간송)용: 정상 검증을 먼저 시도하고, 인증서 오류일 때만
    그 요청에 한해 검증을 건너뛴다. 읽기만 하는 공개 전시 목록이라 값이 오가지는 않는다.
    사이트가 중간 인증서를 제대로 보내게 되면 자동으로 정상 검증으로 돌아간다."""
    try:
        return fetch(url, data=data, headers=headers, timeout=timeout, encoding=encoding)
    except Exception as e:                     # noqa: BLE001
        if "CERTIFICATE_VERIFY_FAILED" not in str(e) and "not verify" not in str(e):
            raise
        print("  · 경고: %s 인증서 체인 불완전 — 이 사이트만 검증 없이 읽습니다"
              % urllib.parse.urlsplit(url).netloc, flush=True)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        # 인증서 오류는 위에서 '먹통'으로 세지 않았지만, 혹시 쌓인 기록을 지우고 다시 시도한다.
        _HOST_STATE.pop(_host_of(url), None)
        return fetch(url, data=data, headers=headers, timeout=timeout, encoding=encoding, context=ctx)


# ── 출처 7. 서울시립미술관(SeMA) — 본관·분관 전시 목록 (HTML) ────────
SEMA_URL = "https://sema.seoul.go.kr/kr/whatson/landing"
SEMA_QUERY = {"whatsonMenuDivList": "EX", "whatChoice2": "N", "whatChoice3": "N",
              "whatChoice4": "N", "whatChoice5": "N", "whenType": "FROM_TODAY"}


def _sema_events(page_html, days, events, skipped):
    for blk in re.split(r'<div id="dv_\d+"', page_html)[1:]:
        m_title = re.search(r'<strong class="o_h1 s_title">(.*?)</strong>', blk, re.S)
        m_per = re.search(r'<span class="o_h3">(.*?)</span>', blk, re.S)
        if not (m_title and m_per):
            continue
        per = strip_tags(m_per.group(1))
        start, end = parse_period(per)
        if not (start and end):                 # ‘상시’처럼 기간이 없는 항목은 넣지 않는다
            skipped[0] += 1
            continue
        m_place = re.search(r'<span class="o_h2 epEcPlaceNm[^"]*">(.*?)</span>', blk, re.S)
        venue = strip_tags(m_place.group(1)).rstrip(",").strip() if m_place else "서울시립미술관"
        m_img = re.search(r'<img[^>]+src="([^"]+)"', blk)
        m_idx = re.search(r'data-idx="(\d+)"', blk)
        ex_no = m_idx.group(1) if m_idx else re.sub(r"\W+", "", strip_tags(m_title.group(1)))[:40]
        events.append(make_event(
            "sema", ex_no, "전시", strip_tags(m_title.group(1)), venue,
            _facility_of(venue) or "MA-0004", "서울특별시", "", start, end,
            url=("https://sema.seoul.go.kr/kr/whatson/exhibition/detail?exNo=%s" % ex_no)
                if m_idx else "",
            poster=poster_url(_abs_href(m_img.group(1) if m_img else "", "https://sema.seoul.go.kr")),
            source_label="서울시립미술관 공식 홈페이지",
        ))


def collect_sema(days, verbose=True):
    events, errors, skipped = [], [], [0]
    url = SEMA_URL + "?" + urllib.parse.urlencode(SEMA_QUERY)
    try:
        first = fetch(url, encoding="utf-8")
    except Exception as e:                     # noqa: BLE001
        return [], ["목록 실패: %s" % e]
    _sema_events(first, days, events, skipped)
    m = re.search(r"(\d+)\s*/\s*(\d+)\s*페이지", first)
    pages = min(int(m.group(2)), 4) if m else 1       # 2쪽부터는 같은 폼을 POST로 제출해야 온다
    for page in range(2, pages + 1):
        data = dict(SEMA_QUERY)
        data.update({"currentPage": str(page), "targetDate": dt.date.today().strftime("%Y%m%d"),
                     "glolangType": "KOR", "exNo": "0", "acadmyEeNo": "0", "evtNo": "0",
                     "filterFlag": "", "exSearchPlace": ""})
        try:
            _sema_events(fetch(SEMA_URL, data=data, encoding="utf-8",
                               headers={"Referer": url}), days, events, skipped)
        except Exception as e:                 # noqa: BLE001
            errors.append("%s쪽 실패: %s" % (page, e))
        time.sleep(0.4)
    if skipped[0]:
        log("  · 서울시립미술관: 기간 표기 없는 ‘상시’ %d건은 제외" % skipped[0], verbose)
    log("  · 서울시립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 8. 예술의전당 한가람·디자인·서예 (JSON) ─────────────────────
SAC_URL = "https://www.sac.or.kr/site/main/show/dataList"


def _sac_venue(place):
    p = place or ""
    if "디자인" in p:
        return "한가람디자인미술관", "MA-0035"
    if "한가람" in p:
        return "한가람미술관", "MA-0036"
    if "서예" in p:
        return "서울서예박물관", "MA-0018"
    return "예술의전당", "C:sac"


def collect_sac(days, verbose=True):
    today, last = _window(days)
    events, errors = [], []
    for cp in range(1, 6):
        q = urllib.parse.urlencode({"cp": cp, "PAGE_SIZE": 100,
                                    "BEGIN_DATE": today.isoformat(), "END_DATE": last.isoformat()})
        try:
            data = json.loads(fetch(SAC_URL + "?" + q, encoding="utf-8", headers={
                "Referer": "https://www.sac.or.kr/site/main/show/show_list",
                "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}))
        except Exception as e:                 # noqa: BLE001
            errors.append("%s쪽 실패: %s" % (cp, e))
            break
        rows = (data.get("paging") or {}).get("result") or []
        if not rows:
            break
        for r in rows:
            if "전시" not in (r.get("CATEGORY_SECONDARY_NAME") or ""):
                continue
            start, end = parse_period(r.get("PBLPRFR_PERIOD") or "")
            if not (start and end):
                continue
            place = strip_tags(r.get("PLACE_NAME") or "")
            venue, fid = _sac_venue(place)
            thumb = (r.get("thumb") or {}).get("filePath") or ""
            events.append(make_event(
                "sac", r.get("SN") or re.sub(r"\W+", "", r.get("PROGRAM_SUBJECT") or "")[:40],
                "전시", strip_tags(r.get("PROGRAM_SUBJECT") or ""), venue, fid, "서울특별시", place,
                start, end,
                url="https://www.sac.or.kr/site/main/show/show_view?SN=%s" % r.get("SN"),
                poster=poster_url(_abs_href(thumb, "https://www.sac.or.kr")),
                note=" · ".join(x for x in (strip_tags(r.get("CATEGORY_NAME") or ""),
                                            strip_tags(r.get("PROGRAM_SUBJECT_EN") or "")) if x)[:120],
                source_label="예술의전당 공식 공연·전시 안내",
            ))
        total = _to_int(data.get("total"))
        if total and cp * 100 >= total:
            break
        time.sleep(0.4)
    log("  · 예술의전당: %d건" % len(events), verbose)
    return events, errors


# ── 출처 9. 리움미술관 (JSON, 상설·야외작 종료일 보정) ─────────────────
LEEUM_URL = "https://www.leeumhoam.org/leeum/exhibition/list"


def collect_leeum(days, verbose=True):
    today, last = _window(days)
    events, errors, fixed = [], [], 0
    for state, label in ((1, "현재"), (2, "예정")):
        q = urllib.parse.urlencode({"view": "grid", "state[]": state, "keyword": "",
                                    "startDate": "", "endDate": "", "limit": 30,
                                    "mainFlag": "false", "found": "LM", "page": 1,
                                    "tab": "present"}, doseq=True)
        try:
            data = json.loads(fetch(LEEUM_URL + "?" + q, encoding="utf-8", headers={
                "Referer": "https://www.leeumhoam.org/leeum/exhibition",
                "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}))
        except Exception as e:                 # noqa: BLE001
            errors.append("%s 실패: %s" % (label, e))
            continue
        for x in data.get("list") or []:
            start = norm_date(x.get("startDate"))
            end = norm_date(x.get("endDate"))
            # 상설·야외 설치는 1900-01-01 / 2099-12-31 / 9999-12-31 같은 자리표시자가 온다.
            raw_end = str(x.get("endDate") or "")
            if raw_end and (raw_end[:4] < "2020" or raw_end[:4] > "2035"):
                end = None
            start, end, fixed_now = _open_end(start, end, days)
            if fixed_now:
                fixed += 1
            if not _in_window(start, end, days):
                continue
            venue, place = "리움미술관", strip_tags(x.get("location") or "")
            img = x.get("image") or ""
            events.append(make_event(
                "leeum", x.get("exhibitionSeq") or re.sub(r"\W+", "", x.get("title") or "")[:30],
                "전시", strip_tags(x.get("title") or ""), venue, "MA-0014", "서울특별시", place,
                start, end, note="상설·야외 작품(상시 관람)" if fixed_now else "",
                url="https://www.leeumhoam.org/leeum/exhibition/%s" % x.get("exhibitionSeq"),
                poster=poster_url("https://www.leeumhoam.org/upload/exhibition/"
                                  + urllib.parse.quote(img)) if img else "",
                source_label="리움미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    if fixed:
        log("  · 리움미술관: 상설·야외작 종료일 %d건 보정" % fixed, verbose)
    log("  · 리움미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 10. 아모레퍼시픽미술관(APMA) — 쪼개진 카드를 한 전시로 병합 ──
APMA_LIST = "https://apma.amorepacific.com/contents/exhibition/index.do"
APMA_VIEW = "https://apma.amorepacific.com/contents/exhibition/%s/view.do"
# 2026-12-14 06:12 실행에서 목록이 HTTP 403으로 막혔다(같은 주소가 다른 환경에서는 200).
# 일반 브라우저와 같은 머리말(참조 주소·수락 형식)을 붙여 사이트 쪽 봇 차단을 피해 본다.
APMA_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://apma.amorepacific.com/",
    "Upgrade-Insecure-Requests": "1",
}
APMA_SKIP_SUB = ("작가 소개", "전시관람 예약", "관람 안내")


def collect_apma(days, verbose=True):
    events, errors = [], []
    try:
        listing = fetch(APMA_LIST, encoding="utf-8", headers=APMA_HEADERS)
    except Exception as e:                     # noqa: BLE001
        return [], ["목록 실패: %s" % e]
    cards, groups, order = [], {}, []
    for blk in re.split(r'<li class="photoLst">', listing)[1:]:
        m_id = re.search(r'/contents/exhibition/(\d+)/view\.do', blk)
        m_tit = re.search(r'<span class="tit">.*?<strong>(.*?)</strong>', blk, re.S)
        if not (m_id and m_tit):
            continue
        m_img = re.search(r'data-src="([^"]+)"', blk)
        cards.append({"id": m_id.group(1), "title": strip_tags(m_tit.group(1)),
                      "poster": m_img.group(1) if m_img else ""})
    for card in cards:
        title = card["title"]
        m = re.match(r"\s*\[([^\]]+)\]\s*(.*)$", title)
        base, sub = (strip_tags(m.group(1)), strip_tags(m.group(2))) if m else (title, "")
        if not base:
            continue
        # 같은 전시를 ‘Sol LeWitt’ · ‘Sol Lewitt’처럼 대소문자만 다르게 쓴 카드가 있어
        # 글자·공백을 지운 키로 묶고, 화면에 보일 이름은 먼저 나온 표기를 쓴다.
        key = re.sub(r"[\s\W_]+", "", base).lower()
        if key not in groups:
            groups[key] = {"base": base, "subs": [], "place": "", "period": "",
                           "url": "", "poster": ""}
            order.append(key)
        g = groups[key]
        if sub and sub not in APMA_SKIP_SUB and sub not in g["subs"]:
            g["subs"].append(sub)
        if not g["url"]:
            g["url"] = APMA_VIEW % card["id"]
        if not g["poster"] and card.get("poster"):
            g["poster"] = card["poster"]
        try:                                   # 상세에서 기간·장소 읽기(목록엔 기간이 없다)
            detail = fetch(APMA_VIEW % card["id"], encoding="utf-8", headers=APMA_HEADERS)
            li = re.search(r'<li class="place">(.*?)</li>', detail, re.S)
            if li:
                txt = strip_tags(li.group(1))
                parts = [x.strip() for x in txt.split("|")]
                dates = re.findall(r"20\d{2}\.\s?\d{1,2}\.\s?\d{1,2}", parts[0] if parts else txt)
                if len(dates) >= 2 and not g["period"]:
                    g["period"] = "%s ~ %s" % (dates[0], dates[-1])
                if len(parts) > 1 and not g["place"]:
                    g["place"] = parts[-1]
            time.sleep(0.3)
        except Exception as e:                 # noqa: BLE001
            errors.append("상세 %s 실패: %s" % (card["id"], e))
    skipped = 0
    for key in order:
        g = groups[key]
        base = g["base"]
        start, end = parse_period(g["period"])
        if not (start and end) or not _in_window(start, end, days):
            skipped += 1
            continue
        note = ("세부 전시: " + " · ".join(g["subs"])) if g["subs"] else ""
        events.append(make_event(
            "apma", re.sub(r"\W+", "", base)[:40] + (start or ""), "전시", base,
            "아모레퍼시픽미술관", "MA-0025", "서울특별시", g["place"], start, end,
            url=g["url"], note=short_note(note, 150),
            poster=poster_url(_abs_href(g["poster"])),
            source_label="아모레퍼시픽미술관 공식 홈페이지",
        ))
    if skipped:
        log("  · 아모레퍼시픽미술관: 기간 밖·기간 미상 %d건 제외" % skipped, verbose)
    log("  · 아모레퍼시픽미술관: %d건(카드 %d장 병합)" % (len(events), len(cards)), verbose)
    return events, errors


# ── 출처 11. 대구미술관 (HTML, 현재·예정) ─────────────────────────────
def collect_daegu(days, verbose=True):
    events, errors = [], []
    for menu in ("00000729", "00000731"):
        url = "https://www.daeguartmuseum.or.kr/index.do?menu_id=%s" % menu
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("menu %s 실패: %s" % (menu, e))
            continue
        for blk in re.split(r'<div class="item">', html_text)[1:]:
            m_tit = re.search(r'<span class="item_tit">(.*?)</span>', blk, re.S)
            m_per = re.search(r'<span class="info_date">(.*?)</span>', blk, re.S)
            if not (m_tit and m_per):
                continue
            start, end = parse_period(strip_tags(m_per.group(1)))
            if not (start and end):
                continue
            title_daegu = strip_tags(m_tit.group(1))
            if re.search(r"전시\s*일정$", title_daegu):    # 연간 일정 포스터·공지는 전시가 아니다
                continue
            m_place = re.search(r'<em class="info_tit">장소</em><span[^>]*>(.*?)</span>', blk, re.S)
            place = strip_tags(m_place.group(1)) if m_place else "대구미술관"
            m_img = re.search(r"<img src='([^']+)'", blk)
            m_id = re.search(r"fnView\('(\w+)'\)", blk)
            ehi = m_id.group(1) if m_id else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
            events.append(make_event(
                "daegu", ehi, "전시", title_daegu, "대구미술관", "MA-0055",
                "대구광역시", place, start, end,
                url=("https://www.daeguartmuseum.or.kr/index.do?menu_id=%s"
                     "&menu_link=/front/ehi/ehiViewFront.do&ehi_id=%s" % (menu, ehi)),
                poster=poster_url(_abs_href(m_img.group(1) if m_img else "",
                                            "https://www.daeguartmuseum.or.kr")),
                source_label="대구미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    log("  · 대구미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 12. 부산광역시립미술관 (HTML, 현재·예정) ─────────────────────
def collect_busanart(days, verbose=True):
    events, errors = [], []
    for path in ("listNowClient.nm", "listFutureClient.nm"):
        url = "https://art.busan.go.kr/tblTsite07Display/" + path
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("%s 실패: %s" % (path, e))
            continue
        for blk in re.split(r'<li>\s*<div class="thumb_img">', html_text)[1:]:
            m_tit = re.search(r'<span class="tit">.*?<a[^>]*>(.*?)</a>', blk, re.S)
            m_per = re.search(r'<span class="date">(.*?)</span>', blk, re.S)
            if not (m_tit and m_per):
                continue
            start, end = parse_period(strip_tags(m_per.group(1)).replace("–", "~"))
            start, end, _fixed = _open_end(start, end, days)
            if not _in_window(start, end, days):
                continue
            m_img = re.search(r'<img src="([^"]+)"', blk)
            m_id = re.search(r'viewNowClient\.nm\?id=(\w+)', blk)
            vid = m_id.group(1) if m_id else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
            events.append(make_event(
                "busanart", vid, "전시", strip_tags(m_tit.group(1)),
                "부산광역시립미술관", "MA-0045", "부산광역시", "", start, end,
                note="상설 전시(상시 관람)" if _fixed else "",
                url="https://art.busan.go.kr/tblTsite07Display/viewNowClient.nm?id=%s" % vid,
                poster=poster_url(_abs_href(urllib.parse.quote(m_img.group(1)) if m_img else "",
                                            "https://art.busan.go.kr")),
                source_label="부산광역시립미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    log("  · 부산광역시립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 13. 부산현대미술관 (HTML, 현재·예정) ────────────────────────
def collect_bmoca(days, verbose=True):
    events, errors, skipped = [], [], 0
    for path in ("exhibition01", "exhibition02"):
        url = "https://www.busan.go.kr/moca/" + path
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("%s 실패: %s" % (path, e))
            continue
        for blk in re.split(r'<li[^>]*>\s*<a href="/moca/%s/' % path, html_text)[1:]:
            m_id = re.match(r"(\d+)", blk)
            m_tit = re.search(r'<strong class="tit">(.*?)</strong>', blk, re.S)
            m_per = re.search(r'<span class="date">(.*?)</span>', blk, re.S)
            if not (m_tit and m_per):
                continue
            start, end = parse_period(strip_tags(m_per.group(1)))
            if not (start and end):            # ‘~ 상설’은 기간을 만들 수 없다
                skipped += 1
                continue
            m_img = re.search(r'<img src="([^"]+)"', blk)
            eid = m_id.group(1) if m_id else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
            events.append(make_event(
                "bmoca", eid, "전시", strip_tags(m_tit.group(1)),
                "부산현대미술관", "MA-0046", "부산광역시", "", start, end,
                url="https://www.busan.go.kr/moca/%s/%s" % (path, eid),
                poster=poster_url(_abs_href(m_img.group(1) if m_img else "",
                                            "https://www.busan.go.kr")),
                source_label="부산현대미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    if skipped:
        log("  · 부산현대미술관: 상설(기간 없음) %d건 제외" % skipped, verbose)
    log("  · 부산현대미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 14. 제주도립미술관 (HTML, 진행·예정) ────────────────────────
def collect_jeju(days, verbose=True):
    events, errors = [], []
    for stat in ("ING", "READY"):
        url = "https://www.jeju.go.kr/jmoa/show/current.htm?stat=%s" % stat
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("stat=%s 실패: %s" % (stat, e))
            continue
        for blk in re.split(r'<div class="list ex col-md-4', html_text)[1:]:
            m_tit = re.search(r'<a[^>]+title="([^"]+)"', blk)
            m_per = re.search(r"(20\d{2}\.\d{1,2}\.\d{1,2})\s*~\s*(20\d{2}\.\d{1,2}\.\d{1,2})",
                              strip_tags(blk))
            if not (m_tit and m_per):
                continue
            start, end = norm_date(m_per.group(1)), norm_date(m_per.group(2))
            m_img = re.search(r"background-image:\s*url\((/files/exhibition/[^)]+)\)", blk)
            m_seq = re.search(r"seq=(\d+)", blk)
            seq = m_seq.group(1) if m_seq else re.sub(r"\W+", "", m_tit.group(1))[:40]
            poster = _abs_href(m_img.group(1).replace("_t.jpg", ".jpg"), "https://www.jeju.go.kr") \
                if m_img else ""
            events.append(make_event(
                "jeju", seq, "전시", strip_tags(m_tit.group(1)),
                "제주도립미술관", "MA-0275", "제주특별자치도", "", start, end,
                url="https://www.jeju.go.kr/jmoa/show/current.htm?act=view&seq=%s" % seq,
                poster=poster_url(poster),
                source_label="제주도립미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    log("  · 제주도립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 15. 대전시립미술관 (HTML, 현재·예정) ────────────────────────
def collect_daejeon(days, verbose=True):
    events, errors = [], []
    for ex_type, menu in (("01", "6082"), ("02", "6084")):
        url = "https://www.daejeon.go.kr/dma/DmaExhibList.do?exType=%s&menuSeq=%s" % (ex_type, menu)
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("exType=%s 실패: %s" % (ex_type, e))
            continue
        for blk in re.split(r'<li>\s*<a href="/dma/DmaExhibView.do', html_text)[1:]:
            m_tit = re.search(r"<strong>(.*?)</strong>", blk, re.S)
            m_per = re.search(r'<span class="info_date">(.*?)</span>', blk, re.S)
            if not (m_tit and m_per):
                continue
            start, end = parse_period(strip_tags(m_per.group(1)))
            if not (start and end):
                continue
            m_img = re.search(r'<img src="([^"]+)"', blk)
            m_seq = re.search(r"exSeq=(\d+)", blk)
            seq = m_seq.group(1) if m_seq else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
            events.append(make_event(
                "daejeon", seq, "전시", strip_tags(m_tit.group(1)),
                "대전시립미술관", "MA-0081", "대전광역시", "", start, end,
                url=("https://www.daejeon.go.kr/dma/DmaExhibView.do?exType=%s&menuSeq=%s&exSeq=%s"
                     % (ex_type, menu, seq)),
                poster=poster_url(_abs_href(m_img.group(1) if m_img else "",
                                            "https://www.daejeon.go.kr")),
                source_label="대전시립미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    log("  · 대전시립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 16. 광주시립미술관 (HTML, 현재·예정) ────────────────────────
def collect_gwangju(days, verbose=True):
    events, errors = [], []
    for ex_tp, page_id in (("N", "artmuse0209000000"), ("F", "artmuse0210000000")):
        url = ("https://gjartmuse.jeonnam-gwangju.go.kr/pj/pjExhibit.php"
               "?pageID=%s&action=list&exhiTp=%s" % (page_id, ex_tp))
        try:
            html_text = fetch(url, encoding="utf-8")
        except Exception as e:                 # noqa: BLE001
            errors.append("exhiTp=%s 실패: %s" % (ex_tp, e))
            continue
        for blk in re.split(r'<li>\s*<a href="/pj/pjExhibit.php', html_text)[1:]:
            m_tit = re.search(r'<span class="title">(.*?)</span>', blk, re.S)
            m_per = re.search(r"기간</span><p>(.*?)</p>", blk, re.S)
            if not (m_tit and m_per):
                continue
            start, end = parse_period(strip_tags(m_per.group(1)))
            if not (start and end):
                continue
            m_place = re.search(r"장소</span><p>(.*?)</p>", blk, re.S)
            m_fee = re.search(r"관람료</span><p>(.*?)</p>", blk, re.S)
            m_img = re.search(r'<img src="([^"]+)"', blk)
            m_seq = re.search(r"eSeq=(\d+)", blk)
            seq = m_seq.group(1) if m_seq else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
            events.append(make_event(
                "gwangju", seq, "전시", strip_tags(m_tit.group(1)),
                "광주시립미술관", "MA-0067", "광주광역시",
                strip_tags(m_place.group(1)) if m_place else "", start, end,
                fee=strip_tags(m_fee.group(1)) if m_fee else "",
                url=("https://gjartmuse.jeonnam-gwangju.go.kr/pj/pjExhibit.php"
                     "?action=view&exhiTp=%s&lang=KOR&eSeq=%s" % (ex_tp, seq)),
                poster=poster_url(_abs_href(m_img.group(1) if m_img else "",
                                            "https://gjartmuse.jeonnam-gwangju.go.kr")),
                source_label="광주시립미술관 공식 홈페이지",
            ))
        time.sleep(0.4)
    log("  · 광주시립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 17. 전북특별자치도립미술관 (HTML, 본관) ─────────────────────
def collect_jeonbuk(days, verbose=True):
    events, errors = [], []
    url = "https://www.jma.go.kr/web/page.php?pcode=AA02"
    try:
        html_text = fetch(url, encoding="utf-8")
    except Exception as e:                     # noqa: BLE001
        return [], ["목록 실패: %s" % e]
    for blk in re.split(r'<li>\s*<a href="https://www.jma.go.kr/web/page.php\?pcode=AA02', html_text)[1:]:
        m_tit = re.search(r'<div class="tit">(.*?)</div>', blk, re.S)
        m_etc = re.search(r'<div class="etc">(.*?)</div>', blk, re.S)
        if not (m_tit and m_etc):
            continue
        etc = strip_tags(m_etc.group(1))
        start, end = parse_period(etc.split("|")[-1])
        if not (start and end):
            continue
        m_img = re.search(r'<img src="([^"]+)"', blk)
        m_code = re.search(r"exhibit_code=(\d+)", blk)
        code = m_code.group(1) if m_code else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
        events.append(make_event(
            "jeonbuk", code, "전시", strip_tags(m_tit.group(1)),
            "전북도립미술관", "MA-0192", "전북특별자치도", etc.split("|")[0].strip(), start, end,
            url="https://www.jma.go.kr/web/page.php?pcode=AA02&exhibit_code=%s" % code,
            poster=poster_url(_abs_href(m_img.group(1) if m_img else "")),
            source_label="전북특별자치도립미술관 공식 홈페이지",
        ))
    log("  · 전북도립미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 18. 대구간송미술관 (HTML, 인증서 체인 보정) ─────────────────
def collect_kansong(days, verbose=True):
    events, errors = [], []
    try:
        html_text = _soft_fetch("https://www.kansong.org/daegu/index.do")
    except Exception as e:                     # noqa: BLE001
        return [], ["목록 실패: %s" % e]
    i = html_text.find("slickwrap exhzone")     # 머리 배너를 빼고 전시 블록만 본다
    seg = html_text[i:] if i > 0 else html_text
    j = seg.find("교육ㆍ프로그램")
    if j > 0:
        seg = seg[:j]
    for blk in re.split(r'<div class="item">', seg)[1:]:
        m_tit = re.search(r'<span class="item_tit">(.*?)</span>', blk, re.S)
        m_per = re.search(r'<span class="date">(.*?)</span>', blk, re.S)
        if not (m_tit and m_per):
            continue
        start, end = parse_period(strip_tags(m_per.group(1)))
        if not (start and end):
            continue
        m_place = re.search(r'<span class="place">(.*?)</span>', blk, re.S)
        m_img = re.search(r'<img src="([^"]+)"', blk)
        m_id = re.search(r"ehi_id=(\w+)", blk)
        ehi = m_id.group(1) if m_id else re.sub(r"\W+", "", strip_tags(m_tit.group(1)))[:40]
        events.append(make_event(
            "kansong", ehi, "전시", strip_tags(m_tit.group(1)),
            "대구간송미술관", "MA-0056", "대구광역시",
            strip_tags(m_place.group(1)) if m_place else "", start, end,
            url=("https://www.kansong.org/daegu/index.do"
                 "?menu_link=/front/ehi/selectViewEhi.do&ehi_id=%s" % ehi),
            poster=poster_url(_abs_href(m_img.group(1) if m_img else "",
                                        "https://www.kansong.org")),
            source_label="대구간송미술관 공식 홈페이지",
        ))
    log("  · 대구간송미술관: %d건" % len(events), verbose)
    return events, errors


# ── 출처 19. 서울 간송미술관(보화각) — 폼 POST 목록 (현재·예정 없으면 0건) ──
def collect_kansong_seoul(days, verbose=True):
    events, errors = [], []
    shell_url = "https://www.kansong.org/seoul/index.do?menu_id=00004404"
    try:
        shell = _soft_fetch(shell_url)
        i = shell.find('id="ehiVO"')
        if i < 0:
            return [], ["#ehiVO 폼을 찾지 못했습니다(사이트 개편 의심)"]
        fs, fe = shell.rfind("<form", 0, i), shell.find("</form>", i)
        data = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', shell[fs:fe]))
        data.update({"menu_link": "/front/ehi/all/ehiListFront.do", "pageIndex": "1",
                     "searchCondition2": "24"})
        html_text = _soft_fetch("https://www.kansong.org/seoul/index.do", data=data,
                                headers={"Content-Type": "application/x-www-form-urlencoded",
                                         "Referer": shell_url})
    except Exception as e:                     # noqa: BLE001
        return [], ["목록 실패: %s" % e]
    for m in re.finditer(r'<span class="tit">(.*?)</span>\s*<span class="desc">(.*?)</span>\s*'
                         r'<span class="date">(.*?)</span>', html_text, re.S):
        title = strip_tags(m.group(1))
        venue = strip_tags(m.group(2)) or "간송미술관"
        start, end = parse_period(strip_tags(m.group(3)))
        if not (start and end):
            continue
        events.append(make_event(
            "kansong-seoul", re.sub(r"\W+", "", title)[:40] + start, "전시", title,
            "간송미술관", "MB-0043", "서울특별시", venue, start, end,
            url=shell_url, source_label="간송미술관(서울 보화각) 공식 홈페이지",
        ))
    log("  · 서울 간송미술관: %d건(현재·예정만 남김)" % len(events), verbose)
    return events, errors


# ── 전시 지역(sido) 보완 ──────────────────────────────────────
# 문화공공데이터광장 전시정보(API_CCA_145)는 AREA가 비어 오는 경우가 많아 지역 버튼
# 검색에서 빠졌다. 기관명·장소·제목의 지역 키워드로 빈칸을 채운다. 긴 이름·구체적인
# 이름을 먼저 보므로 ‘광주시립미술관’이 경기 광주시로 잘못 잡히지 않는다.
SIDO_KEYWORDS = [
    # 시·도 정식 이름
    ("서울특별시", "서울특별시"), ("부산광역시", "부산광역시"), ("대구광역시", "대구광역시"),
    ("인천광역시", "인천광역시"), ("광주광역시", "광주광역시"), ("대전광역시", "대전광역시"),
    ("울산광역시", "울산광역시"), ("세종특별자치시", "세종특별자치시"), ("경기도", "경기도"),
    ("강원특별자치도", "강원특별자치도"), ("강원도", "강원특별자치도"),
    ("충청북도", "충청북도"), ("충청남도", "충청남도"),
    ("전북특별자치도", "전북특별자치도"), ("전라북도", "전북특별자치도"),
    ("전라남도", "전라남도"), ("경상북도", "경상북도"), ("경상남도", "경상남도"),
    ("제주특별자치도", "제주특별자치도"),
    # 기관·랜드마크
    ("국립중앙박물관", "서울특별시"), ("국립민속박물관", "서울특별시"),
    ("국립한글박물관", "서울특별시"), ("대한민국역사박물관", "서울특별시"),
    ("서울공예박물관", "서울특별시"), ("서울역사박물관", "서울특별시"),
    ("국립현대미술관 서울", "서울특별시"), ("국립현대미술관 덕수궁", "서울특별시"),
    ("국립현대미술관 과천", "경기도"), ("국립현대미술관 청주", "충청북도"),
    ("예술의전당", "서울특별시"), ("한가람", "서울특별시"), ("서예박물관", "서울특별시"),
    ("덕수궁", "서울특별시"), ("광화문", "서울특별시"), ("안국", "서울특별시"),
    ("삼청", "서울특별시"), ("종로", "서울특별시"), ("용산", "서울특별시"),
    ("성북", "서울특별시"), ("서초", "서울특별시"), ("잠실", "서울특별시"),
    ("노원", "서울특별시"), ("마포", "서울특별시"), ("여의도", "서울특별시"),
    ("동대문디자인플라자", "서울특별시"), ("DDP", "서울특별시"), ("코엑스", "서울특별시"),
    ("리움", "서울특별시"), ("아모레퍼시픽", "서울특별시"),
    ("아시아문화전당", "광주광역시"), ("국립어린이청소년도서관", "서울특별시"),
    ("한국예술종합학교", "서울특별시"), ("국립박물관문화재단", "서울특별시"),
    ("국립현대미술관", "서울특별시"),
    ("경기도 광주", "경기도"), ("과천", "경기도"), ("성남", "경기도"), ("수원", "경기도"),
    ("고양", "경기도"), ("일산", "경기도"), ("킨텍스", "경기도"), ("용인", "경기도"),
    ("부천", "경기도"), ("안양", "경기도"), ("안산", "경기도"), ("의정부", "경기도"),
    ("남양주", "경기도"), ("하남", "경기도"), ("김포", "경기도"), ("광명", "경기도"),
    ("시흥", "경기도"), ("군포", "경기도"), ("오산", "경기도"), ("이천", "경기도"),
    ("평택", "경기도"), ("파주", "경기도"), ("분당", "경기도"), ("판교", "경기도"),
    ("인천", "인천광역시"), ("송도", "인천광역시"), ("부평", "인천광역시"),
    ("계양", "인천광역시"), ("연수", "인천광역시"),
    ("부산", "부산광역시"), ("해운대", "부산광역시"), ("사하", "부산광역시"),
    ("수영", "부산광역시"), ("금정", "부산광역시"), ("동래", "부산광역시"),
    ("대구", "대구광역시"), ("수성", "대구광역시"), ("달서", "대구광역시"),
    ("광주", "광주광역시"), ("대전", "대전광역시"), ("유성", "대전광역시"),
    ("둔산", "대전광역시"), ("울산", "울산광역시"), ("세종", "세종특별자치시"),
    ("춘천", "강원특별자치도"), ("원주", "강원특별자치도"), ("강릉", "강원특별자치도"),
    ("속초", "강원특별자치도"), ("평창", "강원특별자치도"), ("양양", "강원특별자치도"),
    ("동해", "강원특별자치도"), ("삼척", "강원특별자치도"), ("인제", "강원특별자치도"),
    ("홍천", "강원특별자치도"), ("횡성", "강원특별자치도"), ("태백", "강원특별자치도"),
    ("정선", "강원특별자치도"), ("철원", "강원특별자치도"), ("화천", "강원특별자치도"),
    ("양구", "강원특별자치도"), ("영월", "강원특별자치도"),
    ("청주", "충청북도"), ("충주", "충청북도"), ("제천", "충청북도"), ("단양", "충청북도"),
    ("음성", "충청북도"), ("진천", "충청북도"), ("옥천", "충청북도"), ("영동", "충청북도"),
    ("보은", "충청북도"), ("괴산", "충청북도"), ("증평", "충청북도"),
    ("천안", "충청남도"), ("공주", "충청남도"), ("아산", "충청남도"), ("서산", "충청남도"),
    ("논산", "충청남도"), ("부여", "충청남도"), ("당진", "충청남도"), ("금산", "충청남도"),
    ("보령", "충청남도"), ("서천", "충청남도"), ("청양", "충청남도"), ("홍성", "충청남도"),
    ("예산", "충청남도"), ("태안", "충청남도"),
    ("전주", "전북특별자치도"), ("익산", "전북특별자치도"), ("군산", "전북특별자치도"),
    ("정읍", "전북특별자치도"), ("남원", "전북특별자치도"), ("김제", "전북특별자치도"),
    ("완주", "전북특별자치도"), ("부안", "전북특별자치도"), ("고창", "전북특별자치도"),
    ("순창", "전북특별자치도"), ("임실", "전북특별자치도"), ("장수", "전북특별자치도"),
    ("무주", "전북특별자치도"), ("진안", "전북특별자치도"),
    ("목포", "전라남도"), ("여수", "전라남도"), ("순천", "전라남도"), ("나주", "전라남도"),
    ("광양", "전라남도"), ("담양", "전라남도"), ("곡성", "전라남도"), ("구례", "전라남도"),
    ("고흥", "전라남도"), ("보성", "전라남도"), ("화순", "전라남도"), ("장흥", "전라남도"),
    ("강진", "전라남도"), ("해남", "전라남도"), ("영암", "전라남도"), ("무안", "전라남도"),
    ("함평", "전라남도"), ("영광", "전라남도"), ("장성", "전라남도"), ("완도", "전라남도"),
    ("진도", "전라남도"), ("신안", "전라남도"),
    ("경주", "경상북도"), ("포항", "경상북도"), ("안동", "경상북도"), ("구미", "경상북도"),
    ("김천", "경상북도"), ("영주", "경상북도"), ("영천", "경상북도"), ("상주", "경상북도"),
    ("문경", "경상북도"), ("경산", "경상북도"), ("청도", "경상북도"), ("고령", "경상북도"),
    ("성주", "경상북도"), ("봉화", "경상북도"), ("울진", "경상북도"), ("예천", "경상북도"),
    ("창원", "경상남도"), ("진주", "경상남도"), ("김해", "경상남도"), ("양산", "경상남도"),
    ("거제", "경상남도"), ("통영", "경상남도"), ("사천", "경상남도"), ("밀양", "경상남도"),
    ("함안", "경상남도"), ("거창", "경상남도"), ("합천", "경상남도"), ("창녕", "경상남도"),
    ("남해", "경상남도"), ("하동", "경상남도"), ("산청", "경상남도"), ("함양", "경상남도"),
    ("의령", "경상남도"),
    ("제주", "제주특별자치도"), ("서귀포", "제주특별자치도"),
    # 영어 표기(국립한글박물관이 장소를 영어로 주는 경우)
    ("Seoul", "서울특별시"), ("Busan", "부산광역시"), ("Incheon", "인천광역시"),
    ("Gwangju", "광주광역시"), ("Daegu", "대구광역시"), ("Daejeon", "대전광역시"),
    ("Jeju", "제주특별자치도"), ("Gyeonggi", "경기도"),
]


def infer_sido(venue_name, place="", title=""):
    """기관명 → 장소 → 제목 순서로 지역 키워드를 찾아 시·도 정식 이름을 돌려준다."""
    foreign = re.compile(r"\[(?:일본|중국|대만|홍콩|미국|프랑스|독일|영국|이탈리아|스페인|호주|캐나다|"
                         r"러시아|싱가포르|태국|베트남|인도네시아|필리핀|말레이시아|오스트리아|네덜란드|"
                         r"벨기에|스위스|스웨덴|노르웨이|덴마크|핀란드|폴란드|체코|헝가리|터키|이집트|브라질|"
                         r"멕시코|아르헨티나|뉴질랜드|아랍에미리트|카타르|몽골|인도)")
    for text in (venue_name, place, title):
        t = str(text or "")
        if not t:
            continue
        if foreign.search(t):
            return "해외"
        for kw, sido in VENUE_SIDO.items():        # 표에 있는 기관 이름이 먼저
            i = t.find(kw) if kw else -1
            if i < 0:
                continue
            if i and _other_place_in(t[:i]):
                continue                           # ‘천안예술의전당’은 서울 예술의전당이 아니다
            return sido
        for kw, sido in SIDO_KEYWORDS:
            i = t.find(kw) if kw else -1
            if i < 0:
                continue
            if i and _other_place_in(t[:i]):
                continue                           # 앞에 다른 지역 이름이 있으면 그 이름부터 본다
            return sido
    return ""


def fill_sido(events):
    """sido가 빈 전시·공연을 기관명·장소 키워드로 채우고, 단축형(서울·경기…)은
    정식 이름(서울특별시·경기도…)으로 맞춘다. (남은 빈칸, 바꿔 쓴 값)을 돌려준다."""
    short = {"서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시",
             "인천": "인천광역시", "광주": "전남광주통합특별시", "대전": "대전광역시",
             "울산": "울산광역시", "세종": "세종특별자치시", "경기": "경기도",
             "광주광역시": "전남광주통합특별시", "전남": "전남광주통합특별시",
             "전라남도": "전남광주통합특별시", "전남광주": "전남광주통합특별시",
             "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도",
             "전북": "전북특별자치도", "전라북도": "전북특별자치도", "경북": "경상북도",
             "경남": "경상남도", "제주": "제주특별자치도"}
    left = fixed = 0
    for e in events:
        cur = (e.get("sido") or "").strip()
        if cur:
            full = short.get(cur)
            if full:
                e["sido"] = full
                fixed += 1
            continue
        sido = infer_sido(e.get("venue_name"), e.get("place"), e.get("title"))
        if sido:
            e["sido"] = sido
        else:
            left += 1
    return left, fixed


def _plain_text(s):
    """XML로 받은 평문 필드: 두 번 인코딩된 엔티티를 풀고 공백만 정리한다.
    (제목의 ‘<오백에 삼십>’ 같은 궁샬호는 태그가 아니므로 지우지 않는다.)"""
    t = html.unescape(html.unescape(str(s or "")))
    return re.sub(r"\s+", " ", t).strip()


def _ymd(s):
    """'20261210' → '2026-12-10'"""
    d = re.sub(r"\D", "", str(s or ""))
    if len(d) != 8:
        return None
    return norm_date("%s-%s-%s" % (d[:4], d[4:6], d[6:]))


# ── 출처 20. 공공데이터포털 ‘한눈에 보는 문화정보’ (DATA_GO_KR_API_KEY) ──
#  경남도립미술관·지자체·문화재단처럼 개별 홈페이지에서 긁기 어려운 곳의 전시·공연이
#  올라온다. 목록(period2)만으로는 상세 링크·요금이 없어 detail2를 항목별로 한 번 더
#  읽는다(1건 약 0.5초). 그래서 전시를 먼저 채우고 정해진 시간 안에서만 상세를 본다.
CULTUREINFO_URL = "https://apis.data.go.kr/B553457/cultureinfo/period2"
CULTUREINFO_DETAIL_URL = "https://apis.data.go.kr/B553457/cultureinfo/detail2"
CULTUREINFO_ROWS = 500
CULTUREINFO_PAGES = 20
CULTUREINFO_DETAIL_BUDGET = 150          # 상세(detail2) 조회에 쓸 수 있는 초
CULTUREINFO_SIDO = {
    "서울": "서울특별시", "서울시": "서울특별시", "부산": "부산광역시", "대구": "대구광역시",
    "인천": "인천광역시", "광주": "전남광주통합특별시", "대전": "대전광역시", "울산": "울산광역시",
    "세종": "세종특별자치시", "경기": "경기도", "강원": "강원특별자치도",
    "충북": "충청북도", "충남": "충청남도", "전북": "전북특별자치도",
    "전북특별자치도": "전북특별자치도", "전남": "전남광주통합특별시", "전남광주통합": "전남광주통합특별시",
    "전라남도": "전남광주통합특별시", "광주광역시": "전남광주통합특별시",
    "경북": "경상북도", "경남": "경상남도", "제주": "제주특별자치도",
}


def collect_cultureinfo(days, verbose=True):
    key = os.environ.get("DATA_GO_KR_API_KEY", "").strip()
    if not key:
        return None, ("DATA_GO_KR_API_KEY 없음 — 건너뜀(공공데이터포털 15138937 활용신청 후 "
                      ".env에 DATA_GO_KR_API_KEY=... 로 넣으면 자동 수집)")
    today, last = _window(days)
    events, errors = [], []
    raw_items, total = [], 0
    for page in range(1, CULTUREINFO_PAGES + 1):
        q = urllib.parse.urlencode({"serviceKey": key, "PageNo": page,
                                    "numOfrows": CULTUREINFO_ROWS,
                                    "from": today.strftime("%Y%m%d"),
                                    "to": last.strftime("%Y%m%d"), "keyword": ""}, safe="%")
        try:
            raw = fetch(CULTUREINFO_URL + "?" + q, encoding="utf-8", retries=1)
            root = ET.fromstring(raw)
        except Exception as e:                 # noqa: BLE001
            errors.append("%s쪽 실패: %s" % (page, e))
            break
        code = (root.findtext(".//resultCode") or "").strip()
        if code and code != "00":
            errors.append("오류 %s %s" % (code, (root.findtext(".//resultMsg") or "").strip()))
            break
        total = _to_int(root.findtext(".//totalCount"))
        page_items = list(root.iter("item"))
        if not page_items:
            break
        raw_items.extend(page_items)
        if total and page * CULTUREINFO_ROWS >= total:
            break
        time.sleep(0.3)

    skipped = {}
    for it in raw_items:
        svc = (it.findtext("serviceName") or "").strip()
        if svc not in ("전시", "공연"):
            skipped[svc or "분류없음"] = skipped.get(svc or "분류없음", 0) + 1
            continue
        title = _plain_text(it.findtext("title"))
        start, end = _ymd(it.findtext("startDate")), _ymd(it.findtext("endDate"))
        if not (title and start and end):
            continue
        venue = _plain_text(it.findtext("place"))
        area = (it.findtext("area") or "").strip()
        realm = _plain_text(it.findtext("realmName"))
        seq = (it.findtext("seq") or "").strip() or re.sub(r"\W+", "", title)[:40] + start
        gx = (it.findtext("gpsX") or "").strip()
        gy = (it.findtext("gpsY") or "").strip()
        extra = {}
        if gx and gy:
            extra["gps_x"], extra["gps_y"] = gx, gy
        events.append(make_event(
            "cultureinfo", seq, "전시" if svc == "전시" else "공연", title, venue,
            _facility_of(venue), CULTUREINFO_SIDO.get(area, area), "", start, end,
            note=realm, poster=poster_url(_plain_text(it.findtext("thumbnail"))),
            extra=extra or None, source_label="공공데이터포털 한눈에 보는 문화정보",
        ))

    # 상세(detail2)로 요금·공식 링크·주소 보강 — 전시를 먼저.
    events.sort(key=lambda e: 0 if e["kind"] == "전시" else 1)
    deadline = time.time() + CULTUREINFO_DETAIL_BUDGET
    filled = 0
    for e in events:
        if time.time() > deadline:
            break
        seq = e["id"].split(":", 1)[1]
        q = urllib.parse.urlencode({"serviceKey": key, "seq": seq}, safe="%")
        try:
            node = ET.fromstring(fetch(CULTUREINFO_DETAIL_URL + "?" + q, encoding="utf-8", retries=1))
        except Exception:                      # noqa: BLE001 (상세는 있으면 좋은 정도)
            continue
        item = next(node.iter("item"), None)
        if item is None:
            continue
        price = _plain_text(item.findtext("price"))
        link = _plain_text(item.findtext("url")) or _plain_text(item.findtext("placeUrl"))
        img = _plain_text(item.findtext("imgUrl"))
        addr = _plain_text(item.findtext("placeAddr"))
        if price:
            e["fee"] = norm_fee(price)
        if link.startswith("https://"):
            e["url"] = link
        elif link.startswith("http://"):
            e["url"] = "https://" + link[7:]
        if img and not e.get("poster"):
            e["poster"] = poster_url(img)
        if addr:
            e["addr"] = addr
        filled += 1
    if skipped:
        log("  · 한눈에 보는 문화정보: 분야 밖 제외 " +
            ", ".join("%s %d" % (k, v) for k, v in sorted(skipped.items())), verbose)
    if len(events) > filled:
        log("  · 한눈에 보는 문화정보: 상세 미조회 %d건(시간 한도) — 목록 정보만 실음"
            % (len(events) - filled), verbose)
    log("  · 한눈에 보는 문화정보: %d건(목록 %d / 상세 %d)" % (len(events), len(raw_items), filled), verbose)
    return events, errors


# ── 출처 21. 서울 열린데이터광장 ‘서울시 문화행사 정보’ (SEOUL_API_KEY) ──
#  서울시·자치구·등록 사립 갤러리의 전시와 공연이 한꺼번에 온다.
#  주의: 이 서비스는 8088 포트를 쓴다. 일부 개발 환경은 이 포트를 막아 두므로,
#        연결이 안 되면 경고만 남기고 나머지 출처 수집을 계속한다(GitHub Actions에서는 열려 있다).
SEOUL_URL = "http://openapi.seoul.go.kr:8088/%s/json/culturalEventInfo/%d/%d/"
SEOUL_ROWS = 1000
SEOUL_MAX_ROWS = 6000
SEOUL_EXHIBIT = ("전시/미술", "전시")
SEOUL_PERFORM = ("콘서트", "클래식", "연극", "뮤지컬/오페라", "뮤지컬", "오페라", "국악", "무용", "영화")


def _seoul_date(s):
    m = re.search(r"(20\d{2})[.\-/년]\s*(\d{1,2})[.\-/월]\s*(\d{1,2})", str(s or ""))
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def collect_seoul(days, verbose=True):
    key = os.environ.get("SEOUL_API_KEY", "").strip()
    if not key:
        return None, ("SEOUL_API_KEY 없음 — 건너뜀(서울 열린데이터광장 OA-15486 인증키를 "
                      ".env에 SEOUL_API_KEY=... 로 넣으면 자동 수집)")
    rows, errors, total = [], [], None
    first = 1
    while first <= SEOUL_MAX_ROWS:
        url = SEOUL_URL % (urllib.parse.quote(key, safe=""), first, first + SEOUL_ROWS - 1)
        try:
            data = json.loads(fetch(url, encoding="utf-8", timeout=15, retries=0))
        except Exception as e:                 # noqa: BLE001 (8088 차단 포함)
            msg = str(e)
            if "Connection refused" in msg or "timed out" in msg or "Errno 111" in msg:
                msg = ("8088 포트 접속 차단 — 이 환경에서는 받을 수 없고, 8088이 열린 "
                       "GitHub Actions에서 자동 수집됩니다")
            errors.append("호출 실패(%d~%d): %s" % (first, first + SEOUL_ROWS - 1, msg))
            break
        body = data.get("culturalEventInfo") if isinstance(data, dict) else None
        if not isinstance(body, dict):
            res = (data.get("RESULT") or {}) if isinstance(data, dict) else {}
            errors.append("응답 형식 오류: %s" % ((res.get("MESSAGE") or str(data))[:160]))
            break
        page_rows = body.get("row") or []
        if isinstance(page_rows, dict):
            page_rows = [page_rows]
        total = _to_int(body.get("list_total_count") or total)
        rows.extend(page_rows)
        if not page_rows or (total and first + SEOUL_ROWS > total):
            break
        first += SEOUL_ROWS

    events, skipped = [], {}
    for r in rows:
        code = _plain_text(r.get("CODENAME"))
        if code in SEOUL_EXHIBIT:
            kind = "전시"
        elif code in SEOUL_PERFORM:
            kind = "공연"
        else:                                  # 축제·교육/체험·기타는 전시·공연이 아니다
            skipped[code or "분류없음"] = skipped.get(code or "분류없음", 0) + 1
            continue
        title = _plain_text(r.get("TITLE"))
        start, end = parse_period(_plain_text(r.get("DATE")))
        if not start:
            start = _seoul_date(r.get("STRTDATE"))
            end = _seoul_date(r.get("END_DATE")) or start
        if not (title and start and end):
            continue
        venue = _plain_text(r.get("PLACE"))
        gu = _plain_text(r.get("GUNAME"))
        fee = _plain_text(r.get("USE_FEE"))
        if not fee and _plain_text(r.get("IS_FREE")) == "무료":
            fee = "무료"
        link = _plain_text(r.get("ORG_LINK")) or _plain_text(r.get("HMPG_ADDR"))
        extra = {}
        lat, lon = _plain_text(r.get("LAT")), _plain_text(r.get("LOT"))
        if lat and lon:
            extra["gps_x"], extra["gps_y"] = lon, lat
        events.append(make_event(
            "seoul", re.sub(r"\W+", "", title)[:40] + start, kind, title, venue,
            _facility_of(venue), "서울특별시", gu, start, end, fee=fee, url=link,
            note=code, poster=poster_url(_plain_text(r.get("MAIN_IMG"))),
            extra=extra or None, source_label="서울 열린데이터광장 문화행사 정보",
        ))
    if skipped:
        log("  · 서울 문화행사: 분야 밖 제외 " +
            ", ".join("%s %d" % (k, v) for k, v in sorted(skipped.items())), verbose)
    log("  · 서울 문화행사: %d건(목록 %d건 / 전체 %s건)"
        % (len(events), len(rows), total if total is not None else "?"), verbose)
    return events, errors


SOURCES = [
    # 공식 홈페이지(기관이 직접 올린 기록)를 먼저 받아, 같은 전시가 API에도 있을 때
    # 공식 기록이 남고 API 쪽 빈 칸만 채워지게 한다.
    ("mmca", "국립현대미술관", "https://www.mmca.go.kr/exhibitions/progressList.do", collect_mmca),
    ("nmk", "국립중앙박물관", "https://www.museum.go.kr/MUSEUM/contents/M0202010000.do?menuId=current", collect_nmk),
    ("acc", "국립아시아문화전당", "https://www.acc.go.kr/main/exhibition.do?PID=0202", collect_acc),
    ("sejong", "세종문화회관", "https://www.sejongpac.or.kr/portal/performance/performance/performList.do?menuNo=200320", collect_sejong),
    # ── 2026-12-10 추가: 시·도립·사립 미술관 12곳(+서울 간송) ──────────
    ("sema", "서울시립미술관", "https://sema.seoul.go.kr/kr/whatson/landing", collect_sema),
    ("sac", "예술의전당", "https://www.sac.or.kr/site/main/show/show_list", collect_sac),
    ("leeum", "리움미술관", "https://www.leeumhoam.org/leeum/exhibition", collect_leeum),
    ("apma", "아모레퍼시픽미술관", "https://apma.amorepacific.com/contents/exhibition/index.do", collect_apma),
    ("daegu", "대구미술관", "https://www.daeguartmuseum.or.kr/", collect_daegu),
    ("busanart", "부산광역시립미술관", "https://art.busan.go.kr/", collect_busanart),
    ("bmoca", "부산현대미술관", "https://www.busan.go.kr/moca/exhibition01", collect_bmoca),
    ("jeju", "제주도립미술관", "https://www.jeju.go.kr/jmoa/", collect_jeju),
    ("daejeon", "대전시립미술관", "https://www.daejeon.go.kr/dma/", collect_daejeon),
    ("gwangju", "광주시립미술관", "https://gjartmuse.jeonnam-gwangju.go.kr/", collect_gwangju),
    ("jeonbuk", "전북도립미술관", "https://www.jma.go.kr/web/page.php?pcode=AA02", collect_jeonbuk),
    ("kansong", "대구간송미술관", "https://www.kansong.org/daegu/index.do", collect_kansong),
    ("kansong-seoul", "간송미술관(서울)", "https://www.kansong.org/seoul/index.do", collect_kansong_seoul),
    # ── 인증키 불필요 공개 JSON (2026-12-12 추가, scripts/fetch_extra_museums.py) ──
    #   호암미술관·대림미술관/디뮤지엄/D PUBLIC PROJECT·뮤지엄산.
    #   아래 정부 공공 API보다 **먼저** 둔다 — 같은 전시가 API에도 있을 때 기관 공식 기록이
    #   남고 API 쪽 빈 칸만 채워지게 하기 위해서다(위 공식 홈페이지 출처와 같은 이유).
    # ── 2026-12-17 추가: 국공립·대학박물관 14곳(scripts/fetch_extra_museums_tier3.py) ──
    #   서울공예·울산·독립기념관 + 대학박물관 11곳. 2순위와 같은 이유로 정부 공공 API보다 앞에 둔다.
] + _EXTRA_SOURCES + _TIER2_SOURCES + _TIER3_SOURCES + [
    # ── 정부 공공 API ────────────────────────────
    ("kopis", "KOPIS 공연예술통합전산망", "http://www.kopis.or.kr/", collect_kopis),
    ("culture", "문화공공데이터광장 전시정보", "https://www.culture.go.kr/data/", collect_culture),
    ("cultureinfo", "공공데이터포털 한눈에 보는 문화정보",
     "https://www.data.go.kr/data/15138937/openapi.do", collect_cultureinfo),
    ("seoul", "서울 열린데이터광장 문화행사 정보",
     "https://data.seoul.go.kr/dataList/OA-15486/S/1/datasetView.do", collect_seoul),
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


def _venue_like(a, b):
    """기관 이름이 사실상 같은 곳인가: 'JTN아트홀' ↔ 'JTN 아트홀(구. 대학로예술마당)'처럼
    한쪽 이름이 다른 쪽에 그대로 들어 있으면 같은 곳으로 본다."""
    x, y = _dup_title(a), _dup_title(b)
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    return len(short) >= 4 and short in long_


def _title_full(t):
    """비교용 제목: 괄호·괄샬호를 지우지 않고 글자·숫자만 남긴다.
    《…》 안이 실제 작품명인 기록이 많아, 지우면 서로 다른 전시가 빈 문자열로 같아진다."""
    return re.sub(r"[^0-9a-z가-힣]+", "", str(t or "").lower())


def _title_close(a, b):
    """같은 기관·같은 기간의 두 전시·공연이 같은 것인지 제목으로 판단한다.
    ‘제26회 이인성미술상 수상자/수상자전’, ‘2026 어미홀 프로젝트 《…》/《…》’처럼
    앞뒤 수식어만 다른 제목을 묶기 위한 것이다(비슷한 이름의 다른 프로그램을 묶지 않도록 기준은 높게)."""
    x, y = _title_full(a), _title_full(b)
    if not x or not y:
        return False
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if short in long_:
        extra = long_.replace(short, "", 1)
        # ‘뮤지컬 …’, ‘연극 <…>’, ‘서울시뮤지컬단, …’처럼 종류·단체 이름만 앞뒤에 붙은 경우.
        # 단 ‘… 플러스’·‘… 시즌2’처럼 다른 프로그램을 가리키는 말이 붙으면 묶지 않는다.
        if len(short) >= 6 and len(extra) <= 12 and not re.search(
                r"[0-9]|플러스|plus|시즌|season|앙코르|encore|2부|part", extra):
            return True
        if len(short) >= 10:
            return True
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.88


def _facility_key(e):
    """중복 비교용 시설 키. 예스트의전당처럼 한 기관이 전시장을 여러 개 가진 경우
    전시장(한가람·디자인·서예)이 달라도 같은 기관 하나로 묶는다."""
    fid = e.get("facility_id")
    if fid:
        return FACILITY_GROUP.get(fid, fid)
    return _dup_title(e.get("venue_name"))


def _dup_title_key(t):
    """중복 판정용 제목 키. 제목이 《…》 안에만 있으면 _dup_title이 빈 문자열을 돌려줘
    서로 다른 전시가 한 건으로 묶일 수 있으므로, 그때는 괄호 안까지 살린 글자를 쓴다."""
    v = _dup_title(t)
    return v or _title_full(t)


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
    seen, twin, tok, loose, fam, pidx, out = {}, {}, {}, {}, {}, {}, []
    for e in events:
        key = e["id"]
        sig = (_dup_title_key(e.get("title")), e.get("start_date"), e.get("end_date"),
               _facility_key(e))
        tsig = (_dup_tokens(e.get("title")), e.get("start_date"), e.get("end_date"), e.get("facility_id"))
        lkey = (_dup_title_key(e.get("title")), e.get("start_date"), e.get("end_date"))
        fkey = (_facility_key(e), e.get("start_date"), e.get("end_date"), e.get("kind"))
        old = seen.get(key) or twin.get(sig) or (tok.get(tsig) if tsig[3] else None)
        if old is None:
            # 20번 출처(한눈에 보는 문화정보)는 다른 출처와 기관 이름 표기가 조금씩 다르다
            # (예: KOPIS ‘JTN 아트홀(구. 대학로예술마당)’ / 문화정보 ‘JTN아트홀’).
            # 제목·기간이 같고 기관 이름이 사실상 같으면 한 건으로 묶어 빈 칸만 보탠다.
            ci = e.get("source") == "cultureinfo"
            for cand in loose.get(lkey, []):
                if ci == (cand.get("source") == "cultureinfo"):
                    continue
                if _venue_like(e.get("venue_name"), cand.get("venue_name")) or \
                        (e.get("facility_id") and e.get("facility_id") == cand.get("facility_id")):
                    old = cand
                    break
        if old is None:
            # 같은 기관·같은 기간에 제목만 살짝 다른 기록(출처마다 다른 표기)도 하나로 묶는다.
            for cand in fam.get(fkey, []):
                if _title_close(e.get("title"), cand.get("title")):
                    old = cand
                    break
        soft = False
        if old is None:
            # 제목은 같고 기간만 한쪽이 다른 쪽을 품는 기록(출처마다 종료일이 며칠 다른 경우)은
            # 날짜는 그대로 두고 빈 칸만 보탠다.
            pkey = (_title_full(e.get("title")), _facility_key(e), e.get("kind"))
            for cand in pidx.get(pkey, []):
                if not (cand.get("start_date") and e.get("start_date")):
                    continue
                if (cand["start_date"] <= e["start_date"] and cand["end_date"] >= e["end_date"]) or \
                   (e["start_date"] <= cand["start_date"] and e["end_date"] >= cand["end_date"]):
                    old = cand
                    soft = True
                    break
        if old is not None:
            if soft:
                for k, v in e.items():
                    if v not in ("", None) and k not in KEEP and not old.get(k):
                        old[k] = v
            else:
                old.update({k: v for k, v in e.items() if v not in ("", None) and k not in KEEP})
            seen[key] = old
            continue
        seen[key] = e
        twin[sig] = e
        loose.setdefault(lkey, []).append(e)
        fam.setdefault(fkey, []).append(e)
        pidx.setdefault((_title_full(e.get("title")), _facility_key(e), e.get("kind")), []).append(e)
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
    ap.add_argument("--only", default="",
                    help="쉼표로 출처 지정 (mmca,nmk,acc,sejong,kopis,culture,"
                         "sema,sac,leeum,apma,daegu,busanart,bmoca,jeju,daejeon,gwangju,jeonbuk,"
                         "kansong,kansong-seoul,hoam,daelim,museumsan,"
                         "ilmin,artsonje,arko,mow,aviation,nfm,soma,njp,gmoma,whanki)")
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
    run_start = time.time()
    print("《전국 전시·공연 찾기》 캐시 생성 — %s" % started)

    all_events, status, failures = [], [], []
    failed_calls = []                          # 2차 수집 대상(실패한 출처)
    for sid, name, url, fn in SOURCES:
        if only and sid not in only:
            # --only로 일부만 받을 때는 나머지 출처의 직전 수집분과 그 상태 기록을 그대로 살린다.
            kept = prev_by_source.get(sid, [])
            if kept:
                all_events.extend(kept)
                prev_status = {s.get("id"): s for s in ((prev or {}).get("sources") or [])}
                st = dict(prev_status.get(sid) or {"id": sid, "name": name, "url": url,
                                                   "status": "kept", "count": len(kept),
                                                   "message": "이번 수집 대상이 아니어서 직전 수집분 유지",
                                                   "fetched_at": None})
                st.setdefault("elapsed_s", 0.0)
                status.append(st)
            continue
        print("[%s] %s" % (sid, name))
        t0 = time.time()
        prev_list = prev_by_source.get(sid, [])
        prev_n = len(prev_list)
        try:
            events, errors = fn(args.days, args.verbose)
            if events is None:                 # 키 없음 → 이전 수집분 유지
                status.append({"id": sid, "name": name, "url": url, "status": "skipped",
                               "count": len(prev_list), "message": str(errors),
                               "fetched_at": None, "elapsed_s": round(time.time() - t0, 1)})
                all_events.extend(prev_list)
                continue
            if not events and errors:          # 전부 실패 → 이전 수집분 유지
                raise RuntimeError("; ".join(errors)[:300])
            # 예외 없이 0건 — 사이트 개편·차단 응답(빈 목록)인 경우가 많다. 직전 수집분을 살린다.
            if prev_n >= KEEP_PREV_MIN and not events:
                raise RuntimeError("0건 — 직전 수집분 %d건을 그대로 유지" % prev_n)
            # 직전보다 절반 넘게 줄어도 부분 실패로 본다 — 직전분과 합쳐 아무것도 잃지 않는다.
            if prev_n >= KEEP_PREV_MIN and len(events) * 2 < prev_n:
                print("  · 신규 %d건이 직전 %d건의 절반 미만 — 직전 수집분과 합칩니다"
                      % (len(events), prev_n))
                all_events.extend(prev_list)
                all_events.extend(events)
                kept_msg = "신규 %d건(직전 %d건) — 줄어 직전 수집분과 합침" % (len(events), prev_n)
                status.append({"id": sid, "name": name, "url": url, "status": "ok",
                               "count": len(events) + prev_n,
                               "message": "; ".join([m for m in ["; ".join(errors), kept_msg] if m])[:300],
                               "fetched_at": now_iso(), "elapsed_s": round(time.time() - t0, 1)})
                continue
            all_events.extend(events)
            status.append({"id": sid, "name": name, "url": url, "status": "ok" if events else "empty",
                           "count": len(events), "message": "; ".join(errors)[:300],
                           "fetched_at": now_iso(), "elapsed_s": round(time.time() - t0, 1)})
        except Exception as e:                 # noqa: BLE001
            failures.append((sid, str(e)))
            print("  ! 실패: %s" % e)
            all_events.extend(prev_list)
            status.append({"id": sid, "name": name, "url": url, "status": "failed",
                           "count": len(prev_list), "message": str(e)[:300],
                           "fetched_at": None, "elapsed_s": round(time.time() - t0, 1)})
            failed_calls.append((sid, name, url, fn))     # 2차에서 한 번 더 시도

    # ── 2차 수집 (2026-12-14 추가) ────────────────────────────────
    #  1차에서 실패한 출처만 모아, 조금 쉬었다가 한 번 더 시도한다.
    #  하루 한 번 도는 자동 갱신에서 '그 순간 막힌 사이트'를 그대로 잃지 않게 하는 장치다.
    #  · 한 출처가 조금 늦게 받아도 전체는 그대로 돌아간다(1차 15분 + 2차 최대 10분).
    #  · 2차에서 받으면 상태를 'ok'로 바꾸고, 1차에 유지했던 직전 수집분은 새 결과로 교체한다.
    retry_report = None
    if failed_calls and SECOND_PASS and not only and (time.time() - run_start) < 2400:
        names = ", ".join(sid for sid, _, _, _ in failed_calls)
        print("\n↻ 1차 실패 %d곳(%s) — %.0f초 뒤 2차 수집" % (len(failed_calls), names, SECOND_PASS_WAIT))
        time.sleep(SECOND_PASS_WAIT)
        reset_host_guard()
        retry_report = {"retried": [], "recovered": [], "failed": []}
        for sid, name, url, fn in failed_calls:
            t0 = time.time()
            print("[%s] %s (2차)" % (sid, name))
            try:
                events, errors = fn(args.days, args.verbose)
                if events is None or (not events and errors):
                    raise RuntimeError("; ".join(errors or ["0건"])[:300])
            except Exception as e:             # noqa: BLE001
                print("  ! 2차도 실패: %s" % e)
                retry_report["failed"].append(sid)
                continue
            all_events = [e for e in all_events if e.get("source") != sid]
            all_events.extend(events)
            i = next((k for k, s in enumerate(status) if s.get("id") == sid), None)
            new = {"id": sid, "name": name, "url": url, "status": "ok" if events else "empty",
                   "count": len(events),
                   "message": "; ".join(["2차 수집 성공"] + list(errors))[:300],
                   "fetched_at": now_iso(), "elapsed_s": round(time.time() - t0, 1)}
            if i is None:
                status.append(new)
            else:
                status[i] = new
            retry_report["retried"].append(sid)
            retry_report["recovered"].append(sid)
            failures[:] = [f for f in failures if f[0] != sid]
        print("↻ 2차 결과: 회복 %d곳(%s) · 실패 %d곳"
              % (len(retry_report["recovered"]), ", ".join(retry_report["recovered"]) or "없음",
                 len(retry_report["failed"])))

    # ── 지방 국립박물관 13곳 보정 — dedupe() **앞**에 둔다 (2026-12-12 추가) ────────
    #  ① `(가제)` 제목과 정식 제목이 따로 들어온 사본 8~10쌍 병합
    #  ② 공식 홈페이지로 확인한 날짜 보정(부여 「상설전시실 재개관」, 익산 「제석사…」) · start>end 정규화
    #  원본 중복을 먼저 정리하면 dedupe()는 출처 간(kopis ↔ cultureinfo 등) 병합에 집중할 수 있고,
    #  dedupe()가 (가제) 사본을 다른 출처 중복으로 오인해 먼저 지우는 일도 막는다.
    #  실패해도 수집은 계속된다(그때는 dedupe()·culture_normalize만 적용).
    national_fix = None
    if fix_national_museum_events is None:
        print("::warning::dedup_national_museums.py가 없어 국립박물관 보정을 건너뜁니다")
    else:
        try:
            all_events, nreport = fix_national_museum_events(all_events, apply_supplements=False)
            nc = nreport["counts"]
            national_fix = nc
            print("국립박물관 보정: %d건 → %d건 (국립박물관 %d → %d건 · 병합 %d쌍 · 장소 %d · 제목 %d · 날짜 %d)"
                  % (nc["input"], nc["output"], nc["national_museum_rows_in"],
                     nc["national_museum_rows_out"], nc["merged_pairs"], nc["venue_fixed"],
                     nc["title_fixed"], nc["date_fixed"]))
            # 건별 내역은 20줄까지만 찍는다 — 새로 수집하면 API 이력 전체가 들어와 병합이 수백 쌍이 된다.
            shown = 0
            for a in nreport["actions"]:
                if a["type"] == "merge":
                    if shown >= 20:
                        continue
                    shown += 1
                    print("  · 병합 %s: %s ← %s" % (a["venue"], a["kept"].get("title"),
                                                  a["dropped"].get("title")))
                elif a["type"] in ("title_fixed", "date_fixed"):
                    print("  · %s %s: %s → %s" % ("제목" if a["type"] == "title_fixed" else "날짜",
                                                a.get("venue"), a.get("before"), a.get("after")))
            if nc["merged_pairs"] > 20:
                print("  · 병합 내역은 20쌍까지만 표시(%d쌍 중)" % nc["merged_pairs"])
        except Exception as e:                 # noqa: BLE001 — 보정 실패로 수집 전체를 멈추지 않는다
            print("::warning::국립박물관 보정을 건너뜁니다: %s" % e)

    # ── 2순위 전시관 중복 정리 — dedupe() **앞**에 둔다 (2026-12-12 추가) ────────────
    #  일민·아트선재·아르코·세계문자·항공·민속·소마·백남준·경기도·환기의 공식 기록이
    #  열린데이터·문화정보 API의 같은 전시와 겹치면(dedupe()는 id·제목이 같을 때만 합친다),
    #  공식 기록을 남기고 API 사본의 빈 칸(fee·place·gps 등)만 옮겨 담은 뒤 사본을 지운다.
    #  실패해도 수집은 계속된다(그때는 사본이 한 건씩 더 보일 뿐이다).
    tier2_fix = None
    if _merge_tier2_duplicates is None:
        print("::warning::fetch_extra_museums_tier2.py가 없어 2순위 중복 정리를 건너뜁니다")
    else:
        try:
            all_events, trep = _merge_tier2_duplicates(all_events, verbose=args.verbose)
            tier2_fix = {"merged": trep["count"], "removed": trep["removed"],
                         "pairs": [{"kept": p["new"], "dropped": p["existing"],
                                    "similarity": p["similarity"]} for p in trep["pairs"]]}
            print("2순위 중복 정리: %d쌍 병합(기존 %d건 흡수)" % (trep["count"], trep["count"]))
        except Exception as e:                 # noqa: BLE001 — 중복 정리 실패로 수집을 멈추지 않는다
            print("::warning::2순위 중복 정리를 건너뜁니다: %s" % e)

    tier3_fix = None
    if _merge_tier3_duplicates is None:
        print("::warning::fetch_extra_museums_tier3.py가 없어 3순위 중복 정리를 건너뜁니다")
    else:
        try:
            all_events, t3rep = _merge_tier3_duplicates(all_events, verbose=args.verbose)
            tier3_fix = {"merged": t3rep["count"], "removed": t3rep["removed"],
                         "pairs": [{"kept": p["new"], "dropped": p["existing"],
                                    "similarity": p["similarity"]} for p in t3rep["pairs"]]}
            print("3순위 중복 정리: %d쌍 병합(기존 %d건 흡수)" % (t3rep["count"], t3rep["count"]))
        except Exception as e:                 # noqa: BLE001 — 중복 정리 실패로 수집을 멈추지 않는다
            print("::warning::3순위 중복 정리를 건너뜁니다: %s" % e)

    # 정리: 기간 없는 항목 제외, 오래 끝난 항목 제거, 중복 병합
    cutoff = (dt.date.today() - dt.timedelta(days=args.keep_old_days)).isoformat()
    cleaned = [e for e in dedupe(all_events)
               if e.get("start_date") and e.get("end_date") and e["end_date"] >= cutoff]
    cleaned.sort(key=lambda e: (e.get("start_date") or "", e.get("venue_name") or "", e.get("title") or ""))

    # 지역(sido) 빈칸 보완 — 기관명·장소·제목 키워드로 채운다.
    missing_sido, sido_fixed = fill_sido(cleaned)

    # 내용 정규화 — 지방 국립박물관 기관·지역 정정, 교차출처 중복 병합,
    # 시작일>종료일 모순 제거, 광주/전남 → 전남광주통합특별시 통일.
    before = len(cleaned)
    cleaned, nstats = normalize_events(cleaned)
    cleanup = adjustments_of(nstats)
    print("내용 정규화: %d건 → %d건 (국립박물관 정정 %d · 지역 통일 %d · 기간 모순 제거 %d · 중복 병합 %d)"
          % (before, len(cleaned), cleanup["museum_fixed"], cleanup["sido_normalized"],
             cleanup["date_range_fixed"], cleanup["dedupe_removed"]))
    missing_sido = sum(1 for e in cleaned if not (e.get("sido") or "").strip())
    print("\n지역(sido) 빈칸: %d건 / 전체 %d건 (단축형→정식 이름 정리 %d건)"
          % (missing_sido, len(cleaned), sido_fixed))
    for e in [x for x in cleaned if not (x.get("sido") or "").strip()][:8]:
        print("  · 아직 빈칸: %s | %s" % ((e.get("venue_name") or "(기관명 없음)")[:40],
                                       (e.get("title") or "")[:40]))

    # ── 손으로 확인해 넣은 일정(scripts/manual_events.json) 합치기 (2026-12-27 추가) ──
    #  자동 수집에 없는 전시·공연을 보도·기관 안내로 확인해 넣는다. 매일 새벽 fetch 가
    #  캐시를 새로 써도 이 파일의 일정은 빠지지 않는다(종료일이 지나면 자동으로 빠짐).
    #  정규화(normalize_events) **뒤**에 더해 자동 수집분과 섞여 중복 병합되는 일을 막는다.
    manual_report = None
    if _merge_manual_events is None:
        print("::warning::manual_events.py가 없어 손으로 확인한 일정 합치기를 건너뜁니다")
    else:
        try:
            cleaned, manual_report = _merge_manual_events(cleaned, cutoff=cutoff)
            print("손으로 확인한 일정: %d건 (넣음 %d · 건너뜀 %d · 오류 %d)"
                  % (manual_report["total"], len(manual_report["added"]),
                     len(manual_report["skipped"]), len(manual_report["errors"])))
            for it in manual_report["added"]:
                print("  · 넣음 %s | %s (%s~%s)" % (it.get("title"), it.get("venue_name"),
                                                it.get("start_date"), it.get("end_date")))
            for it in manual_report["skipped"]:
                print("  · 건너뜀 %s (%s)" % (it.get("id"), it.get("reason")))
            for it in manual_report["errors"]:
                print("::warning::손으로 확인한 일정 %s 오류: %s" % (it.get("id"), it.get("reason")))
            if manual_report["added"]:
                status.append({"id": "manual", "name": "손으로 확인해 추가", "url": "",
                               "status": "ok", "count": len(manual_report["added"]),
                               "message": "scripts/manual_events.json — 매일 자동 갱신에도 유지",
                               "fetched_at": None, "elapsed_s": 0.0})
        except Exception as e:                 # noqa: BLE001 — 합치기 실패로 수집 전체를 멈추지 않는다
            print("::warning::손으로 확인한 일정 합치기를 건너뜁니다: %s" % e)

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
                   "venues": len(venues), "sido_missing": missing_sido},
        "sources": status,
        "adjustments": cleanup,
        "national_fix": national_fix,       # 국립박물관 13곳 보정 건수(화면에는 쓰지 않는 기록)
        "tier2_fix": tier2_fix,             # 2순위 전시관 중복 정리 내역(같은 이유로 기록만 남김)
        "tier3_fix": tier3_fix,             # 3순위 국공립·대학박물관 중복 정리 내역
        "manual_fix": manual_report,        # 손으로 확인해 넣은 일정(scripts/manual_events.json) 합치기 내역
        "retry_pass": retry_report,         # 2차 수집 결과(회복·실패 출처) — 화면에는 쓰지 않음
        "events": cleaned,
    }

    # ── 교차출처 중복 제거 (scripts/dedupe_events.py · 2026-12-27 추가) ──────────
    #  같은 장소(정규화 장소명)·같은 기간·같은 분류(kind) 안에서 출처가 다른 같은 작품·공연을
    #  한 건으로 병합하고, 대표 건의 빈 칸(poster·fee·url·note·place·addr·gps·facility_id 등)을
    #  다른 출처 값으로 채운다. totals 와 adjustments(dedupe_clusters·dedupe_removed)도 이 모듈이
    #  더해 갱신한다. 손으로 확인한 일정(manual) 뒤에 돌려 자동 수집분과 섞이지 않게 한다.
    dedupe_report = None
    if _dedupe_events_extra is None:
        print("::warning::dedupe_events.py가 없어 교차출처 중복 제거를 건너뜁니다")
    else:
        try:
            cache, dedupe_report = _dedupe_events_extra(cache)
            cleaned = cache["events"]
            print("교차출처 중복 제거: %d건 → %d건 (병합 %d묶음 · 제거 %d건 · 빈 칸 보충 %d건)"
                  % (dedupe_report["input_events"], dedupe_report["output_events"],
                     dedupe_report["clusters"], dedupe_report["removed"], dedupe_report["enriched_events"]))
        except Exception as e:                 # noqa: BLE001 — 중복 제거 실패로 수집 전체를 멈추지 않는다
            print("::warning::교차출처 중복 제거를 건너뜁니다: %s" % e)
            dedupe_report = None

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
