#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""《전국 전시·공연 찾기》 events_cache.json 교차출처 중복 제거(dedupe) 모듈 — **v2.1 (홀·별칭 정규화 + kind 보정 + 부제 생략 부분 문자열 병합)**.

v1(2026-12-27 1차)의 제목 판정·우선순위·빈 필드 보충은 그대로 두고,
**장소(venue_name) 정규화에 홀·별칭 매핑(`VENUE_ALIAS_GROUPS`)을 더한 버전**(v2)에
아래 2가지 추가 보완(v2.1)을 더했다.

  * **kind 보정(`fix_kind_from_note`)**: `note == '전시'` 인데 `kind == '공연'` 으로 잘못 분류된 건을
    점검해, 제목에 공연 성격 키워드(뮤지컬·연극·콘서트·음악회·독주회… )가 없으면 `kind` 를 `'전시'` 로 보정한다.
    보정 전/후 내역(후보 전수·제외 사유)을 report 의 `kind_fix`·`kind_candidates` 에 남긴다.
  * **부제 생략형 부분 문자열 포함 병합(`subtitle_containment`, R6)**: 같은 시설(정규화 후·호환 홀) +
    같은 기간(`start_date`·`end_date`) + 같은 `kind` 안에서, 공백·기호·대괄호 태그(`[서울]` 등)를 뺀
    한쪽 제목(4글자 이상)이 다른 쪽 제목에 그대로 포함(부분 문자열)되면 병합한다.
    예: `넘버블록스` ↔ `넘버블록스 시즌2: 자이언트 랜드를 찾아서 [서울]`.
    안전장치: 4글자 미만 제외, 일반 분류어(뮤지컬·콘서트·특별전·신년음악회 등)만으로 구성된 제목 제외,
    대표 우선순위(공식 > KOPIS > 서울 > cultureinfo > 기타)와 빈 필드 보충은 기존 그대로다.
    기존 규칙(R1~R5, 같은 출처 strong 규칙)으로 먼저 판정하고, 걸리지 않은 쌍에만 R6을 적용한다.

  * 1차는 `venue_name` 문자열이 정규화 후 완전히 같을 때만 비교했다.
    그래서 `예술의전당 [서울]` ↔ `예술의전당 [서울] 리사이틀홀`, `국립극장` ↔ `국립극장 해오름극장`,
    `세종문화회관` ↔ `세종문화회관 세종대극장`, `영등포 타임스퀘어` ↔ `타임스퀘어`,
    `링크아트센터드림` ↔ `대학로 드림아트센터`(개명), `NOL 씨어터 합정` ↔ `신한카드 판스퀘어`(구명) 같은
    **같은 시설의 다른 표기**로 빠진 교차출처 중복을 잡지 못했다.
  * v2는 `venue_identity(venue_name)` 로 (시설 키, 홀 이름)을 뽑아 비교 범위를 정한다.
      1) 명시 매핑 `VENUE_ALIAS_GROUPS`: (정규화 별칭 → 시설 키, 홀)
      2) `(구. …)` 표기가 있으면 괄호 안 옛 이름 또는 괄호 밖 현재 이름으로 다시 찾는다.
      3) 매핑에 없으면 기존 normalize_venue 결과 그대로(홀 없음).
  * **같은 시설이라도 서로 다른 홀이 명시된 두 건은 비교하지 않는다**(`venues_compatible`).
    예: `예술의전당 [서울] 리사이틀홀` ↔ `예술의전당 [서울] 콘서트홀`, `세종대극장` ↔ `세종체임버홀`.
    한쪽이 시설 대표명(홀 미표기)이거나 같은 홀이면 비교한다.
  * 비교 범위는 여전히 **같은 시설 + 같은 start_date·end_date + 같은 kind** 이고,
    제목 판정(1차 `match_titles`·`strong_same_source_match`)과 대표 우선순위는 1차와 동일하다.
  * 오병합 방지: 1차와 같은 제목 규칙을 그대로 쓰고, 홀 호환 조건을 하나 더 더했다.
    (같은 시설·같은 날짜라도 다른 작품·다른 홀·다른 연주자는 합치지 않는다.)

스키마 호환
  * events_cache.json 최상위 키·자료형·배열 순서를 유지한다(2차가 1차 정제본을 입력으로 받는다).
  * events 항목의 기존 필드 구조를 유지하고, 병합 근거는 기존 데이터가 이미 쓰는
    `also_in`(다른 출처에서 같은 일정으로 확인된 사본) · `merged_from`(병합해 없앤 id) 형식으로 남긴다.
  * totals·adjustments의 건수도 함께 갱신한다(1차 값 + 이번 패스).

사용법
  python3 dedupe_events.py --in out_v1.json --out events_cache_cleaned.json \
      --report dedupe_report.json
  python3 dedupe_events.py --in events_cache.json --out cleaned.json --dry-run   # 계산만, 파일은 안 씀
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

# ──────────────────────────────────────────────────────────────────────────────
# 1) 정규화 규칙
# ──────────────────────────────────────────────────────────────────────────────

# 제목에서 제거할 기호(구분자·괄호류·원문자·따옴표 등). 꺾쇠〈〉<>와 《》는 작품 제목 표시로
# 흔히 쓰이므로 '공백'으로 바꿔 토큰만 분리하고 내용은 살린다.
_SYMBOL_RE = re.compile(
    r"[\s\u00a0\u3000·・ㆍ.,\-\u2010-\u2015'\"‘’“”<>〈〉《》()\[\]{}:;／/\\_!?~@#$%^&*+=|"
    r"①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮…]+"
)
# 괄호 [지역/단체/부제] · (부제/원어) 내용. core 비교에서는 이 안을 통째로 뺀다.
_BRACKET_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|（[^）]*）")

# 접두·접미로 붙는 일반 분류어. 토큰 끝에 붙어 있으면 떼어 낸다.
_GENERIC_WORDS = [
    "어린이가족뮤지컬", "매직드로잉가족극", "가족뮤지컬", "내한공연", "기념공연",
    "정기연주회", "정기공연", "특별공연", "특별전시", "기획전시", "상설전시", "초청전시",
    "기획전", "특별전", "초청전", "연극", "뮤지컬", "공연", "음악회", "콘서트",
    "독주회", "독창회", "리사이틀", "페스티벌", "전시", "가족극", "낭독극", "코믹멜로극",
]
_GENERIC_WORDS_SORTED = sorted(set(_GENERIC_WORDS), key=len, reverse=True)

# 토큰 하나가 통째로 일반 분류어·군더더기일 때는 비교에서 뺀다.
_STOP_TOKENS = set(_GENERIC_WORDS) | {
    "내한", "시리즈", "with", "and", "x", "feat", "featuring", "vol", "part",
    "in", "the", "a", "of", "on", "de", "la", "le",
    # 전국 시·도·주요 지역명(제목 앞뒤에 붙는 지역 표기)
    "서울", "부산", "대구", "대전", "광주", "울산", "인천", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
    "홍대", "대학로", "마포", "종로", "강남", "용인", "평택", "청주", "천안",
    "수원", "성남", "분당", "일산", "판교", "송도", "과천", "광명", "부천", "안양",
}
_ROMAN_RE = re.compile(r"^(?:i{1,3}|iv|v|vi{1,3}|ix|x|xi{1,3}|xiv|xv)$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}년?$")
_ORDINAL_RE = re.compile(r"^제?\d+(?:회|차|기|주년|부작)?$")
_HANGUL_OR_ALPHA = re.compile(r"[0-9a-z\uac00-\ud7a3]")


