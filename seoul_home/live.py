"""시설 상세 조회. 추천 점수의 스냅샷을 변경하지 않음."""
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from seoul_home.connectors import ApiError, seoul_rows, hospital_rows, mart_rows
from seoul_home.data import normalize_facilities
from seoul_home.geo import inside_geometry


def select_live_facilities(frame: pd.DataFrame, geometry: dict) -> pd.DataFrame:
    if frame.empty:
        return frame
    mask = [inside_geometry(float(lon),float(lat),geometry) for lon,lat in zip(frame['longitude'],frame['latitude'])]
    return frame.loc[mask].reset_index(drop=True)


@st.cache_data(ttl=86400,show_spinner=False)
def _live_rows(category: str, dong_code: str, key_fingerprint: str, _api_key: str):
    # 실제 키는 캐시 키에 넣지 않음. 키 변경 시 해시만으로 별도 캐시 사용.
    if category == 'hospital':
        rows = hospital_rows(_api_key)
    elif category == 'culture':
        rows = seoul_rows('culturalSpaceInfo',_api_key)
    else:
        rows = mart_rows(_api_key,dong_code)
    frame = normalize_facilities(pd.DataFrame(rows),category)
    return frame,datetime.now(timezone.utc).isoformat()


def live_facilities(dong_code,gu_name,geojson,keys):
    import hashlib
    feature = next((f for f in geojson['features'] if f['properties']['dong_code'] == dong_code),None)
    if feature is None:
        raise ValueError('선택 동의 경계를 찾을 수 없습니다.')
    frames,messages,times = {},[],[]
    for category,key_name in [('hospital','DATA_GO_KR_API_KEY'),('mart','DATA_GO_KR_API_KEY'),('culture','SEOUL_API_KEY')]:
        key = keys.get(key_name,'')
        if not key:
            messages.append({'hospital':'병원','mart':'마트','culture':'문화시설'}[category]+' 조회 키가 없습니다. 저장된 시설 자료를 이용하세요.')
            continue
        try:
            scope = dong_code if category == 'mart' else ''
            frame,queried_at = _live_rows(category,scope,hashlib.sha256(key.encode()).hexdigest(),key)
            frames[category] = select_live_facilities(frame,feature['geometry'])
            times.append(queried_at)
        except (ApiError,ValueError):
            messages.append({'hospital':'병원','mart':'마트','culture':'문화시설'}[category]+' 최신 조회에 실패했습니다. 저장된 자료는 그대로 이용할 수 있습니다.')
    return {'frames':frames,'messages':messages,'queried_at':' / '.join(sorted(set(times))) or '조회 성공 자료 없음'}
