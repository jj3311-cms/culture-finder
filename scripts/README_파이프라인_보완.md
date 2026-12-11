# 전국 전시·공연 찾기 — 파이프라인 보완 (2026-12-12)

> **통합 완료 (2026-12-12 05:5x KST, 초이)** — 아래는 MOI(@moi2)가 보내온 초안 문서이고,
> 저장소에 합치면서 이렇게 바뀌었다. 초안과 다른 부분만 적는다.
>
> | 항목 | 초안 | 저장소 통합본 |
> |---|---|---|
> | 파일 이름 | `0-fetch_extra_museums.py` · `1-dedup_national_museums.py` | `scripts/fetch_extra_museums.py` · `scripts/dedup_national_museums.py` |
> | 검증 스크립트 | `test_pipeline_보완.py`(받지 못함) | **`scripts/test_pipeline_fix.py`** — 오프라인 21건 + `--live` 1건(직접 작성, 아래 5절과 항목이 같다) |
> | 모듈 A 연결 | `SOURCES + EXTRA_SOURCES`(맨 뒤) | `SOURCES`의 **간송(서울) 다음, 정부 공공 API 앞** — 같은 전시는 기관 공식 기록이 남게 |
> | 모듈 B 연결 | `dedupe()` 앞 함수 호출 | `fetch_culture_events.main()`에서 수집 직후 `dedupe()` 앞에 호출. 건수는 캐시 `national_fix`에, 병합 건별 내역은 워크플로 로그에 |
> | 달구벌 표기 | 손대지 않음(두 비서가 정할 문제) | `달구벌(達句伐): 이어진 터전, 펼쳐진 세계`로 **통일**(`CANONICAL_TITLE` 규칙, `until` 2027-03-07) |
> | 멱등성 | 내용은 같지만 관별 레코드가 목록 끝으로 몰려 **순서가 달라짐** | 4단계 재구성을 **입력 순서 보존**으로 바꿔 내용·순서 모두 같게 |
> | 관 이름 정정 | 이름만 바꾸고 시·도는 비었을 때만 채움 | 이름을 바꿀 때 **시·도도 함께** 정정(API가 ‘국립중앙박물관 + 서울특별시’로 준 지방관 전시가 서울로 남던 문제) |
> | 디뮤지엄 주소 | `…왕십리도선동 왕십리로 83-21` | `서울특별시 성동구 왕십리로 83-21` · D PUBLIC PROJECT도 같은 주소(M1 오픈스페이스) |
> | 상설 note | 다시 돌리면 note가 길어질 수 있음 | `_add_note()`로 한 번만 남김 |
>
> 2026-12-12 05:49 실측(보관소 캐시 사본 3,534건): 국립박물관 53행 중 13곳 34행 → **24행**,
> 병합 10쌍 · 장소 정정 34 · 제목 5 · 날짜 2. 새 출처 5건 수집(호암 2 · 대림 3 · 뮤지엄산 0).
> 아래 본문의 건수·표는 초안 시점(3,534건 v1.2 달력판 기준) 그대로 둔다.
>
> **새로 수집할 때는 건수가 다르다.** `culture`·`cultureinfo`는 그 관의 **전시 이력 전체**를
> 돌려주므로(실측 10,598건) 보정 모듈이 보는 국립박물관 행도 2,026행까지 늘고 병합도 871쌍까지
> 나온다(2026-12-12 05:58 실측 · 처리 0.7초). 대부분은 곧 기간 필터에서 빠지는 지난 전시의
> 사본이라 결과에는 영향이 없다 — 최종 일정은 3,448건 · 국립박물관 21행, `(가제)` 0건이었다.
> 그래서 워크플로 로그에는 병합 내역을 20쌍까지만 찍는다.

최모석 님 측 `update-culture.yml` 파이프라인에 합치기 위한 **인증키 불필요 수집기 1개**와
**지방 국립박물관 보정 모듈 1개**, 그리고 자체 검증 스크립트다.
파이썬 3.8 이상 표준 라이브러리만 쓴다. 추가 설치 없음(`requests`도 쓰지 않는다 — 기존
`fetch_culture_events.py`와 같은 `urllib` 방식).

