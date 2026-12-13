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

1. `scripts/fetch_culture_events.py` — 34개 출처(KOPIS · 문화공공데이터광장 · 공공데이터포털 ‘한눈에 보는 문화정보’ · 서울 열린데이터광장 문화행사 · 국립현대미술관 · 국립중앙박물관 · 국립아시아문화전당 · 세종문화회관 · 서울시립미술관 · 예술의전당 · 리움 · 아모레퍼시픽 · 대구미술관 · 부산시립미술관 · 부산현대미술관 · 제주도립미술관 · 대전시립미술관 · 광주시립미술관 · 전북도립미술관 · 대구간송미술관 · 서울 간송미술관 · **호암미술관 · 대림미술관/디뮤지엄/D PUBLIC PROJECT · 뮤지엄산** · **일민·아트선재·아르코·국립세계문자·국립항공·국립민속(본관+파주)·소마·백남준·경기도·환기**)를 새로 수집해 `events_cache.json` 생성
   수집 직후 `scripts/dedup_national_museums.py`로 지방 국립박물관 13곳의 `(가제)` 사본·날짜를 보정하고, `scripts/fetch_extra_museums_tier2.py`의 `merge_tier2_duplicates()`로 2순위 전시관의 API 사본 중복을 정리한다(아래 항목).
2. `scripts/update_events.py` — 위 수집을 불러 포스터를 보강(`scripts/poster_fallback.json`)하고 `index.html` 에 심음
3. `scripts/embed.py` — `index.html` 의 `EVENTS_EMB`·`EVENTS_META`·`HOT_TOPICS_EMB` 세 줄만 교체(화면·스크립트·스타일은 그대로)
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
5. **시설 연결 지역 검증** — 일정의 시·도와 연결된 시설의 시·도가 다르면 그 연결을 끊는다.
   수집기의 `_facility_of()`도 이름이 앞에서부터 시작할 때만 부분 일치를 인정해,
   천안·경주·광주·의정부예술의전당이 서울 예술의전당(`C:sac`)으로 묶이지 않게 한다.
6. **http → https** — 2026-12-10에 https 응답을 확인한 호스트(`culture_normalize.HTTPS_HOSTS`, 188곳)만
   주소를 https로 올린다. 확인되지 않은 사이트는 http 그대로 둔다.

중복 병합은 괄호 안 작품명(`[에퀴녹스 : 추분_춘분]`), 공연장 이름(세종대극장 → 세종문화회관),
어순만 다른 제목(`제10회 … 정기공연` / `… 제10회 정기공연`)까지 같은 작품으로 보고,
같은 출처끼리는 기관·일정이 완전히 같을 때만 합친다.

보정 내역은 캐시·페이지의 `adjustments`에 남고, 페이지 ‘현황’·‘출처 보기’의
‘수집 → 반영’ 수치가 이 값으로 설명된다.

수동 실행: Actions 탭 → “전시·공연 일정 갱신” → Run workflow

### 일정 탭의 휴관일 처리 (`isFacilityClosedOnDate`)

일정 탭에서 기간을 **‘오늘’** 또는 **📅 날짜 선택**(하루)으로 보면, 그 일정이 연결된 시설
(`evFacilityKey` → `KEY2REC`)이 그날 휴관이면 **전시를 목록에서 뺀다**. 판정은 시설 탭과 같은
`infoFor()`를 그대로 쓰므로 요일 휴관(요일표·`closedDow`), 설·추석·1월 1일 같은 문구,
총람 기준 ‘휴관 중(status=1)’이 모두 같은 규칙으로 걸린다.
(예: 월요일 휴관인 국립진주박물관·경남도립미술관 전시가 12/14(월)에 뜨던 문제)

- **공연은 빼지 않는다** — 그날 실제 무대가 있는 일정이라 시설의 정기 휴관과 따로 본다.
- **이번 주말·전체**는 그대로 둔다(주말 이틀 중 하루라도 열려 있으면 보여 주는 규칙 유지).
- 부제와 기간·유형·지역 칩 숫자는 목록과 같은 함수(`evFiltered`)를 쓰므로 항상 일치하고,
  ‘휴관일이라 뺀 전시 N건’을 함께 적는다. 0건이면 그 이유를 목록 자리에 안내한다.