# ──────────────────────────────────────────────────────────────────────────────
# 1-a) kind 보정 (v2.1): note == '전시' 인데 kind == '공연' 인 오분류를 안전하게 바로잡는다
# ──────────────────────────────────────────────────────────────────────────────
KIND_FIX_NOTE = "전시"
# 제목에 이런 단어가 있으면 공연 성격이므로 kind 를 바꾸지 않는다(제외 사유로 기록).
_KIND_FIX_PERF_KEYWORDS = (
    "뮤지컬", "연극", "콘서트", "음악회", "연주회", "독주회", "독창회", "리사이틀", "오페라", "발레",
    "무용", "국악", "창극", "페스티벌", "공연", "재즈", "합창", "오케스트라", "교향악단", "밴드",
    "아이돌", "팬미팅", "쇼케이스", "서커스", "마술", "낭독극", "가족극", "아동극", "영상화",
)
# 제목·장소에서 전시 성격을 보강 확인하는 힌트(보정 근거 기록용, 보정 조건 자체는 note=='전시').
_KIND_FIX_EXHIBIT_HINTS = (
    "展", "전시", "기획전", "특별전", "상설전", "소장품전", "개인전", "단체전", "초대전",
    "기획전시", "특별전시", "상설전시", "소장품 상설전",
)
_KIND_FIX_VENUE_HINTS = ("미술관", "갤러리", "뮤지엄", "전시관", "박물관", "아트")


