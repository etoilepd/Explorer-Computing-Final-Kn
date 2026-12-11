"""서울시 자치구 공용관리비 조회와 소형 임대 면적 기준 추정."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import re
import shutil
import json
import math
import logging
import os
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from seoul_home.domain import eligible_rents

SOURCE_URL = (
    'https://openapt.seoul.go.kr/commonPortal/programLink.do'
    '?jspNm=/portal/aMenu/keyStatis/sstMgr.open&comcod=gu'
)
SEOUL_GU = (
    '강남구', '강동구', '강북구', '강서구', '관악구', '광진구', '구로구', '금천구', '노원구',
    '도봉구', '동대문구', '동작구', '마포구', '서대문구', '서초구', '성동구', '성북구', '송파구',
    '양천구', '영등포구', '용산구', '은평구', '종로구', '중구', '중랑구',
)
UTILITIES_MANWON = 12.0
CACHE_PATH = Path(__file__).resolve().parents[1] / 'data' / 'cache' / 'management.json'


def load_saved_management(path=None):
    """완전한 공식 조회 결과만 복원한다. 손상된 저장값은 사용하지 않는다."""
    try:
        value = json.loads(Path(path or CACHE_PATH).read_text(encoding='utf-8'))
        if value.get('source') != SOURCE_URL:
            return None
        report = ManagementReport(value['month'],value['rates'],datetime.fromisoformat(value['checked_at']))
        validate_report(report)
        return report
    except (OSError, ValueError, TypeError, KeyError):
        return None


def validate_report(report):
    if not re.fullmatch(r'\d{4}\.(0[1-9]|1[0-2])', report.month):
        raise ValueError('관리비 기준월이 올바르지 않습니다.')
    if set(report.rates) != set(SEOUL_GU) or not all(
        isinstance(rate,(int,float)) and math.isfinite(rate) and rate > 0
        for rate in report.rates.values()
    ):
        raise ValueError('25개 구의 유효한 관리비 단가가 필요합니다.')


def save_management(report, path=None):
    validate_report(report)
    target = Path(path or CACHE_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=target.parent,delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({'source':SOURCE_URL,'month':report.month,'rates':report.rates,
                       'checked_at':report.checked_at.isoformat()},handle,ensure_ascii=False)
        os.replace(temporary,target)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class ManagementLookupError(RuntimeError):
    pass


@dataclass(frozen=True)
class ManagementReport:
    month: str
    rates: dict[str, float]
    checked_at: datetime


@dataclass(frozen=True)
class ManagementEstimate:
    mean_area: float
    amount: int


def read_management_rows(rows):
    if not rows:
        return {}
    header = next((row for row in rows if '공용관리비용' in row and '관리비 등록' in row), None)
    if header is None or '구분' not in header:
        raise ManagementLookupError('서울시 관리비 표의 항목을 확인할 수 없습니다.')
    district, registered, rate = (header.index(name) for name in ('구분', '관리비 등록', '공용관리비용'))
    seen, rates = set(), {}
    for row in rows:
        if len(row) <= max(district, registered, rate) or row[district] not in SEOUL_GU:
            continue
        gu = row[district]
        if gu in seen:
            raise ManagementLookupError('관리비 표에 자치구가 중복되었습니다.')
        seen.add(gu)
        count = re.fullmatch(r'([\d,]+)\s*단지', row[registered])
        amount = re.fullmatch(r'([\d,]+(?:\.\d+)?)\s*원', row[rate])
        if count and amount and int(count[1].replace(',', '')) > 0:
            value = float(amount[1].replace(',', ''))
            if value > 0:
                rates[gu] = value
    return rates


def newest_complete_month(read_month, today: date, *, max_months: int = 12):
    current = today.year * 12 + today.month - 1
    for offset in range(max_months):
        year, month = divmod(current - offset, 12)
        label = f'{year}.{month + 1:02d}'
        rates = read_management_rows(read_month(label))
        if set(rates) == set(SEOUL_GU):
            return ManagementReport(label, rates, datetime.now(ZoneInfo('Asia/Seoul')))
    raise ManagementLookupError('최근 12개월에 25개 구가 모두 등록된 관리비 표가 없습니다.')


def fetch_management():
    from selenium import webdriver
    from selenium.common.exceptions import WebDriverException, NoSuchDriverException, TimeoutException, StaleElementReferenceException
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    driver = None
    try:
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument('--disable-dev-shm-usage')
        if executable := shutil.which('chromium'):
            options.binary_location = executable
        service = Service(executable_path=shutil.which('chromedriver'))
        driver = webdriver.Chrome(service=service, options=options)
        driver.set_page_load_timeout(20)
        driver.get(SOURCE_URL)
        wait = WebDriverWait(driver, 25, ignored_exceptions=(StaleElementReferenceException,))
        wait.until(lambda page: page.find_element(By.ID, 'searchDate').get_property('value'))

        def read_month(month):
            driver.execute_script('''
                const input = document.getElementById('searchDate');
                input.value = arguments[0];
                input.dispatchEvent(new Event('change', {bubbles: true}));
            ''', month)
            driver.find_element(By.ID, 'schBbsBtn').click()

            def matching_table(page):
                wrapper = page.find_element(By.ID, 'dataCreateWrap')
                if wrapper.find_elements(By.ID, 'loadingImg'):
                    return False
                text = ' '.join(wrapper.text.split())
                if not re.search(r'기준년월\s*:\s*' + re.escape(month) + r'(?!\d)', text):
                    return False
                return wrapper

            table = wait.until(matching_table)
            if not re.search(r'원\s*/\s*㎡', table.text) or '주거공급면적' not in table.text.replace(' ', ''):
                raise ManagementLookupError('서울시 표의 관리비 단위 또는 기준 면적을 확인할 수 없습니다.')
            return [[cell.text.strip() for cell in row.find_elements(By.CSS_SELECTOR, 'th, td')]
                    for row in table.find_elements(By.CSS_SELECTOR, 'tr')]

        return newest_complete_month(read_month, datetime.now(ZoneInfo('Asia/Seoul')).date())
    except NoSuchDriverException as exc:
        logging.getLogger(__name__).exception('관리비 수집 브라우저 준비 실패')
        raise ManagementLookupError('관리비 수집용 Chrome/Chromium 또는 드라이버를 준비하지 못했습니다. 브라우저 설치와 서버의 외부 연결을 확인해 주세요.') from exc
    except TimeoutException as exc:
        logging.getLogger(__name__).exception('관리비 페이지 응답 시간 초과')
        raise ManagementLookupError('서울시 관리비 페이지의 응답이 늦거나 조회 결과를 확인하지 못했습니다. 잠시 후 다시 조회해 주세요.') from exc
    except WebDriverException as exc:
        logging.getLogger(__name__).exception('관리비 수집 실패')
        raise ManagementLookupError('관리비 수집 브라우저나 서울시 페이지에서 오류가 발생했습니다. 기존에 저장한 자료가 있으면 계속 사용합니다.') from exc
    finally:
        if driver is not None:
            try:
                driver.quit()
            except WebDriverException:
                pass


def estimate_management(rents, districts, report):
    # 보증금 상한과 관계없이 계획의 소형 월세 분석 표본 전체를 사용합니다.
    eligible = eligible_rents(rents, 1e12)
    # 하나의 법정동 거래가 여러 행정동에 배분되므로 구 평균에는 원거래를 한 번만 쓴다.
    if 'trade_id' in eligible:
        eligible = eligible.drop_duplicates('trade_id')
    by_dong = districts.set_index('dong_code')['gu_name']
    gu_names = eligible['dong_code'].map(by_dong)
    if 'gu_name' in eligible:
        gu_names = gu_names.where(gu_names.isin(SEOUL_GU), eligible['gu_name'])
    means = eligible['area'].groupby(gu_names).mean()
    result = {}
    for gu, mean in means.items():
        if gu in report.rates:
            amount = Decimal(str(mean)) * Decimal(str(report.rates[gu]))
            result[gu] = ManagementEstimate(float(mean), int(amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)))
    return result


def monthly_subtotal(rent, management, living_expenses):
    return rent + UTILITIES_MANWON + sum(living_expenses.values()) + (
        management.amount / 10_000 if management is not None else 0
    )