- 기간 버튼은 한 줄이다 — `오늘 · 이번 주말 · 📅 날짜 선택 · 전체`. 버튼에 붙던 건수 숫자를 뺐고,
  네 버튼은 `grid-template-columns:repeat(4,1fr)`로 위 검색창·아래 유형·지역 줄과 **같은 폭을
  똑같이 네 칸으로 나눠 채운다**(오른쪽 끝선 일치). 360px에서는 `@media(max-width:430px/370px)`로
  글자(13 / 12.5px)·좌우 여백·달력 아이콘만 줄여 네 개가 한 줄에 들어가고, 320px에서는 아이콘을
  뺀다. 건수는 바로 아래 유형·지역 버튼에 그대로 남아 있다.
- `✕ 날짜 해제` 버튼은 없앴다 — 날짜를 골랐을 때는 `오늘`·`이번 주말`·`전체` 중 하나를 누르면
  그 기간으로 바뀌면서 날짜 지정이 함께 풀린다.

### 일정 탭 ‘🏛️ 시설로 찾기’ 카드 (2026-12-11 정리)

일정 탭은 ① 실데이터 일정 목록 ② 큐레이션 시설 33곳 카드, 두 부분이다. ②의 필터가
① 목록 끝(`목록 전체 보기`) 바로 밑에 제목 없이 붙어 있어 일정 목록의 필터처럼 읽혔고,
모바일에서 칩이 네 줄을 차지했다. 그래서 이렇게 정리했다.

- 카드 맨 위에 제목 `🏛️ 시설로 찾기`와 한 줄 설명을 넣어 일정 목록과 분리했다.
  (PC에서는 이 카드가 결과 그리드 옆 고정 사이드바라 제목이 곧 사이드바 제목이 된다.)
- `권역` 칩(전체·서울·경기·강원·영남·호남·충청·제주)을 뺐다 — 시설 탭의 시·도 18개 격자와
  일정 목록의 지역 칩에 이미 있는 구분이다. 지역으로 좁히려면 시설 탭을 쓴다.
- `수요일·금요일·토요일 야간 · 날짜` 칩 3개를 뺐다 — 라벨이 길어 세 줄을 먹었고,
  날짜가 박힌 라벨은 그 주가 지나면 낡는다.
- 남긴 것: 유형(전체·미술관·박물관·문예회관), 조건(전체·오늘 밤 열림·무료·★ 즐겨찾기).
  390px 기준 카드 높이 644 → 427px, 칩 19 → 8개.
- `★ 즐겨찾기`는 0일 때 숫자를 빼고, 하나라도 있으면 개수를 붙인다.
- 함께 지운 것: 상태 `S.region`, `hasNightOn()`, `nearDate()`(다른 곳에서 쓰지 않던 코드).

### 🔥 핫토픽 탭 (`scripts/hot_topics.json`)

상단 네 번째 탭 `🔥 핫토픽`의 카드 목록은 손으로 고른 큐레이션이다. 원본은
`scripts/hot_topics.json` 한 파일이고, `scripts/embed.py`가 `HOT_TOPICS_EMB` 한 줄로 심는다.
화면은 그 데이터를 그리기만 하므로, 목록을 바꾸려면 JSON만 고치고 `python3 scripts/embed.py`를 돌리면 된다.

- 선정 기준 네 가지: ① 흥행·화제성 ② 시기성(D-14) ③ SNS 화제 픽 ④ 지역 균형(서울 밖 2~3건 이상)
- 카드 한 건의 필드: `title` `subtitle` `venue` `region` `kind` `period` `point`(1줄 화제 포인트)
  `poster`(공식 포스터 URL) `link`·`link_label`(기관 안내) `news`·`news_label`(근거 기사)
  `badges`(`흥행 화제`·`마감 임박`·`지역 대표`·`SNS 픽`) `match`{`title`,`venue`}(검색기 일정 찾기용)
- `match`는 `EVENTS_EMB`에서 그 일정을 찾아 ‘상세 보기’ 모달로 이어 준다.
  제목은 정확히, 기관명은 부분 일치로 본다. 못 찾으면 기관 상세 → 그래도 없으면 일정 탭 검색으로 넘긴다.
