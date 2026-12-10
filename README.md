# culture-finder

《전국 전시·공연 찾기》 — 진주에서 전국 전시·공연 일정을 한 화면에서 보는 페이지.
https://jj3311-cms.github.io/culture-finder/

## 매일 자동 갱신

> 한 번만 손으로 해 두면 되는 일 두 가지(2026-12-10 기준, Pickle의 GitHub 연결에
> Workflows·Secrets 권한이 없어 대신 넣지 못했다):
> 1. `ci/update-culture.yml` 을 `.github/workflows/update-culture.yml` 로 옮긴다
>    (GitHub 웹에서 https://github.com/jj3311-cms/culture-finder/new/main/.github/workflows → 파일 이름 `update-culture.yml` → 내용 붙여넣기 → Commit).
> 2. Settings → Secrets and variables → Actions 에 `KOPIS_API_KEY`, `CULTURE_API_KEY`, `DATA_GO_KR_API_KEY`, `SEOUL_API_KEY` 등록.

`.github/workflows/update-culture.yml`(= `ci/update-culture.yml`) 이 매일 한국시간 05:00 에 아래를 실행한다.

1. `scripts/fetch_culture_events.py` — 21개 출처(KOPIS · 문화공공데이터광장 · 공공데이터포털 ‘한눈에 보는 문화정보’ · 서울 열린데이터광장 문화행사 · 국립현대미술관 · 국립중앙박물관 · 국립아시아문화전당 · 세종문화회관 · 서울시립미술관 · 예술의전당 · 리움 · 아모레퍼시픽 · 대구미술관 · 부산시립미술관 · 부산현대미술관 · 제주도립미술관 · 대전시립미술관 · 광주시립미술관 · 전북도립미술관 · 대구간송미술관 · 서울 간송미술관)를 새로 수집해 `events_cache.json` 생성
2. `scripts/update_events.py` — 위 수집을 불러 포스터를 보강(`scripts/poster_fallback.json`)하고 `index.html` 에 심음
3. `scripts/embed.py` — `index.html` 의 `EVENTS_EMB`·`EVENTS_META` 두 줄만 교체(화면·스크립트·스타일은 그대로)
4. `index.html`·`events_cache.json` 이 바뀌었을 때만 커밋·푸시 (GitHub Pages 자동 반영)

### 수집 데이터 정규화 규칙 (`scripts/culture_normalize.py`)

수집기와 임베더가 함께 적용한다. 페이지가 내장 데이터(`EVENTS_EMB`)와 외부 캐시
(`events_cache.json`)를 모두 읽으므로, 두 쪽에 같은 결과가 들어가야 숫자가 어긋나지 않는다.

1. **지방 국립박물관 정정** — 국립중앙박물관 목록에 섞여 들어온 지방관 전시를 링크 도메인
   (`jinju`·`naju`·`jeonju`·`gimhae`·`gongju`·`jeju`·`cheongju`·`daegu`·`chuncheon`·`buyeo`·`gyeongju`·`iksan`·`gwangju`
   .museum.go.kr)으로 보고 기관명·시·도를 바로잡는다.
2. **교차출처 중복 병합** — ID가 달라도 출처가 다르고 제목(`(가제)` 접두·접미 무시)·일정·기관이
   사실상 같으면 한 건으로 합치고, 합쳐진 기록은 `also_in`에 남긴다.
3. **시작일 > 종료일** 항목은 버린다.
4. **광주·전남 → `전남광주통합특별시`** 로 통일한다(지역 버튼은 ‘전남광주’로 표시).

보정 내역은 캐시·페이지의 `adjustments`에 남고, 페이지 ‘현황’·‘출처 보기’의
‘수집 → 반영’ 수치가 이 값으로 설명된다.

수동 실행: Actions 탭 → “전시·공연 일정 갱신” → Run workflow

### 필요한 Secrets

KOPIS·문화공공데이터광장·공공데이터포털·서울 열린데이터광장 네 출처는 인증키가 있어야 수집된다. 저장소 → Settings → Secrets and variables → Actions 에서 등록한다.

| 이름 | 값 |
| --- | --- |
| `KOPIS_API_KEY` | 공연예술통합전산망(kopis.or.kr) OPEN API 인증키 |
| `CULTURE_API_KEY` | 문화공공데이터광장(culture.go.kr/data) 전시정보 서비스키 (data.go.kr 키와 별개) |
| `DATA_GO_KR_API_KEY` | 공공데이터포털(data.go.kr 15138937) ‘한눈에 보는 문화정보’ 서비스키 (자동승인) |
| `SEOUL_API_KEY` | 서울 열린데이터광장(data.seoul.go.kr OA-15486) 문화행사 정보 인증키 (즉시 발급) |

키가 없으면 그 출처는 “skipped”로 기록되고, 나머지 출처와 직전 수집분으로 페이지를 유지한다.

### 손으로 돌려 보기

```bash
python3 scripts/update_events.py --days 120      # 수집 + 임베드
python3 scripts/fetch_culture_events.py --only mmca,nmk --dry-run   # 일부 출처만 확인
```
