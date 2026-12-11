"""지방재정365 화면을 Selenium으로 조회하는 구별 사업 워드클라우드."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import os
import logging
from zoneinfo import ZoneInfo

from io import BytesIO
import streamlit as st

SOURCE_URL = 'https://www.lofin365.go.kr/portal/LF3120202.do'
CACHE = Path(__file__).resolve().parents[1] / 'data' / 'cache' / 'finance'


class FinanceLookupError(RuntimeError):
    pass


def yesterday_seoul():
    return (datetime.now(ZoneInfo('Asia/Seoul')).date() - timedelta(days=1)).isoformat()


def weighted_words(rows):
    """같은 단어에 해당하는 사업의 계를 먼저 합산한 다음 제곱근 적용."""
    totals = defaultdict(Decimal)
    for row in rows:
        # 같은 사업명에 단어가 반복되어도 그 사업의 금액은 한 번만 반영.
        name = re.sub(r'^\s*\d+\s*[.)]\s*', '', str(row['project']))
        words = {word for word in re.findall(r'[가-힣A-Za-z0-9]+',name)
                 if re.search(r'[가-힣A-Za-z]',word)}
        try:
            amount = Decimal(str(row['total']))
        except InvalidOperation as exc:
            raise FinanceLookupError('사업의 계 금액을 숫자로 읽을 수 없습니다.') from exc
        if not amount.is_finite() or amount < 0:
            raise FinanceLookupError('계에 음수 또는 유효하지 않은 금액이 있어 제곱근을 계산할 수 없습니다.')
        for word in words:
            totals[word] += amount
    return sorted([{'word':word,'total':float(total),'weight':math.sqrt(float(total))}
                   for word,total in totals.items() if total > 0],
                  key=lambda x:(-x['weight'],x['word']))


def validate_rows(rows, gu, expected_count):
    if len(rows) != expected_count:
        raise FinanceLookupError(f'전체 {expected_count:,}건 중 {len(rows):,}건만 수집되어 워드클라우드를 만들지 않았습니다.')
    numbers = [int(row['rn']) for row in rows]
    if numbers != list(range(1,expected_count+1)):
        raise FinanceLookupError('페이지의 행 번호가 중복되거나 누락되었습니다.')
    if any(row['gu'] != gu for row in rows):
        raise FinanceLookupError('선택한 구와 다른 자치단체 자료가 섞여 있습니다.')
    weighted_words(rows)


def create_browser():
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    options = webdriver.ChromeOptions()
    options.add_argument('--headless=new')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--no-sandbox')
    if executable := shutil.which('chromium'):
        options.binary_location = executable
    driver_path = shutil.which('chromedriver')
    if not driver_path:
        cached = list((Path.home()/'.cache/selenium/chromedriver').glob('*/**/chromedriver.exe'))
        if cached:
            driver_path = str(max(cached,key=lambda p:tuple(int(n) for n in p.parent.name.split('.'))))
    return webdriver.Chrome(service=Service(executable_path=driver_path),options=options)


def collect_finance(gu, reference_date):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select, WebDriverWait
    from selenium.common.exceptions import WebDriverException, StaleElementReferenceException, TimeoutException
    driver = None
    try:
        driver = create_browser()
        driver.set_page_load_timeout(35)
        driver.get(SOURCE_URL)
        wait = WebDriverWait(driver,35,ignored_exceptions=(StaleElementReferenceException,))
        wait.until(lambda d:len(d.find_elements(By.CSS_SELECTOR,'#inqSgg option'))>20)
        wait.until(lambda d:d.execute_script('return window.grid && grid.getData().length > 0 && (!window.jQuery || jQuery.active === 0)'))
        Select(driver.find_element(By.ID,'inqCap')).select_by_value('11')
        wait.until(lambda d:any(o.text.strip()=='서울'+gu for o in Select(d.find_element(By.ID,'inqSgg')).options))
        Select(driver.find_element(By.ID,'inqSgg')).select_by_visible_text('서울'+gu)
        wait.until(lambda d:d.execute_script('return !window.jQuery || jQuery.active === 0'))
        gu_value = driver.find_element(By.ID,'inqSgg').get_attribute('value')
        driver.execute_script('''
            document.getElementById('inqDtaCd').value='';
            document.getElementById('inqDtaCd2').value='';
            document.getElementById('inqYmd').value=arguments[0];
            document.getElementById('inqBgngYmd').value=arguments[0].replaceAll('-','');
            document.getElementById('inqYr').value=arguments[0].slice(0,4);
            document.getElementById('srchCrstCn').value='';
        ''',reference_date)
        driver.find_element(By.ID,'srchBtn').click()

        def page_rows(page):
            # 가상 스크롤로 DOM에 나타난 일부 행 대신 현재 표시 페이지의 전체 행을 읽는다.
            result = driver.execute_script('''
                if (!window.grid || !grid.getData) return null;
                return {rows:grid.getData(),columns:grid.getColumns().map(x=>[x.name,x.header]),
                        date:document.getElementById('inqBgngYmd').value,
                        page:document.getElementById('curPage').value};
            ''')
            if not result or not result['rows']:
                return False
            rows=result['rows']
            if str(result['page']) != str(page) or int(rows[0]['rn']) != (page-1)*100+1:
                return False
            if any(str(row.get('lafCd'))!=gu_value for row in rows):
                return False
            if result['date'] != reference_date.replace('-',''):
                raise FinanceLookupError('조회 기준일이 일치하지 않습니다.')
            if dict(result['columns']).get('amt1')!='계' or dict(result['columns']).get('codeNm4')!='세부사업명':
                raise FinanceLookupError('지방재정365의 표 구조가 바뀌었습니다.')
            return rows

        raw = wait.until(lambda d:page_rows(1))
        text = driver.find_element(By.TAG_NAME,'body').text
        total_match = re.search(r'총\s*([\d,]+)\s*건',text)
        if not total_match:
            raise FinanceLookupError('전체 사업 건수를 확인할 수 없습니다.')
        expected = int(total_match[1].replace(',',''))
        logging.getLogger(__name__).info('finance gu=%s date=%s total=%s',gu,reference_date,expected)
        if expected > 100000:
            raise FinanceLookupError('자치단체 조회 범위가 올바른지 확인해 주세요.')
        for page in range(2, math.ceil(expected/100)+1):
            # 화면의 페이지 번호 버튼과 같은 조회 동작. 별도 API를 사용하지 않음.
            for attempt in range(2):
                driver.execute_script('lf.search(arguments[0]);',str(page))
                try:
                    current=wait.until(lambda d:page_rows(page))
                    raw.extend(current)
                    logging.getLogger(__name__).info('finance page=%s collected=%s',page,len(raw))
                    break
                except TimeoutException:
                    logging.getLogger(__name__).warning('finance page mismatch: %s',driver.execute_script('''
                        return {page:document.getElementById('curPage').value,
                                first:window.grid?grid.getData().slice(0,1):[],
                                codes:window.grid?[...new Set(grid.getData().map(x=>x.lafCd))]:[]};
                    '''))
                    if attempt == 1:
                        raise FinanceLookupError(f'{gu} {page}페이지를 확인하지 못했습니다. 일부 자료로 워드클라우드를 만들지 않았습니다. 다시 불러오기를 눌러 주세요.')
        # 화면 기본 단위는 백만원. 반올림된 표시값 대신 원 단위 원자료를 백만원으로 환산.
        rows=[{'rn':int(r['rn']),'gu':r['codeNm2'],'project':r['codeNm4'],
               'account':r['codeNm3'],'project_code':r.get('code',''),
               'total':str(Decimal(str(r['amt1']))/Decimal(1000000))} for r in raw]
        validate_rows(rows,gu,expected)
        return {'source':SOURCE_URL,'gu':gu,'reference_date':reference_date,
                'checked_at':datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
                'unit':'백만원','expected_count':expected,'rows':rows}
    except FinanceLookupError:
        raise
    except (WebDriverException, ValueError, KeyError, TypeError, InvalidOperation) as exc:
        raise FinanceLookupError('지방재정365 조회에 실패했습니다. 브라우저 준비 또는 페이지 응답 상태를 확인해 주세요.') from exc
    finally:
        if driver is not None:
            try: driver.quit()
            except WebDriverException: pass


def fetch_finance(gu, reference_date, *, refresh=False):
    # 구·날짜별로 구분하여 같은 구의 다른 동에서는 수집한 전체 자료를 재사용.
    if not re.fullmatch(r'[가-힣]+구',gu) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',reference_date):
        raise FinanceLookupError('자치구 또는 기준일이 올바르지 않습니다.')
    path = CACHE / f'{gu}_{reference_date}.json'
    if not refresh:
        try:
            report=json.loads(path.read_text(encoding='utf-8'))
            if report['source']==SOURCE_URL and report['gu']==gu and report['reference_date']==reference_date:
                validate_rows(report['rows'],gu,report['expected_count'])
                return report
        except (OSError, ValueError, KeyError, TypeError, FinanceLookupError): pass
    report = collect_finance(gu,reference_date)
    try:
        CACHE.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=CACHE,delete=False) as f:
            json.dump(report,f,ensure_ascii=False)
            temp=Path(f.name)
        os.replace(temp,path)
    except OSError:
        # 저장이 불가능해도 검증한 수집 결과는 현재 접속에서 사용할 수 있다.
        pass
    return report


def korean_font():
    candidates = [Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/malgun.ttf',
                  Path('/usr/share/fonts/truetype/nanum/NanumGothic.ttf'),
                  Path('/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf')]
    for path in candidates:
        if path.is_file():
            return str(path)
    raise OSError('한글 글꼴이 없습니다. 배포 환경에 fonts-nanum을 설치해 주세요.')


@st.cache_data(show_spinner=False)
def wordcloud_image(frequencies, font_path):
    from wordcloud import WordCloud
    colors=['#285139','#386849','#487b4d','#609356','#355e45']
    def color(*args,random_state=None,**kwargs):
        return colors[random_state.randrange(len(colors))]
    cloud=WordCloud(font_path=font_path,width=1600,height=800,
                    background_color='#f7f9f4',max_words=len(frequencies),
                    min_font_size=8,max_font_size=150,prefer_horizontal=.95,
                    relative_scaling=1,random_state=42,color_func=color,
                    collocations=False).generate_from_frequencies(dict(frequencies))
    output=BytesIO()
    cloud.to_image().save(output,format='PNG')
    return output.getvalue(),len(cloud.layout_)


def render_finance_wordcloud(gu):
    st.subheader('구별 사업 키워드 워드클라우드')
    day=yesterday_seoul()
    st.info(f'이 워드클라우드는 동 단위가 아닌 {gu} 전체 자료입니다. 같은 구에 속한 동은 같은 워드클라우드를 표시합니다.')
    st.caption(f'조회 조건: 서울 {gu} · 회계 전체 · 분야 전체 · {day} 기준 예산현액의 계(백만원)')
    with st.expander('어떤 자료로, 어떻게 만든 워드클라우드인가요?',expanded=False):
        st.markdown('**1. 해당 구의 사업 예산을 가져옵니다.**')
        st.write(f'지방재정365의 「세부사업별 세출현황」에서 서울 {gu}, 회계 전체, 분야 전체, '
                 f'{day}(어제)로 조회합니다. 웹 크롤링으로 모든 페이지의 사업 이름과 '
                 '예산현액의 합계인 ‘계’를 가져옵니다. 어제 하루 쓴 돈이 아니라 어제 기준의 사업 예산입니다.')
        st.markdown('**2. 사업 이름을 단어로 나눕니다.**')
        st.write('예를 들어 ‘주거 복지’는 ‘주거’와 ‘복지’로 나눕니다. 띄어쓰기와 문장부호를 기준으로 나누고, '
                 '번호만 있는 조각은 제외합니다. 붙여 쓴 단어는 그대로 사용하며, 한 사업명 안에서 같은 단어가 반복돼도 한 번만 셉니다.')
        st.markdown('**3. 관련 사업의 예산이 클수록 글자가 커집니다.**')
        st.write('같은 단어가 들어간 사업들의 ‘계’를 먼저 더한 뒤, 그 합계의 제곱근을 글자 크기의 기준으로 사용합니다. '
                 '제곱근을 쓰면 예산이 큰 일부 사업의 단어만 지나치게 커지는 차이를 줄일 수 있습니다.')
        st.caption('예: ‘주거 복지’ 25, ‘주거 생활’ 36이면 → 주거 √61 ≈ 7.81, 복지 √25 = 5, 생활 √36 = 6')
        st.write('큰 단어는 관련 사업들의 예산 합계가 크다는 뜻입니다. 단순히 많이 등장한 단어나 '
                 '살기 좋은 동네를 뜻하지 않습니다. 글자 색과 위치에는 별도 의미가 없고, 공간에 들어가는 단어만 표시합니다.')
        st.caption('금액은 백만원으로 환산해 계산합니다. 이 자료는 구 전체 기준이며 동별 예산을 보여 주지 않습니다. 동네 추천 점수에는 반영하지 않습니다.')
        st.link_button('지방재정365 원문',SOURCE_URL)
    key=f'finance_{gu}_{day}'
    retry=st.button('사업 워드클라우드 새로 불러오기',key=key+'_refresh')
    if key not in st.session_state or retry:
        try:
            with st.spinner(f'{gu}의 사업 자료를 모든 페이지에서 수집하고 있습니다…'):
                st.session_state[key]=fetch_finance(gu,day,refresh=retry)
        except (FinanceLookupError,ImportError) as exc:
            st.session_state[key]={'error':str(exc)}
    report=st.session_state[key]
    if 'error' in report:
        st.warning(report['error'])
        return
    words=weighted_words(report['rows'])
    if not words:
        st.info('해당 기준일에 양수인 계를 가진 사업 단어가 없습니다.')
        return
    try:
        image,displayed=wordcloud_image(tuple((x['word'],x['weight']) for x in words),korean_font())
    except (ImportError,OSError,ValueError) as exc:
        st.warning(f'워드클라우드를 그리지 못했습니다: {exc}')
        return
    st.image(image,width='stretch')
    st.caption(f'전체 사업 {report["expected_count"]:,}건 · 전체 단어 {len(words):,}개 중 {displayed:,}개 표시 · 수집 시각 {report["checked_at"]}')