def find_kind_mismatches(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """`note == '전시'` + `kind == '공연'` 후보를 전수 점검한다(보정 전 audit).

    `eligible=True` 인 건만 `kind` 를 '전시' 로 보정한다. 제목에 공연 성격 키워드가 하나라도 있으면 제외한다.
    """
    rows: list[dict[str, Any]] = []
    for ev in events:
        if str(ev.get("kind") or "").strip() != "공연":
            continue
        if str(ev.get("note") or "").strip() != KIND_FIX_NOTE:
            continue
        title = str(ev.get("title") or "")
        venue = str(ev.get("venue_name") or "")
        perf_hits = [k for k in _KIND_FIX_PERF_KEYWORDS if k in title]
        exh_hits = [k for k in _KIND_FIX_EXHIBIT_HINTS if k in title]
        venue_hits = [k for k in _KIND_FIX_VENUE_HINTS if k in venue]
        rows.append({
            "id": ev.get("id"), "source": ev.get("source"), "title": title, "venue_name": venue,
            "start_date": ev.get("start_date"), "end_date": ev.get("end_date"),
            "note": ev.get("note"), "kind_before": ev.get("kind"),
            "kind_after": KIND_FIX_NOTE if not perf_hits else ev.get("kind"),
            "eligible": not perf_hits,
            "perf_keyword_hits": perf_hits, "exhibition_title_hints": exh_hits, "venue_hints": venue_hits,
            "reason": "note=='전시'이고 제목에 공연 성격 키워드 없음 → '전시'로 보정" if not perf_hits
            else f"제목에 공연 키워드({', '.join(perf_hits)})가 있어 보정 보류",
        })
    return rows


def fix_kind_from_note(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """events 목록(사본)의 kind 오분류를 제자리에서 보정하고 (보정 내역, 후보 전수 audit) 을 돌려준다."""
    audit = find_kind_mismatches(events)
    by_id = {str(ev.get("id")): ev for ev in events}
    fixed: list[dict[str, Any]] = []
    for row in audit:
        if not row["eligible"]:
            continue
        ev = by_id.get(str(row["id"]))
        if ev is None:
            continue
        ev["kind"] = KIND_FIX_NOTE
        fixed.append({"id": row["id"], "source": row["source"], "title": row["title"],
                      "venue_name": row["venue_name"], "start_date": row["start_date"],
                      "end_date": row["end_date"], "note": row["note"],
                      "kind_before": "공연", "kind_after": KIND_FIX_NOTE,
                      "exhibition_title_hints": row["exhibition_title_hints"],
                      "venue_hints": row["venue_hints"], "reason": row["reason"]})
    return fixed, audit


def normalize_venue(name: str | None) -> str:
    """장소명 정규화: NFKC·소문자·공백/구두점 제거. [마포]/[부산] 같은 지역 표기는 남긴다."""
    s = unicodedata.normalize("NFKC", str(name or "")).lower()
    s = re.sub(r"[\s\u00a0\u3000]+", "", s)
    s = re.sub(r"[·・ㆍ.,\-\u2010-\u2015'\"‘’“”<>〈〉《》:;／/\\_]+", "", s)
    return s


# ──────────────────────────────────────────────────────────────────────────────
# 1-b) v2 홀·별칭 정규화 매핑 (시설 키 → {정규화 별칭: 홀 이름, ''=시설 대표명/홀 미표기})
# ──────────────────────────────────────────────────────────────────────────────
# 키는 모두 normalize_venue() 를 거친 형태다(공백·구두점 제거, 소문자, []·() 는 남김).
# 매핑 근거: 상용·공식 공연장 표기와 2026-12-27 라이브 데이터의 venue_name 실제 표기를 대조해 큐레이션했다.
#   · 부모 시설 + 홀 이름(대극장·콘서트홀·해오름극장·아트홀맥·1관 등) → 부모 시설, 홀 라벨은 별도 보관
#   · 개명·구명 표기(링크아트센터드림←드림아트센터, NOL 씨어터 합정←신한카드 SOL페이 스퀘어/판스퀘어,
#     비유아트홀←효천아트센터 그라운드씬, 대학로 든해 소극장←모모씨어터, XSCALA←신세계 메사홀) → 현재 시설 키
#   · 기관 표기 차이(부산광역시립미술관←부산시립미술관, 국립현대미술관 과천관←국립현대미술관 어린이미술관,
#     서울공예박물관←교육동 어린이박물관/전시3동 쇼윈도 갤러리, DDP←동대문디자인플라자(DDP) 뮤지엄 …,
#     숙명여대 정영양자수박물관←르네상스플라자 1층, 양천문화회관←양천중앙도서관 1층 현관) → 시설 키
#   · 홀 정규화만 하는 그룹(EXTRA)은 현재 데이터에 같은 일정 매치가 없어도 표기 통일을 위해 포함했다.
VENUE_ALIAS_GROUPS: list[tuple[str, dict[str, str]]] = [
    ("예술의전당[서울]", {
        "예술의전당": "", "예술의전당[서울]": "", "예술의전당콘서트홀": "콘서트홀",
        "예술의전당[서울]콘서트홀": "콘서트홀", "예술의전당[서울]리사이틀홀": "리사이틀홀",
        "예술의전당[서울]인춘아트홀": "인춘아트홀",
        "예술의전당[서울]ibk기업은행챔버홀": "ibk기업은행챔버홀",
        "예술의전당[서울]오페라극장": "오페라극장",
    }),
    ("국립극장", {
        "국립극장": "", "국립극장해오름극장": "해오름극장", "국립극장하늘극장": "하늘극장",
        "국립극장달오름극장": "달오름극장", "국립극장무대예술지원센터": "무대예술지원센터",
    }),
    ("세종문화회관", {
        "세종문화회관": "", "세종대극장": "세종대극장", "세종m씨어터": "세종m씨어터",
        "세종s씨어터": "세종s씨어터", "세종문화회관세종대극장": "세종대극장",
        "세종문화회관세종체임버홀": "세종체임버홀", "세종문화회관세종m씨어터": "세종m씨어터",
        "세종문화회관세종미술관1관": "세종미술관1관",
        "세종문화회관외벽미디어파사드": "외벽미디어파사드",
    }),
    ("대학로예술극장", {"대학로예술극장": "", "대학로예술극장대극장": "대극장", "대학로예술극장소극장": "소극장"}),
    ("아르코예술극장", {"아르코예술극장": "", "아르코예술극장대극장": "대극장", "아르코예술극장소극장": "소극장"}),
    ("링크아트센터드림", {
        "링크아트센터드림": "", "드림아트센터": "", "대학로드림아트센터": "",
        "대학로드림아트센터4관": "4관", "링크아트센터드림1관": "1관", "링크아트센터드림2관": "2관",
        "링크아트센터드림3관": "3관", "링크아트센터드림4관": "4관",
    }),
    ("마포아트센터", {
        "마포아트센터": "", "마포아트센터아트홀맥": "아트홀맥", "마포아트센터갤러리맥": "갤러리맥",
        "마포아트센터스튜디오3": "스튜디오3", "마포아트센터플레이맥": "플레이맥",
    }),
    ("성남아트센터", {
        "성남아트센터": "", "성남아트센터콘서트홀": "콘서트홀", "성남아트센터오페라하우스": "오페라하우스",
        "성남아트센터앙상블씨어터": "앙상블씨어터", "성남아트센터큐브플라자": "큐브플라자",
    }),
    ("충무아트센터", {
        "충무아트센터": "", "충무아트센터대극장": "대극장", "충무아트센터소극장": "소극장",
        "충무아트센터갤러리": "갤러리",
    }),
    ("강동아트센터", {
        "강동아트센터": "", "강동아트센터대극장한강": "대극장한강",
        "강동아트센터소극장드림": "소극장드림", "강동아트센터복합문화공간아트랑": "아트랑",
        "강동아트센터#1": "#1",
    }),
    ("서울남산국악당", {"서울남산국악당": "", "서울남산국악당크라운해태홀": "크라운해태홀"}),
    ("대학로스타릿홀", {"대학로스타릿홀": "", "대학로스타릿홀공연장": "공연장", "대학로스타릿홀5층": "5층"}),
    ("서울시립북서울미술관", {
        "서울시립북서울미술관": "", "서울시립북서울미술관1층라운지1": "1층라운지1",
        "서울시립북서울미술관12층전시실": "12층전시실",
        "서울시립북서울미술관2층유휴공간라운지23": "2층유휴공간라운지23",
        "서울시립북서울미술관지하1층전시실56": "지하1층전시실56",
    }),
    ("서울시립미술아카이브", {"서울시립미술아카이브": "", "서울시립미술아카이브모음동12층": "모음동12층"}),
    ("서울시립미술관서소문본관", {
        "서울시립미술관서소문본관": "", "서울시립미술관서소문본관1층전시실": "1층전시실",
        "서울시립미술관서소문본관2층가나아트컬렉션전시실상설전시실": "2층가나아트컬렉션전시실",
    }),
    ("국립현대미술관과천관", {
        "국립현대미술관과천관": "", "국립현대미술관과천": "",
        "국립현대미술관어린이미술관": "어린이미술관",
    }),
    ("부산광역시립미술관", {"부산광역시립미술관": "", "부산시립미술관": ""}),
    ("숙명여자대학교정영양자수박물관", {
        "숙명여자대학교정영양자수박물관": "",
        "숙명여자대학교르네상스플라자1층": "르네상스플라자1층",
    }),
    ("양천문화회관", {
        "양천문화회관": "", "양천문화회관대극장": "대극장",
        "양천중앙도서관1층현관": "양천중앙도서관1층현관",
    }),
    ("서울공예박물관", {
        "서울공예박물관": "", "교육동기타장소3층어린이박물관": "어린이박물관",
        "전시3동1층쇼윈도갤러리": "쇼윈도갤러리",
    }),
    ("ddp동대문디자인플라자", {
        "ddp동대문디자인플라자": "",
        "동대문디자인플라자(ddp)뮤지엄3층둘레길갤러리": "뮤지엄3층둘레길갤러리",
    }),
    ("omgseoul", {"omgseoul": "", "서울시용산구대사관로12길8omg": ""}),
    ("경기아트센터", {
        "경기아트센터": "", "경기아트센터(구경기도문화의전당)": "", "경기아트센터소극장": "소극장",
    }),
    ("gs칼텍스예울마루", {"gs칼텍스예울마루": "", "예울마루대극장": "대극장"}),
    ("타임스퀘어", {"타임스퀘어": "", "영등포타임스퀘어": ""}),
    ("nol씨어터합정", {
        "nol씨어터합정(구신한카드sol페이스퀘어)": "", "nol씨어터합정": "", "신한카드판스퀘어": "",
    }),
    ("비유아트홀", {
        "비유아트홀": "", "비유아트홀(구효천아트센터그라운드씬)": "", "효천아트센터그라운드씬": "",
    }),
    ("대학로든해소극장", {
        "대학로든해소극장": "", "모모씨어터b1": "",
        "대학로든해소극장(구모모씨어터)서울특별시종로구성균관로158지하1층": "",
    }),
    ("xscala(엑스칼라)", {"xscala(엑스칼라)": "", "신세계메사홀": ""}),
    ("창원과학체험관", {"창원과학체험관": "", "창원과학체험관다목적강당": "다목적강당"}),
    ("서천문예의전당", {"서천문예의전당": "", "서천문예의전당대강당": "대강당"}),
    ("울산북구문화예술회관", {"울산북구문화예술회관": "", "울산북구문화예술회관공연장": "공연장"}),
    ("윤당아트홀", {"윤당아트홀": "", "윤당아트홀1관": "1관"}),
    ("봉산문화회관", {"봉산문화회관": "", "봉산문화회관가온홀": "가온홀"}),
    ("더같음", {"더같음": "", "더같음더같음홀": "더같음홀"}),
    ("삼청각", {"삼청각": "", "삼청각일화당": "일화당"}),
    # ── 아래는 이번 데이터에서 같은 일정 매치는 없지만, 시설 안 홀 표기를 같은 시설로 묶는 정규화(표기 통일) ──
    ("국립국악원", {"국립국악원": "", "국립국악원예악당": "예악당", "국립국악원우면당": "우면당"}),
    ("국립중앙박물관", {"국립중앙박물관": "", "국립중앙박물관극장용": "극장용"}),
    ("국립정동극장", {"국립정동극장": "", "국립정동극장세실": "세실"}),
    ("강북문화예술회관", {"강북문화예술회관": "", "강북문화예술회관강북소나무홀": "강북소나무홀", "강북문화예술회관진달래홀갤러리": "진달래홀갤러리"}),
    ("경주예술의전당", {"경주예술의전당": "", "경주예술의전당알천미술관": "알천미술관"}),
    ("광림아트센터", {"광림아트센터": "", "광림아트센터장천홀": "장천홀"}),
    ("구리아트홀", {"구리아트홀": "", "구리아트홀코스모스대극장": "코스모스대극장"}),
    ("대덕문화전당", {"대덕문화전당": "", "대덕문화전당드림홀": "드림홀"}),
    ("부평아트센터", {"부평아트센터": "", "부평아트센터해누리극장": "해누리극장"}),
    ("서울도시건축전시관", {"서울도시건축전시관": "", "서울도시건축전시관지하2층": "지하2층"}),
    ("서울아트센터", {"서울아트센터": "", "서울아트센터도암도암갤러리": "도암갤러리"}),
    ("서울아트책보고예술책방", {"서울아트책보고예술책방": "", "서울아트책보고예술책방내팝업존": "내팝업존"}),
    ("아트센터림", {"아트센터림": "", "아트센터림1층아트윈도우2층갤러리12관": "1층아트윈도우2층갤러리12관", "아트센터림아트홀": "아트홀"}),
    ("아트센터인천", {"아트센터인천": "", "아트센터인천다목적홀": "다목적홀"}),
    ("안산문화예술의전당", {"안산문화예술의전당": "", "안산문화예술의전당달맞이극장": "달맞이극장"}),
    ("어댑터씨어터", {"어댑터씨어터": "", "어댑터씨어터2관": "2관"}),
    ("엑스코(exco)", {"엑스코(exco)": "", "엑스코(exco)오디토리움": "오디토리움"}),
    ("용산아트홀", {"용산아트홀": "", "용산아트홀대극장미르": "대극장미르"}),
    ("이천아트홀", {"이천아트홀": "", "이천아트홀아트갤러리": "아트갤러리"}),
    ("익산예술의전당", {"익산예술의전당": "", "익산예술의전당대공연장": "대공연장"}),
    ("천마아트센터", {"천마아트센터": "", "천마아트센터챔버홀": "챔버홀"}),
    ("청주예술의전당", {"청주예술의전당": "", "청주예술의전당대공연장": "대공연장", "청주예술의전당소공연장": "소공연장"}),
    ("코엑스", {"코엑스": "", "코엑스아티움(coexartium)": "아티움"}),
    ("포항문화예술회관", {"포항문화예술회관": "", "포항문화예술회관소공연장": "소공연장"}),
    ("하남문화예술회관", {"하남문화예술회관": "", "하남문화예술회관검단홀(대극장)": "검단홀(대극장)"}),
    ("청라복합문화센터블루노바홀", {"청라복합문화센터블루노바홀": "", "청라복합문화센터블루노바홀공연장": "공연장"}),
    ("금정문화회관", {"금정문화회관": "", "금정문화회관대공연장(금빛누리홀)": "대공연장(금빛누리홀)"}),
    ("kbs스포츠월드(아레나)", {"kbs스포츠월드(아레나)": "", "kbs스포츠월드(아레나)kbs아레나": "kbs아레나"}),
    # ── 같은 시설의 다른 표기(구명·약칭·주소 표기)만 묶는 별칭 ──
    ("광주시문화예술의전당", {"광주시문화예술의전당": "", "광주시문화예술의전당(구남한산성아트홀)": ""}),
    ("본동어울마당아트홀", {"본동어울마당아트홀": "", "본동어울마당아트홀(노량진로32길79지하1층)": ""}),
    ("성수소극장", {"성수소극장": "", "성수소극장(일루미스튜디오)": ""}),
    ("소극장혜화당", {"소극장혜화당": "", "소극장혜화당(구까망소극장)": ""}),
    ("소월아트홀", {"소월아트홀": "", "소월아트홀(성동문화회관)": ""}),
    ("영산아트홀", {"영산아트홀": "", "영산아트홀(여의도)": ""}),
    ("올웨이즈씨어터", {"올웨이즈씨어터": "", "올웨이즈씨어터(구아티스탄홀)": ""}),
]

_VENUE_LOOKUP: dict[str, tuple[str, str]] = {}
for _canon_name, _members in VENUE_ALIAS_GROUPS:
    _ckey = normalize_venue(_canon_name)
    for _alias, _hall in _members.items():
        _akey = normalize_venue(_alias)
        _prev = _VENUE_LOOKUP.get(_akey)
        if _prev is not None and _prev != (_ckey, _hall):
            raise ValueError(f"VENUE_ALIAS_GROUPS 충돌: {_alias!r} {_prev} vs {(_ckey, _hall)}")
        _VENUE_LOOKUP[_akey] = (_ckey, _hall)
    _VENUE_LOOKUP.setdefault(_ckey, (_ckey, ""))

_PAREN_RE = re.compile(r"\(([^)]*)\)")


def venue_identity(name: str | None) -> tuple[str, str]:
    """장소명 → (시설 키, 홀 라벨). 홀 라벨은 시설 대표명이면 ''.

    1) 명시 매핑 `VENUE_ALIAS_GROUPS`(정규화 별칭)에서 찾는다.
    2) `(구. …)` 표기가 있으면 괄호 안 옛 이름(앞의 '구' 제거)으로, 없으면 괄호 밖 이름으로 한 번 더 찾는다.
    3) 괄호 안이 '구'(이전 이름)로 시작하면 괄호 밖 현재 이름을 시설 키로 쓴다(같은 시설의 구명 표기).
    4) 아무것도 없으면 normalize_venue 결과 그대로(홀 없음).
    """
    n = normalize_venue(name)
    hit = _VENUE_LOOKUP.get(n)
    if hit is not None:
        return hit
    m = _PAREN_RE.search(n)
    if m:
        inner_raw = m.group(1)
        inner = re.sub(r"^구[.,]?", "", inner_raw)
        if inner in _VENUE_LOOKUP:
            return _VENUE_LOOKUP[inner]
        base = n[:m.start()] + n[m.end():]
        if base in _VENUE_LOOKUP:
            return _VENUE_LOOKUP[base]
        if inner_raw.startswith("구") and base:
            return (base, "")
    return (n, "")


def canonical_venue(name: str | None) -> str:
    """홀·별칭을 접은 시설 키(비교 그룹의 장소 키)."""
    return venue_identity(name)[0]


def venue_hall(name: str | None) -> str:
    """시설 안의 홀 라벨. 시설 대표명(홀 미표기)이면 ''."""
    return venue_identity(name)[1]


def venues_compatible(a: str | None, b: str | None) -> bool:
    """두 venue_name 이 '같은 시설의 같은 홀(또는 한쪽이 홀 미표기)'인지.

    같은 시설이라도 **서로 다른 홀이 명시된 경우는 비교하지 않는다**
    (예: 예술의전당 [서울] 리사이틀홀 ↔ 예술의전당 [서울] 콘서트홀, 세종대극장 ↔ 세종체임버홀).
    """
    ca, ha = venue_identity(a)
    cb, hb = venue_identity(b)
    if ca != cb:
        return False
    if ha and hb and ha != hb:
        return False
    return True


def _is_stop_token(tok: str) -> bool:
    if not tok:
        return True
    if tok in _STOP_TOKENS:
        return True
    # 따옴표가 공백으로 바뀌며 생기는 한 글자 영문('MOTHER'S'→'s' 등)은 버린다.
    if len(tok) == 1 and tok.isascii() and tok.isalpha():
        return True
    if _YEAR_RE.match(tok) or _ORDINAL_RE.match(tok) or _ROMAN_RE.match(tok):
        return True
    return False


def _strip_generic_suffix(tok: str) -> str:
    """'그루브공연'→'그루브', '신년음악회'→'신년'처럼 끝에 붙은 분류어를 떼어 낸다.
    남는 부분이 2글자 이상일 때만 떼어 낸다('공연'·'음악회' 자체는 통째로 버린다)."""
    changed = True
    while changed:
        changed = False
        for suf in _GENERIC_WORDS_SORTED:
            if tok.endswith(suf) and len(tok) > len(suf) + 1:
                tok = tok[: -len(suf)]
                changed = True
                break
    return tok


def title_tokens(title: str | None, *, drop_brackets: bool = False) -> tuple[str, ...]:
    """제목을 비교용 토큰으로 정리한다.

    NFKC·소문자 → (core일 때만) [괄호] 내용 제거 → 기호를 공백으로 → 군더더기 토큰 제거 →
    끝에 붙은 분류어 제거.
    """
    s = unicodedata.normalize("NFKC", str(title or "")).lower()
    if drop_brackets:
        s = _BRACKET_RE.sub(" ", s)
    s = _SYMBOL_RE.sub(" ", s)
    out: list[str] = []
    for raw in s.split():
        if _is_stop_token(raw):
            continue
        tok = _strip_generic_suffix(raw)
        if _is_stop_token(tok):
            continue
        out.append(tok)
    return tuple(out)


@dataclass(frozen=True)
class TitleSig:
    full_tokens: tuple[str, ...]     # 괄호 내용까지 살린 토큰
    core_tokens: tuple[str, ...]     # [괄호] 내용을 뺀 토큰
    full_core: str                   # full_tokens 이어 붙인 문자열
    core: str                        # core_tokens 이어 붙인 문자열


def title_signature(title: str | None) -> TitleSig:
    ft = title_tokens(title, drop_brackets=False)
    ct = title_tokens(title, drop_brackets=True)
    return TitleSig(ft, ct, "".join(ft), "".join(ct))


# ──────────────────────────────────────────────────────────────────────────────
# 2) 제목 동일성 판정
# ──────────────────────────────────────────────────────────────────────────────

MIN_CONTAIN_LEN = 2       # 포함 관계로 볼 최소 핵심 문자열 길이(글자 수)
MIN_SHARED_TOKENS = 2     # 토큰 겹침으로 볼 최소 공통 토큰 수
TOKEN_OVERLAP_RATIO = 0.70  # 짧은 쪽 토큰 대비 공통 토큰 비율 하한
MIN_SHARED_LATIN = 2      # 영어 제목구(HE and SHE, Lee Jones 등)로 볼 최소 공통 라틴 토큰 수
MIN_SAME_SOURCE_LATIN = 3  # 같은 출처끼리 병합할 때 요구하는 최소 공통 라틴 토큰 수(시리즈물 오병합 방지)
_LATIN_TOKEN_RE = re.compile(r"^[a-z]{2,}$")


def match_titles(a: TitleSig | str | None, b: TitleSig | str | None) -> dict[str, Any]:
    """두 제목이 같은 일정인지 판정한다.

    반환: {"match": bool, "rule": str, "score": float, "shared": [...]}
    규칙(하나라도 만족하면 같은 일정):
      R1 core_containment — 괄호를 뺀 핵심 문자열이 한쪽에 그대로 포함(짧은 쪽 ≥2글자, 글자 포함)
      R2 full_containment — 괄호 내용까지 포함한 핵심 문자열의 포함 관계
      R3 token_overlap    — 괄호 포함 토큰 겹침(공통 ≥2개, 짧은 쪽 대비 ≥70%)
      R4 core_token_overlap — 괄호를 뺀 토큰 겹침(공통 ≥2개, 짧은 쪽 대비 ≥70%)
      R5 latin_phrase     — 두 글자 이상 영어 토큰을 2개 이상 공유(예: 'HE and SHE', 'Lee Jones')
    """
    sa = a if isinstance(a, TitleSig) else title_signature(a)
    sb = b if isinstance(b, TitleSig) else title_signature(b)

    for rule, ka, kb in (("core_containment", sa.core, sb.core),
                         ("full_containment", sa.full_core, sb.full_core)):
        if ka and kb:
            short, long_ = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
            if (len(short) >= MIN_CONTAIN_LEN and short in long_
                    and _HANGUL_OR_ALPHA.search(short)):
                return {"match": True, "rule": rule, "score": round(len(short) / len(long_), 3),
                        "shared": []}

    for rule, ta, tb in (("token_overlap", sa.full_tokens, sb.full_tokens),
                         ("core_token_overlap", sa.core_tokens, sb.core_tokens)):
        A, B = set(ta), set(tb)
        if not A or not B:
            continue
        shared = sorted(A & B)
        if len(shared) >= MIN_SHARED_TOKENS:
            ratio = len(shared) / min(len(A), len(B))
            if ratio >= TOKEN_OVERLAP_RATIO:
                return {"match": True, "rule": rule, "score": round(ratio, 3), "shared": shared}

    # R5: 두 글자 이상 영어 토큰을 2개 이상 공유하되, 그 공통 영어 토큰 말고는
    #     양쪽에 남는 토큰이 각각 1개 이하일 때만 같은 작품명의 다른 표기로 본다.
    #     (예: '카페연극 HE and SHE' ↔ '히앤쉬 HE and SHE')
    #     두 단체가 같은 곡명('MOTHER'S LOVE')만 함께 부르는 다른 공연은 걸러진다.
    shared_full = sorted(set(sa.full_tokens) & set(sb.full_tokens))
    latin_shared = [t for t in shared_full if _LATIN_TOKEN_RE.match(t)]
    if len(latin_shared) >= MIN_SHARED_LATIN:
        extra_a = len([t for t in sa.full_tokens if t not in shared_full])
        extra_b = len([t for t in sb.full_tokens if t not in shared_full])
        if extra_a <= 1 and extra_b <= 1:
            return {"match": True, "rule": "latin_phrase", "score": 1.0, "shared": shared_full}

    return {"match": False, "rule": "", "score": 0.0, "shared": []}


def strong_same_source_match(a: TitleSig | str | None, b: TitleSig | str | None) -> dict[str, Any]:
    """같은 출처(예: KOPIS 내부) 쌍은 오병합 위험이 커서 훨씬 엄격한 조건만 인정한다.

      S1 latin3     — 두 글자 이상 영어 토큰을 3개 이상 공유(예: Tiffany Day HALO WORLD TOUR)
      S2 core_equal — 괄호를 뺀 핵심 문자열이 글자까지 완전히 같음(≥3글자)
      S3 token_set  — 괄호 포함 토큰 집합이 완전히 같음(≥2토큰)
    같은 시리즈의 다른 회차(First Track #1 …, Billboard Korea …)처럼 두 토큰만 겹치는 경우는
    일부러 걸러 내기 위해 2토큰 라틴 겹침은 인정하지 않는다.
    """
    sa = a if isinstance(a, TitleSig) else title_signature(a)
    sb = b if isinstance(b, TitleSig) else title_signature(b)
    shared_full = sorted(set(sa.full_tokens) & set(sb.full_tokens))
    latin_shared = [t for t in shared_full if _LATIN_TOKEN_RE.match(t)]
    if len(latin_shared) >= MIN_SAME_SOURCE_LATIN:
        return {"match": True, "rule": "latin3", "score": 1.0, "shared": shared_full}
    if sa.core and sb.core and len(sa.core) >= 3 and sa.core == sb.core:
        return {"match": True, "rule": "core_equal", "score": 1.0, "shared": shared_full}
    A, B = set(sa.full_tokens), set(sb.full_tokens)
    if len(A) >= 2 and A == B:
        return {"match": True, "rule": "token_set", "score": 1.0, "shared": shared_full}
    return {"match": False, "rule": "", "score": 0.0, "shared": []}


# ──────────────────────────────────────────────────────────────────────────────
# 2-b) R6 부제 생략형 부분 문자열 포함 (v2.1)
# ──────────────────────────────────────────────────────────────────────────────
# 규칙: 같은 시설(정규화 후·호환 홀) + 같은 기간(start_date·end_date) + 같은 kind 안에서,
#       공백·기호·대괄호 태그([서울] 등)를 뺀 한쪽 제목(4글자 이상)이 다른 쪽 제목에 그대로
#       포함(부분 문자열)되면 같은 일정으로 본다.
#   예: '넘버블록스' ⊂ '넘버블록스 시즌2: 자이언트 랜드를 찾아서 [서울]'
# 안전장치
#   1) 대괄호 태그([...]) 내용은 지워 버린다(도시·지역 표기, 예: [서울]·[서울 종로]).
#   2) 남은 글자에서 공백·기호·괄호류를 모두 빼고 한글·영문 소문자·숫자만 이어 붙인다.
#   3) 짧은 쪽 정규화 제목이 4글자 미만이면 보지 않는다.
#   4) 짧은 쪽 제목이 일반 분류어(뮤지컬·콘서트·특별전·신년음악회·내한공연…)·지역명·연도/회차 같은
#      군더더기만으로 이루어지면(알맹이 4글자 미만) 보지 않는다.
#   5) 두 정규화 제목이 완전히 같으면 기존 규칙(core_containment 등)에 맡기고 R6은 발동하지 않는다.
#   6) 기존 규칙(R1~R5·같은 출처 strong 규칙)으로 먼저 판정하고, 걸리지 않은 쌍에만 R6을 적용한다.
MIN_SUBSTRING_LEN = 4
_SUBTITLE_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_SUBTITLE_NONWORD_RE = re.compile(r"[^0-9a-z\uac00-\ud7a3]+")


def subtitle_norm(title: str | None) -> str:
    """R6 비교용 정규화: NFKC·소문자 → 대괄호 태그([...]) 제거 → 공백·기호 제거(한글/영문/숫자만)."""
    s = unicodedata.normalize("NFKC", str(title or "")).lower()
    s = _SUBTITLE_BRACKET_RE.sub(" ", s)
    return _SUBTITLE_NONWORD_RE.sub("", s)


def subtitle_meaningful(title: str | None) -> str:
    """제목에서 일반 분류어·지역명·연도/회차 같은 군더더기를 뺀 '알맹이' 문자열(길이 판정용)."""
    return "".join(tok for tok in title_tokens(title, drop_brackets=True) if len(tok) >= 2)


def subtitle_containment(a: str | None, b: str | None) -> dict[str, Any]:
    """R6: 부제 생략형 부분 문자열 포함 판정.

    반환: {"match": bool, "rule": "subtitle_containment", "score": float, "shared": [],
           "short_norm": str, "long_norm": str, "meaningful": str}
    """
    ta, tb = str(a or ""), str(b or "")
    na, nb = subtitle_norm(ta), subtitle_norm(tb)
    if not na or not nb:
        return {"match": False, "rule": "", "score": 0.0, "shared": []}
    if len(na) <= len(nb):
        short_norm, long_norm, short_title = na, nb, ta
    else:
        short_norm, long_norm, short_title = nb, na, tb
    if short_norm == long_norm:
        return {"match": False, "rule": "", "score": 0.0, "shared": []}  # 동일 제목은 기존 규칙 담당
    if len(short_norm) < MIN_SUBSTRING_LEN or short_norm not in long_norm:
        return {"match": False, "rule": "", "score": 0.0, "shared": []}
    meaningful = subtitle_meaningful(short_title)
    if len(meaningful) < MIN_SUBSTRING_LEN:
        return {"match": False, "rule": "", "score": 0.0, "shared": [],
                "rejected": "generic_only", "short_norm": short_norm, "long_norm": long_norm,
                "meaningful": meaningful}
    return {"match": True, "rule": "subtitle_containment", "score": round(len(short_norm) / len(long_norm), 3),
            "shared": [], "short_norm": short_norm, "long_norm": long_norm, "meaningful": meaningful}


# ──────────────────────────────────────────────────────────────────────────────
# 3) 대표 건 우선순위 · 빈 필드 보충
# ──────────────────────────────────────────────────────────────────────────────

# 기관 공식 홈페이지 > KOPIS > 서울 열린데이터광장 > 공공데이터포털(cultureinfo) > 기타 집계
RANK_OFFICIAL = 0
RANK_KOPIS = 1
RANK_SEOUL = 2
RANK_CULTUREINFO = 3
RANK_OTHER = 4

# 값이 있어도 알맹이가 없는 자리표시(빈 칸으로 보고 보충 대상으로 삼는다).
EMPTY_PLACEHOLDERS = {"", "-", "—", "정보 없음", "정보없음", "미정", "상이", "공연별 상이", "상세 참조", "별도 문의"}


def source_rank(ev: dict[str, Any]) -> int:
    """대표 건 우선순위(작을수록 우선).

    기관 공식 홈페이지(라벨에 '공식' 포함, 예: 국립현대미술관·울산박물관·국립아시아문화전당·세종문화회관 공식)
    → KOPIS(공연) → 서울 열린데이터광장 → 공공데이터포털(cultureinfo) → 기타 집계(culture 등).
    """
    src = str(ev.get("source") or "").lower()
    label = str(ev.get("source_label") or "")
    if src == "kopis":
        return RANK_KOPIS
    if src == "seoul":
        return RANK_SEOUL
    if src == "cultureinfo":
        return RANK_CULTUREINFO
    if "공식" in label:
        return RANK_OFFICIAL
    return RANK_OTHER


_ENRICH_FIELDS = ("poster", "fee", "url", "note", "time_text", "place", "addr",
                  "gps_x", "gps_y", "facility_id", "sido")


def is_blank(value: Any, *, field_name: str | None = None) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        v = value.strip()
        if v in EMPTY_PLACEHOLDERS:
            return True
        if field_name == "fee" and v in EMPTY_PLACEHOLDERS:
            return True
        return v == ""
    return False


def completeness_score(ev: dict[str, Any]) -> tuple[int, int, int]:
    """동순위 대표 건 tie-break용 점수(클수록 좋음): 알찬 필드 수, 실제 요금 여부, 포스터 여부."""
    score = 0
    for k in ("title", "venue_name", "sido", "place", "start_date", "end_date",
              "time_text", "fee", "url", "poster", "note", "gps_x", "gps_y", "addr", "facility_id"):
        if not is_blank(ev.get(k), field_name=k):
            score += 1
    fee_real = 1 if not is_blank(ev.get("fee"), field_name="fee") else 0
    poster_real = 1 if not is_blank(ev.get("poster")) else 0
    return (score, fee_real, poster_real)


def rep_sort_key(ev: dict[str, Any]) -> tuple:
    """작을수록 대표로 우선: 출처 순위 → 알찬 정도(내림) → id 사전순."""
    comp = completeness_score(ev)
    return (source_rank(ev), -comp[0], -comp[1], -comp[2], str(ev.get("id") or ""))


def _also_in_entry(ev: dict[str, Any]) -> dict[str, Any]:
    """기존 데이터의 also_in 항목과 같은 형식(6개 키)으로 사본 정보를 만든다."""
    return {
        "source": ev.get("source", ""),
        "source_label": ev.get("source_label", ""),
        "id": ev.get("id", ""),
        "start_date": ev.get("start_date", ""),
        "end_date": ev.get("end_date", ""),
        "venue_name": ev.get("venue_name", ""),
    }


def enrich_event(kept: dict[str, Any], partners: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """대표 건(kept)의 빈 칸을 병합 대상(partners)에서 보충한다. 기존 값은 덮어쓰지 않는다.

    반환: [{"field": 필드명, "from": 제공 id, "source": 제공 출처}] 목록.
    """
    filled: list[dict[str, Any]] = []
    for p in partners:
        for k in _ENRICH_FIELDS:
            if not is_blank(kept.get(k), field_name=k):
                continue
            pv = p.get(k)
            if is_blank(pv, field_name=k):
                continue
            # gps는 x·y가 한쪽만 있으면 보충하지 않는다.
            if k == "gps_x" and is_blank(p.get("gps_y")):
                continue
            if k == "gps_y" and is_blank(p.get("gps_x")):
                continue
            kept[k] = pv
            filled.append({"field": k, "from": p.get("id", ""), "source": p.get("source", "")})
    return filled


def _add_provenance(kept: dict[str, Any], partner: dict[str, Any]) -> None:
    """병합 사실을 기존 스키마(also_in / merged_from)로 남긴다."""
    if partner.get("source") != kept.get("source"):
        lst = kept.setdefault("also_in", [])
        if not isinstance(lst, list):
            kept["also_in"] = lst = []
        if not any(isinstance(x, dict) and x.get("id") == partner.get("id") for x in lst):
            lst.append(_also_in_entry(partner))
    else:
        lst = kept.setdefault("merged_from", [])
        if not isinstance(lst, list):
            kept["merged_from"] = lst = []
        if partner.get("id") not in lst:
            lst.append(partner.get("id"))


# ──────────────────────────────────────────────────────────────────────────────
# 4) 본체: dedupe
# ──────────────────────────────────────────────────────────────────────────────

def _group_key(ev: dict[str, Any]) -> tuple[str, str, str, str]:
    """비교 그룹 키: (시설 키(홀·별칭 정규화), start_date, end_date, kind).

    v2 부터 첫 요소가 `canonical_venue()`(홀·별칭을 접은 시설 키)다.
    같은 시설 안에서 홀이 다르면 그룹 안에서도 `venues_compatible()` 로 걸러 짝짓지 않는다.
    """
    return (
        canonical_venue(ev.get("venue_name")),
        str(ev.get("start_date") or "").strip(),
        str(ev.get("end_date") or "").strip(),
        str(ev.get("kind") or "").strip(),
    )


def dedupe_events(data: dict[str, Any], *, applied_at: str | None = None,
                  include_same_source: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """events_cache.json 딕셔너리를 받아 중복을 정리한 새 딕셔너리와 검증 보고서를 돌려준다.

    입력은 바뀌지 않는다(copy 후 처리).
    · 출처가 다른 쌍은 match_titles()로 판정해 병합한다.
    · 같은 출처끼리 쌍은 strong_same_source_match()의 엄격한 조건으로만 병합한다
      (include_same_source=True이면 같은 출처에도 match_titles()를 그대로 적용).
    """
    out_data = copy.deepcopy(data)
    events_in: list[dict[str, Any]] = list(out_data.get("events") or [])
    n_before = len(events_in)

    # v2.1: note == '전시' 인데 kind == '공연' 인 오분류를 그룹화 전에 먼저 바로잡는다.
    kind_fixes, kind_audit = fix_kind_from_note(events_in)

    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for ev in events_in:
        key = _group_key(ev)
        if not key[0] or not key[1] or not key[2] or not key[3]:
            continue  # 장소·기간·분류가 비면 비교하지 않고 그대로 둔다
        groups[key].append(ev)

    drop_ids: set[str] = set()
    pairs_report: list[dict[str, Any]] = []
    clusters_report: list[dict[str, Any]] = []
    enriched_report: list[dict[str, Any]] = []
    unmatched_same_key: list[dict[str, Any]] = []

    for gkey, members in groups.items():
        if len(members) < 2:
            continue
        # 우선순위 순으로 정렬해 앞선 건을 대표 후보로 삼는다.
        ordered = sorted(members, key=rep_sort_key)
        sigs = {id(ev): title_signature(ev.get("title")) for ev in ordered}
        sub_norms = {id(ev): subtitle_norm(ev.get("title")) for ev in ordered}
        sub_meaningful = {id(ev): subtitle_meaningful(ev.get("title")) for ev in ordered}
        consumed: set[int] = set()

        for i, rep in enumerate(ordered):
            if id(rep) in consumed:
                continue
            partners: list[dict[str, Any]] = []
            for cand in ordered[i + 1:]:
                if id(cand) in consumed:
                    continue
                # v2: 같은 시설이라도 서로 다른 홀이 명시된 두 건은 비교하지 않는다.
                if not venues_compatible(rep.get("venue_name"), cand.get("venue_name")):
                    continue
                same_source = cand.get("source") == rep.get("source")
                if same_source:
                    m = (match_titles(sigs[id(rep)], sigs[id(cand)]) if include_same_source
                         else strong_same_source_match(sigs[id(rep)], sigs[id(cand)]))
                    if m["match"]:
                        m = dict(m, rule="same_source_strong:" + m["rule"])
                else:
                    m = match_titles(sigs[id(rep)], sigs[id(cand)])
                if not m["match"]:
                    # v2.1 R6: 부제 생략형 부분 문자열 포함(기존 규칙에 걸리지 않은 쌍에만 적용)
                    m = subtitle_containment(rep.get("title"), cand.get("title"))
                    if m["match"] and same_source:
                        m = dict(m, rule="same_source:" + m["rule"])
                if m["match"]:
                    partners.append(cand)
                    r_ca, r_ha = venue_identity(rep.get("venue_name"))
                    c_ca, c_ha = venue_identity(cand.get("venue_name"))
                    pairs_report.append({
                        "group": {"venue_name": rep.get("venue_name"), "kind": rep.get("kind"),
                                  "start_date": rep.get("start_date"), "end_date": rep.get("end_date"),
                                  "venue_canonical": r_ca},
                        "kept": {"id": rep.get("id"), "source": rep.get("source"), "title": rep.get("title"),
                                 "venue_name": rep.get("venue_name"), "venue_hall": r_ha},
                        "dropped": {"id": cand.get("id"), "source": cand.get("source"), "title": cand.get("title"),
                                    "venue_name": cand.get("venue_name"), "venue_hall": c_ha},
                        "venue_alias_applied": (r_ca == c_ca and normalize_venue(rep.get("venue_name")) != normalize_venue(cand.get("venue_name"))),
                        "venue_hall_resolved": (r_ha != c_ha),
                        "cross_source": not same_source,
                        "rule": m["rule"], "score": m["score"], "shared": m.get("shared", []),
                        "subtitle_rule": ("subtitle_containment" in m["rule"]),
                        "subtitle_short_norm": m.get("short_norm"), "subtitle_long_norm": m.get("long_norm"),
                    })
            if not partners:
                continue

            # 병합: 빈 칸 보충 → 병합 근거 기록 → dropped 처리
            filled = enrich_event(rep, partners)
            if filled:
                enriched_report.append({"id": rep.get("id"), "title": rep.get("title"),
                                        "filled": filled})
            for p in partners:
                _add_provenance(rep, p)
                consumed.add(id(p))
                drop_ids.add(str(p.get("id")))

            clusters_report.append({
                "kept": {"id": rep.get("id"), "source": rep.get("source"), "title": rep.get("title"),
                         "rank": source_rank(rep)},
                "merged": [{"id": p.get("id"), "source": p.get("source"), "title": p.get("title")}
                           for p in partners],
                "venue_name": rep.get("venue_name"), "kind": rep.get("kind"),
                "start_date": rep.get("start_date"), "end_date": rep.get("end_date"),
                "enriched_fields": [f["field"] for f in filled],
            })

        # 같은 장소·기간·분류인데 병합하지 않고 남긴 교차출처 쌍(오병합 안 됨을 검토하기 위한 목록)
        remaining = [ev for ev in ordered if id(ev) not in consumed]
        for x in range(len(remaining)):
            for y in range(x + 1, len(remaining)):
                a, b = remaining[x], remaining[y]
                if a.get("source") != b.get("source"):
                    if not venues_compatible(a.get("venue_name"), b.get("venue_name")):
                        continue
                    m = match_titles(sigs[id(a)], sigs[id(b)])
                    if not m["match"]:
                        m = subtitle_containment(a.get("title"), b.get("title"))
                    if not m["match"]:
                        unmatched_same_key.append({
                            "venue_name": a.get("venue_name"), "kind": a.get("kind"),
                            "start_date": a.get("start_date"), "end_date": a.get("end_date"),
                            "a": {"id": a.get("id"), "source": a.get("source"), "title": a.get("title")},
                            "b": {"id": b.get("id"), "source": b.get("source"), "title": b.get("title")},
                        })

    events_after = [ev for ev in events_in if str(ev.get("id")) not in drop_ids]
    n_after = len(events_after)
    out_data["events"] = events_after

    # ── totals 갱신 ──────────────────────────────────────────────────────────
    totals = dict(out_data.get("totals") or {})
    exhibitions = sum(1 for e in events_after if e.get("kind") == "전시")
    performances = sum(1 for e in events_after if e.get("kind") == "공연")
    venues = len({str(e.get("venue_name") or "").strip() for e in events_after if str(e.get("venue_name") or "").strip()})
    sido_missing = sum(1 for e in events_after if not str(e.get("sido") or "").strip())
    totals.update({"events": n_after, "exhibitions": exhibitions, "performances": performances,
                   "venues": venues, "sido_missing": sido_missing})
    out_data["totals"] = totals

    # ── adjustments 갱신(기존 카운터에 이번 패스 실적을 더함) ─────────────────
    adjustments = dict(out_data.get("adjustments") or {})
    if adjustments:
        adjustments["dedupe_clusters"] = int(adjustments.get("dedupe_clusters") or 0) + len(clusters_report)
        adjustments["dedupe_removed"] = int(adjustments.get("dedupe_removed") or 0) + (n_before - n_after)
        out_data["adjustments"] = adjustments

    applied = applied_at or _dt.datetime.now().astimezone().isoformat(timespec="seconds")
    report = {
        "module": "dedupe_events.py",
        "version": "v2.1-venue-alias-kind-substring",
        "applied_at": applied,
        "venue_alias_groups": len(VENUE_ALIAS_GROUPS),
        "venue_alias_count": len(_VENUE_LOOKUP),
        "input_events": n_before,
        "output_events": n_after,
        "clusters": len(clusters_report),
        "removed": n_before - n_after,
        "pairs": len(pairs_report),
        "cross_source_pairs": sum(1 for p in pairs_report if p.get("cross_source")),
        "same_source_pairs": sum(1 for p in pairs_report if not p.get("cross_source")),
        "kind_checked": len(kind_audit),
        "kind_fixed": len(kind_fixes),
        "kind_fix": kind_fixes,
        "kind_skipped": [r for r in kind_audit if not r["eligible"]],
        "kind_candidates": kind_audit,
        "subtitle_rule_pairs": sum(1 for p in pairs_report if p.get("subtitle_rule")),
        "pair_list": pairs_report,
        "clusters_detail": clusters_report,
        "enriched_events": len(enriched_report),
        "enrichment": enriched_report,
        "unmatched_cross_source_same_key": unmatched_same_key,
        "totals_before": dict(data.get("totals") or {}),
        "totals_after": totals,
        "adjustments_after": out_data.get("adjustments"),
    }
    return out_data, report


# ──────────────────────────────────────────────────────────────────────────────
# 5) CLI
# ──────────────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="《전국 전시·공연 찾기》 events_cache 교차출처 중복 제거 (v2.1: 홀·별칭 정규화 + kind 보정 + 부제 생략 부분 문자열 병합)")
    ap.add_argument("--in", dest="inp", required=True, help="입력 events_cache.json 경로")
    ap.add_argument("--out", dest="out", required=True, help="정제된 events_cache.json 출력 경로")
    ap.add_argument("--report", default="", help="검증 보고서(JSON) 출력 경로(선택)")
    ap.add_argument("--applied-at", default="", help="적용 시각(ISO8601). 기본은 현재 시각")
    ap.add_argument("--dry-run", action="store_true", help="계산만 하고 파일을 쓰지 않는다")
    ap.add_argument("--include-same-source", action="store_true",
                    help="같은 출처끼리의 쌍도 비교한다(기본은 교차출처만)")
    a = ap.parse_args(argv)

    with open(a.inp, encoding="utf-8") as f:
        data = json.load(f)
    cleaned, report = dedupe_events(data, applied_at=a.applied_at or None,
                                    include_same_source=a.include_same_source)
    print(json.dumps({k: report[k] for k in ("input_events", "output_events", "clusters", "removed",
                                             "pairs", "enriched_events", "kind_checked", "kind_fixed",
                                             "subtitle_rule_pairs")}, ensure_ascii=False))
    if not a.dry_run:
        # 원본과 같은 직렬화 형식(ensure_ascii=False, indent=1, 끝 개행 없음)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False, indent=1)
        if a.report:
            with open(a.report, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
