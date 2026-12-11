"""지도와 차트의 표시 자료 구성."""
from __future__ import annotations

import copy
import html
import math

import pandas as pd
import pydeck as pdk
import plotly.graph_objects as go

PALETTE = [[229,239,221,210],[191,214,176,215],[138,182,123,220],[82,143,86,225],[39,97,60,230]]
CATEGORY_LABELS = {'hospital':'병원·의원','mart':'마트·슈퍼','culture':'문화시설','subway':'지하철역','bus':'버스정류장'}
CATEGORY_COLORS = {'hospital':[175,60,65,230], 'mart':[213,145,62,230], 'culture':[116,104,169,230],
                   'subway':[34,88,173,230], 'bus':[51,127,91,230]}


def rent_transport_scatter(scored, selected, saved):
    """보증금 조건을 적용한 동별 월세와 교통 점수의 관계."""
    return rent_score_scatter(scored,selected,saved,'transport')


def rent_facilities_scatter(scored, selected, saved):
    return rent_score_scatter(scored,selected,saved,'facilities')


def rent_score_scatter(scored, selected, saved, metric):
    facility = metric == 'facilities'
    score_column = metric+'_score'
    score_label = '생활 편의시설 점수' if facility else '교통 점수'
    counts = ['hospital_count','mart_count','culture_count'] if facility else ['subway_station_count','bus_route_count','subway_line_count']
    details = ('<br>병원·의원 %{customdata[2]:,}곳 · 마트·슈퍼 %{customdata[3]:,}곳'
               '<br>문화시설 %{customdata[4]:,}곳') if facility else (
               '<br>지하철역 %{customdata[2]:,}곳 · 버스 노선 %{customdata[3]:,}개'
               '<br>지하철 호선 %{customdata[4]:,}개')
    data = scored.loc[scored['rent_count'].ge(5)].dropna(subset=['rent_median',score_column]).copy()
    data['name'] = data['gu_name']+' '+data['dong_name']
    groups = [
        ('서울 동네',~data['dong_code'].isin([selected,*saved]),'#bdcbb8',8,'circle',.65),
        ('관심 동네',data['dong_code'].isin(saved)&data['dong_code'].ne(selected),'#669454',12,'circle',1),
        ('선택한 동네',data['dong_code'].eq(selected),'#234e36',16,'diamond',1),
    ]
    figure = go.Figure()
    for label,mask,color,size,symbol,opacity in groups:
        frame=data.loc[mask]
        if frame.empty:
            continue
        custom=frame[['name','rent_count',*counts]].copy()
        custom['name']=custom['name'].map(html.escape)
        figure.add_trace(go.Scatter(
            x=frame['rent_median'],y=frame[score_column],name=label,mode='markers',
            marker={'size':size,'color':color,'symbol':symbol,'opacity':opacity,
                    'line':{'color':'#ffffff','width':1}},
            customdata=custom.to_numpy(),
            hovertemplate=('<b>%{customdata[0]}</b><br>월세 중앙값 %{x:,.1f}만 원'
                           '<br>'+score_label+' %{y:.1f}점<br>거래 기록 %{customdata[1]:,}건'
                           +details+'<extra></extra>'),
        ))
    figure.update_layout(height=470,margin={'l':15,'r':15,'t':20,'b':15},
                          paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='#f7f9f4',
                          font={'color':'#25392d'},legend={'orientation':'h','y':1.08},
                          xaxis={'title':'월세 중앙값 (만 원/월)','rangemode':'tozero','gridcolor':'#e1e8dc'},
                          yaxis={'title':score_label+' (점)','range':[-3,103],'gridcolor':'#e1e8dc'},
                          hovermode='closest')
    return figure


def score_text(value):
    return '자료 부족' if pd.isna(value) else f'{value:.1f}점'


