"""공식 원본 정규화와 검증된 데이터 묶음 로딩."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from seoul_home.domain import HOUSING_TYPES
from seoul_home.geo import bounds, geometry_area_km2

ROOT = Path(__file__).resolve().parents[1]
DISTRICT_COLUMNS = ['dong_code','dong_name','gu_code','gu_name','longitude','latitude','area_km2','crime_rate']
RENT_COLUMNS = ['dong_code','deposit','monthly_rent','area','building_type','contract_date']
FACILITY_COLUMNS = ['facility_id','name','category','longitude','latitude','address','gu_name','phone','url']


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pick(frame: pd.DataFrame, names: list[str], *, default=None) -> pd.Series:
    for name in names:
        if name in frame:
            return frame[name]
    if default is not None:
        return pd.Series(default, index=frame.index)
    raise ValueError('필수 열이 없습니다: ' + ' / '.join(names))


def numbers(series):
    return pd.to_numeric(series.astype(str).str.replace(',', '', regex=False).str.strip(), errors='coerce')


def normalize_rents(raw: pd.DataFrame) -> pd.DataFrame:
    result = pd.DataFrame(index=raw.index)
    aliases = {
        'deposit':['deposit','GRFE','RENT_GTN','보증금(만원)','보증금'],
        'monthly_rent':['monthly_rent','RTFE','RENT_FEE','임대료(만원)','임대료'],
        'area':['area','RENT_AREA','임대면적(㎡)','임대면적'],
    }
    for name, cols in aliases.items():
        result[name] = numbers(pick(raw, cols))
    result['building_type'] = pick(raw, ['building_type','BLDG_USG','건물용도']).astype(str).str.replace('연립/다세대', '연립다세대', regex=False)
    dates = pick(raw, ['contract_date','CTRT_DAY','CNTRCT_DE','계약일']).astype(str).str.replace(r'\.0$', '', regex=True)
    result['contract_date'] = pd.to_datetime(dates, format='mixed', errors='coerce').dt.strftime('%Y-%m-%d')
    result['gu_code'] = pick(raw, ['gu_code','CGG_CD','자치구코드']).astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(5)
    result['gu_name'] = pick(raw, ['gu_name','CGG_NM','자치구명']).astype(str)
    legal = pick(raw, ['legal_dong','STDG_NM','BJDONG_NM','법정동명'])
    main = pick(raw, ['MNO','본번'], default='').fillna('').astype(str).str.strip().str.replace(r'\.0$', '', regex=True).str.lstrip('0')
    sub = pick(raw, ['SNO','부번'], default='').fillna('').astype(str).str.strip().str.replace(r'\.0$', '', regex=True).str.lstrip('0')
    parcel = pick(raw, ['LOTNO_SE','지번구분'],default='1').fillna('').astype(str).str.replace(r'\.0$', '',regex=True)
    result['address'] = ['서울특별시 ' + str(gu) + ' ' + str(dong) + ' ' + ('산 ' if kind == '2' else '') + str(m) + ('-' + str(s) if s else '')
                         for gu, dong, m, s, kind in zip(result['gu_name'], legal, main, sub, parcel)]
    result['address_valid'] = main.str.fullmatch(r'[0-9]+', na=False) & sub.str.fullmatch(r'[0-9]*',na=False) & parcel.isin(['1','2'])
    # 법정동 코드는 행정동으로 간주하지 않음. 좌표가 있으면 전처리에서 검증·공간 결합.
    for dest, cols in {'longitude':['longitude','경도'], 'latitude':['latitude','위도']}.items():
        if any(c in raw for c in cols):
            result[dest] = numbers(pick(raw, cols))
    if 'dong_code' in raw:
        result['dong_code'] = raw['dong_code'].astype(str)
    return result


def normalize_facilities(raw: pd.DataFrame, category: str) -> pd.DataFrame:
    if raw.empty:
        return pd.DataFrame(columns=FACILITY_COLUMNS)
    result = pd.DataFrame(index=raw.index)
    if category == 'hospital':
        types = pick(raw, ['clCdNm','종별코드명','type'])
        keep = types.isin(['의원','병원','종합병원','상급종합','상급종합병원'])
        names = ['name','yadmNm','요양기관명']
        lon, lat = ['longitude','XPos','xPos'], ['latitude','YPos','yPos']
        ids = ['facility_id','ykiho']
    elif category == 'mart':
        types = pick(raw, ['상권업종소분류명','indsSclsNm','업종명','type'])
        keep = types.isin(['슈퍼마켓','대형마트','체인화 편의점 제외 슈퍼마켓','대형 종합 소매업','기타 대형 종합 소매업'])
        names = ['name','상호명','bizesNm']
        lon, lat = ['longitude','경도','lon'], ['latitude','위도','lat']
        ids = ['facility_id','상가업소번호','bizesId']
    elif category == 'culture':
        types = pick(raw, ['SUBJCODE','주제분류','type'])
        keep = types.isin(['도서관','공연장','박물관/기념관','박물관','미술관','미술관/갤러리','문화원','문화예술회관'])
        names = ['name','FAC_NAME','문화시설명']
        lon, lat = ['longitude','Y_COORD','경도'], ['latitude','X_COORD','위도']
        ids = ['facility_id','NUM','번호']
    else:
        raise ValueError('지원하지 않는 시설 종류입니다.')
    result['name'] = pick(raw, names).fillna('').astype(str)
    result['facility_id'] = pick(raw, ids, default='').astype(str)
    result['longitude'], result['latitude'] = numbers(pick(raw, lon)), numbers(pick(raw, lat))
    # 일부 원본에서 X/Y 이름과 위경도 순서가 상이한 경우 값의 서울 범위로 검증.
    swapped = result['longitude'].between(33, 39) & result['latitude'].between(124, 132)
    result.loc[swapped, ['longitude','latitude']] = result.loc[swapped, ['latitude','longitude']].to_numpy()
    result['category'] = category
    result['address'] = pick(raw, ['address','addr','ADDR','도로명주소','rdnmAdr','주소'], default='').fillna('').astype(str)
    result['gu_name'] = pick(raw, ['gu_name','sgguCdNm','자치구명','signguNm','GU_NM','자치구'], default='').fillna('').astype(str)
    result['phone'] = pick(raw, ['phone','telno','PHNE','전화번호'], default='').fillna('').astype(str)
    result['url'] = pick(raw, ['url','hospUrl','HOMEPAGE','홈페이지'], default='').fillna('').astype(str)
    keep &= result['longitude'].between(126, 128) & result['latitude'].between(37, 38)
    result = result.loc[keep, FACILITY_COLUMNS]
    return result.drop_duplicates(['name','longitude','latitude']).reset_index(drop=True)


def summarize_population(frame: pd.DataFrame):
    data = frame.copy()
    data['hour'] = pd.to_numeric(data['hour'], errors='coerce')
    data['population'] = numbers(data['population'])
    data.loc[data['population'].lt(0), 'population'] = np.nan
    data = data.loc[data['hour'].between(0, 23)]
    if data.duplicated(['dong_code','date','hour']).any():
        raise ValueError('생활인구의 동·일자·시간이 중복됩니다. 같은 원본을 중복 수집하지 않았는지 확인하세요.')
    hourly = data.groupby(['dong_code','hour'], as_index=False)['population'].mean()
    night = hourly.loc[hourly['hour'].isin([22,23])].groupby('dong_code')['population'].agg(['mean','count'])
    night.loc[night['count'].ne(2), 'mean'] = np.nan
    return hourly, night[['mean']].rename(columns={'mean':'night_population'}).reset_index()


def empty_bundle(status='missing', message='실제 데이터가 아직 준비되지 않았습니다.'):
    return {'status':status, 'message':message, 'districts':pd.DataFrame(columns=DISTRICT_COLUMNS),
        'rents':pd.DataFrame(columns=RENT_COLUMNS), 'facilities':pd.DataFrame(columns=FACILITY_COLUMNS),
        'hourly':pd.DataFrame(columns=['dong_code','hour','population']),
        'geojson':{'type':'FeatureCollection','features':[]}, 'manifest':{}, 'demo':False}


def validate_bundle(bundle: dict) -> None:
    for key, cols in [('districts',DISTRICT_COLUMNS), ('rents',RENT_COLUMNS), ('facilities',FACILITY_COLUMNS), ('hourly',['dong_code','hour','population'])]:
        if not set(cols).issubset(bundle[key].columns):
            raise ValueError(f'{key} 필수 열이 누락되었습니다.')
    districts = bundle['districts']
    if districts.empty or districts['dong_code'].duplicated().any():
        raise ValueError('동별 기준 정보가 비어 있거나 동 코드가 중복되었습니다.')
    if not districts['area_km2'].gt(0).all():
        raise ValueError('행정동 면적이 올바르지 않습니다.')
    if (districts.groupby('gu_code')['crime_rate'].nunique() > 1).any():
        raise ValueError('같은 자치구의 범죄율이 일치하지 않습니다.')
    codes = set(districts['dong_code'])
    geometry_codes = [f['properties']['dong_code'] for f in bundle['geojson']['features']]
    if len(geometry_codes) != len(set(geometry_codes)) or set(geometry_codes) != codes:
        raise ValueError('행정동 지표와 지도 경계의 코드가 일치하지 않습니다.')
    if not set(bundle['rents']['dong_code'].dropna()).issubset(codes):
        raise ValueError('거래의 행정동 코드가 기준 경계에 없습니다.')
    if not set(bundle['hourly']['dong_code'].dropna()).issubset(codes):
        raise ValueError('생활인구의 행정동 코드가 기준 경계에 없습니다.')


def load_bundle(directory: Path | None = None) -> dict:
    if directory is None:
        root = ROOT / 'data' / 'processed'
        latest = load_latest_bundle(root)
        if latest['status'] != 'missing':
            return latest
        full = load_bundle(root)
        if full['status'] == 'subway_preview':
            return empty_bundle('missing', '종합 추천에 필요한 실제 데이터 묶음을 확인해 주세요.')
        return full
    directory = Path(directory) if directory is not None else ROOT / 'data' / 'processed'
    if (directory / 'CURRENT').exists():
        child = (directory / 'CURRENT').read_text(encoding='utf-8').strip()
        if not child or Path(child).name != child or child in ('.','..'):
            return empty_bundle('invalid', '데이터 버전 경로가 올바르지 않습니다.')
        directory = directory / child
    manifest_path = directory / 'manifest.json'
    if not manifest_path.exists():
        return empty_bundle()
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if manifest.get('version') != 1 or manifest.get('demo') is not False:
            raise ValueError('실제 데이터 묶음의 버전 또는 모드가 올바르지 않습니다.')
        required = ['districts.csv','rents.csv','facilities.csv','hourly.csv','boundaries.geojson']
        for name in required:
            expected = manifest.get('artifacts', {}).get(name)
            if not expected or sha256(directory / name) != expected:
                raise ValueError('데이터 파일이 누락되었거나 검증값이 다릅니다: ' + name)
        read = lambda name: pd.read_csv(directory / name, dtype={'dong_code':str,'gu_code':str}, keep_default_na=True)
        status = 'subway_preview' if manifest.get('mode') == 'subway_preview' else 'ready'
        bundle = {'status':status,'message':'','demo':False,'manifest':manifest,
            'districts':read('districts.csv'), 'rents':read('rents.csv'),
            'facilities':read('facilities.csv').fillna(''), 'hourly':read('hourly.csv'),
            'geojson':json.loads((directory / 'boundaries.geojson').read_text(encoding='utf-8'))}
        validate_bundle(bundle)
        return bundle
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return empty_bundle('invalid', f'실제 데이터 검증 실패: {type(exc).__name__}. 데이터 준비 명령을 다시 실행하세요.')


def load_latest_bundle(directory: Path) -> dict:
    """2026년 실제 원본에서 만든 배포용 자료를 기본 추천 자료로 읽는다."""
    names = ('score_inputs_2026.csv', 'rents_admdong_estimate_2026.csv.gz',
             'facilities_2026.csv', 'boundaries_2026.geojson')
    if not all((directory / name).is_file() for name in names):
        return empty_bundle()
    try:
        districts = pd.read_csv(directory / names[0], dtype={'dong_code':str, 'gu_code':str})
        rents = pd.read_csv(directory / names[1], dtype={'dong_code':str, 'gu_code':str})
        facilities = pd.read_csv(directory / names[2], dtype={'dong_code':str}).fillna('')
        geojson = json.loads((directory / names[3]).read_text(encoding='utf-8'))
        districts['crime_rate'] = districts['crime_per_10000']
        districts['crime_year'] = 2025
        geometry = {f['properties']['dong_code']:f['geometry'] for f in geojson['features']}
        if set(geometry) != set(districts['dong_code']):
            raise ValueError('2026년 경계와 동별 지표 코드가 일치하지 않습니다.')
        boxes = districts['dong_code'].map(lambda code: bounds(geometry[code]))
        districts['longitude'] = boxes.map(lambda box: (box[0] + box[2]) / 2)
        districts['latitude'] = boxes.map(lambda box: (box[1] + box[3]) / 2)
        districts['area_km2'] = districts['dong_code'].map(lambda code: geometry_area_km2(geometry[code]))
        bundle = {'status':'ready', 'message':'', 'demo':False,
                  'districts':districts, 'rents':rents, 'facilities':facilities,
                  'hourly':pd.DataFrame(columns=['dong_code','hour','population']),
                  'geojson':geojson,
                  'manifest':{'version':1, 'demo':False,
                              'rent_period':['2026-01-01','2026-12-01'],
                              'crime_year':2025, 'population_period':'2026-08~2026-10',
                              'boundary_date':'2026-10-01',
                              'quality':{'dong_count':len(districts),
                                         'unique_rent_trades':int(rents['trade_id'].nunique()),
                                         'mapped_rent_rows':len(rents)}}}
        validate_bundle(bundle)
        return bundle
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return empty_bundle('invalid', f'2026년 실제 자료 검증 실패: {type(exc).__name__}: {exc}')
