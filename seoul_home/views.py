"""승인한 추천·상세 화면. 저장한 관심 동네를 세 화면이 공유합니다."""
from html import escape

import pandas as pd
import streamlit as st

from seoul_home.charts import score_text, rent_transport_scatter, rent_facilities_scatter
from seoul_home.design import PRIORITIES, add_interest, grade, score_neighborhoods, score_subway
from seoul_home.domain import aggregate_rents
from seoul_home.finance import render_finance_wordcloud
from seoul_home.selector import neighborhood_detail_map, neighborhood_selector


def prepare_view(bundle):
    base = bundle['districts'].drop(columns=['rent_median','rent_count'],errors='ignore')
    rents = aggregate_rents(bundle['rents'],st.session_state['deposit_cap'])
    base = base.merge(rents,on='dong_code',how='left')
    base['rent_count'] = base['rent_count'].fillna(0).astype(int)
    weights = {key:st.session_state.get('weight_'+key,3) for key in PRIORITIES}
    if bundle['status'] == 'subway_preview':
        return score_subway(base), {'transport':1}
    return score_neighborhoods(base,weights), weights


def pick_row(scored):
    indexed = scored.set_index('dong_code')
    code = st.session_state.get('selected_dong')
    if code not in indexed.index:
        code = indexed.index[0]
        st.session_state['selected_dong'] = code
    return code,indexed


def apply_pick(picked,indexed):
    if picked in indexed.index:
        st.session_state['selected_dong'] = picked
    return st.session_state['selected_dong']


def fmt(value, suffix, decimals=0):
    return '자료 부족' if pd.isna(value) else f'{value:,.{decimals}f}{suffix}'


def badge(text):
    return '<span class="score-badge">'+escape(text)+'</span>'


def figures(row):
    count = lambda key,suffix: fmt(row.get(key),suffix)
    return [
        ('낮은 범죄율',grade(row['crime_score'],crime=True),fmt(row['crime_rate'],'건 / 1만 명',1)),
        ('교통 접근성',grade(row['transport_score']),
         f'역 {count("subway_station_count","곳")} / 버스 {count("bus_route_count","개")} / 호선 {count("subway_line_count","개")}'),
        ('생활 편의시설',grade(row['facilities_score']),
         f'병원 {count("hospital_count","곳")} / 마트 {count("mart_count","곳")} / 문화 {count("culture_count","곳")}'),
    ]