| 파일 | 역할 | 크기 |
|---|---|---|
| `fetch_extra_museums.py` | **모듈 A** — 호암미술관 · 대림미술관/디뮤지엄/D PUBLIC PROJECT · 뮤지엄산 공개 JSON 수집 | 26KB |
| `dedup_national_museums.py` | **모듈 B** — 지방 국립박물관 13곳 `(가제)` 중복 병합 · 부여 날짜 보정 · 날짜 모순 정규화 | 32KB |
| `test_pipeline_fix.py` | 두 모듈·파이프라인 통합 검증(오프라인 21건 + `--live` 1건) | 15KB |
| `README_파이프라인_보완.md` | 이 문서 | 19KB |

두 모듈 모두 **캐시 스키마(events_cache.json / EVENTS_EMB)를 바꾸지 않는다.** 필드 이름·형식이
기존 `fetch_culture_events.make_event()`와 같아서 그대로 `events` 목록에 붙이면 된다.

---

## 1. 지금 바로 확인한 실측 결과 (2026-12-12 05:35~05:40 KST)

### 모듈 A — 실제 API 호출

| 출처 | 응답 행 | 수집 | 비고 |
|---|---|---|---|
| `hoam` 호암미술관 | 4 | **2** | 상설 1건(이우환 〈실렌티움〉, 1753~9999) 제외 · 120일 창 밖 예정 1건(트레이시 에민, 2027-07-27) 제외 · `(가제)` 2건 정리 |
| `daelim` 대림재단 | 3 | **3** | 대림미술관 1 · 디뮤지엄 1 · D PUBLIC PROJECT 1 |
| `museumsan` 뮤지엄산 | 0 | **0** | `timeStatus=CURRENT`가 0건인 기간 — **정상 응답**(오류 아님) |
| 합계 | | **5건** | 전시 5 · 기관 4곳 |

수집된 5건 (제목은 `(가제)`를 뗀 상태, `note`에 `가제`·`예정` 표시):

```
hoam      2026-09-01 ~ 2026-12-27  호암미술관        2026 아트스펙트럼 《방이있고모든라디오가각기다른주파수를향하고있다》
daelim    2026-10-30 ~ 2027-05-30  대림미술관        DCF COLLECTION: 대림문화재단 소장품전
daelim    2026-11-10 ~ 2027-05-30  D PUBLIC PROJECT  PUBLIC ART SPACE: 김환기
daelim    2026-12-19 ~ 2027-06-27  디뮤지엄          취향가옥 3: The Collectors   (예정)
hoam      2027-03-16 ~ 2027-06-13  호암미술관        분청사기                     (가제·예정)
```

포스터·상세 URL은 실제로 열리는지 확인했다(모두 HTTP 200):
`leeumhoam.org/upload/exhibition/*` · `leeumhoam.org/hoam/exhibition/{seq}` ·
`cdn.daelimmuseum.org/*` · `daelimmuseum.org/exhibition/current`.

### 모듈 B — 실제 내장 `EVENTS_EMB` dry-run

| 대상 | 입력 | 출력 | 국립박물관 | 병합 | 제목 보정 | 날짜 보정 |
|---|---|---|---|---|---|---|
| **v1.2 달력판**(우리 미니앱) | 3,534 | **3,524** | 34 → **24** | **10쌍** | 4 | 2 |
| **v4.1 최종본**(최모석 님 측) | 3,510 | **3,506** | 28 → **24** | **4쌍** | 2 | 2 |

v4.1은 이미 대구·공주·나주·제주 중복이 일부 정리돼 있어 남은 4쌍(김해·익산·부여·춘천)만 잡힌다.
**두 데이터 모두 최종 국립박물관 행 수가 24건으로 같아진다** — 어느 쪽에서 돌려도 같은 결과로 수렴한다.

v1.2에서 실제로 병합된 10쌍:

| 관 | 남긴 레코드 | 삭제한 레코드 | 근거 |
|---|---|---|---|
| 국립대구박물관 | 「보존과학자가 들려주는 고대 나무 이야기」 | 「고대 유물에 담긴 나무이야기(가제)」 | 같은 기간(2026-11-03~2027-10-04) · 한쪽만 가제 |
| 국립대구박물관 | 「달구벌達句伐, 이어진 터전, 펼쳐진 세계」 | 「고대 왕국의 풍경 - 달구벌의 지배자(가제)」 | 같은 기간(2026-11-24~2027-03-07) |
| 국립김해박물관 | 「창원 현동 사람들 이야기 : 가야, 바다, 무덤」 | 「가야의 무역항, 창원 현동(가제)」 | 기간 1일 차(09-18/09-19) · 제목 유사 0.44 |
| 국립공주박물관 | 「한국의 영산, 계룡산」 (정식 표기로 교체) | 「한국의 영산, 계룡산(가제)」 | 같은 기간 · 둘 다 가제 |
| 국립제주박물관 | 「찰나의 영원, 제주를 담다 - 고 김영갑 작가 기증 사진전」 | 「고 김영갑 작가 기증 사진전(가제)」(culture) | 출처 간(cultureinfo ↔ culture) 같은 기간 |
| 국립익산박물관 | 「명명백백 제석사, 백제왕실 사찰을 밝히다」 | 「제석사 백제왕실 사찰을 밝히다」 | 제목 유사 0.88, 기간 2일 차 → 공식 기간(02-09)으로 보정 |
| 국립부여박물관 | 「상설전시실 재개관」 | 「상설전시실 재개관」(주최 기관 사본) | 같은 제목·같은 기간 |
| 국립춘천박물관 | 「강원의 통일신라」 (2026-09-15~) | 「강원의 통일신라」 (2026-11-24~) | 같은 제목·다른 시작일 |
| 국립나주박물관 | 「모던시대 선비의 안목이 머문 자리 - 일상과 예술의 균형」 | 「모던시대, 어느 선비의 안목이 머문 자리 - 예술과 일상의 균형」 | 어순만 다름(0.76/0.75) |
| 국립나주박물관 | 「마한, 낯선 것을 만나다: 영산강 유역 마한의 성장과 수입 문물」 | 「국립나주박물관 특별전 '마한, 낯선 것을 만나다'」 | 제목 유사 0.61/0.80 → 공식 표기로 교체 |

사전 조사에서 센 `(가제)` 8쌍은 이 10쌍 안에 모두 들어 있다(대구 2 · 김해 1 · 공주 1 · 제주 1 ·
나주 2는 가제가 아닌 어순 차이였고, 익산 1 · 부여 1 · 춘천 1은 같은 전시가 두 사본으로 들어온 경우).

### 특별 보정 2건

| 대상 | 전 | 후 | 근거 |
|---|---|---|---|
| 국립부여박물관 「상설전시실 재개관」 | 2026-12-15 ~ 2026-12-15 | **2027-01-26 ~ 2027-12-31** | 공식 홈페이지 `buyeo.museum.go.kr/speclExhibit/list.do?key=2301110005` (2027-01-26 개관, 종료일 미정 → 잠정 2027-12-31) |
| 국립익산박물관 「명명백백 제석사…」 | 2026-11-10 ~ 2027-02-07 | 2026-11-10 ~ **2027-02-09** | 공식 홈페이지 `iksan.museum.go.kr/kor/html/sub02/0202.html` |

> 종료일 `2027-12-31`은 **공식 확정값이 아니라** 화면 계산을 위한 잠정값이다(공식 사이트는 "2027-01-26 ~"로
> 종료일이 비어 있다). `note`에도 `종료일 미정`이라고 남긴다.

---

## 2. `update-culture.yml`에 합치는 방법

### 방법 1 — 함수로 직접 호출 (권장)

```yaml
- name: 3종 JSON 수집 (호암·대림/디뮤지엄·뮤지엄산)
  run: python3 scripts/fetch_extra_museums.py --out events_extra.json
```

```python
# scripts/ 아래에 두고, 기존 수집 스크립트에서 이렇게 읽는다
import json
from fetch_extra_museums import collect_all
extra, errors = collect_all(days=120)      # 기존 events 목록에 그대로 extend
```

기존 `fetch_culture_events.py`처럼 출처 단위로 붙이려면:

```python
from fetch_extra_museums import EXTRA_SOURCES   # [(sid, name, url, fn), ...]
SOURCES = SOURCES + EXTRA_SOURCES               # fn(days, verbose) -> (events, errors)
```

함수 시그니처가 기존 출처 함수와 같아서 `main()`의 상태 집계·실패 시 이전 수집분 유지 로직이
그대로 동작한다. id 접두사가 `hoam:` `daelim:` `museumsan:`이라 기존 출처와 겹치지 않는다.

### 방법 2 — 파일로 합치기

```bash
python3 fetch_extra_museums.py --merge events_cache.json --out events_cache.json
```

같은 id는 새 값으로 바꾸고, 새 id는 더한다. `totals`도 다시 계산한다.

### 모듈 B는 `dedupe()` **앞**에 둔다

```python
from dedup_national_museums import fix_national_museum_events

events, report = fix_national_museum_events(events, apply_supplements=False)
print(report["counts"])       # 병합·보정 건수
json.dump(report, open("national_fix_report.json", "w"), ensure_ascii=False, indent=1)
```

