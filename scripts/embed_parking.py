#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""주변 주차장 매칭 결과(모이 @moi2)를 두 검색기 HTML에 심는다 — 2026-12-14.

심는 곳
  1) index.html          … `var PARK_EMB = {...};` 한 줄 (핫토픽 줄 다음)
  2) park-golf/index.html … `window.PARKING_DATA = {...};` 한 줄 (PARKGOLF_SRC 줄 다음)

바꾸는 것은 그 한 줄뿐이고, 나머지 화면·스크립트·스타일은 건드리지 않는다.
scripts/embed.py(매일 06:00 자동 갱신)는 EVENTS_EMB·EVENTS_META·HOT_TOPICS_EMB 세 줄만
다시 심으므로 이 줄은 그대로 남는다. 이 스크립트도 그 세 줄과 겹치지 않게 확인하고 쓴다.

입력(기본값은 작업 폴더의 내려받은 최신본)
  --exhib    2026-12-13_전시관_주변_주차장_매칭/parking_near.json      (1,510곳 · 2,436건)
  --parkgolf 2026-12-13_파크골프_주차장_매칭/parkgolf_parking_near.json (703곳 · 779건)

화면에 쓰는 필드만 남겨 용량을 줄인다(항목 배열 순서).
  [0] n 주차장명  [1] a 주소  [2] d 거리(m)  [3] k 공영·민영  [4] f 무료·유료·혼합
  [5] r 요금 요약 [6] o 운영시간  [7] c 주차면수  [8] v 자료 기준일
값이 없는 칸은 빈 문자열로 두고, 뒤쪽 빈 칸은 잘라 낸다(화면에서 빈 값은 감춘다).

사용: python3 scripts/embed_parking.py [--exhib 경로] [--parkgolf 경로] [--html 경로] [--html-pg 경로]
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

EXH_START = "  var PARK_EMB = "                    # index.html 자리
EXH_MARK = "  /* 🅿️ 주변 주차장 —"
PG_START = "window.PARKING_DATA = "                 # park-golf/index.html 자리
PG_MARK = "/* 🅿️ 주변 주차장 —"

# embed.py가 매일 다시 심는 줄 — 여기와 겹치면 안 된다.
PROTECTED = ("var EVENTS_EMB = ", "\n  var EVENTS_META = ", "var HOT_TOPICS_EMB = ")


def fail(msg):
    print("주차장 임베드 실패: %s" % msg, file=sys.stderr)
    raise SystemExit(1)


