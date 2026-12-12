"""지역 경계 지도와 동 이름 검색을 공유하는 Streamlit 컴포넌트."""

from pathlib import Path
import math
from html import escape

import pandas as pd
import streamlit as st

from seoul_home.geo import bounds, inside_geometry, sample_points
from seoul_home.charts import CATEGORY_COLORS, CATEGORY_LABELS

ASSETS = Path(__file__).with_name('ui')
# 0·25·50·75·100점: 명도 차이를 넓혀 작은 점수 변화도 더 잘 구분한다.
PALETTE = ['#f4faef','#d6edc7','#6cbc6b','#158047','#003d24']


def score_color(score):
    """현재 중요도로 계산한 0~100점 적합도를 연속 색상으로 변환."""
    if score is None or pd.isna(score):
        return '#d9ddd6'
    position=max(0.,min(100.,float(score)))/100*(len(PALETTE)-1)
    index=min(int(position),len(PALETTE)-2)
    fraction=position-index
    start=tuple(int(PALETTE[index][i:i+2],16) for i in (1,3,5))
    end=tuple(int(PALETTE[index+1][i:i+2],16) for i in (1,3,5))
    return '#'+''.join(f'{round(a+(b-a)*fraction):02x}' for a,b in zip(start,end))


def selector_component():
    return st.components.v2.component('neighborhood_selector',
        html='<div class="selector"></div>',
        js=(ASSETS/'selector.js').read_text(encoding='utf-8'),
        css=(ASSETS/'selector.css').read_text(encoding='utf-8'))


def projection(boxes):
    west,south = min(b[0] for b in boxes),min(b[1] for b in boxes)
    east,north = max(b[2] for b in boxes),max(b[3] for b in boxes)
    scale_x = math.cos(math.radians((south+north)/2))
    scale = min(668/max((east-west)*scale_x,1e-8),392/max(north-south,1e-8))
    x_start = (720-(east-west)*scale_x*scale)/2
    y_start = (440-(north-south)*scale)/2
    def point(x,y):
        return [round(x_start+(x-west)*scale_x*scale,2),round(y_start+(north-y)*scale,2)]
    return point


def svg_path(geometry,point):
    polygons = geometry['coordinates'] if geometry['type']=='MultiPolygon' else [geometry['coordinates']]
    return ' '.join('M'+' L'.join(','.join(map(str,point(*xy[:2]))) for xy in ring)+' Z'
                    for polygon in polygons for ring in polygon)


@st.cache_data(show_spinner=False)
def map_shapes(features):
    features = [f for f in features if f['geometry']['coordinates']]
    if not features:
        return []
    boxes = [bounds(f['geometry']) for f in features]
    point = projection(boxes)
    shapes = []
    for feature,box in zip(features,boxes):
        geometry = feature['geometry']
        polygons = geometry['coordinates'] if geometry['type']=='MultiPolygon' else [geometry['coordinates']]
        x,y = (box[0]+box[2])/2,(box[1]+box[3])/2
        if not inside_geometry(x,y,geometry):
            try:
                x,y = min(sample_points(geometry),key=lambda p:(p[0]-x)**2+(p[1]-y)**2)
            except ValueError:
                x,y = polygons[0][0][0][:2]
        shapes.append({'code':feature['properties']['dong_code'],'path':svg_path(geometry,point),'label':point(x,y)})
    return shapes


def neighborhood_selector(bundle, scored, selected, ranked, key, *, small=False, weights=None):
    rows = scored.set_index('dong_code')
    shapes = []
    for shape in map_shapes(bundle['geojson']['features']):
        if shape['code'] not in rows.index:
            continue
        row = rows.loc[shape['code']]
        score = row['total_score']
        shapes.append({**shape,'dong':str(row['dong_name']),'gu':str(row['gu_name']),
            'color':score_color(score),'score':None if pd.isna(score) else float(score)})
    result = selector_component()(key=key,data={'shapes':shapes,'selected':selected,'top':ranked,'small':small,
                                              'weights':weights or {},'palette':PALETTE},
        on_pick_change=lambda:None)
    return result.get('pick')


def neighborhood_detail_map(feature,points,name,*,available=None,score=None):
    geometry = feature['geometry']
    point = projection([bounds(geometry)])
    pins = []
    categories = [category for category in ('subway','bus','hospital','culture')
                  if available is None or category in available]
    for item in points.itertuples():
        x,y = point(item.longitude,item.latitude)
        color = '#{:02x}{:02x}{:02x}'.format(*CATEGORY_COLORS[item.category][:3])
        caption = escape(f'{CATEGORY_LABELS[item.category]} · {item.name}')
        pins.append(f'<circle cx="{x}" cy="{y}" r="6" fill="{color}" stroke="white" stroke-width="2"><title>{caption}</title></circle>')
    legend = ' '.join(
        '<span><i style="background:#{:02x}{:02x}{:02x}"></i>{}</span>'.format(
            *CATEGORY_COLORS[category][:3],CATEGORY_LABELS[category])
        for category in categories)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 440" role="img">'
           f'<title>{escape(name)} 시설 지도</title><rect width="720" height="440" rx="12" fill="#f5f7f0"/>'
           f'<path d="{svg_path(geometry,point)}" fill="{score_color(score)}" stroke="#487656" stroke-width="3" fill-rule="evenodd"/>'
           +''.join(pins)+'</svg>')
    st.image(svg,width='stretch')
    score_text='계산 불가' if score is None or pd.isna(score) else f'{score:.1f}점'
    st.caption(f'현재 중요도를 적용한 종합 적합도 {score_text} · 동 영역은 위 서울 지도와 같은 색입니다.')
    st.html(f'<div class="detail-map-legend">{legend}</div>')
