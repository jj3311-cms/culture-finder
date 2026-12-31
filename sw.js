/* 《전국 전시·공연 찾기》 v1.31 (2026-12-31) — 최소 서비스 워커
 *
 * 원칙: '새 자료가 늘 이긴다.'
 *  · 캐시를 미리 채워 두지 않는다(precache 없음). 오프라인으로 강제하지 않는다.
 *  · 이 폴더(scope) 안의 같은 출처 GET 요청만 다룬다. 다른 사이트 요청·POST 등은 손대지 않는다.
 *  · HTML·events_cache.json을 포함한 모든 요청은 network-first + cache:"no-store"
 *    — 브라우저 HTTP 캐시도 건너뛰고 매번 네트워크에서 새로 받는다(모바일 뒤로가기 캐시 문제 방지).
 *  · 네트워크가 끊겼을 때만, 마지막으로 성공한 응답을 잠깐 보여 준다. 그것도 없으면 오류 응답.
 *  · data.go.kr 등 외부 API/이미지, Kakao/Naver 지도 링크는 건드리지 않는다.
 */
const CACHE_PREFIX = "culture-finder-";
const CACHE_NAME = "culture-finder-v131";
const MAX_CACHE_ENTRIES = 24;   /* 오프라인 대비로 남기는 최근 응답 수 상한(오래된 것부터 삭제) */

self.addEventListener("install", () => {
  /* 기다리지 않고 바로 새 워커로 — 이전 워커의 캐시가 화면을 붙잡지 않게 */
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((k) => k.startsWith(CACHE_PREFIX) && k !== CACHE_NAME)
          .map((k) => caches.delete(k))
      );
      await self.clients.claim();
    } catch (_) { /* 정리 실패가 등록을 막지 않게 */ }
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  let url;
  try { url = new URL(req.url); } catch (_) { return; }
  if (url.origin !== self.location.origin) return;            /* 외부 출처는 통과 */
  let scopePath;
  try { scopePath = new URL(self.registration.scope).pathname; } catch (_) { scopePath = "/"; }
  if (url.pathname.indexOf(scopePath) !== 0) return;          /* 이 검색기 폴더 밖은 통과 */
  event.respondWith(networkFirst(req));
});

async function networkFirst(req) {
  const cache = await caches.open(CACHE_NAME);
  try {
    /* no-store: HTTP 캐시·앞선 응답을 무시하고 항상 서버에서 새로 */
    const res = await fetch(req, { cache: "no-store" });
    if (res && res.ok && res.type === "basic") {
      try { await cache.put(req, res.clone()); await prune(cache); } catch (_) {}
    }
    return res;
  } catch (err) {
    /* 오프라인일 때만 — 마지막으로 성공한 응답 */
    try {
      const hit = await cache.match(req);
      if (hit) return hit;
      if (req.mode === "navigate") {
        const shell = await cache.match(new URL("./index.html", self.registration.scope).href);
        if (shell) return shell;
      }
    } catch (_) {}
    return Response.error();
  }
}

async function prune(cache) {
  try {
    const keys = await cache.keys();
    if (keys.length <= MAX_CACHE_ENTRIES) return;
    const extra = keys.length - MAX_CACHE_ENTRIES;
    for (let i = 0; i < extra; i++) await cache.delete(keys[i]);
  } catch (_) {}
}
