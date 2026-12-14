# -*- coding: utf-8 -*-
"""잡코리아·사람인 서울·경기 채용공고 수집 → 제외 기준 적용 → 웹페이지 data.json 생성.
(사람인은 2026-12-13 추가. 같은 회사명+제목 공고는 잡코리아 행 하나로 합침)

사용법 (각 명령은 10분 안에 끝나도록 나뉘어 있음):
  python3 collect.py list   --out out                                     # 목록 수집 → out/list.json (약 3~6분)
  python3 collect.py finish --out out --cache cache.json --prev-meta meta.json  # 종료 코드 3이면 같은 명령 반복

출력(out/): data.json, cache.json, meta.json
종료 코드(finish): 0 게시 가능, 2 이상 감지(게시 금지), 3 상세 조회 남음(다시 실행).
규칙 출처: 2026-12-08~09 채팅에서 쓴 브라우저 수집 코드(목록 API, 직무·업종·근무형태 분류,
상세 자격요건·우대사항 추출)를 Python으로 옮긴 것. 인수인계 문서의 제외 기준 1~7을 모두 적용.
"""
import argparse, json, os, re, sys, time, datetime, threading
from concurrent.futures import ThreadPoolExecutor
import requests
from bs4 import BeautifulSoup
import lxml.html as LH

BASE = 'https://www.jobkorea.co.kr'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
COND = {'condition[local]': 'I000,B000', 'condition[edu]': '0,3,4', 'condition[career]': '1,8',
        'condition[jobtype]': '1,2,3,4,5,6,8,9,10', 'condition[menucode]': ''}
PAGESIZE = 200
REG_FROM = '2026-07-01'   # 2026년 하반기 등록 공고만 (사용자 조건)

_local = threading.local()
def sess():
    s = getattr(_local, 's', None)
    if s is None:
        s = requests.Session()
        s.headers.update({'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9'})
        _local.s = s
    return s

def kst_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(hours=9)

def norm(s):
    return re.sub(r'\s+', ' ', s or '').strip()

# ---------------- 목록 ----------------
def list_count():
    r = sess().post(BASE + '/Recruit/Home/_SearchCount/', data=COND, timeout=30,
                    headers={'X-Requested-With': 'XMLHttpRequest'})
    r.raise_for_status()
    return int(re.sub(r'\D', '', r.text) or 0)

# 잡코리아는 한 검색에 앞에서부터 1만 건까지만 준다. 그래서 지역·학력·경력·고용형태로 나눠 조회한다.
# 1만 건이 넘는 조각은 구·시 단위로 더 나누고, '전지역' 공고를 위해 부모 조각도 등록일순·마감일순 1만 건씩 받는다.
SEOUL_D = ['I%03d' % i for i in range(10, 260, 10)]
GG_D = ['B010', 'B020', 'B030', 'B031', 'B040', 'B050', 'B060', 'B070', 'B080', 'B090', 'B100', 'B110', 'B125', 'B150', 'B160',
        'B170', 'B180', 'B190', 'B200', 'B201', 'B210', 'B220', 'B221', 'B230', 'B240', 'B250', 'B260', 'B270', 'B280', 'B290',
        'B300', 'B310', 'B311', 'B312', 'B320', 'B330', 'B340', 'B350', 'B360', 'B370', 'B380', 'B390', 'B391', 'B392', 'B393']
CAP = 10000

def slice_count(o):
    d = dict(COND); d.update(o)
    last = None
    for a in range(4):
        try:
            r = sess().post(BASE + '/Recruit/Home/_SearchCount/', data=d, timeout=30,
                            headers={'X-Requested-With': 'XMLHttpRequest'})
            r.raise_for_status()
            return int(re.sub(r'\D', '', r.text) or 0)
        except Exception as e:
            last = e; time.sleep(2 * (a + 1))
    raise RuntimeError('count failed: %s' % last)

