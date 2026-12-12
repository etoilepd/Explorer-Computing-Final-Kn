"""실행: python -m streamlit run app.py"""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from html import escape

import pandas as pd
import streamlit as st

from seoul_home.connectors import get_keys
from seoul_home.data import load_bundle
from seoul_home.domain import representative_rental
from seoul_home.design import PRIORITIES
from seoul_home.views import detail_tab, pick_row, prepare_view, recommendation_tab
from seoul_home.management import (
    SOURCE_URL, UTILITIES_MANWON, ManagementLookupError, estimate_management,
    fetch_management, monthly_subtotal, load_saved_management, save_management,
)
from seoul_home.sources import SOURCES

st.set_page_config(page_title='그래, 내 동네 · 자취 동네 찾기',page_icon='🏡',layout='wide',initial_sidebar_state='expanded')
st.markdown('''<style>
 .block-container {max-width:1680px;padding:1rem 1.5rem 1.5rem}
 .block-container [data-testid="stVerticalBlock"] {gap:.55rem}
 h1 {letter-spacing:-1.5px} h2,h3 {letter-spacing:-.6px}
 .block-container h2 {font-size:1.55rem;padding:.15rem 0 .35rem}
 .block-container h3 {font-size:1.15rem;padding:.1rem 0 .25rem}
 .block-container [data-testid="stMarkdownContainer"] p {margin-bottom:.3rem}
 .block-container [data-testid="stCaptionContainer"] p {font-size:.8rem;line-height:1.45;margin-bottom:.2rem}
 .block-container .st-key-weight_rent,.block-container .st-key-weight_crime,.block-container .st-key-weight_transport,.block-container .st-key-weight_facilities {margin-top:1rem}
 .block-container [data-testid="stMetricValue"] {font-size:2rem}
 @media(min-width:1100px){[data-testid="stSidebar"]{width:14rem !important;min-width:14rem !important;max-width:14rem !important}}
 .site-brand {font-size:1rem;font-weight:700;color:#284e36;padding:.25rem 0 .65rem;border-bottom:1px solid #dce3d6}
 .site-brand span {font-weight:400;color:#526457;margin-left:.8rem}
 .project-intro {margin:.15rem 0;color:#526457;font-size:.9rem;line-height:1.5}
 .section-space {height:1rem}
 .block-container .st-key-budget_page[data-testid="stVerticalBlock"],.block-container .st-key-finance_section[data-testid="stVerticalBlock"] {gap:.8rem}
 .st-key-budget_page [data-testid="stHeading"] [data-testid="stMarkdownContainer"],.st-key-finance_section [data-testid="stHeading"] [data-testid="stMarkdownContainer"] {margin-bottom:0 !important}
 .st-key-budget_page h2,.st-key-finance_section h3 {margin-bottom:.4rem}
 .st-key-finance_section [data-testid="stCaptionContainer"] p {margin-bottom:.5rem;line-height:1.6}
 .management-source a,.management-source a:visited {color:#454545 !important;text-decoration:underline}
 div[data-testid="stMetricValue"] {font-variant-numeric:tabular-nums}
 .score-badge {display:inline-block;background:#dfece0;color:#234c35;border-radius:999px;padding:.18rem .55rem;font-size:.87rem;font-weight:700;white-space:nowrap}
 .selected-name {padding:.5rem;background:#e7efdf;border-radius:.5rem;text-align:center;font-weight:700}
 .detail-map-legend {display:flex;flex-wrap:wrap;gap:.8rem;padding:.6rem .9rem;font-size:.82rem}
 .detail-map-legend i {display:inline-block;width:.65rem;height:.65rem;margin-right:.25rem;border-radius:50%}
 .compare-scroll {overflow:auto;max-height:350px}
 .compare-table {width:100%;border-collapse:collapse;font-size:.92rem}
 .compare-table th,.compare-table td {padding:.6rem .7rem;text-align:left;border-bottom:1px solid #dce3d6;min-width:100px}
 .compare-table th {position:sticky;top:0;background:#edf2e8;color:#254934}
 @media(max-width:700px){.block-container{padding-top:1rem}}
 </style>''',unsafe_allow_html=True)

NAV = ['나에게 맞는 동네','동네 자세히 보기','자취 예산 계산기']