def map_data(geojson: dict, scored: pd.DataFrame, selected: str | None) -> dict:
    collection = copy.deepcopy(geojson)
    indexed = scored.set_index('dong_code')
    for feature in collection['features']:
        props = feature['properties']
        code = props['dong_code']
        record = indexed.loc[code]
        score = record['total_score']
        props['fill_color'] = [180,184,180,170] if pd.isna(score) else PALETTE[min(int(score//20),4)]
        props['line_color'] = [19,62,42,255] if code == selected else [255,255,255,180]
        props['line_width'] = 4 if code == selected else 1
        props['display_name'] = html.escape(str(record['gu_name'])+' '+str(record['dong_name']))
        props['score_text'] = score_text(score)
        props['score_detail'] = '<br>'.join(f'{label}: {score_text(record[key+"_score"])}' for key,label in [
            ('rent','주거비'),('transport','교통'),('facilities','생활 편의'),('crime','낮은 범죄율')])
    return collection


def district_deck(geojson, scored, selected, *, demo=False, detail=False, facilities=None):
    data = map_data(geojson,scored,selected)
    selected_frame = scored.loc[scored['dong_code'].eq(selected)]
    selected_row = selected_frame.iloc[0] if not selected_frame.empty else None
    if detail:
        data['features'] = [f for f in data['features'] if f['properties']['dong_code'] == selected]
    layers = [pdk.Layer('GeoJsonLayer',id='dong-polygons',data=data,pickable=True,
        stroked=True,filled=True,get_fill_color='properties.fill_color',get_line_color='properties.line_color',
        get_line_width='properties.line_width',line_width_units='pixels',line_width_min_pixels=1)]
    if facilities is not None and not facilities.empty:
        frame = facilities.copy()
        frame['color'] = frame['category'].map(CATEGORY_COLORS)
        frame['display_name'] = frame['name'].map(lambda name:html.escape(str(name)))
        frame['score_text'] = frame['category'].map(CATEGORY_LABELS)
        frame['score_detail'] = frame['address'].map(lambda value:html.escape(str(value)))
        frame['properties'] = frame[['display_name','score_text','score_detail']].to_dict('records')
        layers.append(pdk.Layer('ScatterplotLayer',id='facility-points',data=frame.to_dict('records'),
            get_position='[longitude,latitude]',get_fill_color='color',get_radius=45,radius_min_pixels=4,
            radius_max_pixels=8,pickable=True))
    center = (float(selected_row['latitude']),float(selected_row['longitude'])) if detail and selected_row is not None else (37.5665,126.9780)
    # 체험용 사각형을 실제 지도 경계로 오인하지 않도록 배경 지도를 생략.
    return pdk.Deck(layers=layers, map_provider=None if demo else 'carto', map_style=None if demo else 'light',
        initial_view_state=pdk.ViewState(latitude=center[0],longitude=center[1],zoom=12.5 if detail else 10.5,pitch=0),
        tooltip={'html':'<b>{properties.display_name}</b><br>{properties.score_text}<br>{properties.score_detail}'})


def hourly_chart(hourly: pd.DataFrame):
    fig = go.Figure(go.Scatter(x=hourly['hour'],y=hourly['population'],mode='lines+markers',
        line={'color':'#416c4f','width':3},marker={'size':5},hovertemplate='%{x}시 · %{y:,.0f}명<extra></extra>'))
    fig.add_vrect(x0=21.5,x1=23.5,fillcolor='#b7cf9c',opacity=.22,line_width=0)
    fig.update_layout(height=260,margin={'l':10,'r':10,'t':15,'b':10},
        xaxis_title='시간대 (시)',yaxis_title='평균 생활인구 (명)',xaxis={'dtick':3,'range':[-.5,23.5]})
    return fig


def budget_chart(items: dict[str,float]):
    positive = {k:v for k,v in items.items() if v > 0}
    fig = go.Figure(go.Pie(labels=list(positive),values=list(positive.values()),hole=.65,
        marker={'colors':['#345d43','#6c916a','#a7bd8c','#d1dcbc','#c5ab7d','#9a9c8b','#dce6d4','#859c97']},
        textinfo='percent',hovertemplate='%{label}: %{value:,.1f}만원<extra></extra>'))
    fig.update_layout(height=300,margin={'l':10,'r':10,'t':10,'b':10},legend={'orientation':'h'})
    return fig
