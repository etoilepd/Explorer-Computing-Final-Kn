"""추천 화면의 지표와 관심 동네 상태."""

import pandas as pd

from seoul_home.domain import percentile_score

PRIORITIES = {'rent':'주거비', 'crime':'낮은 범죄율', 'transport':'교통 접근성', 'facilities':'생활 편의시설'}
COUNT_COLUMNS = ('subway_station_count','bus_route_count','subway_line_count','hospital_count','mart_count','culture_count')


def score_subway(frame):
    result = frame.copy()
    result['transport_score'] = (2*percentile_score(frame['subway_station_count'])
                                 + percentile_score(frame['subway_line_count']))/3
    result['total_score'] = result['transport_score']
    result['crime_score'] = float('nan')
    result['facilities_score'] = float('nan')
    return result


def score_neighborhoods(frame, weights):
    result = frame.copy()
    for column in COUNT_COLUMNS:
        if column not in result:
            result[column] = float('nan')
    def score(column):
        return percentile_score(result[column])

    result['rent_score'] = percentile_score(result['rent_median'].where(result['rent_count'].ge(5)), True)
    crime = result.groupby('gu_code')['crime_rate'].first()
    result['crime_score'] = result['gu_code'].map(percentile_score(crime, True))
    result['transport_score'] = .4 * score('subway_station_count') + .4 * score('bus_route_count') + .2 * score('subway_line_count')
    result['facilities_score'] = .5 * score('hospital_count') + .2 * score('mart_count') + .3 * score('culture_count')
    active = {key:weights[key] for key in PRIORITIES if weights.get(key,0) > 0}
    result['total_score'] = sum(result[f'{key}_score'] * weight for key,weight in active.items()) / sum(active.values()) if active else float('nan')
    return result


def grade(score, *, crime=False):
    if pd.isna(score):
        return '자료 부족'
    labels = ('미흡','보통','양호','좋음') if crime else ('낮음','보통','양호','좋음')
    return labels[min(int(score // 25),3)]


def add_interest(candidates, code):
    return list(dict.fromkeys([*candidates,code]))