def navigate(tab):
    st.session_state['navigation'] = tab


def project_guide():
    st.html('<p class="project-intro">공공데이터로 나에게 맞는 동네를 찾고, 생활환경과 한 달 예산을 함께 비교해 보세요.</p>')
    with st.expander('프로젝트 개요 · 주요 기능 · 사용 방법',expanded=False):
        st.markdown('**프로젝트 개요**')
        st.write('자취를 준비할 때 따로 찾아봐야 하는 주거비, 범죄 발생률, 교통, 생활 편의시설 정보를 '
                 '서울 행정동 지도에 모았습니다. 사용자가 정한 중요도로 동네별 상대 적합도를 계산하고, '
                 '관심 동네를 저장해 상세 정보와 예상 생활비까지 이어서 살펴볼 수 있습니다.')
        features,steps = st.columns(2,gap='large')
        with features:
            st.markdown('**주요 기능**')
            st.markdown('''- **나에게 맞는 동네**: 중요도와 보증금 상한을 조절해 지도에서 동네를 비교합니다.
- **동네 자세히 보기**: 월세·교통·범죄 정보와 시설 위치, 해당 구의 사업 키워드 워드클라우드를 확인하고 관심 동네에 추가합니다.
- **자취 예산 계산기**: 참고 월세·관리비·공과금에 직접 입력한 생활비를 더해 관심 동네별 월 지출을 비교합니다.''')
        with steps:
            st.markdown('**사용 방법**')
            st.markdown('''1. **중요도 0~5와 보증금 상한**을 설정합니다. 0은 반영 안 함, 5는 가장 중요함입니다.
2. 지도·동 이름 검색·추천 상위 3곳에서 동네를 선택하고 **관심 동네에 추가**합니다. 지도는 확대하거나 드래그할 수 있습니다.
3. **동네 자세히 보기**에서 관심 동네를 고르고 추천의 근거와 주변 시설을 확인합니다.
4. **자취 예산 계산기**에서 최신 관리비를 불러오고 식비·교통비·통신비·기타 생활비를 조절합니다.''')
        st.caption('결과 읽기: 추천 점수가 높을수록 현재 설정한 우선순위에 가깝고 지도 색도 진해집니다. '
                   '월세는 법정동 기준 추정, 범죄율과 사업 워드클라우드는 구 단위 자료입니다. '
                   '실시간 매물 정보가 아니며, 자료의 출처와 시점·계산 방식은 페이지 아래에서 확인할 수 있습니다.')


def method_notes(bundle):
    with st.expander('데이터 출처 · 기준 시점 · 점수 계산 방식'):
        if bundle['status'] == 'subway_preview':
            st.write('각 행정동의 지하철역 수와 호선 수를 서울 전체에서 상대 점수로 환산해 ⅔와 ⅓의 비중으로 합산합니다.')
            st.caption('같은 동 안의 환승역은 역 이름으로 한 번 세고, 해당 역의 각 호선은 호선 수에 반영합니다.')
            st.dataframe(pd.DataFrame(bundle['manifest']['sources']),
                         column_config={'url':st.column_config.LinkColumn('공식 자료')},hide_index=True)
            return
        st.caption('주거비 2026년 계약 · 범죄 발생 2025년 · 등록인구 2026년 8~10월 평균 · 경계 2026년 10월')
        if bundle['manifest'].get('created_at'):
            st.caption('데이터 묶음 생성: '+bundle['manifest']['created_at'])
        st.markdown('''- 네 항목의 상대 점수를 중요도에 따라 가중평균합니다. 높은 점수는 **현재 비교 대상 내에서 조건에 더 가깝다**는 뜻입니다.
- 교통: 동 안 지하철역 40% + 정차하는 고유 버스 노선 40% + 지하철 호선 20%.
- 생활 편의: 동 안 병원·의원 50% + 마트·슈퍼 20% + 문화시설 30%. 항목별 시설 수의 상대 점수를 사용합니다.
- 월세 중앙값은 보증금 상한 이내, 전용 40㎡ 이하 오피스텔·연립다세대 거래 기준입니다. 5건 미만이면 점수에 사용하지 않습니다. 현재 입주 가능한 매물 정보가 아닙니다.
- 범죄는 주민등록인구 1만 명당 5대 범죄 발생 건수이며 **같은 구의 모든 동에 동일하게 적용**합니다. 유동인구 차이를 완전히 반영하지 않습니다.
- 월세는 법정동 거래를 해당 행정동들에 같은 값으로 적용한 **법정동 기준 추정**입니다. 여러 동의 거래 건수를 더하면 원거래보다 많아집니다.
''')
        st.dataframe(pd.DataFrame(SOURCES),column_config={'url':st.column_config.LinkColumn('공식 자료')},hide_index=True)
        quality = bundle['manifest'].get('quality',{})
        if quality:
            st.json(quality,expanded=False)