- 끝난 전시(`end` < 오늘)는 화면에서 자동으로 빠지고, 남은 건수만 탭에 표시된다.
  그래서 오래 두면 카드가 줄어드니, 주기적으로 `updated_at`과 목록을 손보고 `point`의 근거도 새 기사로 바꾼다.
- `poster`는 기관 서버를 그대로 가리킨다(사본을 저장소에 넣지 않는다). 이미지가 막히면 카드에 ‘포스터 준비 중’만 뜬다.
- 사본 테스트: `embed.py`는 `.tmp` 사본에 먼저 쓰고, 세 블록 JSON 복원·데이터 밖 글자 동일·
  `#viewHot`·`#tabHot`·`#hotGrid` 틀 유지를 확인한 뒤에만 원본을 바꾼다.

### 방문자 관심 통계(GA4) 자리

`index.html` 맨 위 `var GA4_MEASUREMENT_ID = "";` 에 측정 ID(`G-XXXXXXXXXX`)를 넣으면 그때부터 켜진다.
비어 있으면 외부 스크립트를 부르지 않고 `trackEvent()`도 아무 것도 하지 않는다(콘솔 오류·요청 0건).
연결된 이벤트: `tab_switch` `item_click` `venue_click` `hot_topic_click` `filter_click`.

### 필요한 Secrets

KOPIS·문화공공데이터광장·공공데이터포털·서울 열린데이터광장 네 출처는 인증키가 있어야 수집된다. 저장소 → Settings → Secrets and variables → Actions 에서 등록한다.

| 이름 | 값 |
| --- | --- |
| `KOPIS_API_KEY` | 공연예술통합전산망(kopis.or.kr) OPEN API 인증키 |
| `CULTURE_API_KEY` | 문화공공데이터광장(culture.go.kr/data) 전시정보 서비스키 (data.go.kr 키와 별개) |
| `DATA_GO_KR_API_KEY` | 공공데이터포털(data.go.kr 15138937) ‘한눈에 보는 문화정보’ 서비스키 (자동승인) |
| `SEOUL_API_KEY` | 서울 열린데이터광장(data.seoul.go.kr OA-15486) 문화행사 정보 인증키 (즉시 발급) |

키가 없으면 그 출처는 “skipped”로 기록되고, 나머지 출처와 직전 수집분으로 페이지를 유지한다.

### 인증키 불필요 JSON 3곳 + 지방 국립박물관 보정 (`fetch_extra_museums.py` · `dedup_national_museums.py`)

2026-12-12 통합. 둘 다 표준 라이브러리만 쓰고, 캐시 스키마(`events_cache.json`·`EVENTS_EMB`)를
바꾸지 않는다. 자세한 근거·API 실측은 `scripts/README_파이프라인_보완.md`에 있다.

- **`scripts/fetch_extra_museums.py`** — 호암미술관(`leeumhoam.org` found=HA) · 대림미술관/디뮤지엄/
  D PUBLIC PROJECT(`api.daelimmuseum.org`) · 뮤지엄산(`museumsan.org`) 공개 JSON을 읽어 전시 레코드를
  만든다. 상설전(1753~9999 센티널)은 건너뛰고, `(가제)`는 떼어 `note`에 남기며, 예정 전시는 `note:"예정"`.  
  `SOURCES`에서 **정부 공공 API보다 앞**에 두었다 — 같은 전시가 API에도 있으면 기관 공식 기록이 남는다.
- **`scripts/dedup_national_museums.py`** — 지방 국립박물관 13곳 레코드를 `dedupe()` **앞에서** 보정한다.
  ① `(가제)` 제목과 정식 제목이 두 사본으로 들어온 10쌍 병합(`merged_from`·`note`에 흔적)
  ② 공식 홈페이지로 확인한 날짜 보정(부여 「상설전시실 재개관」 2027-01-26~, 익산 「제석사…」 2027-02-09까지),
  `start_date > end_date` 교환 ③ 관 이름을 바로잡을 때 시·도·시설ID도 함께 맞춤
  ④ 대구 「달구벌(達句伐): 이어진 터전, 펼쳐진 세계」 표기로 통일.  
  돌린 결과는 캐시 `national_fix`에 건수로 남고(화면에는 쓰지 않음), 워크플로 로그에 병합 건별 내역이 찍힌다.
  실패해도 수집은 멈추지 않는다(그때는 `dedupe()`·`culture_normalize`만 적용).
