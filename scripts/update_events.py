#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""전시·공연 데이터를 새로 모아 index.html을 갱신한다 — GitHub Actions용 한 번 실행 스크립트.

하는 일
  1) scripts/fetch_culture_events.py 로 공식 출처 48곳(KOPIS·문화공공데이터광장·MMCA·ACC·국립중앙박물관·세종문화회관 …
     2026-12-12 추가: 호암미술관·대림미술관/디뮤지엄/D PUBLIC PROJECT·뮤지엄산,
     그리고 일민·아트선재·아르코·세계문자·항공·민속(본관+파주)·소마·백남준·경기도·환기 10곳,
     2026-12-17 추가: 서울공예·울산·독립기념관 + 대학박물관 11곳)를
     새로 수집해 events_cache.json 을 만든다. 수집기가 수집 직후 지방 국립박물관 13곳
     (`(가제)` 사본 병합·공식 날짜 보정, scripts/dedup_national_museums.py)과 2·3순위 전시관의
     API 사본 중복(scripts/fetch_extra_museums_tier2.py·tier3.py 의 `merge_*_duplicates()`)을 처리한다.
  2) 포스터가 비어 있는 전시 중 공식 페이지에서 확인해 둔 대체 이미지(scripts/poster_fallback.json)를 채운다.
  3) scripts/embed.py 로 index.html 의 EVENTS_EMB·EVENTS_META 두 줄만 바꿔 심는다.
     화면(기간 `오늘/이번 주말/전체`·유형 `전체/전시/공연` 버튼, 포스터, 설명, 마감 D-n, 전남광주 통합,
     PC 반응형 등)은 그대로 둔다.
  4) scripts/archive_events.py 로 archive/ 누적 아카이브에 합친다(events_archive_all.json·events_YYYY.json·summary.json).
     한 번이라도 수집된 일정을 id 기준으로 중복 없이 쌓고 first_seen·last_seen 을 남긴다.
     아카이브는 검색기 화면(index.html)에는 심지 않는다. 실패해도 수집·임베드 결과는 그대로 두고 경고만 남긴다
     (아카이브는 git 이력에서 scripts/rebuild_archive_from_git.py 로 언제든 다시 만들 수 있다).

필요한 환경변수(없으면 그 출처만 건너뛰고 나머지로 계속한다)
  KOPIS_API_KEY     공연예술통합전산망 인증키
  CULTURE_API_KEY   문화공공데이터광장 전시정보 서비스키

사용: python3 scripts/update_events.py [--days 120] [--cache events_cache.json] [--html index.html]
                                  [--archive-dir archive] [--no-archive]
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MIN_EVENTS = 100          # 이보다 적으면 수집이 망가진 것으로 보고 실패한다
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def load_dotenv():
    """저장소 폴더의 .env(있다면)를 읽어 환경변수로 올린다. 이미 있는 값은 건드리지 않는다."""
    for path in (os.path.join(ROOT, ".env"), os.path.join(os.getcwd(), ".env")):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.lower().startswith("export "):
                    k = k[7:].strip()
                os.environ.setdefault(k, v.strip().strip('"').strip("'"))
        print("· .env 불러옴: %s" % path)
        return


def run(args):
    print("$ " + " ".join(args), flush=True)
    return subprocess.call(args)


def apply_poster_fallback(cache_path):
    """포스터 없는 항목에 확인된 대체 이미지를 채운다(현재는 문화공공데이터광장 전시 5건)."""
    fb_path = os.path.join(HERE, "poster_fallback.json")
    if not os.path.isfile(fb_path):
        return 0
    with open(fb_path, encoding="utf-8") as f:
        fallback = json.load(f)
    with open(cache_path, encoding="utf-8") as f:
        cache = json.load(f)
    filled = 0
    for e in cache.get("events", []):
        if e.get("poster"):
            continue
        url = fallback.get(e.get("id") or "")
        if url and str(url).startswith("https://"):
            e["poster"] = url
            filled += 1
    if filled:
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
    print("· 대체 포스터 %d건 채움" % filled)
    return filled


def main():
    ap = argparse.ArgumentParser(description="문화 일정 수집 + index.html 갱신")
    ap.add_argument("--days", type=int, default=120, help="오늘부터 며칠 뒤까지 모을지 (기본 120)")
    ap.add_argument("--only", default="",
                    help="일부 출처만 수집(mmca,nmk,acc,sejong,kopis,culture,hoam,daelim,museumsan…) — 손으로 확인할 때")
    ap.add_argument("--cache", default=os.path.join(ROOT, "events_cache.json"))
    ap.add_argument("--html", default=os.path.join(ROOT, "index.html"))
    ap.add_argument("--archive-dir", default=os.path.join(ROOT, "archive"),
                    help="누적 아카이브 폴더 (기본: 저장소의 archive/)")
    ap.add_argument("--no-archive", action="store_true", help="누적 아카이브 갱신을 건너뛴다")
    args = ap.parse_args()

    load_dotenv()
    missing = [k for k in ("KOPIS_API_KEY", "CULTURE_API_KEY", "DATA_GO_KR_API_KEY", "SEOUL_API_KEY")
               if not os.environ.get(k)]
    if missing:
        print("::warning::인증키 없음: %s — 해당 출처는 건너뜁니다" % ", ".join(missing))

    # 1) 수집 — 한 출처가 실패해도 수집기는 이전 데이터로 채우고 계속한다.
    cmd = [sys.executable, os.path.join(HERE, "fetch_culture_events.py"),
           "--out", args.cache, "--days", str(args.days)]
    if args.only:
        cmd += ["--only", args.only]
    rc = run(cmd)
    if not os.path.isfile(args.cache):
        print("::error::캐시 파일이 만들어지지 않았습니다: %s" % args.cache)
        return 1

    with open(args.cache, encoding="utf-8") as f:
        cache = json.load(f)
    events = cache.get("events") or []
    print("· 수집 %d건 (전시 %s · 공연 %s)"
          % (len(events), (cache.get("totals") or {}).get("exhibitions", "?"),
             (cache.get("totals") or {}).get("performances", "?")))
    if len(events) < MIN_EVENTS:
        print("::error::수집된 일정이 %d건뿐이라 갱신을 멈춥니다(기준 %d건)" % (len(events), MIN_EVENTS))
        return 1
    if rc != 0:
        failed = [s.get("id") for s in cache.get("sources", []) if s.get("status") == "failed"]
        print("::warning::일부 출처 실패(%s) — 나머지 출처 데이터로 계속합니다"
              % ", ".join(str(x) for x in failed))

    # 2) 포스터 보강
    apply_poster_fallback(args.cache)

    # 3) index.html에 심기
    rc2 = run([sys.executable, os.path.join(HERE, "embed.py"), args.html, args.cache])
    if rc2 != 0:
        print("::error::index.html 임베드 실패")
        return 1

    # 4) 누적 아카이브 — 오늘 수집분을 archive/ 에 합친다(화면에는 심지 않는다).
    if not args.no_archive:
        try:
            import archive_events
            res = archive_events.accumulate(args.cache, args.archive_dir)
            if res.get("skipped"):
                print("· 누적 아카이브: 이미 반영한 스냅샷이라 건너뜀 (전체 %d건)" % res.get("total", 0))
        except Exception as exc:              # 아카이브 실패가 오늘의 수집·화면 갱신을 막지 않게
            print("::warning::누적 아카이브 갱신 실패(화면 갱신은 그대로 반영): %s" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