def budget_tab(bundle):
    with st.container(key='budget_page'):
        budget_content(bundle)


def budget_content(bundle):
    st.header('자취 예산 계산기')
    ready = bundle['status'] == 'ready'
    code = row = None
    if ready:
        scored, _ = prepare_view(bundle)
        code, indexed = pick_row(scored)
        row = indexed.loc[code]
        st.caption(f'현재 동네 · {row["gu_name"]} {row["dong_name"]} · 금액 단위: 만 원 · 보증금은 참고값입니다.')
    else:
        st.caption('금액 단위: 만 원 · 보증금은 참고값입니다.')
    st.html('<div style="height:6px" aria-hidden="true"></div>')
    cap = st.session_state['deposit_cap']
    ref = representative_rental(bundle['rents'], code, cap) if ready else None
    if not st.session_state.get('management_report'):
        saved_report = load_saved_management()
        if saved_report:
            st.session_state['management_report'] = saved_report
    if st.button('최신 관리비 불러오기', key='refresh_management'):
        try:
            with st.spinner('25개 자치구의 자료가 있는 최신 월을 찾고 있습니다…'):
                fetched = fetch_management()
                st.session_state['management_report'] = fetched
                try:
                    save_management(fetched)
                except OSError:
                    st.warning('최신 자료는 불러왔지만 서버에 저장하지 못했습니다. 현재 접속 중에는 사용할 수 있습니다.')
        except (ManagementLookupError, ImportError) as exc:
            detail = str(exc) if isinstance(exc, ManagementLookupError) else 'Selenium이 설치되지 않았습니다.'
            st.warning(detail + (' 마지막으로 확인한 자료를 사용합니다.'
                                  if st.session_state.get('management_report') else ''))
    report = st.session_state.get('management_report')
    if report:
        st.caption(f'자료 기준월 {report.month} · 확인 시각 {report.checked_at:%Y-%m-%d %H:%M} (서울)')
    estimates = estimate_management(bundle['rents'], bundle['districts'], report) if ready and report else {}
    management = estimates.get(row['gu_name']) if row is not None else None
    if report and not management:
        st.info('공용관리비 단가는 확인했습니다. 선택한 구의 월세 거래 평균 전용면적 자료가 필요합니다.')
    if ref is not None:
        st.caption(f'참고 보증금 {ref["deposit"]:,.0f}만원 · 월세 중앙값에 가장 가까운 거래를 사용합니다. 법정동 기준 추정입니다.')
    elif ready:
        st.info('현재 보증금 조건에서 참고 월세를 가져올 수 있는 거래가 없습니다.')

    st.html('<div style="height:8px" aria-hidden="true"></div>')
    left,right = st.columns([1.2,1],gap='large')
    with left.container(border=True):
        st.subheader('한 달 예산')
        def fixed_amount(label, amount, *, two_decimals=False):
            if amount is None:
                value = '자료 없음'
            elif two_decimals:
                rounded = Decimal(str(amount)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
                value = f'{rounded:,.2f}만 원'
            else:
                value = f'{amount:,.4f}'.rstrip('0').rstrip('.') + '만 원'
            st.markdown(f'**{label}**')
            st.html('<div style="border:1px solid #cbd5c7;border-radius:8px;'
                    'padding:8px 12px;margin-bottom:5px;background:#edf2e8;'
                    'color:#25392d;font-size:1.1rem;font-weight:700">'+value+'</div>')
        management_manwon = management.amount / 10_000 if management else None
        housing=st.columns(3,gap='small')
        with housing[0]:
            if ready:
                monthly_rent = float(ref['monthly_rent']) if ref is not None else None
                fixed_amount('참고 월세',monthly_rent)
            else:
                monthly_rent = st.number_input('월세 직접 입력',min_value=0.,value=None,step=5.,key='budget_rent')
        with housing[1]:
            fixed_amount('관리비 참고 추정치',management_manwon,two_decimals=True)
        with housing[2]:
            fixed_amount('공과금',UTILITIES_MANWON)
        if not report:
            st.caption('관리비는 위의 최신 관리비 불러오기를 누르면 채워집니다.')
        st.caption('공과금은 예산 비교를 위해 월 12만 원으로 고정했습니다. 사용량이나 요금표로 계산한 금액이 아닙니다.')
        st.html('<div style="height:6px" aria-hidden="true"></div>')
        st.markdown('**직접 조절하는 생활비**')
        expenses = {}
        cols = st.columns(2)
        for index, label in enumerate(['식비','교통비','통신비','기타 생활비'], start=2):
            expenses[label] = cols[index%2].number_input(label,min_value=0.,value=None,step=1.,key='expense_'+str(index)) or 0.
        st.caption('생활비 초기값은 입력 예시이며 공식 평균이나 동별 추정값이 아닙니다.')

    total = monthly_subtotal(monthly_rent or 0., management, expenses)
    missing = [label for label, value in [('월세',monthly_rent),('관리비',management)] if value is None]
    with right.container(border=True):
        st.metric('월 지출 소계',f'{total:,.2f}만원')
        if missing:
            st.info('소계에서 제외된 항목 · '+', '.join(missing)+' 자료 없음')
        candidates = st.session_state.get('candidate_codes',[])
        st.subheader('관심 동네별 월 지출')
        if ready and candidates:
            dongs = bundle['districts'].set_index('dong_code')
            records = []
            for candidate in candidates:
                candidate_row = dongs.loc[candidate]
                candidate_ref = representative_rental(bundle['rents'],candidate,cap)
                rent = float(candidate_ref['monthly_rent']) if candidate_ref is not None else None
                estimate = estimates.get(candidate_row['gu_name'])
                records.append({'동네':f'{candidate_row["gu_name"]} {candidate_row["dong_name"]}',
                    '월 지출 소계(만원)':round(monthly_subtotal(rent,estimate,expenses),2) if rent is not None else None,
                    '자료 부족 항목':', '.join(label for label,value in [('월세',rent),('관리비',estimate)] if value is None) or '없음'})
            comparison = pd.DataFrame(records).style.map(
                lambda value:'color: #777777' if value == '없음' else '',subset=['자료 부족 항목']
            ).format({'월 지출 소계(만원)':'{:,.2f}'},na_rep='자료 없음')
            st.dataframe(comparison,hide_index=True,height=min(284,36*(len(records)+1)))
        else:
            st.caption('나에게 맞는 동네에서 관심 동네를 추가하면 이곳에서 월 지출을 비교할 수 있어요.')

    st.html(f'<p class="management-source"><a href="{escape(SOURCE_URL,quote=True)}" '
            'target="_blank" rel="noopener noreferrer">서울시 자치구별 공용관리비 출처</a></p>')
    with st.expander('관리비 자료와 최신 조회는 어떻게 계산하나요?'):
        st.write('서울시 공동주택 통합정보마당의 자치구별 공용관리비 단가(원/㎡)에 '
                 '2026년 소형 월세 거래의 구별 평균 전용면적을 곱합니다. 같은 구 안의 동에는 같은 추정치를 적용합니다.')
        st.write('최신 관리비 불러오기를 누르면 Selenium이 서울시 페이지를 열고 이번 달부터 한 달씩 거슬러 올라가며 '
                 '최대 12개월을 확인합니다. 25개 구 모두 관리비 등록 단지와 유효한 단가가 있는 가장 최근 달을 사용합니다. '
                 '수집한 기준월과 확인 시각을 표시하고, 선택한 동네와 관심 동네의 예산을 다시 계산합니다.')
        st.caption('아파트 공용관리비의 공급면적 기준 단가를 소형 월세 주택의 전용면적에 적용한 참고 추정치입니다. '
                   '개별 건물의 실제 청구액과 다를 수 있습니다. 성공한 조회 결과는 서버에 저장해 다음 접속에도 사용합니다. '
                   '새 조회가 실패하면 마지막 성공 자료와 그 기준월을 유지합니다.')


def setup_view(bundle):
    st.header('그래, 내 동네를 준비하고 있어요')
    st.warning('실제 동네 추천에 필요한 데이터가 아직 연결되지 않았습니다.')
    st.info('2026년 행정동별 자료가 연결되면 네 항목을 조절해 서울 동네들을 지도에서 비교할 수 있어요.')
    if bundle['status'] == 'invalid':
        st.error(bundle['message'])
    st.markdown('**내 기준으로 찾기 → 동네의 근거 확인 → 자취 예산 계산**')
    st.button('직접 입력으로 예산 계산하기 →',type='primary',on_click=navigate,args=(NAV[2],))
    with st.expander('데이터 준비 방법'):
        st.markdown('1. `.streamlit/secrets.toml.example`을 `secrets.toml`로 복사해 키를 입력합니다.\n2. `docs/DATA_GUIDE.md`의 공식 자료를 내려받습니다.\n3. 수집·가공 명령으로 검증된 데이터 묶음을 생성합니다.')
        st.code('python -m scripts.collect --source all\npython -m scripts.prepare --config data/config.json',language='bash')
        st.caption('실제 자료가 없는데 가상 수치를 실제 추천처럼 표시하지 않습니다.')


with st.sidebar:
    st.markdown('## 🏡 그래, 내 동네')
    st.session_state.setdefault('navigation',NAV[0])
    st.markdown('**동네 찾기**')
    for key,label in zip(('recommendation','detail','budget'),NAV):
        if key == 'budget':
            st.divider()
        st.button(label,key='nav_'+key,type='primary' if st.session_state['navigation']==label else 'secondary',
                  width='stretch',on_click=navigate,args=(label,))
    st.divider()
    with st.expander('데이터 연결 상태'):
        keys = get_keys()
        for name,label in [('SEOUL_API_KEY','서울 열린데이터'),('DATA_GO_KR_API_KEY','공공데이터포털'),('VWORLD_API_KEY','브이월드')]:
            st.caption(('연결 설정됨 · ' if keys[name] else '키 미입력 · ')+label)
        st.caption('발급된 키의 실제 활용 승인은 수집 시 확인합니다.')
        if st.button('가공 데이터 다시 읽기'):
            st.cache_data.clear()
            st.rerun()
    st.divider()
    st.caption('데이터로 후보를 좁히고, 직접 방문해 생활환경을 확인해 보세요.')

st.html('<div class="site-brand">그래, 내 동네 <span>서울에서 나에게 맞는 자취 동네 찾기</span></div>')
if st.session_state.get('navigation',NAV[0]) == NAV[0]:
    project_guide()
for key in PRIORITIES:
    st.session_state.setdefault('weight_'+key,3)
st.session_state.setdefault('deposit_cap',2000.)
st.session_state.setdefault('navigation',NAV[0])
st.session_state.setdefault('candidate_codes',[])
for key,value in {'expense_'+str(i):v for i,v in enumerate([30.,7.,4.,20.], start=2)}.items():
    st.session_state.setdefault(key,value)

# 다른 탭에서 슬라이더가 렌더링되지 않아도 선호가 지워지지 않도록 앱 소유 상태 유지.
for key in ['weight_'+k for k in PRIORITIES] + ['deposit_cap','selected_dong','candidate_codes'] + ['expense_'+str(i) for i in range(2,6)] + ['budget_rent']:
    if key in st.session_state:
        st.session_state[key] = st.session_state[key]

bundle = load_bundle()
valid_codes = set(bundle['districts']['dong_code'])
st.session_state['candidate_codes'] = [code for code in st.session_state['candidate_codes'] if code in valid_codes]
tab = st.session_state['navigation']
if tab == NAV[2]:
    budget_tab(bundle)
elif bundle['status'] != 'ready':
    setup_view(bundle)
elif tab == NAV[0]:
    recommendation_tab(bundle,navigate)
else:
    detail_tab(bundle,navigate)
st.html('<div class="section-space" aria-hidden="true"></div>')
method_notes(bundle)
