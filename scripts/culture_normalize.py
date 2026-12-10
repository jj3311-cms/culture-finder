#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""수집 데이터 정규화 — 수집기(fetch)·임베더(embed)가 함께 쓰는 핵심 규칙.

1) 지방 국립박물관 정정: 국립중앙박물관 목록에 섞여 들어오는 지방관 전시를
   링크 도메인(jinju·naju·jeonju·gimhae·gongju·jeju·cheongju·daegu·chuncheon·
   buyeo·gyeongju·iksan·gwangju.museum.go.kr)으로 보고 기관명·지역(sido)을 바로잡는다.
2) 중복 병합: ID·출처가 달라도 제목(‘(가제)’ 접두·접미, 괄호 안 작품명 포함)·일정·기관이
   사실상 같으면 한 건으로 합치고, 합쳐진 쪽은 `also_in`에 남긴다. 같은 출처끼리도
   기관·일정이 완전히 같고 제목이 같은 중복은 합친다.
3) 시작일 > 종료일 모순 항목 제거.
4) 광주·전남 → ‘전남광주통합특별시’ 통일 (전남 소재 기관 포함).
5) 시설 연결 검증: 일정의 시·도와 연결된 시설의 시·도가 다르면 그 연결을 끊는다
   (천안·경주·광주·의정부예술의전당이 서울 예술의전당에 붙던 오매칭).
6) 홈페이지 주소 http→https: 실제로 https 응답이 오는 것을 확인한 호스트만 올린다.

