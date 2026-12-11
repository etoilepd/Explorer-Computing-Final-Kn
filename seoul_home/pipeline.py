"""검증 가능한 파일 입력 → 동별 지표 → 원자적으로 교체하는 데이터 묶음."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from seoul_home.data import (DISTRICT_COLUMNS, FACILITY_COLUMNS, RENT_COLUMNS, empty_bundle, pick,
    numbers, normalize_rents, summarize_population, validate_bundle, sha256)
from seoul_home.domain import eligible_rents
from seoul_home.geo import (assign_dong, bounds, sample_points, mean_nearest_distance,
                            geometry_area_km2, to_wgs84)


def read_table(path: Path) -> pd.DataFrame:
    path = Path(path)
    if path.suffix.lower() in ('.xlsx','.xls'):
        return pd.read_excel(path, dtype=str)
    for encoding in ('utf-8-sig','cp949','utf-16'):
        try:
            return pd.read_csv(path, dtype=str, encoding=encoding)
        except UnicodeError:
            continue
    raise ValueError('CSV 인코딩을 읽을 수 없습니다. UTF-8로 저장하세요.')


def normalize_boundaries(collection: dict, source_crs: str = 'EPSG:4326') -> dict:
    if collection.get('type') != 'FeatureCollection':
        raise ValueError('경계는 GeoJSON FeatureCollection이어야 합니다.')
    features, seen = [], set()
    for source in collection['features']:
        prop = source['properties']
        def field(keys):
            return next((str(prop[k]).strip() for k in keys if k in prop and prop[k] is not None), '')
        code = field(['dong_code','ADSTRD_CD','ADSTRD_COD','ADM_CD','adm_cd'])
        name = field(['dong_name','ADSTRD_NM','ADM_NM','adm_nm'])
        if not code.startswith('11'):
            continue
        if len(code) == 10 and code.endswith('00'):
            code = code[:8]
        if len(code) != 8 or not code.isdigit():
            raise ValueError('경계에 주민등록 행정기관코드 8자리가 필요합니다. 통계청 코드와 자동 혼용하지 않습니다.')
        if code in seen or not name:
            raise ValueError('경계 동 코드가 중복되었거나 이름이 없습니다.')
        seen.add(code)
        gu_code = field(['gu_code','SIGNGU_CD','SIG_CD']) or code[:5]
        geometry = to_wgs84(source['geometry'], source_crs)
        if geometry['type'] not in ('Polygon','MultiPolygon'):
            raise ValueError('폴리곤 경계가 아닙니다.')
        minx,miny,maxx,maxy = bounds(geometry)
        if not (126 < minx <= maxx < 128 and 37 < miny <= maxy < 38):
            raise ValueError('경계 좌표가 서울 범위가 아닙니다. 원본 좌표계를 확인하세요.')
        features.append({'type':'Feature','properties':{'dong_code':code,'dong_name':name,
            'gu_code':gu_code,'gu_name':field(['gu_name','SIGNGU_NM','SIG_KOR_NM'])}, 'geometry':geometry})
    if not features:
        raise ValueError('서울 행정동 경계를 찾지 못했습니다.')
    return {'type':'FeatureCollection','features':features}


def normalize_points(raw: pd.DataFrame, category: str, source_crs: str = 'EPSG:4326') -> pd.DataFrame:
    if category == 'bus':
        names, lon, lat = ['name','정류소명','정류소이름','정류장명','STTN_NM'], ['longitude','X좌표','경도','XCRD'], ['latitude','Y좌표','위도','YCRD']
    else:
        names, lon, lat = ['name','BLDN_NM','역사명'], ['longitude','LOT','경도'], ['latitude','LAT','위도']
    result = pd.DataFrame({'name':pick(raw,names), 'longitude':numbers(pick(raw,lon)), 'latitude':numbers(pick(raw,lat))})
    if source_crs.upper() != 'EPSG:4326':
        try:
            from pyproj import Transformer
        except ImportError:
            raise ValueError('원본 좌표계 변환에 pyproj가 필요합니다. requirements-preprocess.txt를 설치하세요.') from None
        transformer = Transformer.from_crs(source_crs,'EPSG:4326',always_xy=True)
        result['longitude'],result['latitude'] = transformer.transform(result['longitude'].to_numpy(),result['latitude'].to_numpy())
    elif (result['longitude'].abs().gt(180) | result['latitude'].abs().gt(90)).any():
        raise ValueError('위경도가 아닌 좌표가 있습니다. 원본의 좌표계를 확인하고 bus_crs를 명시하세요.')
    if category == 'bus':
        result['stop_id'] = pick(raw,['stop_id','표준정류소ID','표준정류장ID','NODE_ID','STTN_ID'],default='')
    else:
        result['line'] = pick(raw,['line','ROUTE','호선','노선명'],default='')
    return result.loc[result['longitude'].between(126,128) & result['latitude'].between(37,38)].drop_duplicates().reset_index(drop=True)


def validate_time_coverage(rents: pd.DataFrame, population: pd.DataFrame | None, codes: set[str]):
    months = set(pd.to_datetime(rents['contract_date'],errors='coerce').dt.strftime('%Y-%m').dropna())
    expected_months = set(pd.period_range('2025-11','2026-10',freq='M').astype(str))
    if months != expected_months:
        raise ValueError('주거비는 2025년 11월부터 2026년 10월까지 12개월 거래가 모두 필요합니다.')
    if population is None:
        return
    required = {'dong_code','date','hour','population'}
    if not required.issubset(population.columns) or set(population['dong_code']) != codes:
        raise ValueError('생활인구에 경계의 모든 행정동이 포함되어야 하며 미확인 코드를 섞을 수 없습니다.')
    data = population.copy()
    data['date'] = data['date'].astype(str).str.replace('-','',regex=False)
    data['hour'] = pd.to_numeric(data['hour'],errors='coerce')
    data['population'] = numbers(data['population'])
    expected_dates = set(pd.date_range('2026-10-01','2026-10-31').strftime('%Y%m%d'))
    if (not set(data['date']).issubset(expected_dates) or not data['hour'].isin(range(24)).all()
        or data['population'].isna().any() or data['population'].lt(0).any()
        or data.duplicated(['dong_code','date','hour']).any()):
        raise ValueError('생활인구의 날짜·시간·인구 또는 중복 관측을 확인하세요.')
    counts = data.groupby('dong_code').size()
    if not counts.eq(31*24).all():
        raise ValueError('생활인구는 각 행정동별 2026년 10월 31일×24시간의 관측이 모두 필요합니다.')


def normalize_population(raw: pd.DataFrame) -> pd.DataFrame:
    aliases = {
        'dong_code':['dong_code','ADSTRD_CD','ADMDONG_CD','행정동코드'],
        'date':['date','STDR_DE_ID','기준일ID','일자'],
        'hour':['hour','TMZON_PD_SE','시간대구분','시간'],
        'population':['population','TOT_LVPOP_CO','총생활인구수','생활인구합계'],
    }
    out = pd.DataFrame({key:pick(raw,cols) for key,cols in aliases.items()})
    out['dong_code'] = out['dong_code'].astype(str).str.replace(r'\.0$', '', regex=True)
    out['date'] = out['date'].astype(str).str.replace(r'[^0-9]', '', regex=True).str[:8]
    if not out['date'].str.startswith('202610').all():
        raise ValueError('생활인구는 2026년 10월 자료만 넣어 주세요.')
    return out


def match_rents_to_boundaries(rents: pd.DataFrame, features: list[dict], geocode, cache_path: Path):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
    frame = rents.copy()
    coordinates = {}
    valid = frame.get('address_valid', pd.Series(False,index=frame.index)).fillna(False)
    for address in frame.loc[valid, 'address'].drop_duplicates():
        if address not in cache:
            # 실패는 캐시하지 않음. 키 부족·API 중단을 주소 없음으로 취급하지 않음.
            cache[address] = list(geocode(address))
            temp = cache_path.with_suffix('.tmp')
            temp.write_text(json.dumps(cache,ensure_ascii=False), encoding='utf-8')
            os.replace(temp, cache_path)
        coordinates[address] = cache[address]
    frame['dong_code'] = [assign_dong(*coordinates[a],features) if a in coordinates else None for a in frame['address']]
    # 검색 결과가 다른 자치구로 연결된 경우 채택하지 않음.
    if 'gu_code' in frame:
        frame.loc[frame['dong_code'].notna() & frame['dong_code'].str[:5].ne(frame['gu_code']), 'dong_code'] = None
    return frame


def normalize_bus_service(raw: pd.DataFrame) -> pd.DataFrame:
    aliases = {'stop_id':['stop_id','표준정류소ID','표준정류장ID','STTN_ID'],
        'route_id':['route_id','노선ID','ROUTE_ID'], 'route_name':['route_name','노선번호','노선명'],
        'route_type':['route_type','노선유형','노선유형명']}
    routes = pd.DataFrame({key:pick(raw,labels).astype('string').str.strip() for key,labels in aliases.items()})
    if routes.isna().any().any() or routes.eq('').any().any():
        raise ValueError('버스 정차 노선의 정류소 ID·노선 ID·번호·유형을 확인하세요.')
    allowed = {'마을','마을버스','시내','시내버스','간선','간선버스','지선','지선버스',
               '순환','순환버스','심야','심야버스','공항','공항버스','공항리무진'}
    excluded = {'광역','광역버스','직행좌석','직행좌석버스','급행광역','급행광역버스','시외','시외버스','고속','고속버스'}
    types = routes['route_type'].str.replace(r'\s+', '', regex=True)
    if not types.isin(allowed | excluded).all():
        raise ValueError('버스 노선 유형에 미확인 값이 있습니다. 자료의 코드표에 따라 한글 유형으로 변환하세요.')
    result = routes.loc[types.isin(allowed)].drop_duplicates(['stop_id','route_id'])
    if result.empty:
        raise ValueError('마을·일반 시내·공항버스 정차 노선이 없습니다.')
    return result


def count_dong_services(features, subway, bus, facilities, routes):
    boxed = [{**feature,'bbox':bounds(feature['geometry'])} for feature in features]

    def locate(frame):
        frame = frame.copy()
        frame['dong_code'] = [assign_dong(x,y,boxed) for x,y in zip(frame['longitude'],frame['latitude'])]
        return frame.dropna(subset=['dong_code'])

    if 'line' not in subway or subway['line'].fillna('').str.strip().eq('').any():
        raise ValueError('지하철 역사 자료에 역별 호선이 필요합니다.')
    if 'stop_id' not in bus or bus['stop_id'].fillna('').str.strip().eq('').any():
        raise ValueError('버스정류소 자료에 표준정류소 ID가 필요합니다.')
    subway = locate(subway)
    bus = locate(bus)
    facilities = locate(facilities)
    bus['stop_id'] = bus['stop_id'].astype('string').str.strip()
    bus = bus.merge(routes,on='stop_id',how='inner')
    if bus.empty or subway.empty:
        raise ValueError('서울 행정동 경계 안에서 지하철역 또는 정차 노선을 찾지 못했습니다. 좌표와 정류소 ID를 확인하세요.')
    rail_groups = {key:group for key,group in subway.groupby('dong_code')}
    bus_groups = {key:group for key,group in bus.groupby('dong_code')}
    facility_counts = facilities.groupby(['dong_code','category']).size().to_dict()
    result = {}
    for feature in features:
        code = feature['properties']['dong_code']
        rail = rail_groups.get(code,subway.iloc[:0])
        local_bus = bus_groups.get(code,bus.iloc[:0])
        lines = sorted(set(rail['line'].str.strip()))
        result[code] = {'subway_station_count':rail['name'].str.strip().nunique(),
            'subway_line_count':len(lines),'subway_lines':', '.join(lines),
            'bus_route_count':local_bus['route_id'].nunique(),'bus_routes':', '.join(sorted(set(local_bus['route_name']))),
            **{category+'_count':facility_counts.get((code,category),0) for category in ('hospital','mart','culture')}}
    pins = [facilities]
    for category,frame,identity in [('subway',subway,'name'),('bus',bus,'stop_id')]:
        frame = frame.drop_duplicates(['dong_code',identity]).copy()
        frame['category'] = category
        frame['facility_id'] = category+'-'+frame.index.astype(str)
        for field in ('address','gu_name','phone','url'):
            frame[field] = ''
        pins.append(frame[[*FACILITY_COLUMNS,'dong_code']])
    return result,pd.concat(pins,ignore_index=True)


def build_subway_preview(boundaries, subway, map_points=None):
    features = boundaries['features']
    boxed = [{**feature,'bbox':bounds(feature['geometry'])} for feature in features]
    if not subway['line'].fillna('').str.strip().ne('').all():
        raise ValueError('지하철 역사 자료에 역별 호선이 필요합니다.')
    subway = subway.assign(dong_code=[assign_dong(x,y,boxed) for x,y in zip(subway['longitude'],subway['latitude'])])
    subway = subway.dropna(subset=['dong_code'])
    if subway.empty:
        raise ValueError('서울 행정동 경계 안에서 지하철역을 찾지 못했습니다.')
    by_dong = {code:rows for code,rows in subway.groupby('dong_code')}
    districts = []
    for feature in boxed:
        props = feature['properties']
        west,south,east,north = feature['bbox']
        rail = by_dong.get(props['dong_code'],subway.iloc[:0])
        lines = sorted(set(rail['line'].str.strip()))
        districts.append({**props,'longitude':(west+east)/2,'latitude':(south+north)/2,
            'area_km2':geometry_area_km2(feature['geometry']),'crime_rate':np.nan,
            'subway_station_count':rail['name'].str.strip().nunique(),'subway_line_count':len(lines),
            'subway_lines':', '.join(lines)})
    pins = subway.drop_duplicates(['dong_code','name']).copy()
    pins['facility_id'] = 'subway-'+pins.index.astype(str)
    pins['category'] = 'subway'
    for field in ('address','gu_name','phone','url'):
        pins[field] = ''
    pins = pins[[*FACILITY_COLUMNS,'dong_code']]
    if map_points is not None and not map_points.empty:
        map_points = map_points.assign(dong_code=[
            assign_dong(x,y,boxed) for x,y in zip(map_points['longitude'],map_points['latitude'])
        ]).dropna(subset=['dong_code'])
        pins = pd.concat([pins,map_points],ignore_index=True)
        counts = map_points.groupby(['dong_code','category']).size()
        count_categories = set(map_points['category']) & {'hospital','mart','culture'}
        for district in districts:
            for category in count_categories:
                district[category+'_count'] = counts.get((district['dong_code'],category),0)
    result = empty_bundle('subway_preview','지하철 기준 임시 점수')
    result.update(districts=pd.DataFrame(districts),facilities=pins,
                  geojson=boundaries,coverage_verified=True)
    validate_bundle(result)
    return result


def build_bundle(boundaries: dict, rents: pd.DataFrame, subway: pd.DataFrame, bus: pd.DataFrame,
                 facilities: pd.DataFrame, population: pd.DataFrame | None, crime: pd.DataFrame,
                 *, bus_routes: pd.DataFrame | None = None) -> dict:
    for name, frame in [('지하철',subway),('버스',bus)]:
        if frame.empty:
            raise ValueError(name + ' 위치 자료가 비어 있습니다.')
    if not set(('hospital','mart','culture')).issubset(set(facilities['category'])):
        raise ValueError('병원·마트·문화시설 중 빈 자료가 있습니다. 업종 필터와 원본을 확인하세요.')
    codes = {f['properties']['dong_code'] for f in boundaries['features']}
    validate_time_coverage(rents,population,codes)
    if not pd.to_numeric(crime['year'],errors='coerce').eq(2024).all():
        raise ValueError('범죄·인구 자료는 2024년 기준이어야 합니다.')
    crime = crime.copy()
    crime['gu_code'] = crime['gu_code'].astype(str)
    if crime['gu_code'].duplicated().any():
        raise ValueError('자치구 범죄 지표가 중복되었습니다.')
    for col in ['occurrences','resident_population']:
        crime[col] = numbers(crime[col])
    if crime['occurrences'].isna().any() or crime['occurrences'].lt(0).any() or not crime['resident_population'].gt(0).all():
        raise ValueError('범죄 발생 건수 또는 인구 분모가 잘못되었습니다.')
    crime['crime_rate'] = crime['occurrences'] / crime['resident_population'] * 10000
    gu = crime.set_index('gu_code')
    hourly = pd.DataFrame(columns=['dong_code','hour','population'])
    counts = {}
    if bus_routes is not None:
        counts, facilities = count_dong_services(boundaries['features'],subway,bus,facilities,bus_routes)
    if population is not None:
        hourly, night = summarize_population(population)
        night = night.set_index('dong_code')['night_population']
    points_by_category = {name:frame[['longitude','latitude']].to_numpy() for name,frame in [
        ('subway',subway),('bus',bus), *[(k,facilities.loc[facilities['category'].eq(k)]) for k in ['hospital','mart','culture']]]}
    records = []
    for feature in boundaries['features']:
        props = feature['properties']
        if props['gu_code'] not in gu.index:
            raise ValueError('경계의 자치구에 대응하는 범죄 자료가 없습니다.')
        points = sample_points(feature['geometry'])
        longitude, latitude = np.mean(points, axis=0)
        area = geometry_area_km2(feature['geometry'])
        record = {**props, 'longitude':float(longitude),'latitude':float(latitude),'area_km2':area}
        if population is not None:
            for name, locations in points_by_category.items():
                record[name + '_distance_m'] = mean_nearest_distance(points, locations)
            record['night_density'] = night.get(props['dong_code'],np.nan) / area
        record.update(counts.get(props['dong_code'],{}))
        record['crime_rate'] = float(gu.loc[props['gu_code'],'crime_rate'])
        record['crime_occurrences'] = float(gu.loc[props['gu_code'],'occurrences'])
        record['resident_population'] = float(gu.loc[props['gu_code'],'resident_population'])
        record['crime_year'] = 2024
        record['sample_points'] = len(points)
        records.append(record)
    districts = pd.DataFrame(records)
    # 구 이름은 경계에 없을 수 있으므로 검증한 거래·시설에서 코드별 참고 이름을 연결.
    if 'gu_code' in rents and 'gu_name' in rents:
        names = rents.groupby('gu_code')['gu_name'].first()
        districts['gu_name'] = districts['gu_name'].replace('',np.nan).fillna(districts['gu_code'].map(names)).fillna(districts['gu_code'])
    else:
        districts['gu_name'] = districts['gu_name'].replace('',np.nan).fillna(districts['gu_code'])
    matched = rents.loc[rents['dong_code'].isin(codes)].copy()
    result = {'status':'ready','demo':False,'message':'','coverage_verified':True,'districts':districts,
        'rents':matched,'facilities':facilities,'hourly':hourly,'geojson':boundaries,'manifest':{}}
    validate_bundle(result)
    return result


def publish_bundle(bundle: dict, directory: Path, sources: list[dict], quality: dict | None = None):
    validate_bundle(bundle)
    if not bundle.get('coverage_verified'):
        raise ValueError('원본 기간의 완전성을 검사한 데이터 묶음만 게시할 수 있습니다.')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    version = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    target = directory / version
    target.mkdir()
    for key in ['districts','rents','facilities','hourly']:
        bundle[key].to_csv(target / f'{key}.csv', index=False, encoding='utf-8-sig')
    (target/'boundaries.geojson').write_text(json.dumps(bundle['geojson'],ensure_ascii=False), encoding='utf-8')
    files = ['districts.csv','rents.csv','facilities.csv','hourly.csv','boundaries.geojson']
    manifest = {'version':1,'demo':False,'created_at':datetime.now(timezone.utc).isoformat(),
        'rent_period':['2025-11-01','2026-10-31'],'crime_year':2024,
        'sources':sources,'quality':quality or {},'artifacts':{name:sha256(target/name) for name in files},
        'method':{'transport_weights':{'stations':.4,'bus_routes':.4,'subway_lines':.2},
                  'facility_weights':{'hospital':.5,'mart':.2,'culture':.3}}}
    if bundle['status'] == 'subway_preview':
        manifest.update(mode='subway_preview',method={'stations':2/3,'subway_lines':1/3})
        manifest.pop('rent_period')
        manifest.pop('crime_year')
    (target/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    # 모든 산출물/해시가 완성된 후에만 현재 버전을 교체.
    temp = directory / ('CURRENT.'+uuid.uuid4().hex+'.tmp')
    temp.write_text(version,encoding='utf-8')
    os.replace(temp,directory/'CURRENT')
    return target