> 저장소 통합본에서는 이 호출이 `fetch_culture_events.main()`에 이미 들어가 있다(수집 직후·`dedupe()` 앞).
> 따로 부를 일은 없다 — 건수만 `events_cache.json`의 `national_fix`에서 보면 된다.

* 원본 중복을 먼저 정리하면 기존 `dedupe()`는 출처 간(예: `kopis` ↔ `cultureinfo`) 병합에 집중할 수 있다.
* `dedupe()` **뒤**에 두어도 동작하지만, 그러면 `dedupe()`가 `(가제)` 사본을 다른 출처 중복으로
  오인해 먼저 지울 수 있어 권장하지 않는다.
* `fix_national_museum_events()`는 **입력을 복사해서** 돌려준다(원본 목록을 바꾸지 않는다).

### CLI

```bash
python3 dedup_national_museums.py --events events_cache.json                     # dry-run(보고만)
python3 dedup_national_museums.py --events events_cache.json --write fixed.json --report r.json
python3 dedup_national_museums.py --html 전국_전시_공연_검색기_v1.2_달력판.html     # 내장 EVENTS_EMB 점검
python3 dedup_national_museums.py --events events_cache.json --supplements      # 누락 테마전도 추가
```

---

## 3. 모듈 A — API 3종 상세

| 항목 | 호암미술관 | 대림미술관·디뮤지엄·D PUBLIC | 뮤지엄산 |
|---|---|---|---|
| 엔드포인트 | `leeumhoam.org/leeum/exhibition/list?page=1&view=grid&state[]=1&state[]=2&found=HA&limit=16` | `api.daelimmuseum.org/v1/program/exhibition/searchCurrentExhibition?pageNo=1&prgPlcCds=` | `museumsan.org/api/v1/exhibition-plans/page?page=0&size=20&timeStatus=CURRENT` |
| 인증키 | 불필요 | 불필요 | 불필요 |
| 응답 | `{total, list:[{title,startDate,endDate,location,image,exhibitionSeq,state}]}` | `{resultCode, data:{data:[{prgIdx,prgNm,prgPlcVal,prgStartDt,prgEndDt,prgImgFileUrl}]}}` | `{code, data:{content:[{id,title,planStartDate,planEndDate,imageUrl,gubun}]}}` |
| 관 구분 | `found=HA`(호암) / `found=LM`(리움, 기본 제외) | `prgPlcVal` 값 그대로 (대림미술관 · 디뮤지엄 · D PUBLIC PROJECT) | 단일관 |
| 상세 URL | `leeumhoam.org/hoam/exhibition/{exhibitionSeq}` | 목록 `daelimmuseum.org/exhibition/current` (SPA가 상세 id를 URL에 쓰지 않음) | `museumsan.org/museum/gallery/exhibition/{id}` |
| 포스터 | `leeumhoam.org/upload/exhibition/` + `image` | `prgImgFileUrl` (CDN 절대주소) | `imageUrl` (절대주소) |
| 상태 표시 | `state=1` 현재 / `state=2` → `note:"예정"` | `prgStartDt > 오늘` → `note:"예정"` | `planStartDate > 오늘` → `note:"예정"` |
| 센티널 | `1753-01-01~9999-12-31`(이우환 상설), `1900-01-01`(리움) → 기본 제외 | 없음 | 없음 |
| 0건일 때 | — | `count:0` | `content:[]` → **빈 목록, 오류 아님** |
| 실패 시 | `(빈 목록, ["호암(HA) 요청 실패: …"])` | 동일 | 동일 |

**주의해서 처리한 것**

1. **상설 센티널** — `end_date >= 2100-01-01` 또는 `start_date <= 1901-01-01`이면 상설로 보고 건너뛴다.
   `--keep-permanent`를 주면 `end_date=2099-12-31`, `note="상설전"`으로 남긴다(화면의 마감 D-n 계산이
   9999년을 만나지 않게). `normalizeEvents()`가 `end_date` 없는 레코드를 버리므로 `end_date`는 항상 채운다.
2. **`(가제)`** — 제목에서 떼고 `note`에 `가제`를 남긴다(사용자에게 미정 제목임을 알린다).
3. **시설 연결** — `facility_id`는 전국 문화시설 1,500곳 DB에서 가져왔다.
   호암 `MB-0381`(총람에 '박물관'으로 수록) · 대림 `MA-0012` · 뮤지엄산 `MB-0460`.
   디뮤지엄·D PUBLIC PROJECT는 **1,500곳 DB에 없어** `facility_id` 없이 이름으로만 연결된다
   (디뮤지엄 주소는 공식 홈페이지 확인값 `서울특별시 성동구 왕십리로 83-21`).