merge/normalize는 원본을 바꾸지 않고 새 목록을 돌려준다.
"""
import difflib
import re

JEONNAM_GWANGJU = "전남광주통합특별시"

# 도메인 → (기관 정식 이름, 시·도)
MUSEUM_DOMAIN = {
    "jinju": ("국립진주박물관", "경상남도"),
    "naju": ("국립나주박물관", JEONNAM_GWANGJU),
    "jeonju": ("국립전주박물관", "전북특별자치도"),
    "gimhae": ("국립김해박물관", "경상남도"),
    "gongju": ("국립공주박물관", "충청남도"),
    "jeju": ("국립제주박물관", "제주특별자치도"),
    "cheongju": ("국립청주박물관", "충청북도"),
    "daegu": ("국립대구박물관", "대구광역시"),
    "chuncheon": ("국립춘천박물관", "강원특별자치도"),
    "buyeo": ("국립부여박물관", "충청남도"),
    "gyeongju": ("국립경주박물관", "경상북도"),
    "iksan": ("국립익산박물관", "전북특별자치도"),
    "gwangju": ("국립광주박물관", JEONNAM_GWANGJU),
}
MUSEUM_RE = re.compile(r"^https?://([a-z0-9-]+)\.museum\.go\.kr", re.I)

# 광주·전남 표기를 통합특별시 하나로 모은다.
SIDO_UNIFY = {
    "광주광역시": JEONNAM_GWANGJU,
    "광주": JEONNAM_GWANGJU,
    "전라남도": JEONNAM_GWANGJU,
    "전남": JEONNAM_GWANGJU,
    "전남광주": JEONNAM_GWANGJU,
    "광주전남": JEONNAM_GWANGJU,
    "전라남도광주시": JEONNAM_GWANGJU,
}

GAJE_RE = re.compile(r"[\(\[\{〈《<]\s*가?\s*제\s*[\)\]\}〉》>]")          # (가제) · [가제] · 〈가제〉 …
BRACKET_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]|〈[^〉]*〉|《[^》]*》|<[^>]*>")

# 같은 기관의 여러 공연장·전시장 이름을 한 기관으로 묶는다(중복 판정용).
HALL_ALIAS = {
    "세종대극장": "세종문화회관", "세종m씨어터": "세종문화회관",
    "세종s씨어터": "세종문화회관", "세종체임버홀": "세종문화회관",
    "해오름극장": "국립극장", "달오름극장": "국립극장", "별오름극장": "국립극장", "하늘극장": "국립극장",
    "예악당": "국립국악원", "우면당": "국립국악원", "풍류사랑방": "국립국악원", "연희마당": "국립국악원",
}

# 시설 키 → 시·도(짧은 이름). 시설 연결이 다른 지역으로 되어 있으면 끊는다.
FACILITY_SIDO = {
    "C:sac": "서울", "MA-0035": "서울", "MA-0036": "서울", "MA-0018": "서울", "MA-0004": "서울",
    "MB-0001": "서울", "MA-0014": "서울", "MA-0025": "서울", "MB-0043": "서울",
    "SUB-5": "서울", "SUB-6": "서울", "MC-0021": "서울",
    "MA-0001": "경기", "SUB-7": "충북", "MA-0055": "대구", "MA-0056": "대구",
    "MA-0045": "부산", "MA-0046": "부산", "MA-0067": "전남광주", "C:acc": "전남광주",
    "MA-0216": "전남광주", "MA-0081": "대전", "MA-0192": "전북", "MA-0261": "경남", "MA-0275": "제주",
}
SIDO_SHORT = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종", "경기도": "경기",
    "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전북특별자치도": "전북", "전라북도": "전북", "전라남도": JEONNAM_GWANGJU,
    "광주광역시": JEONNAM_GWANGJU, "광주": JEONNAM_GWANGJU, "전남": JEONNAM_GWANGJU,
    JEONNAM_GWANGJU: "전남광주", "경상북도": "경북", "경상남도": "경남", "제주특별자치도": "제주",
}

# 작품명 앞뒤에 단체·주최 이름만 붙은 제목(예: ‘서울시국악관현악단, 송년 음악회’).
PRESENTER_RE = re.compile(r"관현악단|교향악단|합창단|무용단|국악단|예술단|오케스트라|앙상블|필하모닉|문화재단|시립|도립")

# 2026-12-10 확인: https://<호스트>/ 가 응답하거나 http→https로 넘겨 주는 호스트만.
HTTPS_HOSTS = set("""
adventure.lotteworld.com andamirospout.com ansan.go.kr ansanculture.or.kr apma.amorepacific.com
arisu.seoul.go.kr art.dima.ac.kr art.geumjeong.go.kr art.seoultech.ac.kr
artcenter.gyeongnam.go.kr artdangrim.creatorlink.net artmuse.gwangju.go.kr
artmuseum.jeonnam.go.kr artmuseum.knu.ac.kr arts.iksan.go.kr artscenter.junggu.ulsan.kr
audeum.org baekjemuseum.seoul.go.kr behm.pen.go.kr blog.naver.com brushstory.co.kr
buncheong.goheung.go.kr buyeo.museum.go.kr buyeolifemuseum.modoo.at cafe.daum.net cafe.naver.com
cheongju.go.kr cheongju.museum.go.kr choiyongshin.ansan.go.kr chuncheon.museum.go.kr
chungnam.go.kr cinekidw.wixsite.com citizen.tongyeong.go.kr cjkcm.org cmoa.cheongju.go.kr
cms.dankook.ac.kr community.bu.ac.kr computermuseum.nexon.com craftmuseum.seoul.go.kr
culture.gangseo.seoul.kr culture.seogwipo.go.kr daegu.museum.go.kr daeguartscenter.or.kr
daejeon.go.kr daljinmuseum.com dangjin.go.kr designthinkingmuseum.com deungjan.org dforest.co.kr
dgumuseum.dongguk.edu doja.mokpo.go.kr dongdukrenaissancehall.com dotmuseum.co.kr dssiseol.or.kr
edu.ginue.ac.kr edumuseum.sen.go.kr eherstory.mogef.go.kr forest.jb.go.kr gbartmuseum.or.kr
gyeonghoonmuseum.creatorlink.net hckmm.modoo.at iksan.museum.go.kr jeju43peace.or.kr
jeonju.go.kr jindo.go.kr jinju.museum.go.kr kbeautymuseum.org kisanmuseum.creatorlink.net
mmhm.modoo.at mnh.knu.ac.kr moca-museum.co.kr museum.busan.go.kr museum.chosun.ac.kr
museum.cku.ac.kr museum.dankook.ac.kr museum.goseong.go.kr museum.knu.ac.kr museum.mokpo.go.kr
museum.scnu.ac.kr museum.seoul.go.kr museum.shingu.ac.kr museum.wku.ac.kr museumhodu.com
museumhyur.creatorlink.net museumnamhae.modoo.at naju.museum.go.kr najulro.modoo.at
nhm.khu.ac.kr onggimuseum.modoo.at oryundaemuseum.modoo.at pknmuseum.modoo.at
samseonghyeon.gbgs.go.kr sbart.or.kr science.kma.go.kr seohaemuseum.creatorlink.net taean.go.kr
tour.muju.go.kr unpm.or.kr whiteblock.org www.33mf.org www.acc.go.kr www.ahnsangchul.co.kr
www.andong.go.kr www.anseong.go.kr www.asan.go.kr www.ayac.or.kr www.bauzium.co.kr
www.bmca.or.kr www.boseong.go.kr www.bscc.or.kr www.buan.go.kr www.busan.go.kr
www.camelliahill.co.kr www.cbec.go.kr www.changwon.go.kr www.cheonan.go.kr www.chungju.go.kr
www.cwcf.or.kr www.cwdmuseum.com www.daejeon.go.kr www.dokdomuseum.go.kr www.doraji.co.kr
www.eumseong.go.kr www.gb.go.kr www.gbgs.go.kr www.gc.go.kr www.gcf.or.kr www.geomuseum.org
www.geumsan.go.kr www.gimje.go.kr www.gjsam.or.kr www.gknu.ac.kr www.gochang.go.kr
www.goesan.go.kr www.goryeong.go.kr www.goseong.go.kr www.gumi.go.kr www.gwangju.go.kr
www.hc.go.kr www.hellomuseum.com www.herbisland.co.kr www.hodonamu.com www.hygn.go.kr
www.iksan.go.kr www.ilchulland.com www.incheon.go.kr www.jecheon.go.kr www.jeju.go.kr
www.jeongeup.go.kr www.jeonju.go.kr www.jindo.go.kr www.kmcaseoul.org www.krnamu.or.kr
www.kunsan.ac.kr www.medicalmuseum.com www.mobapkorea.com www.museum.go.kr www.museum507.org
www.museumhaslla.com www.mvfm.kr www.namuk.or.kr www.namwon.go.kr www.osan.go.kr www.pcfac.or.kr
www.pcu.ac.kr www.pencilmuseum.co.kr www.sac.or.kr www.saekdongmuseum.com www.samcheok.go.kr
www.sangju.go.kr www.sangsangmadang.com www.snart.or.kr www.subong.or.kr www.tribowl.kr
www.ulsan.go.kr www.urisul.net www.yangju.go.kr www.yangsan.go.kr www.yccs.or.kr www.yd21.go.kr
www.yeongam.go.kr www.yesan.go.kr www.yjcf.or.kr www.yongmunsa.kr www.yp21.go.kr
www.zahamuseum.org yesan.go.kr ypark.kr
""".split())


def _title_key(t):
    """중복 판정용 제목: ‘(가제)’ 표기와 괄호 속 한자·설명을 지우고 글자만 남긴다."""
    t = GAJE_RE.sub("", str(t or ""))
    t = BRACKET_RE.sub("", t)
    return re.sub(r"[\s\W_]+", "", t).lower()


def _title_chars(t):
    """괄호를 지우지 않은 비교용 제목(괄호 안이 실제 작품명인 경우가 있다)."""
    t = GAJE_RE.sub("", str(t or ""))
    return re.sub(r"[^0-9a-z가-힣]+", "", t.lower())


def _cmp_key(t):
    """중복 판정에 실제로 쓰는 제목 키.
    ‘연극 <…>’처럼 괄호 밖이 종류 이름뿐이면 괄호를 지운 키가 ‘연극’만 남아
    다른 작품끼리 같아지므로, 그때는 괄호 안까지 살린 키를 쓴다."""
    v = _title_key(t)
    return v if len(v) >= 4 else _title_chars(t)


def _token_key(t):
    """제목을 낱말 단위로 잘라 정렬한 키(어순만 다른 제목 판정). 괄호 안 글자도 살린다."""
    t = GAJE_RE.sub("", str(t or "")).lower()
    return tuple(sorted(x for x in re.split(r"[^0-9a-z가-힣]+", t) if x))


def _bracket_keys(t):
    """괄호 속 글자 키 — ‘[서울공예박물관] 현대공예 기증특별전 [에퀴녹스 : 추분_춘분]’의
    괄호 안 작품명이 다른 출처의 제목과 같을 때 같은 전시로 보기 위해."""
    out = set()
    for m in BRACKET_RE.finditer(str(t or "")):
        k = re.sub(r"[\s\W_]+", "", m.group(0).strip("()[]〈〉《》<> ")).lower()
        if len(k) >= 3:
            out.add(k)
    return out


def _venue_key(v):
    return re.sub(r"[\s\W_]+", "", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", str(v or ""))).lower()


def _venue_group(v):
    """공연장·전시장 이름을 기관 단위로 묶는다: ‘세종대극장’·‘세종문화회관 세종대극장’ → 세종문화회관,
    ‘서울공예박물관 전시1동 3층 기획전시실’ → 서울공예박물관.
    괄호 안 이름은 그대로 둔다 — ‘entry55 [사당]’과 ‘entry55 [성수]’는 다른 지점이다."""
    k = re.sub(r"[\s·,.'\"“”]+", "", str(v or "")).lower()
    if not k:
        return ""
    if k in HALL_ALIAS:
        return HALL_ALIAS[k]
    for alias, main in HALL_ALIAS.items():
        if k.startswith(alias) or k.endswith(alias):
            return main
    k2 = re.sub(r"전시\d+동.*$|\d+층.*$|기획전시실.*$|특별전시실.*$|라운지.*$", "", k)
    return k2 or k


def _suffix_ratio(a, b):
    """두 제목의 공통 앞부분을 걷어 낸 나머지의 유사도 — 괄호를 지우면 같아지는
    제목에서 실제 작품명이 같은지 보는 데 쓴다."""
    ca, cb = _title_chars(a), _title_chars(b)
    n = 0
    while n < min(len(ca), len(cb)) and ca[n] == cb[n]:
        n += 1
    ra, rb = ca[n:], cb[n:]
    if not ra or not rb:
        return 1.0
    return difflib.SequenceMatcher(None, ra, rb, autojunk=False).ratio()


def _title_same(a, b, strict=False):
    """두 제목이 같은 작품을 가리키는가. strict=True(같은 출처)면 더 보수적으로 본다."""
    x, y = _cmp_key(a), _cmp_key(b)
    if not x or not y or len(x) < 3 or len(y) < 3:
        return False
    bx, by = _bracket_keys(a), _bracket_keys(b)
    if x == y:
        # 괄호를 지우면 같아지는 제목은 괄호 안이 다른 작품일 수 있다
        # (예: ‘[미술관] 유휴공간 전시 [A]’와 ‘[미술관] 유휴공간 전시 [B]’).
        # 앞부분(기관 이름)을 걷어 낸 나머지가 비슷할 때만 같은 작품으로 본다.
        return _suffix_ratio(a, b) >= 0.5
    if x in by or y in bx:                       # 괄호 안 작품명이 상대 제목과 같다
        return True
    for k in bx | by:                            # 괄호 안 작품명 + 단체 이름만 다른 제목
        other = y if k in bx else x
        if len(k) >= 4 and k in other:
            extra = other.replace(k, "", 1)
            if len(extra) <= 16 and PRESENTER_RE.search(extra):
                return True
    # 어순만 다른 같은 제목(예: ‘제10회 … 정기공연’ / ‘… 제10회 정기공연’).
    # 괄호 안 글자까지 토큰으로 맞춰야 하므로 ‘크리스마스 캐럴’과 ‘송년 음악회’처럼
    # 괄호만 비슷한 다른 작품은 묶이지 않는다.
    ta, tb = _token_key(a), _token_key(b)
    if len(ta) >= 2 and ta == tb and len("".join(ta)) >= 6:
        return True
    if strict:
        return False
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if short in long_:
        extra = long_.replace(short, "", 1)
        # ‘…일반권’·‘…전회차’처럼 티켓 종류만 붙은 경우.
        if len(short) >= 6 and len(extra) <= 3 and not re.search(r"[0-9]|시즌|플러스|part|2부", extra):
            return True
        # ‘서울시국악관현악단, 송년 음악회’처럼 단체 이름만 앞에 붙은 경우.
        if len(extra) <= 16 and PRESENTER_RE.search(extra):
            return True
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.93


def _venue_same(a, b):
    x, y = _venue_group(a), _venue_group(b)
    if not x or not y:
        return True                      # 한쪽 기관명이 비어 있으면 제목·일정으로만 본다
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    return len(short) >= 4 and short in long_


def _period_ok(a, b):
    sa, ea = a.get("start_date") or "", a.get("end_date") or ""
    sb, eb = b.get("start_date") or "", b.get("end_date") or ""
    if not (sa and ea and sb and eb):
        return False
    if (sa, ea) == (sb, eb):
        return True
    return (sa <= sb and ea >= eb) or (sb <= sa and eb >= ea)


def _sido_short(v):
    s = str(v or "").strip()
    return SIDO_SHORT.get(s, s)


def fix_museum(e):
    """지방 국립박물관 링크면 기관명·지역을 바로잡는다. 고친 경우 True."""
    m = MUSEUM_RE.match(str(e.get("url") or ""))
    if not m or m.group(1) not in MUSEUM_DOMAIN:
        return False
    name, sido = MUSEUM_DOMAIN[m.group(1)]
    venue = str(e.get("venue_name") or "")
    if venue and not venue.startswith("국립중앙박물관") and venue != name:
        return False                      # 이미 다른 기관으로 적혀 있으면 손대지 않는다
    if venue == name and (e.get("sido") or "") == sido:
        return False
    e["venue_name"] = name
    e["sido"] = sido
    e["facility_id"] = None
    return True


def unify_sido(e):
    cur = str(e.get("sido") or "").strip()
    new = SIDO_UNIFY.get(cur)
    if new and cur != new:
        e["sido"] = new
        return True
    return False


def fix_facility_region(e):
    """일정의 시·도와 연결된 시설의 시·도가 다르면 그 연결을 끊는다.
    (천안·경주·광주·의정부예술의전당이 이름이 겹친다는 이유로 서울 예술의전당 카드에 붙던 문제)"""
    fid = e.get("facility_id")
    want = FACILITY_SIDO.get(fid)
    if not want:
        return False
    got = _sido_short(e.get("sido"))
    if not got or got == want or got == "해외":
        return False
    e["facility_id"] = None
    return True


def upgrade_https(e):
    """주소가 http://이고 그 호스트가 https를 받는다고 확인된 경우에만 https로 바꾼다."""
    u = str(e.get("url") or "")
    m = re.match(r"^http://([^/?#]+)(.*)$", u, re.I)
    if not m:
        return False
    host = m.group(1).lower().split(":")[0]
    if host not in HTTPS_HOSTS:
        return False
    e["url"] = "https://" + m.group(1) + m.group(2)
    return True