def plan_slices():
    """[(조건dict, order, 쪽수)] 목록. 건수 조회는 병렬."""
    bases = []
    for loc, dist in (('I000', SEOUL_D), ('B000', GG_D)):
        for edu in ('0', '3', '4'):
            for car in ('1', '8'):
                for jt in ('1', '2', '3', '4', '5', '6', '8', '9', '10'):
                    bases.append(({'condition[local]': loc, 'condition[edu]': edu, 'condition[career]': car, 'condition[jobtype]': jt}, dist))
    with ThreadPoolExecutor(6) as ex:
        cnts = list(ex.map(lambda b: slice_count(b[0]), bases))
    tasks, subs = [], []
    for (o, dist), n in zip(bases, cnts):
        if n == 0: continue
        if n <= CAP:
            tasks.append((o, '2', (n + PAGESIZE - 1) // PAGESIZE))
        else:
            tasks.append((o, '2', CAP // PAGESIZE))
            tasks.append((o, '4', CAP // PAGESIZE))
            subs += [dict(o, **{'condition[local]': d}) for d in dist]
    with ThreadPoolExecutor(6) as ex:
        sc = list(ex.map(slice_count, subs))
    for o2, m in zip(subs, sc):
        if m == 0: continue
        if m > CAP: raise RuntimeError('구·시 조각도 1만 건 초과: %s %d' % (o2, m))
        tasks.append((o2, '2', (m + PAGESIZE - 1) // PAGESIZE))
    return tasks

def list_page(n, o=None, order='2'):
    p = dict(COND, page=str(n), pagesize=str(PAGESIZE), order=order, direct='0', tabindex='0',
             onePick='0', confirm='0', profile='0')
    if o: p.update(o)
    last = None
    for a in range(4):
        try:
            r = sess().post(BASE + '/Recruit/Home/_GI_List/', data=p, timeout=60,
                            headers={'X-Requested-With': 'XMLHttpRequest',
                                     'Referer': BASE + '/recruit/joblist?menucode=local&localorder=1'})
            r.raise_for_status()
            d = LH.fromstring(r.text)
            out = []
            T = lambda el: norm(el.text_content()) if el is not None else ''
            for tr in d.xpath('//tr[contains(concat(" ",normalize-space(@class)," ")," devloopArea ")]'):
                bz = tr.xpath('.//*[@data-brazeinfo]')
                b = bz[0].get('data-brazeinfo').split('|') if bz else []
                co = (tr.xpath('.//td[contains(@class,"tplCo")]//a') or tr.xpath('.//td[contains(@class,"tplCo")]') or [None])[0]
                ti = (tr.xpath('.//td[contains(@class,"tplTit")]//strong//a') or [None])[0]
                dsc = (tr.xpath('.//td[contains(@class,"tplTit")]//p[contains(@class,"dsc")]') or [None])[0]
                out.append({'gno': tr.get('data-gno'), 'co': T(co), 'title': T(ti),
                            'cells': [T(c) for c in tr.xpath('.//td[contains(@class,"tplTit")]//span[contains(concat(" ",normalize-space(@class)," ")," cell ")]')],
                            'kw': T(dsc), 'reg': b[3] if len(b) > 4 else '', 'end': b[4] if len(b) > 4 else ''})
            return out
        except Exception as e:
            last = e
            time.sleep(3 * (a + 1))
    raise RuntimeError('page %d failed: %s' % (n, last))

# ---------------- 사람인 목록 (2026-12-13 추가) ----------------
# 서울·경기, 신입·경력무관(exp_cd=1), 초대졸 이하+학력무관 조건. 사람인 목록은 최근 60일 공고만 준다.
# 등록일순(RD)은 쪽 사이에 공고가 겹치고 빠져서(2026-12-13 시험: 55,148건 중 43,424건만 고유) 마감일순(EA)을 쓴다.
# 목록 행을 잡코리아 행과 같은 모양(co·title·cells·kw·reg·end)으로 바꿔 같은 제외 기준을 적용한다. gno는 'S'+rec_idx.
SR = 'https://www.saramin.co.kr'
SR_COND = {'loc_mcd': '101000,102000', 'exp_cd': '1', 'edu_max': '10', 'edu_none': 'y', 'page_count': '100',
           'isAjaxRequest': '1', 'type': 'domestic', 'is_param': '1', 'sort': 'EA'}

def sr_dates(date, dl, today):
    d0 = datetime.date.fromisoformat(today)
    m = re.search(r'(\d+)\s*(분|시간|일)\s*전', dl)
    reg = (d0 - datetime.timedelta(days=int(m.group(1)) if m.group(2) == '일' else 0)).isoformat() if m else ''
    m = re.search(r'(\d{1,2})\.(\d{1,2})', date)
    if '채용시' in date or '상시' in date: end = '2099-12-31'
    elif '오늘마감' in date: end = today
    elif '내일마감' in date: end = (d0 + datetime.timedelta(days=1)).isoformat()
    elif re.search(r'D-\d+', date): end = (d0 + datetime.timedelta(days=int(re.search(r'D-(\d+)', date).group(1)))).isoformat()
    elif m:
        e = datetime.date(d0.year, int(m.group(1)), int(m.group(2)))
        end = (e if e >= d0 else e.replace(year=d0.year + 1)).isoformat()
    else: end = ''
    return reg, end

def sr_parse(html, today):
    out = []
    T = lambda el: norm(el.get_text(' ')) if el is not None else ''
    for it in BeautifulSoup(html, 'lxml').select('div.list_item'):
        m = re.match(r'rec-(\d+)', it.get('id') or '')
        if not m: continue
        loc = re.sub(r'(서울|경기)전체', r'\1 전지역', T(it.select_one('.work_place')))
        toks = T(it.select_one('.career')).split(' · ')
        car = []
        while toks and re.match(r'(신입|경력)', toks[0]): car.append(toks.pop(0))
        typ = re.sub(r'인턴직', '인턴', ' '.join(toks)).replace('파트', '아르바이트')
        edu = T(it.select_one('.education'))
        edu = '초대졸↑' if edu.startswith('대학(2,3년)') else '대졸↑' if edu.startswith('대학교') else '고졸↑' if edu.startswith('고졸') else edu
        reg, end = sr_dates(T(it.select_one('.support_detail .date')), T(it.select_one('.support_detail .deadlines')), today)
        ti = it.select_one('.job_tit .str_tit')
        out.append({'gno': 'S' + m.group(1), 'src': 'S', 'co': T(it.select_one('.company_nm .str_tit')),
                    'title': norm(ti.get('title')) if ti is not None and ti.get('title') else T(ti),
                    'cells': [loc, '·'.join(car), typ, edu], 'reg': reg, 'end': end,
                    'kw': ', '.join(T(x) for x in it.select('.job_sector > span'))})
    return out

def sr_page(n, today):
    last = None
    for a in range(4):
        try:
            r = sess().get(SR + '/zf_user/jobs/list/domestic', params=dict(SR_COND, page=str(n)), timeout=60,
                           headers={'X-Requested-With': 'XMLHttpRequest'})
            r.raise_for_status()
            j = r.json()
            return int(j.get('total_count') or 0), sr_parse(j.get('contents') or '', today)
        except Exception as e:
            last = e
            time.sleep(3 * (a + 1))
    raise RuntimeError('saramin page %d failed: %s' % (n, last))

def sr_list(today):
    """사람인 목록 전체 → (검색 건수, 행 목록, 실패 쪽, 쪽수)"""
    total, first = sr_page(1, today)
    pages = (total + 99) // 100
    allr, failed = {r['gno']: r for r in first}, []
    def lp(n):
        try: return n, sr_page(n, today)[1]
        except Exception as e: return n, e
    with ThreadPoolExecutor(4) as ex:
        for n, res in ex.map(lp, range(2, pages + 1)):
            if isinstance(res, Exception): failed.append('사람인/%d' % n); continue
            for r in res: allr.setdefault(r['gno'], r)
    return total, list(allr.values()), failed, pages

# ---------------- 분류 (2026-12-08 채팅의 최종 규칙) ----------------
def R(s):
    return re.compile(s, re.I)

JOB = [
 ('IT·개발', R(r'개발자|개발 |개발\(|프로그래머|소프트웨어|웹개발|앱개발|백엔드|프론트엔드|풀스택|DBA|데이터베이스|서버 |서버관제|네트워크|클라우드|보안관제|정보시스템|퍼블리셔|\bQA\b|SW테스트|LLM|\bAI\b|데이터 ?분석|헬프데스크|IT지원|IT ?인프라|PLC|펌웨어|유니티|언리얼|Java|ERP')),
 ('사무·경영지원', R(r'사무|경리|회계|세무|총무|인사|노무|재무|비서|행정|법무|송무|구매|(?<!식)자재|무역|수출입|포워딩|통관|관세|전산|문서|경영지원|Admin|데이터 ?입력|정보입력|급여|채권|추심|보세사|연말정산')),
 ('상담·고객센터', R(r'상담|콜센터|인바운드|아웃바운드|\bTM\b|텔레마케|해피콜|\bCS\b|고객센터|\bCX\b|민원|대표번호|VOC|고객지원|컨시어지|어드바이저')),
 ('운전·배송', R(r'배송|택배|화물|운송|운전|드라이버|납품기사|지입|간선|퀵|배차|택시|버스기사|수행기사|대리기사|탁송|배반차|라우트')),
 ('영업', R(r'영업|세일즈|Sales|보험설계|설계사|\bFC\b|\bRC\b|GFC|컨설턴트|중개|공인중개|분양|대출상담|카마스터|딜러|\bAE\b|\bAM\b|코디|펀드레이저|지점장|사업단장|본부장|자산관리사|금융플래너|매매|임대|커플매니저')),
 ('조리·제빵', R(r'조리(?!원)|요리|셰프|쉐프|주방|제빵|제과|파티시에|BOH|찬모|키친|Kitchen|베이킹|육가공|정육|세절|영양사')),
 ('매장·서비스', R(r'바리스타|홀|서빙|서버|FOH|매장|판매|카운터|소믈리에|바텐더|리셉션|프론트|프런트|하우스키핑|객실|안내|고객응대|스태프|크루|(?<!지)점장|슈퍼바이저|\bSV\b|피부관리|테라피|관리사|미용|사우나|식음|가맹점')),
 ('마케팅·기획·MD', R(r'마케팅|마케터|광고|홍보|\bMD\b|\bAMD\b|\bBM\b|브랜드|콘텐츠|컨텐츠|기획|\bPR\b|SNS|바이럴|에디터|그로쓰|그로스|\bPM\b')),
 ('기술·설계·연구', R(r'건축|토목|설계|CAD|캐드|공무|현장관리|현장소장|안전관리|보건관리|계측|측정|연구|R&D|조사')),
 ('설치·수리·정비', R(r'수리|정비|A/S|\bAS\b|유지보수|설치|시공|엔지니어|기사|승강기|엘리베이터|복합기|도장|도색')),
 ('생산·제조·품질', R(r'생산|제조|조립|가공|포장|품질|\bQC\b|오퍼레이터|용접|CNC|MCT|사출|공장|검사|기능|출력|인쇄|반도체|성능점검|시험')),
 ('물류·창고', R(r'물류|창고|입출고|피킹|재고|상하차|지게차|출고|출하|적재|발주')),
 ('시설·보안·미화', R(r'시설|영선|방재|보안|경비|미화|청소|당직|주차|소방|설비|세척|폐기물')),
 ('기술·설계·연구', R(r'인테리어|전기|기계|기술')),
]
IND = [
 ('카페·베이커리', R(r'카페|커피|베이커리|제과|제빵|빵|디저트|바리스타|도넛|케이크|파티시에|Coffee|브런치|로스터')),
 ('외식·음식점', R(r'식당|레스토랑|다이닝|주방|조리(?!원)|셰프|쉐프|한식|일식|중식|양식|이자카야|라멘|스시|고기|갈비|치킨|피자|샤브|와인바|바텐더|요리|F&B|외식|BOH|FOH|홀서빙|서빙|써브웨이|서브웨이|분식|국밥|막국수|횟집|스테이크|비스트로|오마카세|미슐랭|급식|영양사|뷔페')),
 ('식품 제조·유통', R(r'식품|육가공|축산|정육|한우|수산|떡|김치|밀키트|HACCP|주류|음료|농산|농업회사|식자재|아이스크림|건강기능|와인|사료')),
 ('물류·운송·택배', R(r'물류|택배|운송|화물|배송|로지스|통운|특송|포워딩|퀵|해운|3PL|쿠팡CLS|CJ대한통운|간선|지입|보세')),
 ('호텔·숙박·여행', R(r'호텔|리조트|숙박|호스텔|여행|투어|하우스키핑|객실|크루즈|MICE')),
 ('뷰티·미용·웰니스', R(r'피부|에스테틱|뷰티|헤어|네일|미용|두피|탈모|스파|사우나|다이어트|체형|화장품|코스메틱')),
 ('시설관리·보안·미화', R(r'시설관리|시설기사|\bFM\b|빌딩관리|보안|경비|미화|청소|방재|주차|영선|당직|폐기물')),
 ('부동산', R(r'부동산|공인중개|중개법인|중개사|분양|빌딩매매|오피스텔|리츠')),
 ('보험·금융', R(r'보험|생명|화재|손해|손보|금융|은행|카드|증권|저축|대출|캐피탈|자산|신용정보|대부|모기지|\bGA\b|\bPG\b|\bVAN\b|결제|투자')),
 ('법률·회계·세무', R(r'법무법인|법률|변호사|세무|회계|노무|특허|관세|행정사')),
 ('자동차', R(r'자동차|모터스|모터원|렌터카|렌트카|중고차|딜러|오토모빌|카마스터|타이어|BMW|벤츠|아우디|기아|르노|BYD|신차|장기렌트|스피드메이트')),
 ('수리·AS·서비스센터', R(r'수리|A/S|\bAS\b|서비스센터|유지보수|복구|정비')),
 ('건설·인테리어·설비', R(r'건설|건축|토목|인테리어|시공|엔지니어링|설비|전기공사|소방|엘리베이터|승강기|창호|타일|리모델링|자동문|플랜트|콘크리트')),
 ('IT·소프트웨어·통신', R(r'\bIT\b|소프트웨어|\bSW\b|개발|정보통신|통신|네트워크|클라우드|데이터|플랫폼|\bAI\b|게임|\bKT\b|SKT|유플러스|컴퓨터|노트북|\bPC\b')),
 ('광고·마케팅·미디어', R(r'광고|마케팅|마케터|애드|홍보|미디어|콘텐츠|에이전시|바이럴|퍼포먼스|신문|출판')),
 ('콜센터·인력파견', R(r'고객센터|콜센터|상담센터|인바운드|아웃바운드|\bTM\b|아웃소싱|에이치알|\bHR\b|휴먼|인력파견|인력공급|파견|맨파워|유니에스|제니엘|트랜스코스모스|케이티씨에스|한국고용정보|씨에이치솔루션')),
 ('유통·쇼핑몰·판매', R(r'쇼핑몰|온라인몰|이커머스|e커머스|커머스|유통|도매|소매|마트|편의점|백화점|아울렛|판매|매장|스토어|\bMD\b|오픈마켓|홈쇼핑|무역|수입|다이소|가맹')),
 ('제조·생산', R(r'제조|생산|공장|조립|사출|가공|반도체|부품|전자|화학|금속|인쇄|섬유|의류|산업|테크|정밀|소재|기계|장비|포장|금형|용접|CNC|MCT|변압기|도금')),
]
WORK = [('교대근무', R(r'교대|주야|주주야야|당비비|당-비-비|야비비|격일|주야비')), ('야간근무', R(r'야간|심야|새벽')),
        ('재택 가능', R(r'재택')), ('주4일·4.5일', R(r'주 ?4일|4\.5일|주4\.')), ('기숙사·숙소', R(r'기숙사|숙소'))]

def pick(L, t):
    for n, rx in L:
        if rx.search(t):
            return n
    return ''

# ---------------- 기본 제외 (PDF 조건) ----------------
INST = R(r'학교|초등|중학|고등학|대학|유치원|학원|교습|과외|공부방|어린이집|보육|아동복지|아동센터|청소년|돌봄|아이돌봄|체육|헬스|피트니스|필라테스|요가|수영|태권도|합기도|주짓수|복싱|검도|유도장|당구|골프|클라이밍|스포츠센터|(?<!동물)병원|의원|치과|한의|의료|간호|방사선사|임상병리|물리치료|작업치료|치위생|안경사|치기공|경비원|경비직|경비요원|경비업|시설경비|PC방|피씨방|오락실|게임장|노래연습장|코인노래|도서관|과학관|박물관|미술관|평생교육|복지관|수련관|문화의집|유스호스텔|영화관|CGV|메가박스|롯데시네마|엔터테인먼트|연예기획|학습지|방문교사|눈높이|구몬|웅진씽크빅|교사|강사|튜터|다문화가족|건강가정|급식관리지원')
ART = R(r'디자인|디자이너|미술|음악|보컬|작곡|배우 |연기자|모델 모집|모델 채용|피팅모델|댄스|무용|공연|영상|촬영|사진|방송|연출|\bPD\b|애니메이션|일러스트|웹툰|스포츠|트레이너|코치|뮤지컬|악기|피아노|전시')
# 추가 제외 2 키워드 (회사명·제목)
EX2 = ['유치원', '학교', '교육청', '학원', '교습소', '과외', '평생교육', '대안교육', '청소년', '어린이집', '육아종합지원센터', '보육', '아동', '돌봄',
       '성매매', '성교육', '관리사무소', '태권도', '수영장', '체육관', '체육시설', '병원', '의원', '의료기관', '치과', '보건소', '간호', 'PC방', '피시방',
       '게임장', '오락실', '게임제공', '경비원', '경비업', '연예기획', '노래방', '노래연습장', '코인노래', '학습지', '방문교사', '특수교육', '가족센터',
       '다문화', '어린이급식', '통합서비스', '아이돌봄', '장애인']

def base_reason(r, today):
    txt = ' '.join([r['co'], r['title'], r['kw']])
    c = ' '.join(r['cells'])
    if not r['reg'] or r['reg'] < REG_FROM: return '등록일'
    if not r['end'] or r['end'] < today: return '마감'
    if not re.search(r'서울|경기', c): return '지역'
    if '아르바이트' in c or re.search(r'알바|아르바이트', r['title']): return '알바'
    if not re.search(r'신입|경력무관', c): return '경력직만'
    if re.search(r'대졸↑|대졸\(4년\)|석사|박사|대학원', c) and '초대졸' not in c: return '4년제'
    if INST.search(txt): return '기관'
    if ART.search(txt): return '예체능'
    return ''

def fields(r):
    c = r['cells']
    f = lambda rx: next((x for x in c if re.search(rx, x)), '')
    loc = next((x for x in c if re.match(r'(서울|경기)', x)), '')
    return {'car': next((x for x in c if re.match(r'(경력무관|신입|경력)', x)), ''),
            'edu': f(r'학력무관|졸↑|졸업'), 'loc': loc,
            'typ': f(r'정규직|계약직|프리랜서|인턴|파견|도급|위촉|병역특례|연수생|교육생')}

def extra_reason(r):
    t, kw, co = r['title'], r['kw'], r['co']
    ct = co + ' ' + t
    job, ind = r['job'], r['ind']
    if any(re.search(r'원\s*\(일\)|일급', x) for x in r['cells']) or '일용직' in t: return '제외1 일용직'
    if ind == '물류·운송·택배' or job in ('운전·배송', '물류·창고'): return '제외1 물류·운전'
    if any(k in ct for k in EX2): return '제외2 기관 키워드'
    if '장애인' in ct or '아동' in ct: return '제외3 장애인·아동'
    if '의료기관' in ' '.join([ct, kw]): return '제외4 의료기관'
    if job == '상담·고객센터' or ind == '콜센터·인력파견' or '콜센터' in t: return '제외5 콜센터'
    if ind == '광고·마케팅·미디어' or '마케팅' in t: return '제외5 마케팅'
    if ind in ('외식·음식점', '카페·베이커리') or job == '조리·제빵': return '제외5 요식업'
    if job == '설치·수리·정비' or re.search(r'소방|기사|운전|정비', ct): return '제외6 설치·수리·정비'
    return ''

# ---------------- 상세 (자격요건·우대사항) ----------------
CLEAN = re.compile(r'^[\s:：\[\]\(\)【】<>《》「」『』·\-–—•■□▶▷◆◇●○※★☆✔✓✅▪︎▪◎◼◻❶❷❸①②③\d\.\)]+')
QH = re.compile(r'^(자격\s*요건|지원\s*자격|자격\s*조건|필수\s*(요건|조건|사항|자격)|지원\s*요건|자격\s*사항|지원\s*조건)$')
PH = re.compile(r'^(우대\s*(사항|조건|요건|자격|역량|사항\s*및\s*가산점)?)$')
STOP = re.compile(r'^(근무\s*(조건|환경|형태|지|장소|시간|요일|일시|처)|급여|연봉|시급|월급|복리\s*후생|복지|혜택|전형\s*(절차|방법)|채용\s*(절차|일정|방법)|접수\s*(방법|기간)|지원\s*방법|제출\s*서류|담당\s*업무|주요\s*업무|업무\s*내용|기타\s*사항|모집\s*(부문|분야|인원|요강)|고용\s*형태|회사\s*소개|참고\s*사항|유의\s*사항|문의|포지션|인사\s*담당|근무\s*요건|PREFERRED|CONDITIONS|REQUIRE)', re.I)
PAY = re.compile(r'^(월|연|시급|일급)\s*[\d,]+|만원|[\d,]{5,}\s*원')
NEXTF = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
PREFKW = re.compile(r'\{"type":"PREFERENCE","keyword":"((?:[^"\\]|\\.)*)"\}')
BLOCK_TAGS = ['br', 'p', 'div', 'li', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'h5', 'dt', 'dd', 'strong', 'b']

def clean(s):
    return CLEAN.sub('', s).strip()

def sec(t, H, OTHER):
    out, on = [], False
    for line in t.split('\n'):
        s = line.strip()
        if not s: continue
        c = clean(s)
        head = re.split(r'[:：]', c)[0].strip()
        if not on:
            if H.search(head):
                on = True
                rest = clean(c[len(head):])
                if len(rest) > 1: out.append(rest)
        else:
            if STOP.search(c) or OTHER.search(head) or PAY.search(c): break
            if c: out.append(c)
            if len(out) >= 10: break
    return ' / '.join(out)[:400]

def sr_detail(rid):
    """사람인 상세 본문에서 자격요건·우대사항. 줄 앞의 이모지·기호를 지우고 잡코리아와 같은 규칙(sec)을 쓴다."""
    r = sess().get(SR + '/zf_user/jobs/relay/view-detail', params={'rec_idx': rid, 'rec_seq': '0'}, timeout=30)
    if r.status_code == 404:
        return ['', '']
    r.raise_for_status()
    d = BeautifulSoup(r.text, 'lxml')
    for x in d(['script', 'style']): x.decompose()
    for x in d.find_all(BLOCK_TAGS): x.append('\n')
    t = re.sub(r'[ \t]+', ' ', d.get_text().replace('\xa0', ' '))
    t = '\n'.join(re.sub(r'^[^\w(\[]+', '', s.strip()) for s in t.split('\n') if s.strip())
    return [sec(t, QH, PH), sec(t, PH, QH)]

# 사람인 공고 페이지 '근무지위치'의 data-latitude·data-longitude, 잡코리아 공고 페이지 '위치'(기업정보) 지도 링크의 lat·lng
LL = re.compile(r'data-latitude="([0-9.]+)" data-longitude="([0-9.]+)"|lat=([0-9.]+)(?:&amp;|&|\\u0026)lng=([0-9.]+)')
def latlng(h):
    m = LL.search(h)
    if not m: return ['', '']
    la, ln = float(m.group(1) or m.group(3)), float(m.group(2) or m.group(4))
    return [round(la, 6), round(ln, 6)] if 33 < la < 39 and 124 < ln < 132 else ['', '']

def detail(gno, old=None):
    """[자격요건, 우대사항, 위도, 경도]. old(캐시의 [자격요건, 우대사항])가 있으면 좌표만 새로 읽는다."""
    last = None
    for a in range(3):
        try:
            if gno.startswith('S'):
                qp = old[:2] if old else sr_detail(gno[1:])
                r = sess().get(SR + '/zf_user/jobs/view', params={'rec_idx': gno[1:]}, timeout=30)
                if r.status_code != 404: r.raise_for_status()
                return qp + (latlng(r.text) if r.status_code == 200 else ['', ''])
            r = sess().get(BASE + '/Recruit/GI_Read/' + gno, timeout=30)
            if r.status_code == 404:
                return (old[:2] if old else ['', '']) + ['', '']
            r.raise_for_status()
            h = r.text
            if old: return old[:2] + latlng(h)
            d = BeautifulSoup(h, 'lxml')
            ifr = d.select_one('[data-jobview-section="job_description"] iframe')
            t = ''
            if ifr is not None and ifr.get('srcdoc'):
                dd = BeautifulSoup(ifr['srcdoc'], 'lxml')
                for x in dd(['script', 'style']): x.decompose()
                for x in dd.find_all(BLOCK_TAGS): x.append('\n')
                t = dd.body.get_text() if dd.body else dd.get_text()
            t = t.replace('\xa0', ' ')
            t = re.sub(r'[ \t]+', ' ', t)
            t = re.sub(r'\n\s*\n+', '\n', t).strip()
            txt = ''
            for m in NEXTF.finditer(h):
                try: txt += json.loads(m.group(1))
                except Exception: pass
            kws = []
            for m in PREFKW.finditer(txt):
                try: k = json.loads('"' + m.group(1) + '"')
                except Exception: k = m.group(1)
                if k not in kws: kws.append(k)
            q = sec(t, QH, PH)
            p = sec(t, PH, QH) or ', '.join(kws)
            return [q, p] + latlng(h)
        except Exception as e:
            last = e
            time.sleep(2 * (a + 1))
    raise RuntimeError('detail %s: %s' % (gno, last))

# ---------------- 자격요건 정리 (xlsx 수식 규칙 재현, 기존 데이터와 98.8% 일치) ----------------
EDU_CAR = re.compile(r'학력|경력|무관|나이|성별|연령')
def pairs(items):
    return '\n'.join(' / '.join(items[i:i + 2]) for i in range(0, len(items), 2))
def qual_clean(q):
    if not q: return '', 0
    keep = [x for x in q.split(' / ') if not EDU_CAR.search(x)]
    return pairs(keep), len(keep)
def pref_fmt(p):
    if not p: return ''
    return pairs([x for x in re.split(r' / |\n', p) if x.strip()])

# ---------------- 잡코리아·사람인 중복 합치기 ----------------
def dkey(co, ti):
    co = re.sub(r'\(주\)|㈜|주식회사|\(유\)|유한회사|\(재\)|\(사\)', '', co)
    ti = re.sub(r'[^0-9a-z가-힣]', '', ti.lower())
    return re.sub(r'[^0-9a-z가-힣]', '', co.lower()) + '|' + ti if ti else None

def merge_sources(rows):
    """행 [3]은 비움(원문 자격요건; 정리본 [4]만 씀, 웹페이지 파일 16MB 제한 때문), [16] 출처('J'·'S'·'J,S'), [17] 함께 올라온 사람인 공고 번호(없으면 0),
    [18]·[19] 위도·경도(사람인 근무지위치, 없으면 잡코리아 기업정보 위치. 못 찾으면 null).
    회사명+제목이 같은 사람인 공고는 잡코리아 행에 합치고, 잡코리아 행에 없는 자격요건·우대사항은 사람인 것으로 채운다."""
    J = {}
    for x in rows:
        if x[16] == 'J' and dkey(x[0], x[1]): J.setdefault(dkey(x[0], x[1]), x)
    out, merged = [], 0
    for x in rows:
        if x[16] == 'S':
            y = J.get(dkey(x[0], x[1]))
            if y is not None and not y[17]:
                y[16], y[17] = 'J,S', x[12]
                if x[18] is not None: y[18:20] = x[18:20]   # 사람인 근무지 좌표를 잡코리아 기업 위치보다 우선
                if not (y[4] or y[6]) and (x[4] or x[6]): y[3:7] = x[3:7]
                merged += 1
                continue
        out.append(x)
    return out, merged

# ---------------- main ----------------
def stage_list(a):
    """1단계: 목록 수집 → out/list.json"""
    t0 = time.time()
    for k in range(5):
        try:
            sess().get(BASE + '/recruit/joblist?menucode=local&localorder=1', timeout=30)
            break
        except Exception as e:
            print('첫 접속 재시도', k + 1, type(e).__name__, flush=True); time.sleep(5 * (k + 1))
    total = slice_count({})
    tasks = plan_slices()
    # 구·시 조각이 아닌 조각을 먼저 처리하고, 같은 공고는 먼저 받은 값을 쓴다(근무지·고용형태 표시가 덜 치우치게).
    tasks.sort(key=lambda t: t[0].get('condition[local]') not in ('I000', 'B000'))
    jobs = [(o, od, n) for o, od, np_ in tasks for n in range(1, np_ + 1)]
    print('검색 결과', total, '건, 조각', len(tasks), '개, 요청', len(jobs), '쪽', round(time.time() - t0), 's', flush=True)
    allr, failed = {}, []
    def lp(j):
        o, od, n = j
        try: return j, list_page(n, o, od)
        except Exception as e: return j, e
    with ThreadPoolExecutor(4) as ex:
        for j, res in ex.map(lp, jobs):
            if isinstance(res, Exception): failed.append('%s/%s/%d' % (j[0].get('condition[local]'), j[1], j[2])); continue
            for r in res:
                if r['gno']: allr.setdefault(r['gno'], r)
    try:
        st, sr_rows, sf, sp = sr_list(kst_now().strftime('%Y-%m-%d'))
    except Exception as e:
        st, sr_rows, sf, sp = 0, [], ['사람인 목록 실패: %s' % str(e)[:200]], 0
    print('목록', len(allr), '건, 실패 쪽', len(failed), '/ 사람인', len(sr_rows), '건, 실패 쪽', len(sf), round(time.time() - t0), 's', flush=True)
    json.dump({'total': total, 'pages': len(jobs), 'failed': failed, 'rows': list(allr.values()),
               'sr': {'total': st, 'pages': sp, 'failed': sf, 'rows': sr_rows},
               'listed_at': kst_now().strftime('%Y-%m-%d %H:%M')},
              open(os.path.join(a.out, 'list.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    return 0

def stage_finish(a):
    """2단계: 제외 기준 → 상세(시간 예산 안에서, 이어 하기 가능) → data.json·cache.json·meta.json
    종료 코드 0 게시 가능, 2 이상 감지(게시 금지), 3 상세 조회가 남음(같은 명령을 다시 실행)"""
    t0 = time.time()
    L = json.load(open(os.path.join(a.out, 'list.json'), encoding='utf-8'))
    total, failed, pages = L['total'], L['failed'], L['pages']
    sr = L.get('sr') or {}
    allr = L['rows'] + sr.get('rows', [])
    today = kst_now().strftime('%Y-%m-%d')
    steps = {'검색 결과': total, '목록 수집': len(L['rows']), '사람인 검색 결과': sr.get('total', 0), '사람인 목록 수집': len(sr.get('rows', []))}
    reasons = {}
    stage = []
    for r in allr:
        k = base_reason(r, today)
        if k: reasons[k] = reasons.get(k, 0) + 1; continue
        r.update(fields(r))
        r['job'] = pick(JOB, r['title']) or pick(JOB, r['kw']) or '기타'
        r['ind'] = pick(IND, r['co'] + ' ' + r['title']) or pick(IND, r['kw']) or '기타'
        r['wk'] = ', '.join(n for n, rx in WORK if rx.search(r['title'] + ' ' + r['kw']))
        stage.append(r)
    steps['기본 제외 후'] = len(stage)
    keep = []
    for r in stage:
        k = extra_reason(r)
        if k: reasons[k] = reasons.get(k, 0) + 1; continue
        keep.append(r)
    steps['추가 제외 1~6 후'] = len(keep)

    work = os.path.join(a.out, 'cache_work.json')
    src = work if os.path.exists(work) else a.cache
    cache = json.load(open(src, encoding='utf-8')) if src and os.path.exists(src) else {}
    need = [r['gno'] for r in keep if r['gno'] not in cache]
    print('상세 캐시', len(keep) - len(need), '건, 남은 조회', len(need), '건', flush=True)
    def fetch(gs, t_end):
        stop, fails, n = threading.Event(), [], 0
        def dt(g):
            if stop.is_set() or time.time() > t_end: stop.set(); return g, None
            try: return g, detail(g, cache.get(g))
            except Exception as e: return g, e
        with ThreadPoolExecutor(a.workers) as ex:
            for g, res in ex.map(dt, gs):
                if res is None: continue
                n += 1
                if isinstance(res, Exception): fails.append(g)   # 캐시에 넣지 않음 → 다음 회차에 다시 조회
                else: cache[g] = res
                if n % 500 == 0: print('  상세', n, '/', len(gs), round(time.time() - t0), 's', flush=True)
        return n, fails
    done, dfail = fetch(need, t0 + a.budget)
    json.dump(cache, open(work, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    fs = set(dfail)
    left = sum(1 for r in keep if r['gno'] not in cache and r['gno'] not in fs)
    print('이번 조회', done, '건, 실패', len(dfail), '건, 남은 조회', left, '건', flush=True)
    if len(dfail) > max(50, len(need) // 20):
        print('상세페이지 조회 실패가 많아 중단합니다(%d건). 잡코리아 접속이 막혔을 수 있습니다.' % len(dfail), flush=True)
        json.dump({'abort': '상세페이지 조회 실패 %d건' % len(dfail)}, open(os.path.join(a.out, 'meta.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        return 2
    if left:
        print('상세 조회가 남았습니다. 같은 명령을 다시 실행하세요.', flush=True)
        return 3
    # 좌표가 없는 예전 캐시(2개 값)는 시간 예산 안에서만 채운다(게시를 막지 않음, 남으면 다음 회차).
    geo = [r['gno'] for r in keep if len(cache.get(r['gno'], '1234')) < 4]
    gdone, gfail = fetch(geo, time.time() + a.geo_budget)
    print('좌표 조회', gdone, '건, 실패', len(gfail), '건, 남은 좌표 조회', len(geo) - gdone, '건', flush=True)

    rows = []
    for r in keep:
        q, p, la, ln = (cache.get(r['gno'], []) + ['', '', '', ''])[:4]
        if re.search(r'운전|자차', ' '.join([r['co'], r['title'], q, p])):
            reasons['제외7 운전·자차'] = reasons.get('제외7 운전·자차', 0) + 1; continue
        qc, qn = qual_clean(q)
        end = '상시' if r['end'] >= '2070' else r['end']
        rows.append([r['co'], r['title'], end, '', qc, qn, pref_fmt(p), r['loc'], r['car'], r['edu'], r['typ'],
                     r['reg'], int(r['gno'].lstrip('S')), r['job'], r['ind'], r['wk'], r.get('src', 'J'), 0] + ([round(la, 5), round(ln, 5)] if la != '' else [None, None]))
    steps['추가 제외 7 후'] = len(rows)
    rows, merged = merge_sources(rows)
    steps['중복 합친 후 (최종)'] = len(rows)
    rows.sort(key=lambda x: (x[2] if x[2] != '상시' else '9999', -x[12]))
    live = {r['gno'] for r in keep}
    cache = {g: v for g, v in cache.items() if g in live}
    meta = {'collected_at': L['listed_at'], 'today': today, 'count': len(rows),
            'seoul': sum(1 for x in rows if x[7].startswith('서울')), 'gyeonggi': sum(1 for x in rows if x[7].startswith('경기')),
            'with_detail': sum(1 for x in rows if x[4] or x[6]), 'steps': steps, 'excluded': reasons,
            'by_source': {'잡코리아': sum(1 for x in rows if x[16] == 'J'), '사람인': sum(1 for x in rows if x[16] == 'S'),
                          '잡코리아·사람인': merged},
            'failed_pages': failed + sr.get('failed', []), 'failed_details_this_run': len(dfail),
            'with_geo': {k: sum(1 for x in rows if x[16] == k and x[18] is not None) for k in ('J', 'S', 'J,S')},
            'geo_left': len(geo) - gdone}
    if not sr.get('rows') or len(sr['rows']) < sr.get('total', 0) * 0.85 or len(sr.get('failed', [])) > max(3, sr.get('pages', 0) // 20):
        meta['note_saramin'] = '사람인 목록 수집이 불완전함(%d/%d건, 실패 %s)' % (len(sr.get('rows', [])), sr.get('total', 0), '; '.join(sr.get('failed', []))[:200])
    ok = True
    if len(failed) > max(3, pages // 20): ok = False; meta['abort'] = '목록 쪽 실패가 많음(%d쪽)' % len(failed)
    if dfail: meta['note'] = '상세 조회 실패 %d건은 자격요건·우대사항 없이 넣고 다음 회차에 다시 조회' % len(dfail)
    if len(L['rows']) < total * 0.85: ok = False; meta['abort'] = '목록 수집 건수가 검색 결과의 85% 미만'
    prev = None
    if a.prev_meta and os.path.exists(a.prev_meta):
        try:
            pm = json.load(open(a.prev_meta, encoding='utf-8'))
            prev = pm.get('by_source', {}).get('잡코리아', pm.get('count')) if 'by_source' in pm else pm.get('count')
            if 'by_source' in pm: prev += pm['by_source'].get('잡코리아·사람인', 0)
        except Exception: prev = None
    if prev and sum(1 for x in rows if 'J' in x[16]) < prev * 0.6: ok = False; meta['abort'] = '최종 건수가 이전(%d건)의 60%% 미만' % prev
    if len(rows) < 1000: ok = False; meta['abort'] = '최종 건수 1,000건 미만'
    json.dump(rows, open(os.path.join(a.out, 'data.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    json.dump(cache, open(os.path.join(a.out, 'cache.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    json.dump(meta, open(os.path.join(a.out, 'meta.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(meta, ensure_ascii=False, indent=1))
    return 0 if ok else 2

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('stage', choices=['list', 'finish'])
    ap.add_argument('--cache', default='')
    ap.add_argument('--prev-meta', default='')
    ap.add_argument('--out', default='out')
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--budget', type=int, default=420, help='finish 단계에서 상세 조회에 쓸 최대 초')
    ap.add_argument('--geo-budget', type=int, default=2400, help='예전 캐시의 좌표 채우기에 쓸 최대 초')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    sys.exit(stage_list(a) if a.stage == 'list' else stage_finish(a))

if __name__ == '__main__':
    main()
