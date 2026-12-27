#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수집 견고성 검증 — 2026-12-14 보강분(타임아웃·재시도·호스트 건너뛰기·직전분 유지·2차 수집).

실제 API를 부르지 않는 오프라인 시험이다. 네트워크를 타지 않으므로
GitHub Actions 밖에서도 그대로 돌릴 수 있다.

    python3 scripts/test_fetch_robustness.py

무엇을 확인하나
  1) 요청 한 번의 제한 시간이 40초로 늘었는지, 재시도 간격이 2·4·8초로 벌어지는지
  2) 응답이 없는 호스트는 연속 3번 실패 뒤 이번 실행에서 건너뛰는지(20분 낭비 방지)
  3) 한 출처가 예외·0건·급감일 때 직전 수집분이 0건으로 날아가지 않는지
  4) 1차에서 실패한 출처를 2차에서 회복하는지
"""
import json
import os
import socket
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

os.environ.setdefault("CULTURE_SECOND_PASS_WAIT", "0")
import importlib                                            # noqa: E402
FC = importlib.import_module("fetch_culture_events")


def sample_events(n, source="fake"):
    """실제 캐시(events_cache.json)에서 그대로 떼어 온 레코드 — 스키마가 화면과 같다."""
    path = os.path.join(ROOT, "events_cache.json")
    with open(path, encoding="utf-8") as f:
        cache = json.load(f)
    picked = []
    for e in cache["events"]:
        if e.get("kind") != "전시":
            continue
        e = dict(e)
        e["source"] = source
        e["id"] = "%s:%d" % (source, len(picked))
        e["url"] = "https://example.org/%s/%d" % (source, len(picked))
        picked.append(e)
        if len(picked) >= n:
            break
    return picked


def run_main(prev_events, collector, tmpdir, second_pass="0"):
    """SOURCES를 가짜 출처 하나로 바꾸고 main()을 한 번 돌린다."""
    out = os.path.join(tmpdir, "cache.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"schema_version": "1.0", "generated_at": "2026-12-14T00:00:00+09:00",
                   "totals": {"events": len(prev_events)},
                   "sources": [{"id": "fake", "name": "가짜 출처", "url": "https://example.org",
                                "status": "ok", "count": len(prev_events), "message": ""}],
                   "events": prev_events}, f, ensure_ascii=False)
    os.environ["CULTURE_SECOND_PASS"] = second_pass
    FC.SECOND_PASS = (second_pass != "0")
    old_sources, old_argv = FC.SOURCES, sys.argv
    # 2026-12-27 추가: scripts/manual_events.json 이 이 시험의 가짜 출처 결과에 섞이지 않게
    # 다른(없는) 파일을 가리킨다 — manual_events 합치기 자체는 test_manual_events.py 가 검증한다.
    old_manual = os.environ.get("CULTURE_MANUAL_EVENTS")
    os.environ["CULTURE_MANUAL_EVENTS"] = os.path.join(tmpdir, "no_manual_events.json")
    FC.SOURCES = [("fake", "가짜 출처", "https://example.org", collector)]
    sys.argv = ["fetch_culture_events.py", "--out", out, "--days", "120"]
    try:
        code = FC.main()
    finally:
        FC.SOURCES, sys.argv = old_sources, old_argv
        if old_manual is None:
            os.environ.pop("CULTURE_MANUAL_EVENTS", None)
        else:
            os.environ["CULTURE_MANUAL_EVENTS"] = old_manual
    with open(out, encoding="utf-8") as f:
        cache = json.load(f)
    return code, cache


class HostGuardTest(unittest.TestCase):
    def setUp(self):
        FC.reset_host_guard()
        self.calls = 0
        self.orig = FC.urllib.request.urlopen

    def tearDown(self):
        FC.urllib.request.urlopen = self.orig
        FC.reset_host_guard()

    def _blackhole(self):
        def boom(*a, **k):
            self.calls += 1
            raise socket.timeout("timed out")
        FC.urllib.request.urlopen = boom

    def test_timeout_is_forty_seconds(self):
        self.assertGreaterEqual(FC.FETCH_TIMEOUT, 40)

    def test_backoff_grows_and_is_capped(self):
        self.assertTrue(1.9 <= FC._backoff(0) <= 2.9)
        self.assertTrue(3.9 <= FC._backoff(1) <= 4.9)
        self.assertTrue(FC._backoff(6) <= FC.BACKOFF_CAP + 0.8)

    def test_dead_host_is_skipped_after_streak(self):
        self._blackhole()
        with self.assertRaises(Exception):
            FC.fetch("https://dead.example/a", retries=2)
        self.assertEqual(self.calls, 3)                    # 한 요청에 3번까지만
        with self.assertRaises(TimeoutError):              # 그 뒤로는 기다리지 않는다
            FC.fetch("https://dead.example/b", retries=2)
        self.assertEqual(self.calls, 3)                    # 연결 시도조차 하지 않음

    def test_cert_error_does_not_block_host(self):
        """인증서 체인만 깨진 사이트(간송) — 서버는 살아 있으므로 '먹통'으로 세지 않아야 한다."""
        import ssl as _ssl
        calls = []

        def fake(*a, **k):
            calls.append(k)
            if len(calls) <= 3:
                raise __import__("urllib.error", fromlist=["URLError"]).URLError(
                    _ssl.SSLCertVerificationError(1, "certificate verify failed"))
            class R:
                headers = type("H", (), {"get_content_charset": lambda self: "utf-8"})()
                def read(self):
                    return b"ok"
                def __enter__(self):
                    return self
                def __exit__(self, *x):
                    return False
            return R()

        FC.urllib.request.urlopen = fake
        with self.assertRaises(Exception):                  # 1차: 인증서 오류로 3번 실패
            FC.fetch("https://kansong.example/a", retries=2)
        self.assertFalse(FC._HOST_STATE.get("kansong.example") or {}.get("fails"))
        self.assertEqual(FC.fetch("https://kansong.example/a", retries=0), "ok")   # 검증 없이 재시도가 막히지 않음
        self.assertEqual(len(calls), 4)

    def test_other_hosts_still_tried(self):
        self._blackhole()
        with self.assertRaises(Exception):
            FC.fetch("https://dead.example/a", retries=2)
        with self.assertRaises(TimeoutError):              # 3번 실패로 이 호스트는 차단
            FC.fetch("https://dead.example/a2", retries=2)
        with self.assertRaises(Exception):
            FC.fetch("https://alive.example/a", retries=0)   # 다른 호스트는 그대로 시도
        self.assertEqual(self.calls, 4)                    # 3(먹통) + 0(건넘) + 1(다른 곳)


class KeepPreviousTest(unittest.TestCase):
    """출처가 실패·0건·급감해도 직전 수집분을 잃지 않는지."""

    def setUp(self):
        FC.reset_host_guard()
        self.tmp = tempfile.mkdtemp(prefix="culture-robust-")

    def test_exception_keeps_previous(self):
        prev = sample_events(6)
        def boom(days, verbose=True):
            raise RuntimeError("연결 실패")
        code, cache = run_main(prev, boom, self.tmp)
        self.assertEqual(code, 1)                                  # 실패는 그대로 알린다
        self.assertEqual(cache["totals"]["events"], 6)             # 데이터는 살아 있다
        st = cache["sources"][0]
        self.assertEqual(st["status"], "failed")
        self.assertEqual(st["count"], 6)

    def test_zero_without_error_keeps_previous(self):
        prev = sample_events(6)
        code, cache = run_main(prev, lambda days, verbose=True: ([], []), self.tmp)
        self.assertEqual(cache["totals"]["events"], 6)
        st = cache["sources"][0]
        self.assertEqual(st["status"], "failed")
        self.assertIn("직전 수집분", st["message"])

    def test_small_legit_source_can_become_zero(self):
        """직전 2건짜리(뮤지엄산처럼 원래 0건이 흔한 곳)는 0건을 그대로 받아들인다."""
        prev = sample_events(2)
        code, cache = run_main(prev, lambda days, verbose=True: ([], []), self.tmp)
        self.assertEqual(cache["totals"]["events"], 0)
        self.assertEqual(cache["sources"][0]["status"], "empty")

    def test_partial_drop_merges_previous(self):
        prev = sample_events(10)
        one = sample_events(1)
        code, cache = run_main(prev, lambda days, verbose=True: (one, []), self.tmp)
        self.assertGreaterEqual(cache["totals"]["events"], 10)     # 하나도 잃지 않는다
        st = cache["sources"][0]
        self.assertEqual(st["status"], "ok")
        self.assertIn("합침", st["message"])

    def test_second_pass_recovers(self):
        calls = {"n": 0}
        prev = sample_events(4)
        def flaky(days, verbose=True):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("<urlopen error timed out>")
            return sample_events(7, source="fake"), []
        code, cache = run_main(prev, flaky, self.tmp, second_pass="1")
        self.assertEqual(code, 0)                                  # 2차에서 회복 → 성공
        st = cache["sources"][0]
        self.assertEqual(st["status"], "ok")
        self.assertEqual(calls["n"], 2)
        self.assertIn("2차", st["message"])
        self.assertEqual(cache["retry_pass"]["recovered"], ["fake"])
        self.assertGreaterEqual(cache["totals"]["events"], 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