def _score(e):
    """합칠 때 대표로 남길 기록 고르기: 공식 홈페이지 기록 > 링크·설명·포스터가 찬 기록."""
    s = 0
    if e.get("source") not in ("culture", "cultureinfo"):
        s += 2
    for k in ("url", "poster", "fee", "note", "place", "venue_name"):
        if e.get(k):
            s += 1
    return s


def merge_cross_source(events):
    """같은 전시·공연을 하나로 합친다. (남긴 목록, 병합 건수, 묶음 수)"""
    kept, clusters, removed = [], 0, 0
    for e in events:
        hit = None
        for cand in kept:
            if (cand.get("kind") or "전시") != (e.get("kind") or "전시"):
                continue
            if not _period_ok(cand, e):
                continue
            if not _venue_same(cand.get("venue_name"), e.get("venue_name")):
                continue
            same_src = cand.get("source") == e.get("source")
            if not _title_same(cand.get("title"), e.get("title"), strict=same_src):
                continue
            if same_src and (cand.get("start_date"), cand.get("end_date")) != (e.get("start_date"), e.get("end_date")):
                continue                      # 같은 출처는 일정까지 완전히 같을 때만
            hit = cand
            break
        if hit is None:
            kept.append(e)
            continue
        clusters += 1
        removed += 1
        keep, drop = (hit, e) if _score(hit) >= _score(e) else (e, hit)
        if keep is not hit:                                  # 대표가 바뀌면 자리를 바꾼다
            kept[kept.index(hit)] = keep
        keep.setdefault("also_in", []).append({
            "source": drop.get("source"), "source_label": drop.get("source_label"),
            "id": drop.get("id"), "start_date": drop.get("start_date"),
            "end_date": drop.get("end_date"), "venue_name": drop.get("venue_name"),
        })
        for k, v in drop.items():
            if v not in ("", None, [], {}) and k != "also_in" and not keep.get(k):
                keep[k] = v
    return kept, removed, clusters