4. **요청 예절** — 사이트당 1~2회, 호암은 `found`별로 나눠 호출하고 사이에 0.6초 쉰다.
   실패는 2회까지 재시도(4xx는 재시도하지 않음).
5. **`--with-leeum`** — 같은 엔드포인트에 `found=LM`을 주면 리움미술관 7건이 온다. 리움은 이미
   HTML 파서(`leeum` 출처)가 5건을 받고 있어 **기본은 끔**. 켜면 중복이 생기므로 `dedupe()` 확인 필요.
6. **뮤지엄산 `timeStatus`** — `CURRENT`·`PAST`만 정상이고 `ALL`/`FUTURE`/`SCHEDULED`는 HTTP 500이다.
   그래서 `CURRENT`만 쓴다(현재 전시가 없는 기간이 흔해 0건이 자주 나온다).

---

## 4. 모듈 B — 보정 규칙

### ① `(가제)`·사본 병합 (`_merge_reason`)

같은 관(13곳) 안에서 **기간이 겹치고**(±1일 여유) 아래 중 하나면 같은 전시로 본다.

| 조건 | 판정 | 근거(실측 유사도) |
|---|---|---|
| 한쪽만 `(가제)` + 기간이 같음 | 병합 | 대구 2쌍, 제주 1쌍 |
| 한쪽만 `(가제)` + 제목 2글자묶음 포함률 ≥ 0.30 | 병합 | 김해 0.44 |
| 둘 다 `(가제)` + 기간이 같거나 유사도 ≥ 0.30 | 병합 | 공주 |
| 둘 다 정식 + 2글자묶음 포함률 ≥ 0.60 또는 단어 포함률 ≥ 0.60 | 병합 | 익산 0.88, 나주 0.76 / 0.61 |
| 같은 제목(공백·기호 제외) | 병합 | 춘천(기간만 다름), 부여 |

* **남길 레코드 선택**: 링크·장소·정식 제목·전시장 기록(주최 기관 사본이 아닌 쪽)에 점수를 주어 고른다.
  삭제되는 쪽의 빈 칸(포스터·링크·설명)은 남는 쪽에 채워 넣는다.
* **흔적**: `merged_from: [삭제된 id…]`, `note: "… · 중복 정리(사유)"`를 남겨 나중에 추적할 수 있다.
* **오탐 방지**: 기간이 겹치지 않으면 제목이 같아도 합치지 않는다. 다른 관·다른 종류(공연)는 대상이 아니다.
  국립박물관이 아닌 기관(국립중앙박물관·국립현대미술관·국립극장 등)은 **건드리지 않는다**.

### ② 날짜 보정 (`DATE_FIXES`)

| 규칙 | 조건 | 결과 | 수명(`until`) |
|---|---|---|---|
| 부여 재개관 | 국립부여박물관 + 제목에 `상설전시실 재개관` | `2027-01-26 ~ 2027-12-31`, note에 `종료일 미정` | 없음(상설) |
| 익산 제석사 | 국립익산박물관 + 제목에 `제석사` | `2026-11-10 ~ 2027-02-09` | `2027-02-09` |
| 날짜 모순 | `start_date > end_date` | 두 날짜를 서로 바꿈, note에 `날짜 순서 보정` | — |
| 상설 표시 | `end_date` 연도 ≥ 2100 | 값은 두고 note에 `상설(종료일 미정)` | — |

`until`이 지난 규칙은 자동으로 꺼진다(같은 제목의 **다음** 전시를 잘못 고치지 않게).

### ③ 신규·누락 테마전 (`SUPPLEMENTS`, 기본 OFF)

```python
{"id": "official:jeonju-theme-2026-record", "venue": "국립전주박물관",
 "title": "[테마전] 백성을 위한 기록", "start_date": "2026-12-15", "end_date": "2027-03-16", ...}
```

* 국립전주박물관 「[테마전] 백성을 위한 기록」은 공식 홈페이지에만 있고 `API_CCA_145`에는 없다.
  API 반영이 1~2주 늦을 수 있어 **기본은 넣지 않고**, `--supplements` 또는
  `apply_supplements=True`일 때만 더한다.