def compact(path):
    """매칭 JSON → 화면용 짧은 구조. (meta, {시설id: {q, l}})"""
    if not os.path.isfile(path):
        fail("파일이 없습니다: %s" % path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    near = data.get("near")
    if not isinstance(near, dict) or not near:
        fail("near 가 비었습니다: %s" % path)
    out = {}
    entries = 0
    for fid, v in near.items():
        rows = []
        for it in v.get("list") or []:
            row = [it.get("n") or "", it.get("a") or "", int(it.get("d") or 0),
                   it.get("k") or "", it.get("f") or "", it.get("r") or "",
                   it.get("o") or "", int(it.get("c") or 0) or "", it.get("v") or ""]
            while row and row[-1] == "":
                row.pop()
            rows.append(row)
            entries += 1
        out[fid] = {"q": v.get("q") or "", "l": rows}
    src = data.get("meta") or {}
    meta = {"generated": src.get("generated") or "", "radius_m": src.get("radius_m") or 1000,
            "limit": src.get("limit") or 3, "facilities": len(out), "entries": entries,
            "source": "공공데이터포털 전국주차장정보표준데이터(15012896) · 모이(@moi2) 매칭"}
    return meta, out, entries


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def replace_line(src, start, payload, label):
    """`start`로 시작하는 한 줄을 payload로 바꾼다. 없으면 새로 넣을 자리를 찾는다."""
    i = src.find(start)
    if i >= 0:
        j = src.find("\n", i)
        if j < 0:
            fail("%s 줄 끝을 찾지 못했습니다" % label)
        return src[:i] + start + payload + ";" + src[j:]
    return None


def insert_line(src, anchor, text, label):
    """anchor로 시작하는 줄 다음에 text 한 줄을 넣는다."""
    i = src.find(anchor)
    if i < 0:
        fail("%s 자리를 찾지 못했습니다(넣을 곳 없음)" % label)
    j = src.find("\n", i)
    if j < 0:
        fail("%s 줄 끝을 찾지 못했습니다" % label)
    return src[:j + 1] + text + "\n" + src[j + 1:]


def check_protected(before, after):
    for p in PROTECTED:
        if before.count(p) != after.count(p):
            fail("보호 줄(%s)이 달라졌습니다(중단)" % p.strip())


def write_verified(path, before, after, start, expect_entries, label):
    """사본에 먼저 쓰고, 다시 읽어 그 줄을 JSON으로 풀어 본 뒤 바꾼다."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(after)
    with open(tmp, encoding="utf-8", newline="") as f:
        back = f.read()
    if back != after:
        os.remove(tmp)
        fail("%s 사본이 원본과 다릅니다(중단)" % label)
    i = back.find(start)
    j = back.find("\n", i)
    text = back[i + len(start):j].rstrip()
    if text.endswith(";"):
        text = text[:-1]
    try:
        got = json.loads(text)
    except ValueError as e:
        os.remove(tmp)
        fail("%s 심은 데이터를 다시 읽지 못했습니다: %s" % (label, e))
    if start == EXH_START:
        n = sum(len(v["l"]) for v in got["d"].values())
        if n != expect_entries:
            os.remove(tmp)
            fail("%s 주차장 항목 수가 다릅니다(%d ≠ %d)" % (label, n, expect_entries))
    else:
        n = sum(len(v["l"]) for v in got.values())
        if n != expect_entries:
            os.remove(tmp)
            fail("%s 주차장 항목 수가 다릅니다(%d ≠ %d)" % (label, n, expect_entries))
    if "</script" in text.lower():
        os.remove(tmp)
        fail("%s 심은 데이터에 </script 문자열이 있습니다(중단)" % label)
    check_protected(before, back)
    os.replace(tmp, path)
    return n


def main():
    ap = argparse.ArgumentParser(description="주변 주차장 데이터를 검색기 HTML에 심는다")
    ap.add_argument("--exhib", default=os.path.join(ROOT, "..", "downloads",
                    "2026-12-13-moi-parking-v2", "parking_near.json"))
    ap.add_argument("--parkgolf", default=os.path.join(ROOT, "..", "downloads",
                    "2026-12-13-moi-parkgolf-parking", "parkgolf_parking_near.json"))
    ap.add_argument("--html", default=os.path.join(ROOT, "index.html"))
    ap.add_argument("--html-pg", default=os.path.join(ROOT, "park-golf", "index.html"))
    args = ap.parse_args()

    # ── 전시·공연 찾기 ─────────────────────────────────────────
    emeta, eout, ecount = compact(args.exhib)
    esrc = open(args.html, encoding="utf-8").read()
    payload = dump({"meta": emeta, "d": eout})
    new = replace_line(esrc, EXH_START, payload, "index.html PARK_EMB")
    if new is None:
        block = (EXH_MARK + " 공공데이터 주차장 18,581곳을 시설 좌표와 매칭한 결과"
                 "(1km·최대 3곳). scripts/embed_parking.py가 이 줄만 바꾼다 */\n"
                 + "  " + EXH_START.lstrip() + payload + ";")
        new = insert_line(esrc, "  var HOT_TOPICS_EMB = ", block, "index.html")
    ecount2 = write_verified(args.html, esrc, new, EXH_START, ecount, "index.html")
    print("· index.html: 시설 %d곳 · 주차장 항목 %d건 심음 (%.1f KB)"
          % (len(eout), ecount2, os.path.getsize(args.html) / 1024))

    # ── 파크골프장 찾기 ───────────────────────────────────────
    pmeta, pout, pcount = compact(args.parkgolf)
    psrc = open(args.html_pg, encoding="utf-8").read()
    payload = dump(pout)
    new = replace_line(psrc, PG_START, payload, "park-golf PARKING_DATA")
    if new is None:
        block = (PG_MARK + " 공공데이터 주차장 18,581곳을 구장 좌표와 매칭한 결과"
                 "(1km·최대 3곳). scripts/embed_parking.py가 이 줄만 바꾼다 */\n"
                 + PG_START + payload + ";")
        new = insert_line(psrc, "window.PARKGOLF_SRC = ", block, "park-golf")
    pcount2 = write_verified(args.html_pg, psrc, new, PG_START, pcount, "park-golf")
    print("· park-golf/index.html: 구장 %d곳 · 주차장 항목 %d건 심음 (%.1f KB)"
          % (len(pout), pcount2, os.path.getsize(args.html_pg) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