def normalize(events):
    """여섯 규칙을 차례로 적용한다. (정규화된 목록, 통계 dict)"""
    stats = {"museum_fixed": 0, "sido_unified": 0, "date_dropped": 0,
             "facility_region_fixed": 0, "https_upgraded": 0,
             "dedupe_merged": 0, "dedupe_clusters": 0, "base_total": len(events or [])}
    out = []
    for e in events or []:
        if not isinstance(e, dict):
            continue
        e = dict(e)
        if fix_museum(e):
            stats["museum_fixed"] += 1
        if unify_sido(e):
            stats["sido_unified"] += 1
        if fix_facility_region(e):
            stats["facility_region_fixed"] += 1
        if upgrade_https(e):
            stats["https_upgraded"] += 1
        s, t = e.get("start_date"), e.get("end_date")
        if s and t and s > t:            # 3) 시작일이 종료일보다 뒤 → 모순 항목 제거
            stats["date_dropped"] += 1
            continue
        out.append(e)
    out, stats["dedupe_merged"], stats["dedupe_clusters"] = merge_cross_source(out)
    return out, stats


def adjustments_of(stats):
    """index.html ‘자료 안내’ 패널에 보여 줄 보정 내역."""
    return {
        "base_total": stats.get("base_total", 0),
        "dedupe_clusters": stats.get("dedupe_clusters", 0),
        "dedupe_removed": stats.get("dedupe_merged", 0),
        "museum_fixed": stats.get("museum_fixed", 0),
        "sido_normalized": stats.get("sido_unified", 0),
        "date_range_fixed": stats.get("date_dropped", 0),
        "facility_region_fixed": stats.get("facility_region_fixed", 0),
        "https_upgraded": stats.get("https_upgraded", 0),
        "note": "내용 규칙 반영: 지방 국립박물관 기관·지역 정정, 교차출처·동일출처 중복 병합, "
                "시작>종료 제거, 광주/전남 통합, 시설 지역 불일치 연결 해제, 확인된 주소 https 전환",
    }