- 보정 모듈은 멱등이다(같은 캐시를 두 번 돌려도 내용·순서가 같다) — 테스트 `scripts/test_pipeline_fix.py`가 확인한다.
  새로 수집한 날은 `culture`·`cultureinfo`가 관의 전시 이력 전체를 주므로 보정 대상 행이 수백~수천으로
  늘고 병합 건수도 커진다(2026-12-12 실측 2,026행 · 871쌍 · 0.7초). 대부분 곧 기간 필터에서 빠지는
  지난 전시의 사본이고 최종 일정·국립박물관 행 수는 정상이다. 로그에는 병합 20쌍까지만 찍힌다.

```bash
python3 scripts/test_pipeline_fix.py            # 오프라인 21건(모듈·통합·실제 캐시 사본)
python3 scripts/test_pipeline_fix.py --live     # 실제 API 3곳도 함께 확인
python3 scripts/fetch_extra_museums.py --dry-run            # 3곳만 따로 수집해 보기
python3 scripts/dedup_national_museums.py --events events_cache.json   # 보정 내역만 보기(dry-run)
```

### 2순위 정적 HTML 전시관 10곳 (`fetch_extra_museums_tier2.py`)

2026-12-12 통합. 일민미술관 · 아트선재센터 · 아르코미술관 · 국립세계문자박물관 · 국립항공박물관 ·
국립민속박물관(본관+파주관) · 소마미술관 · 백남준아트센터 · 경기도미술관 · 환기미술관의 공식 홈페이지
목록을 읽어 전시 레코드를 만든다(`requests` 없이 `urllib`만 · 사이트당 1~2회 · 상세는 진행 전시 수만큼).

- `SOURCES`에서 **정부 공공 API보다 앞**에 둔다(공식 기록이 남게).
- `merge_tier2_duplicates()`를 `dedupe()` **앞**에서 돌려, 같은 전시가 API에도 있으면 공식 기록을 남기고
  API 사본의 빈 칸(`fee`·`place`·`gps` 등)만 옮긴 뒤 사본을 지운다. 회차만 다른 전시(하이라이트 I/II)를
  합치지 않도록 숫자·로마숫자 가드를 두고, `VENUE_ALIAS`(세계문자박물관 ← 한글박물관)는 공식 확인한 짝만 적는다.
- 수집 22건 · 상세·포스터 URL 44건 전부 HTTP 200(2026-12-12 실측). 중복 9쌍 병합 — 내역은 캐시 `tier2_fix`.
- 상설 《멈춰서서》(경기도미술관)는 기본 제외(`--keep-permanent`로 포함). 민속 파주관은 총람에 자체 ID가 없어
  `facility_id=null` + 파주 주소로 둔다.

```bash
python3 scripts/test_tier2_museums.py           # 오프라인 30건 (fixtures/ · 네트워크 불필요)
python3 scripts/test_tier2_museums.py --live    # 실제 10곳 + URL 200까지 31건(약 70초)
python3 scripts/fetch_extra_museums_tier2.py --dry-run            # 10곳만 따로 수집해 보기
python3 scripts/fetch_extra_museums_tier2.py --compare events_cache.json   # 기존과 겹치는 전시 보고
```

### 손으로 돌려 보기

```bash
python3 scripts/update_events.py --days 120      # 수집 + 임베드
python3 scripts/fetch_culture_events.py --only mmca,nmk --dry-run   # 일부 출처만 확인
python3 scripts/fetch_culture_events.py --only hoam,daelim,museumsan --dry-run   # 새 JSON 3곳만 확인
```

## 화면 규칙 — 지역·필터 버튼 (v1.4, 2026-12-12)

파크골프장 검색기(`park-golf/`)·평생학습관 검색기(`lifelong/`)와 같은 형태로 맞췄다.
사용자 요청: *"다른 검색기도 이렇게 전체 제일 위 아래 4×4"*, *"전체는 위로 빼고"*.

