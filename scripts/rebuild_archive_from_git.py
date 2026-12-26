#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""git 이력의 events_cache.json 스냅샷을 과거→현재 순으로 모두 합쳐 archive/ 누적 아카이브를 복원한다.

  git log --all --format="%H %ct" -- events_cache.json
        → 커밋 시각 순으로 정렬
        → 각 커밋의 events_cache.json(git show <sha>:events_cache.json)을 읽어
          scripts/archive_events.py 의 merge_events() 로 합친다
        → archive/events_archive_all.json · archive/events_YYYY.json · archive/summary.json 기록

수집 날짜(seen_date)는 스냅샷의 generated_at(한국 날짜)을 쓰고, 없으면 커밋 시각의 한국 날짜를 쓴다.
한 번 만든 아카이브를 지우고 다시 만들 때만 쓴다(평소 매일 갱신은 update_events.py → archive_events.accumulate).

사용: python3 scripts/rebuild_archive_from_git.py [--repo .] [--archive-dir archive] [--verbose]
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import archive_events  # noqa: E402

KST = archive_events.KST
CACHE_PATH = "events_cache.json"


def git(args, repo):
    return subprocess.check_output(["git", "-C", repo] + args)


def snapshot_commits(repo):
    """[(epoch, sha)] — events_cache.json을 건드린 커밋을 시각 순으로."""
    out = git(["log", "--all", "--format=%H %ct", "--", CACHE_PATH], repo).decode("utf-8")
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2:
            rows.append((int(parts[1]), parts[0]))
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows


def kst_day(epoch):
    return datetime.datetime.fromtimestamp(epoch, KST).date().isoformat()


def rebuild(repo, archive_dir, verbose=False):
    rows = snapshot_commits(repo)
    if not rows:
        raise SystemExit("git 이력에서 events_cache.json 스냅샷을 찾지 못했습니다: %s" % repo)
    state = archive_events.empty_state()
    per_day = {}
    latest_gen = None
    for epoch, sha in rows:
        try:
            raw = git(["show", "%s:%s" % (sha, CACHE_PATH)], repo)
            cache = json.loads(raw.decode("utf-8"))
        except (subprocess.CalledProcessError, ValueError) as exc:
            print("::warning::스냅샷 건너뜀 %s: %s" % (sha[:7], exc))
            continue
        events = cache.get("events") or []
        day = archive_events.snapshot_date(cache, fallback=kst_day(epoch))
        stats = archive_events.merge_events(state, events, day)
        state["snapshots_merged"] += 1
        state["first_snapshot_date"] = day if not state["first_snapshot_date"] else min(state["first_snapshot_date"], day)
        state["last_snapshot_date"] = day if not state["last_snapshot_date"] else max(state["last_snapshot_date"], day)
        latest_gen = cache.get("generated_at") or latest_gen
        per_day[day] = per_day.get(day, 0) + 1
        if verbose:
            print("· %s %s %s  입력 %4d → 새 %3d · 갱신 %4d (누적 %d)"
                  % (sha[:7], kst_day(epoch), day, stats["input"], stats["added"], stats["updated"], len(state["events"])))
    state["latest_cache_generated_at"] = latest_gen
    written, summary = archive_events.write_archive(state, archive_dir)
    return {"snapshots": state["snapshots_merged"], "days": len(per_day),
            "total": len(state["events"]), "summary": summary, "written": written}


def main():
    ap = argparse.ArgumentParser(description="git 이력의 events_cache.json으로 archive/ 누적 아카이브 복원")
    ap.add_argument("--repo", default=archive_events.ROOT)
    ap.add_argument("--archive-dir", default=os.path.join(archive_events.ROOT, "archive"))
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    res = rebuild(args.repo, args.archive_dir, verbose=args.verbose)
    t = res["summary"]["totals"]
    print("· 스냅샷 %d개(%d일치) 복원 → 전체 %d건 (전시 %d · 공연 %d)"
          % (res["snapshots"], res["days"], t["events"], t["exhibitions"], t["performances"]))
    print("· 처음 수집 %s · 마지막 수집 %s" % (t["first_seen_min"], t["last_seen_max"]))
    print("· 연도별: " + " · ".join("%s %d건" % (k, v["events"]) for k, v in res["summary"]["year_files"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