* 새 항목을 넣는 기준: ⑴ 공식 홈페이지에서 제목·기간을 **직접 확인**한 것만 ⑵ id는
  `official:<host>:<슬러그>` ⑶ `until`에 그 전시 종료일을 적어 두면 API 반영 후 지우기 쉽다.
* API가 나중에 같은 전시를 넣어도 제목·기간이 같으므로 ①의 병합 규칙이 알아서 하나로 합친다.

### 지금 HTML에 하드코딩된 보정과의 관계

v1.2 HTML에는 화면에서만 동작하는 보정 상수가 있다.

```js
var DUP_DROP = ["culture:국립중앙박물관:3496116", "…3496117", "…3496113", "…3832490",
                "culture:국립대구박물관:142", "culture:국립대구박물관:143"];
var OFFICIAL_TITLE = {"culture:국립공주박물관:97": "한국의 영산, 계룡산",
                      "culture:국립대구박물관:148": "달구벌(達句伐): 이어진 터전, 펼쳐진 세계", …};
```

모듈 B를 파이프라인에 넣으면 이 12개 항목이 **데이터 단계에서** 처리되어 `DUP_DROP`·`OFFICIAL_TITLE`이
필요 없어진다(HTML·미니앱·API 어느 쪽으로 내보내도 중복이 남지 않는다). 다만 대구 「달구벌」 표기는
HTML이 `(達句伐):` 형태, 공식 사이트가 `達句伐,` 형태로 달라 **지금은 손대지 않았다** — 표기를
어느 쪽으로 통일할지는 두 비서가 정할 문제다.

---

## 5. 검증 방법

```bash
python3 scripts/test_pipeline_fix.py            # 오프라인 21건 (API 응답은 고정값으로 대체)
python3 scripts/test_pipeline_fix.py --live     # 실제 API 3곳까지 (22건)
```

```
Ran 20 tests ... OK (skipped=1)      (--live 없이: 실제 API 시험 1건 제외)
Ran 20 tests ... OK                  (--live 시)
  [실제 API]  hoam 2건 · daelim 3건 · museumsan 0건
```

검증 항목: 상설 센티널 제외 · `(가제)` 정리 · 예정 표시 · 포스터/상세 URL · 3개관 분리 ·
0건 응답 · 실패 시 예외 대신 오류 반환 · 스키마 필수 필드 · 가제 병합 · 출처 간 병합 ·
부여 날짜 · start>end 교환 · 비국립 기관 무변경 · URL로 관 되찾기 · **멱등성**(두 번 돌려도 두 번째 0건) · 보충 목록.

---

## 6. 남은 것 · 확인 필요

1. **디뮤지엄·D PUBLIC PROJECT 시설 ID** — 1,500곳 DB에 없다. 총람 다음 판에 들어오면 `FACILITY`에
   ID만 채우면 된다. 지금은 이름으로만 연결되고 `sido`는 서울특별시로 둔다.
2. **뮤지엄산 0건** — 현재 전시가 없는 기간이라 정상이다. `FUTURE`가 500 오류라 **예정 전시는 API로
   받을 수 없다**. 다음 기획전이 게시되면 `CURRENT`에 자동으로 들어온다.
3. **대구 「달구벌」 표기** — ~~`달구벌達句伐,`(공식) vs `달구벌(達句伐):`(HTML) 통일 필요~~
   → 2026-12-12 `달구벌(達句伐): 이어진 터전, 펼쳐진 세계`로 통일(모듈 B `CANONICAL_TITLE`).
4. **부여 종료일** — `2027-12-31`은 잠정값. 공식 사이트에 종료일이 게시되면 `DATE_FIXES`를 고친다.
5. **전주 테마전** — API 반영 여부를 1~2주 뒤 확인하고, 반영되면 `SUPPLEMENTS`에서 지운다.
6. **호암 `found=LM`(리움)** — 지금은 HTML 파서가 리움 5건을 받는다. API로 통일하면 HTML 파서를 빼고
   한 엔드포인트로 리움+호암을 함께 받을 수 있다(중복 정리 필요).
7. **사전 조사 문서의 "나주 2쌍(가제)"** — 실제 데이터에서는 나주에 `(가제)` 행이 없고, **어순만 다른
   두 사본**(모던시대 / 마한)이었다. 모듈 B는 이 둘을 정식 제목 사본으로 병합한다(위 표).

---

*작성: 2026-12-12 05:45 KST · 근거: `_미수집_사전조사_20261212/` 실측 + 위 API 라이브 응답*