1. **지역(시·도)** — 맨 위에 전국 폭 **`🗺️ 전체 N곳/N건`** 버튼 1줄, 그 아래 **4×4 시·도 16칸**.
   - 순서: 서울 · 부산 · 대구 · 인천 · 전남광주 · 대전 · 울산 · 세종 · 경기 · 강원 · 충북 · 충남 · 전북 · 경북 · 경남 · 제주
     (`SIDO_ORDER` 하나로 시설 탭·일정 탭·달력 필터·내 지역 창이 함께 움직인다).
   - 4열은 320·390px 폰과 PC 좌측 300px 사이드바에서 모두 유지한다.
   - 시·도나 시·군·구를 고른 뒤 맨 위 `전체`를 누르면 조건이 모두 풀려 전국으로 돌아온다.
2. **유형 · 조건 · 기간 · 전시/공연** — `전체`는 그룹 위 전국 폭 버튼 한 줄로 빼고, 나머지 버튼만
   빈칸 없는 격자(`.chips.gridf2` / `.gridf3`)로 깐다. 마지막 줄에 한 칸이 남으면
   `:last-child:nth-child(3n+1)`·`(2n+1)` 규칙으로 그 버튼이 남은 칸을 메워 좌우 끝선을 맞춘다.
3. **바로 보기 바**(내 지역 · 찜 · 아이·학생)는 모바일 2열, 달력 도구 줄은 한 줄을 꽉 나눠 쓴다.
4. PC(761px 이상)에서는 일정 탭 필터가 화면 폭만큼 늘어나지 않도록 폭을 모은다(지역 560px · 기간 720px).

> 이 화면 규칙은 `index.html` 안의 HTML·CSS·스크립트에만 있다. 매일 05:00 자동 갱신(`scripts/embed.py`)은
> `EVENTS_EMB`·`EVENTS_META`·`HOT_TOPICS_EMB` 세 줄만 갈아끼우고 나머지 글자는 그대로 두므로 덮어써지지 않는다
> (2026-12-12 `embed.py` 사본 테스트로 확인).

## 화면 규칙 — 달력 날짜 목록 정렬 토글 (v1.6, 2026-12-13)

사용자 요청(클캘 정렬 토글 캡처): *"오키 시행"*. 날짜를 고른 아래 목록 머리말 오른쪽 버튼 하나로
**마감 임박순 ⇅ ↔ 시설별 ⇅** 을 바꾼다(`CAL.sort` = `urgent`(기본) | `venue`).

1. 버튼(`#calSortBtn`, `.cal-sort-btn`)은 지금 순서를 보여 주고, 누르면 다른 순서로 바뀐다
   (title로 다음 순서를 알리고, 토스트로 "시설·공연장별로 묶어 보여 드립니다" / "마감 임박순으로 보여 드립니다").
   `trackEvent("cal_sort_toggle", {sort, date})`.
2. **마감 임박순** — 기존 그대로 `evSortFn`. **시설별** — 같은 시설( `venue_name` → 없으면 `place` → `기타 시설`)의
   전시·공연을 한 묶음으로 모은다(`calVenueGroups`, 표기 차이는 `normName`으로 합침).
   - 시설 순서: 그날 일정이 많은 시설 먼저, 같으면 이름 가나다순.
   - 한 시설 안: 전시 먼저 → 시작일 → 종료일 → 제목순.
3. **중복 줄이기** — 둘 이상 일정이 있는 시설만 머리말(`🏛️ 시설명 / N건`)을 두고, 그 묶음의 줄에서는
   시설명을 빼고 지역만 남긴다. 한 건씩 있는 시설은 맨 아래 `🏛️ 그 밖의 시설 / N곳` 하나로 모아
   줄마다 시설명을 그대로 보여 준다(머리말과 줄이 같은 이름을 두 번 쓰지 않게).
4. `더 보기`는 20건씩이되 시설 묶음을 잘라 먹지 않는다(묶음 단위로 채우고, `그 밖의 시설`만 남은 자리만큼 자른다).

### 마감 임박 빨간 강조는 '마감 날'만 (2026-12-13)

사용자 지시 *"마감 날만"*. 마감 임박(오늘 기준 0~30일, `evUrgent(e)` 그대로) 기간 표기는
`시작일~종료일` 전체가 아니라 **종료일(마감 날)만** 빨간색(`#dc2626`)으로 쓴다.

