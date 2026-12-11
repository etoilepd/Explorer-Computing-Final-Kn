"""명시적 체험 모드 전용 합성 자료. 실재 동네·행정 경계·추천 결과가 아님."""
import math
import pandas as pd

from seoul_home.data import FACILITY_COLUMNS, validate_bundle


def demo_bundle():
    districts, features, rents, facilities, hourly = [], [], [], [], []
    for i in range(9):
        row, col = divmod(i, 3)
        lon, lat = 126.94 + col*.035, 37.52 + row*.025
        code, gu = f'DEMO-{i+1:02}', f'DEMO-GU-{row+1}'
        name, gu_name = f'가상 {chr(65+i)}동', f'가상 {row+1}구'
        geometry = {'type':'Polygon','coordinates':[[[lon,lat],[lon+.028,lat],[lon+.028,lat+.019],[lon,lat+.019],[lon,lat]]]}
        props = {'dong_code':code,'dong_name':name,'gu_code':gu,'gu_name':gu_name}
        features.append({'type':'Feature','properties':props,'geometry':geometry})
        districts.append({**props,'longitude':lon+.014,'latitude':lat+.0095,'area_km2':5.,
            'subway_distance_m':200+i*110, 'bus_distance_m':360-i*28,
            'hospital_distance_m':130+(i*127)%700,'mart_distance_m':150+(i*213)%800,
            'culture_distance_m':250+(i*91)%1100,'night_density':1000+(i*713)%4000,
            'crime_rate':90-row*20,'crime_occurrences':900-row*200,'resident_population':100000,
            'subway_station_count':i%3+1,'bus_route_count':i%4+1,'subway_line_count':i%2+1,
            'hospital_count':i%4+1,'mart_count':i%3+1,'culture_count':i%5+1,
            'subway_lines':', '.join(f'{line}호선' for line in range(2,3+i%2)),
            'bus_routes':', '.join(str(501+j) for j in range(i%4+1)),
            'crime_year':2024,'sample_points':40})
        for j in range(12):
            rents.append({'dong_code':code,'gu_code':gu,'gu_name':gu_name,
                'deposit':[500,1000,2000,3000][j%4],'monthly_rent':float(39+i*3+j%5*2),
                'area':float(18+j%5*3),'building_type':'오피스텔' if j%2 else '연립다세대',
                'contract_date':f'2026-10-{j+1:02}', 'address':'가상 체험 주소'})
        for k,category in enumerate(['hospital','mart','culture','subway','bus']):
            facilities.append({'facility_id':f'{code}-{k}', 'name':f'가상 {name} '+['의원','슈퍼','도서관','역','정류장'][k],
                'category':category,'longitude':lon+.004+k*.004,'latitude':lat+.008,
                'address':'가상 체험 주소','gu_name':gu_name,'phone':'','url':'','dong_code':code})
        for hour in range(24):
            hourly.append({'dong_code':code,'hour':hour,'population':round(1000+i*300+500*math.sin((hour-6)*math.pi/12))})
    bundle = {'status':'ready','message':'가상 체험 자료','demo':True,
        'districts':pd.DataFrame(districts),'rents':pd.DataFrame(rents),
        'facilities':pd.DataFrame(facilities,columns=[*FACILITY_COLUMNS,'dong_code']),'hourly':pd.DataFrame(hourly),
        'geojson':{'type':'FeatureCollection','features':features},
        'manifest':{'demo':True,'sources':[],'created_at':'합성 데이터','quality':{},
            'rent_period':['2025-11-01','2026-10-31'],'population_month':'2026-10','crime_year':2024}}
    validate_bundle(bundle)
    return bundle
