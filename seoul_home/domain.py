"""UI와 외부 API에 의존하지 않는 추천·주거비·예산 계산."""
from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np
import pandas as pd

WEIGHT_LABELS = {
    'rent': '주거비', 'transport': '교통 접근성', 'facilities': '생활 편의시설',
    'night': '야간 생활인구', 'crime': '자치구 범죄 지표',
}
HOUSING_TYPES = ('오피스텔', '연립다세대')
RENT_START = '2026-01-01'
RENT_END = '2026-12-31'


def nonnegative(value: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'{name}은 0 이상의 유한한 수여야 합니다.')
    return value


def percentile_score(values: pd.Series, lower_is_better: bool = False) -> pd.Series:
    values = pd.to_numeric(values, errors='coerce').replace([np.inf, -np.inf], np.nan)
    valid = values.notna()
    result = pd.Series(np.nan, index=values.index, dtype=float)
    if not valid.any():
        return result
    if values[valid].nunique() == 1:
        result.loc[valid] = 50.
        return result
    # 평균 순위로 동점을 동일하게 취급. 결측치를 분모에 넣지 않음.
    ranked = (values[valid].rank(method='average') - 1) / (valid.sum() - 1) * 100
    result.loc[valid] = 100 - ranked if lower_is_better else ranked
    return result


def eligible_rents(rents: pd.DataFrame, deposit_cap: float) -> pd.DataFrame:
    cap = nonnegative(deposit_cap, '보증금 상한')
    frame = rents.copy()
    for col in ('deposit', 'monthly_rent', 'area'):
        frame[col] = pd.to_numeric(frame[col], errors='coerce')
    dates = pd.to_datetime(frame['contract_date'], errors='coerce')
    return frame.loc[
        frame['deposit'].between(0, cap) & frame['monthly_rent'].gt(0)
        & frame['area'].gt(0) & frame['area'].le(40)
        & frame['building_type'].isin(HOUSING_TYPES)
        & dates.between(pd.Timestamp(RENT_START), pd.Timestamp(RENT_END))
    ].copy()


def aggregate_rents(rents: pd.DataFrame, deposit_cap: float) -> pd.DataFrame:
    frame = eligible_rents(rents, deposit_cap)
    return frame.groupby('dong_code', as_index=False).agg(
        rent_median=('monthly_rent', 'median'), rent_count=('monthly_rent', 'size'),
    )


def representative_rental(rents: pd.DataFrame, dong_code: str, deposit_cap: float):
    frame = eligible_rents(rents, deposit_cap)
    frame = frame.loc[frame['dong_code'].eq(dong_code)].copy()
    if frame.empty:
        return None
    frame['difference'] = (frame['monthly_rent'] - frame['monthly_rent'].median()).abs()
    return frame.sort_values(['difference', 'deposit', 'contract_date'], ascending=[True, True, False]).iloc[0]


def score_districts(districts: pd.DataFrame, weights: Mapping[str, float]) -> pd.DataFrame:
    if set(weights) - set(WEIGHT_LABELS):
        raise ValueError('알 수 없는 항목입니다.')
    checked = {key: nonnegative(weights.get(key, 0), key) for key in WEIGHT_LABELS}
    if any(value > 5 for value in checked.values()):
        raise ValueError('중요도는 0~5입니다.')
    result = districts.copy()
    def distance(col):
        return percentile_score(result[col], lower_is_better=True)
    result['rent_score'] = percentile_score(
        result['rent_median'].where(result['rent_count'].ge(5)), lower_is_better=True)
    result['transport_score'] = .5 * distance('subway_distance_m') + .5 * distance('bus_distance_m')
    result['facilities_score'] = (.5 * distance('hospital_distance_m') + .2 * distance('mart_distance_m')
                                  + .3 * distance('culture_distance_m'))
    result['night_score'] = percentile_score(result['night_density'])
    if (result.groupby('gu_code')['crime_rate'].nunique() > 1).any():
        raise ValueError('같은 자치구의 범죄 지표가 서로 다릅니다.')
    crime = result[['gu_code', 'crime_rate']].drop_duplicates('gu_code').set_index('gu_code')['crime_rate']
    result['crime_score'] = result['gu_code'].map(percentile_score(crime, lower_is_better=True))
    active = [key for key, value in checked.items() if value > 0]
    if not active:
        result['total_score'] = np.nan
        result['missing_reason'] = '중요도를 하나 이상 선택하세요.'
        return result
    cols = [f'{key}_score' for key in active]
    missing = result[cols].isna().any(axis=1)
    weighted = sum(result[f'{key}_score'] * checked[key] for key in active) / sum(checked.values())
    result['total_score'] = weighted.where(~missing)
    result['missing_reason'] = result.apply(
        lambda row: ' · '.join(WEIGHT_LABELS[key] for key in active if pd.isna(row[f'{key}_score'])) + ' 자료 부족'
        if pd.isna(row['total_score']) else '', axis=1)
    return result


def calculate_budget(deposit: float, monthly_rent: float, expenses: Mapping[str, float],
                     monthly_budget: float, moving: float, furniture: float) -> dict[str, float]:
    deposit = nonnegative(deposit, '보증금')
    monthly = nonnegative(monthly_rent, '월세') + sum(nonnegative(v, k) for k, v in expenses.items())
    return {
        'monthly_total': monthly,
        'remaining': nonnegative(monthly_budget, '월 예산') - monthly,
        'initial_total': deposit + nonnegative(moving, '이사비') + nonnegative(furniture, '가구비'),
    }


def select_candidate(candidates: list[str], code: str) -> list[str]:
    if code in candidates:
        return list(candidates)
    if len(candidates) >= 3:
        raise ValueError('비교 후보는 최대 3곳입니다. 먼저 후보 하나를 삭제하세요.')
    return [*candidates, code]


def recommendation_reason(row: pd.Series, weights: Mapping[str, float]) -> tuple[str, str]:
    available = [(WEIGHT_LABELS[k], row.get(f'{k}_score', np.nan)) for k in WEIGHT_LABELS if weights.get(k, 0) > 0]
    available = [(label, float(value)) for label, value in available if pd.notna(value)]
    if not available:
        return '항목을 선택하거나 데이터를 준비해 주세요.', '자료가 없는 항목은 평가하지 않습니다.'
    available.sort(key=lambda item: item[1], reverse=True)
    best, worst = available[0], available[-1]
    return (f'{best[0]} 상대 점수 {best[1]:.0f}점',
            f'{worst[0]} 상대 점수 {worst[1]:.0f}점 — 실제 생활 조건도 함께 확인하세요.')