- 공통 헬퍼 `appendPeriod(parent, e, urgent)` 하나로 그린다: 시작일은 회색 그대로, `~` 뒤 종료일만
  `<span class="urgent">`. 하루짜리 일정(`start === end`)은 그날이 곧 마감 날이라 날짜 전체를 감싼다.
- `metaLine`의 bits 항목에 세 번째 값으로 일정을 넘기면(`[fmtPeriod(e), urg, e]`) 그 자리는 `appendPeriod`로 그린다.
  적용처: 시설 카드 `.ev span.d`, 일정 탭 `real-list .sub`, 상세·목록 창 `.dm-ev .meta2`, 달력 탭 `.cal-rx`(마감순·시설별 공통).
- CSS는 `.ev span.d.urgent`(칸 전체를 빨갛게) 대신 `.ev span.d .urgent`(안쪽 날짜만)를 쓴다.
  `.dm-ev .meta2 .urgent` · `.real-list .sub .urgent` · `.cal-rx .urgent`는 그대로.

> 2026-12-13 로컬 확인: 390·360·1280px에서 가로 넘침 0, 콘솔 오류 0. 12월 13일 전국 목록은
> 마감순 20줄 / 시설별 3묶음 23줄(국립아시아문화전당 11 · 국립중앙박물관 6 · 마포아트센터 6), 제주 필터에서는
> 시설 3묶음 + `그 밖의 시설 10곳`. `embed.py` 사본 실행 결과 index.html과 바이트 동일(본문 수정 안전).

## 🅿️ 주변 주차장 (상세 화면, v1.7 · 2026-12-14)

사용자 승인 뒤 모이(`@moi2`)가 공공데이터포털 「전국주차장정보표준데이터」(18,581곳)를
시설·구장 좌표와 매칭한 결과(**1km 이내 · 거리순 최대 3곳**)를 두 검색기의 상세 화면에 붙였다.
2026-12-14 기준 변경으로 공영·민영 × 무료·유료·혼합을 **빼지 않고 모두** 보여 준다.

| 검색기 | 내장 줄 | 규모 |
|---|---|---|
| 《전국 전시·공연 찾기》 `index.html` | `var PARK_EMB = {...};` (핫토픽 줄 다음) | 시설 1,510곳 중 **938곳 · 2,436건** (572곳은 1km 이내 없음·좌표 없음 안내) |
| 《전국 파크골프장 찾기》 `park-golf/index.html` | `window.PARKING_DATA = {...};` (PARKGOLF_SRC 줄 다음) | 구장 703곳 중 **330곳 · 779건** |

- 항목 = `[이름, 주소, 거리m, 공영/민영, 무료/유료/혼합, 요금, 운영시간, 면수, 자료 기준일]`.
  화면에는 주차장명 · 거리 · 배지 · 주소 · (운영시간 · 요금 · 면수)로 나오고,
  6개월 넘은 자료는 `자료 2026.04`처럼 기준일을 함께 적는다.
- 시설 좌표 등급이 `road`(도로명 구간 대표점)면 *“실제 주차장까지 거리는 500m 안팎 차이가 날 수 있습니다”* 를 붙인다
  (`exact`·`address`는 건물 좌표라 그대로 안내).
- 상세 화면의 **‘주차장 정보가 다르면 알려 주세요’** → 기존 구글 폼으로 접수(전시: 정보 수정·신규 제보 / 파크골프: 정보 수정).
  전시·공연 쪽은 ‘수정·삭제·건의’ 창 안내 문구에도 주차장 제보를 함께 적었다.
- 자료 갱신: `python3 scripts/embed_parking.py` (기본값은 내려받은 최신 `parking_near.json`·`parkgolf_parking_near.json`).
  **그 두 줄만** 바꾸고, 심은 뒤 다시 읽어 항목 수를 검사한다.
- 자동 갱신과의 관계: 매일 06:00 `scripts/embed.py`는 `EVENTS_EMB`·`EVENTS_META`·`HOT_TOPICS_EMB` **세 줄만** 다시 심는다.
  2026-12-14 사본 실행(데이터가 바뀐 상황을 흉내 내 두 줄을 일부러 망가뜨린 뒤 재실행)에서 `PARK_EMB` 줄은 바이트 그대로 남았다.