def comparison(indexed):
    st.subheader('관심 동네 비교')
    saved = st.session_state['candidate_codes']
    if not saved:
        st.caption('지도에서 동네를 선택하고 관심 동네에 추가하면 비교할 수 있어요.')
        return
    rows = []
    for code in saved:
        row = indexed.loc[code]
        values = [escape(str(row['gu_name'])+' '+str(row['dong_name'])),
                  badge(score_text(row['total_score'])),escape(fmt(row['rent_median'],'만원',1))]
        values.extend(badge(level)+' '+escape(number) for _,level,number in figures(row))
        rows.append('<tr>'+''.join(f'<td>{value}</td>' for value in values)+'</tr>')
    headers = ['동네','추천 점수','월세 중앙값(추정)','낮은 범죄율','교통 접근성','생활 편의시설']
    st.html('<div class="compare-scroll"><table class="compare-table"><thead><tr>'+
        ''.join(f'<th>{label}</th>' for label in headers)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>')
    remove = st.multiselect('관심 동네에서 제외',saved,
        format_func=lambda c:str(indexed.loc[c,'dong_name']),key='remove_candidates')
    if st.button('선택한 동네 제외',disabled=not remove):
        st.session_state['candidate_codes'] = [c for c in saved if c not in remove]
        st.rerun()


def recommendation_tab(bundle, navigate):
    preview = bundle['status'] == 'subway_preview'
    st.header('나에게 맞는 동네')
    st.caption('중요도 0: 반영 안 함 · 5: 가장 중요 · 조절하면 지도와 추천이 바뀝니다.')
    left,center,right = st.columns([1.2,3.2,1.25],gap='medium')
    with left:
        with st.container(border=True):
            st.markdown('**중요도 설정**')
            notes = {
                'rent':'보증금 상한 이내의 월세 중앙값이 낮은 동네를 우선해요.',
                'crime':'오른쪽일수록 범죄 발생률이 낮은 자치구를 더 우선해요.',
                'transport':'동 안 지하철역 40% · 버스 정차 노선 40% · 지하철 호선 20%',
                'facilities':'병원·의원 50% · 마트·슈퍼 20% · 문화시설 30%',
            }
            icons = {'rent':'🏠','crime':'🛡️','transport':'🚇','facilities':'🏥'}
            brief_notes = {'rent':'월세가 저렴한 동네', 'crime':'범죄 발생률이 낮은 구',
                           'transport':'역 40% · 버스 40% · 호선 20%',
                           'facilities':'병원 50% · 마트 20% · 문화 30%'}
            for key,label in PRIORITIES.items():
                st.markdown(f'**{icons[key]} {label}**',help=notes[key])
                st.caption(brief_notes[key])
                st.slider(label,0,5,key='weight_'+key,label_visibility='collapsed')
            st.number_input('보증금 상한 (만원)',min_value=0.,max_value=100000.,step=500.,key='deposit_cap',
                            help='입력한 보증금 이하인 실제 월세 거래로 동별 중앙값을 계산합니다.')
    scored,weights = prepare_view(bundle)
    if bundle['status'] == 'ready':
        st.caption(f'실제 자료 · 서울 {len(scored):,}개 행정동 · 현재 보증금 조건에서 월세 거래 5건 이상 '
                   f'{int(scored["rent_count"].ge(5).sum()):,}개 동')
    code,indexed = pick_row(scored)
    ranked = scored.dropna(subset=['total_score']).sort_values(['total_score','gu_name','dong_name'],
        ascending=[False,True,True]).head(3)['dong_code'].tolist()
    with center:
        st.markdown('**서울시 행정동 지도**')
        st.caption('＋/− 또는 마우스 휠로 확대·축소 · 지도를 드래그해 이동 · 전체 보기로 초기화')
        if not any(weights.values()):
            st.info('중요도를 하나 이상 선택하세요.')
        code = apply_pick(neighborhood_selector(bundle,scored,code,ranked,'main_neighborhood_map',weights=weights),indexed)
    row = indexed.loc[code]
    with right:
        with st.container(border=True):
            st.subheader('선택한 동네')
            st.html('<div class="selected-name">'+escape(f'{row["gu_name"]} {row["dong_name"]}')+'</div>')
            st.markdown('**'+('지하철 기준 임시 점수' if preview else '종합 적합도')+'**')
            st.html('<span>'+escape(score_text(row['total_score']))+'</span>')
            st.markdown('**월세 중앙값**')
            st.html(badge(fmt(row['rent_median'],'만원',1)))
            if not preview:
                st.caption('법정동 기준 추정')
                if row['rent_count'] < 5:
                    st.caption(f'현재 보증금 조건에서 거래 {int(row["rent_count"])}건 · 5건 미만이어서 주거비 점수는 자료 부족입니다.')
            for title,level,number in figures(row):
                st.markdown(f'**{title}**')
                st.html(badge(level)+' '+escape(number))
            saved = code in st.session_state['candidate_codes']
            if st.button('관심 동네에 추가' if not saved else '관심 동네에 추가됨',
                         type='primary',key='add_candidate',disabled=saved,width='stretch'):
                st.session_state['candidate_codes'] = add_interest(st.session_state['candidate_codes'],code)
                st.rerun()
            st.button('동네 자세히 보기 →',key='open_detail',on_click=navigate,args=('동네 자세히 보기',),width='stretch')
    st.html('<div class="section-space" aria-hidden="true"></div>')
    comparison(indexed)
    with st.expander('월세와 교통 점수 비교',expanded=False):
        st.write('왼쪽일수록 월세가 저렴하고 위쪽일수록 교통 점수가 높습니다. '
                 '왼쪽 위의 동네부터 살펴보며 비슷한 월세로 교통이 더 편리한 곳을 비교해 보세요.')
        valid=scored['rent_count'].ge(5)&scored['rent_median'].notna()&scored['transport_score'].notna()
        if not valid.any():
            st.info('현재 보증금 상한에서 월세 거래가 5건 이상인 동이 없습니다. 보증금 상한을 조절해 주세요.')
        else:
            st.plotly_chart(rent_transport_scatter(scored,code,st.session_state['candidate_codes']),
                            width='stretch',key='rent_transport_eda',config={'displaylogo':False})
            if not bool(valid.loc[scored['dong_code'].eq(code)].any()):
                st.caption('선택한 동네는 현재 조건에서 월세 거래가 5건 미만이거나 필요한 값이 없어 그래프에 표시하지 않습니다.')
        st.caption(f'점 하나는 행정동 하나입니다. 보증금 {st.session_state["deposit_cap"]:,.0f}만 원 이하, '
                   '전용 40㎡ 이하 오피스텔·연립다세대 월세 거래를 반영합니다. 마우스를 올리면 동 이름과 실제 수치를 확인할 수 있습니다.')
        st.caption('월세는 법정동 기준 추정이며 같은 법정동의 값이 여러 행정동에 적용될 수 있습니다. '
                   '교통 점수는 지하철역 수 40%·정차 버스 노선 수 40%·지하철 호선 수 20%의 상대 점수입니다. '
                   '중요도 설정에 따른 종합 추천 점수와는 다르며, 이 그래프만으로 월세와 교통의 인과관계를 판단할 수 없습니다.')
    with st.expander('월세와 생활 편의시설 점수 비교',expanded=False):
        st.write('왼쪽일수록 월세가 저렴하고 위쪽일수록 생활 편의시설 점수가 높습니다. '
                 '왼쪽 위의 동네부터 살펴보며 비슷한 월세로 생활 편의시설이 더 풍부한 곳을 비교해 보세요.')
        valid=scored['rent_count'].ge(5)&scored['rent_median'].notna()&scored['facilities_score'].notna()
        if not valid.any():
            st.info('현재 보증금 조건에서 비교할 자료가 충분한 동이 없습니다. 보증금 상한을 조절해 주세요.')
        else:
            st.plotly_chart(rent_facilities_scatter(scored,code,st.session_state['candidate_codes']),
                            width='stretch',key='rent_facilities_eda',config={'displaylogo':False})
            if not bool(valid.loc[scored['dong_code'].eq(code)].any()):
                st.caption('선택한 동네는 현재 조건에서 월세 거래가 5건 미만이거나 필요한 값이 없어 그래프에 표시하지 않습니다.')
        st.caption(f'점 하나는 행정동 하나입니다. 보증금 {st.session_state["deposit_cap"]:,.0f}만 원 이하, '
                   '전용 40㎡ 이하 오피스텔·연립다세대 월세 거래를 반영합니다. 마우스를 올리면 동 이름과 병원·마트·문화시설 수를 확인할 수 있습니다.')
        st.caption('월세는 법정동 기준 추정입니다. 생활 편의시설 점수는 동 안 병원·의원 수 50%·마트·슈퍼 수 20%·문화시설 수 30%의 상대 점수입니다. '
                   '시설까지의 거리나 시설 품질을 나타내지는 않으며, 중요도 설정에 따른 종합 추천 점수와는 다릅니다.')


def detail_tab(bundle,navigate):
    preview = bundle['status'] == 'subway_preview'
    scored,weights = prepare_view(bundle)
    code,indexed = pick_row(scored)
    st.header('동네 자세히 보기')
    small,saved = st.columns([1,1.5],gap='medium')
    with small:
        code = apply_pick(neighborhood_selector(bundle,scored,code,[],'detail_locator',small=True,weights=weights),indexed)
    with saved:
        st.subheader('관심 동네')
        with st.container(height=180,border=True):
            if not st.session_state['candidate_codes']:
                st.caption('관심 동네를 추가하면 여기에 표시됩니다.')
            for candidate in st.session_state['candidate_codes']:
                item = indexed.loc[candidate]
                if st.button(str(item['gu_name'])+' '+str(item['dong_name']),key='detail_'+candidate,width='stretch'):
                    st.session_state['selected_dong'] = candidate
                    st.rerun()
    row = indexed.loc[code]
    summary_title,summary_score,summary_action=st.columns([2,1,1.4],gap='small')
    with summary_title:
        st.subheader(str(row['dong_name'])+' 요약')
    with summary_score:
        st.html(badge(('지하철 기준 임시 점수 ' if preview else '종합 ')+score_text(row['total_score'])))
    is_saved = code in st.session_state['candidate_codes']
    with summary_action:
        if st.button('관심 동네에 추가됨' if is_saved else '관심 동네에 추가',
                     key='detail_add_candidate',type='primary',disabled=is_saved,width='stretch'):
            st.session_state['candidate_codes'] = add_interest(st.session_state['candidate_codes'],code)
            st.rerun()
    left,right = st.columns([1.2,1],gap='medium')
    with left:
        points = bundle['facilities']
        feature = next(f for f in bundle['geojson']['features'] if f['properties']['dong_code']==code)
        if 'dong_code' in points:
            points = points.loc[points['dong_code'].eq(code)]
        else:
            from seoul_home.geo import inside_geometry
            points = points.loc[[inside_geometry(x,y,feature['geometry']) for x,y in
                                  zip(points['longitude'],points['latitude'])]]
        points = points.loc[points['category'].isin(['hospital','culture','subway','bus'])]
        available = set(bundle['facilities']['category']) if preview else None
        neighborhood_detail_map(feature,points,str(row['dong_name']),available=available,score=row['total_score'])
        if preview and 'bus' in available:
            st.caption('버스는 첨부 자료의 정류소 위치를 표시합니다. 버스 노선 수는 유형 확인 후 계산합니다.')
    with right:
        with st.container(border=True):
            st.markdown('**주거 정보**')
            st.write('자료 준비 중' if preview else '월세 중앙값 '+fmt(row['rent_median'],'만원',1)+' · 거래 '+fmt(row['rent_count'],'건'))
            if not preview:
                st.caption('법정동 기준 추정 · 같은 거래가 여러 행정동에 반영될 수 있습니다.')
                with st.expander('거래 건수는 무엇인가요?'):
                    st.write('서울시 「부동산 전월세가 정보」에서 계약일이 2026년 1월 1일~12월 1일인 '
                             '거래 중 전용면적 40㎡ 이하 오피스텔·연립다세대의 월세 거래를 셉니다. '
                             '현재 설정한 보증금 상한 이하이고 월세가 0원보다 큰 거래만 포함합니다.')
                    st.write('현재 매물 개수나 건물 수가 아닌, 월세 중앙값 계산에 사용한 거래 기록 수입니다. '
                             '한 법정동이 여러 행정동에 걸치면 해당 법정동의 거래를 각 행정동에 같이 적용하므로 '
                             '정확한 행정동별 실거래 건수와는 다를 수 있습니다. 5건 미만이면 주거비 점수는 자료 부족으로 표시합니다.')
                    st.link_button('서울시 전월세 자료 출처',
                                   'https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do?tab=A')
        with st.container(border=True):
            st.markdown('**교통 정보**')
            for field,label,count in [('subway_lines','지하철 호선','subway_line_count'),('bus_routes','버스 번호','bus_route_count')]:
                value = row.get(field)
                text = str(value) if pd.notna(value) and value else ('없음' if row.get(count)==0 else '자료 부족')
                if field == 'bus_routes' and len(text)>100:
                    with st.container(height=80,border=False):
                        st.write(f'{label} · {text}')
                else:
                    st.write(f'{label} · {text}')
            if not preview:
                st.caption('마을·일반 시내·공항버스 포함 / 광역버스 제외')
        with st.container(border=True):
            st.markdown('**낮은 범죄율**')
            if preview:
                st.write('자료 준비 중')
            else:
                st.caption(f'{row["gu_name"]} · {row.get("crime_year",2024)}년 5대 범죄')
                st.write('총 '+fmt(row.get('crime_occurrences'),'건')+' · '+fmt(row['crime_rate'],'건 / 1만 명',1))
                st.html(badge(grade(row['crime_score'],crime=True)))
                st.caption('낮은 범죄율 등급은 구별 발생률의 상대 점수 기준입니다. '
                           '미흡 25점 미만 · 보통 25점 이상 50점 미만 · 양호 50점 이상 75점 미만 · 좋음 75점 이상')
    st.html('<div class="section-space" aria-hidden="true"></div>')
    render_finance_wordcloud(str(row['gu_name']))
    st.html('<div class="section-space" aria-hidden="true"></div>')
    st.button('이 동네로 예산 계산하기 →',key='open_budget',type='primary',on_click=navigate,args=('자취 예산 계산기',))
