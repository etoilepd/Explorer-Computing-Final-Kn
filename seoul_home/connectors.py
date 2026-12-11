"""공식 API 어댑터. 예외에 인증키·요청 URL·원본 응답을 노출하지 않음."""
from __future__ import annotations

import os
import re
import time
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote

import requests


class ApiError(RuntimeError):
    pass


def get_keys(path: Path | None = None) -> dict[str, str]:
    path = path or Path(__file__).resolve().parents[1] / '.streamlit' / 'secrets.toml'
    stored = {}
    if path.exists():
        try:
            with path.open('rb') as handle:
                stored = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError):
            pass
    return {name: str(os.environ.get(name) or stored.get(name) or '').strip()
            for name in ('SEOUL_API_KEY','DATA_GO_KR_API_KEY','VWORLD_API_KEY')}


def request(url: str, params=None, *, session=None) -> requests.Response:
    client = session or requests
    for attempt in range(3):
        try:
            response = client.get(url, params=params, timeout=(5, 20))
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    time.sleep(attempt + 1)
                    continue
            response.raise_for_status()
            if len(response.content) > 20_000_000:
                raise ApiError('API 응답이 허용 크기를 초과했습니다.')
            return response
        except requests.RequestException:
            if attempt == 2:
                raise ApiError('외부 API에 연결할 수 없습니다. 인증·호출 한도·네트워크 상태를 확인하세요.') from None
            time.sleep(attempt + 1)
    raise ApiError('외부 API 요청에 실패했습니다.')


def parse_seoul(payload: dict, service: str) -> tuple[list[dict], int]:
    container = payload.get(service, payload)
    code = str(container.get('RESULT', {}).get('CODE', ''))
    if code == 'INFO-200':
        return [], 0
    if code != 'INFO-000':
        raise ApiError('서울 API가 요청을 처리하지 못했습니다. 오류 코드: ' + (code if re.fullmatch(r'[A-Z0-9-]{1,20}',code) else '확인 필요'))
    rows = container.get('row')
    if not isinstance(rows, list) or 'list_total_count' not in container:
        raise ApiError('서울 API의 응답 형식이 예상과 다릅니다.')
    return rows, int(container['list_total_count'])


def seoul_rows(service: str, key: str, arguments: tuple = (), *, session=None) -> list[dict]:
    if not key:
        raise ApiError('서울 열린데이터광장 API 키가 필요합니다.')
    if not service.replace('_', '').isalnum():
        raise ValueError('API 서비스명이 올바르지 않습니다.')
    rows, start, expected = [], 1, None
    while expected is None or start <= expected:
        suffix = '/'.join(quote(str(value), safe='') for value in arguments)
        # 제공기관이 문서에 공개한 OpenAPI 주소. 키가 들어간 URL은 기록하지 않음.
        url = f'http://openapi.seoul.go.kr:8088/{quote(key, safe="")}/json/{service}/{start}/{start+999}/'
        if suffix:
            url += suffix + '/'
        try:
            payload = request(url, session=session).json()
        except ValueError:
            raise ApiError('서울 API 응답이 JSON이 아닙니다.') from None
        page, total = parse_seoul(payload, service)
        if expected is not None and expected != total:
            raise ApiError('수집 중 전체 건수가 변경되었습니다. 새 스냅샷으로 다시 수집하세요.')
        expected = total
        if not page and start <= total:
            raise ApiError('API 페이지가 중간에 누락되어 수집을 중단했습니다.')
        rows.extend(page)
        start += len(page) or 1000
    if len(rows) != expected:
        raise ApiError('API 전체 건수와 수집 건수가 다릅니다.')
    return rows


def parse_hospitals(text: str) -> tuple[list[dict], int]:
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ApiError('API 응답에 허용되지 않는 XML 선언이 있습니다.')
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ApiError('병원 API 응답이 올바른 XML이 아닙니다.') from None
    code = root.findtext('.//resultCode')
    if code not in ('00','0'):
        raise ApiError('병원 API 인증 또는 조회에 실패했습니다. 서비스 활용 승인을 확인하세요.')
    rows = [{node.tag: node.text or '' for node in item} for item in root.findall('.//items/item')]
    try:
        return rows, int(root.findtext('.//totalCount', '0'))
    except ValueError:
        raise ApiError('병원 API의 전체 건수가 올바르지 않습니다.') from None


def hospital_rows(key: str, *, gu_code: str | None = None, name: str | None = None, session=None):
    if not key:
        raise ApiError('공공데이터포털 병원정보서비스 키가 필요합니다.')
    rows, page_no, expected = [], 1, None
    while expected is None or len(rows) < expected:
        params = {'ServiceKey':unquote(key), 'sidoCd':'110000', 'pageNo':page_no, 'numOfRows':1000}
        if gu_code:
            params['sgguCd'] = gu_code
        if name:
            params['yadmNm'] = name
        response = request('https://apis.data.go.kr/B551182/hospInfoServicev2/getHospBasisList', params, session=session)
        page, total = parse_hospitals(response.text)
        if expected is not None and expected != total:
            raise ApiError('병원 자료 건수가 수집 도중 변경되었습니다. 다시 시도하세요.')
        expected = total
        if not page and len(rows) < total:
            raise ApiError('병원 API의 중간 페이지가 누락되었습니다.')
        rows.extend(page)
        page_no += 1
    if len(rows) != expected:
        raise ApiError('병원 API 수집 건수가 맞지 않습니다.')
    return rows


def geocode_address(address: str, key: str, *, session=None) -> tuple[float, float]:
    if not key:
        raise ApiError('브이월드 API 키가 필요합니다.')
    response = request('https://api.vworld.kr/req/address', {
        'service':'address','request':'getcoord','version':'2.0','crs':'epsg:4326',
        'address':address,'format':'json','type':'parcel','key':key,'refine':'true','simple':'false',
    }, session=session)
    try:
        body = response.json()['response']
        if body.get('status') != 'OK':
            raise ApiError('주소 좌표를 찾지 못했습니다.')
        point = body['result']['point']
        lon, lat = float(point['x']), float(point['y'])
        if not 126 <= lon <= 128 or not 37 <= lat <= 38:
            raise ApiError('주소 검색 결과가 서울 주변 범위를 벗어났습니다.')
        return lon, lat
    except (ValueError, KeyError, TypeError):
        raise ApiError('주소 API의 응답 형식이 예상과 다릅니다.') from None


def mart_rows(key: str, dong_code: str, *, session=None) -> list[dict]:
    if not key:
        raise ApiError('상가정보 API 활용 승인을 받은 공공데이터포털 키가 필요합니다.')
    rows, page_no, expected = [], 1, None
    while expected is None or len(rows) < expected:
        response = request('https://apis.data.go.kr/B553077/api/open/sdsc2/storeListInDong',{
            'serviceKey':unquote(key),'divId':'adongCd','key':dong_code,'type':'xml',
            'pageNo':page_no,'numOfRows':1000,
        },session=session)
        try:
            page,total = parse_hospitals(response.text)
        except ApiError:
            raise ApiError('상가정보 API 조회에 실패했습니다. 서비스 활용 승인과 행정동 코드를 확인하세요.') from None
        if expected is not None and expected != total:
            raise ApiError('수집 도중 상가 자료 건수가 변경되었습니다.')
        expected = total
        if not page and len(rows) < total:
            raise ApiError('상가 API의 중간 페이지가 누락되었습니다.')
        rows.extend(page)
        page_no += 1
    if len(rows) != expected:
        raise ApiError('상가 자료 전체 건수가 일치하지 않습니다.')
    return rows
