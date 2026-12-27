#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""《전국 전시·공연 찾기》 events_cache.json 교차출처 중복 제거(dedupe) 모듈.

적용 대상
  * 같은 장소(venue_name 정규화) · 같은 기간(start_date·end_date) · 같은 분류(kind) 안에서
    출처가 다른 두 일정의 제목이 사실상 같은 작품·공연이면 한 건으로 병합한다.
  * 대표 건 우선순위: 기관 공식 홈페이지 > KOPIS(공연) > 서울 열린데이터광장 > 공공데이터포털(cultureinfo) > 기타
  * 대표 건의 빈 필드(poster·fee·url·note·time_text·place·addr·gps_x·gps_y·facility_id·sido)를
    병합 대상의 다른 출처 자료로 보충(enrich)한다.
  * 오병합 방지: 제목 핵심어의 포함 관계 또는 토큰 겹침이 충분할 때만 병합한다.
    (같은 장소·날짜라도 서로 다른 작품·연주자는 합치지 않는다.)

스키마 호환
  * events_cache.json 최상위 키·자료형·배열 순서를 유지한다.
  * events 항목의 기존 필드 구조를 유지하고, 병합 근거는 기존 데이터가 이미 쓰는
    `also_in`(다른 출처에서 같은 일정으로 확인된 사본) · `merged_from`(병합해 없앤 id) 형식으로 남긴다.
  * totals·adjustments의 건수도 함께 갱신한다.

사용법
  python3 dedupe_events.py --in events_cache.json --out events_cache_cleaned.json \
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


def normalize_venue(name: str | None) -> str:
    """장소명 정규화: NFKC·소문자·공백/구두점 제거. [마포]/[부산] 같은 지역 표기는 남긴다."""
    s = unicodedata.normalize("NFKC", str(name or "")).lower()
    s = re.sub(r"[\s\u00a0\u3000]+", "", s)
    s = re.sub(r"[·・ㆍ.,\-\u2010-\u2015'\"‘’“”<>〈〉《》:;／/\\_]+", "", s)
    return s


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
    return (
        normalize_venue(ev.get("venue_name")),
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
        consumed: set[int] = set()

        for i, rep in enumerate(ordered):
            if id(rep) in consumed:
                continue
            partners: list[dict[str, Any]] = []
            for cand in ordered[i + 1:]:
                if id(cand) in consumed:
                    continue
                same_source = cand.get("source") == rep.get("source")
                if same_source:
                    m = (match_titles(sigs[id(rep)], sigs[id(cand)]) if include_same_source
                         else strong_same_source_match(sigs[id(rep)], sigs[id(cand)]))
                    if m["match"]:
                        m = dict(m, rule="same_source_strong:" + m["rule"])
                else:
                    m = match_titles(sigs[id(rep)], sigs[id(cand)])
                if m["match"]:
                    partners.append(cand)
                    pairs_report.append({
                        "group": {"venue_name": rep.get("venue_name"), "kind": rep.get("kind"),
                                  "start_date": rep.get("start_date"), "end_date": rep.get("end_date")},
                        "kept": {"id": rep.get("id"), "source": rep.get("source"), "title": rep.get("title")},
                        "dropped": {"id": cand.get("id"), "source": cand.get("source"), "title": cand.get("title")},
                        "cross_source": not same_source,
                        "rule": m["rule"], "score": m["score"], "shared": m.get("shared", []),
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
                    m = match_titles(sigs[id(a)], sigs[id(b)])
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
        "applied_at": applied,
        "input_events": n_before,
        "output_events": n_after,
        "clusters": len(clusters_report),
        "removed": n_before - n_after,
        "pairs": len(pairs_report),
        "cross_source_pairs": sum(1 for p in pairs_report if p.get("cross_source")),
        "same_source_pairs": sum(1 for p in pairs_report if not p.get("cross_source")),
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
    ap = argparse.ArgumentParser(description="《전국 전시·공연 찾기》 events_cache 교차출처 중복 제거")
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
                                             "pairs", "enriched_events")}, ensure_ascii=False))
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
