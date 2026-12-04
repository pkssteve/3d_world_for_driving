# 서울 25개 자치구 3D 주행 환경

서울시 전체의 행정경계, 차량 도로, 보행로, 건물과 일부 수면·녹지를 기존 마포구와
동일한 미터 좌표에 배치합니다. GLB 타일은 1,000m 격자를 사용합니다. 경도
126.88925°, 위도 37.57930°가 원점이며 X가 동쪽, Y가 위쪽, Z가 남쪽입니다.
차량 도로 중심선 파일은 동일 원점에서 X가 동쪽, Y가 북쪽입니다.

기존 마포구의 상세 OpenDRIVE와 검증된 신호 일정은 마포구 빌드에서 사용합니다.
서울 전체 빌드에는 OSM 도로 폭·차로수와 건물 높이 태그를 우선 사용하며, 값이 빠진
경우 도로 종류와 기본 건물 높이로 도형을 생성합니다. 기본 지면은 평평하며 교량은
OSM 층 정보를 사용합니다. OSM 신호점은 위치를 표시합니다. 실제 신호 순서와 시간은
공개 교통신호 자료와 별도의 일치·주행 검증이 필요합니다.

| 파일 | 내용 |
| --- | --- |
| seoul-boundaries.geojson | 25개 구의 OSM 행정경계와 원본 관계 ID |
| seoul-motor-ways.zip | 도로 선형, 원본 노드 ID, 방향·차로수·교량 등 태그 |
| coverage.json | 구별 면적·도로·건물·신호 집계와 여러 구 안을 지나는 OSM 도로 |
| seoul-tiles-*.zip | 공통 좌표의 도로·건물·지면 GLB 타일 |
| manifest.json | 전체 타일 목록, ZIP 검증과 해시, 원본과 좌표계 |
| seoul-municipal-facilities.zip | 서울시 신호 부착대와 보행등 시설 메시 및 횡단보도 위치 |
| municipal-coverage.json | 서울시 차선 선형과 시설의 구별 집계 |
| seoul-native-border-fixtures.zip | 별도 OpenDRIVE에서 점검한 구 경계의 CARLA 웨이포인트 |

GeoJSON은 일반 지도 도구에서 열 수 있습니다. GLB ZIP은 압축을 풀고 Blender나 Unreal에
가져올 수 있습니다. 시 전체 자동차 정책 주행, 구를 넘는 교차로 회전, 공개 차선과의
정렬 및 실제 지형 검증은 각각의 완료 기록을 확인해야 합니다.

    pip install -r requirements.txt 'osmium>=4.2,<5' 'pyshp>=2.3,<3'
    source_url=https://download.geofabrik.de/asia/south-korea/south-korea-261202.osm.pbf
    curl -fsS "$source_url" -o south-korea-261202.osm.pbf
    curl -fsS "$source_url.md5" | md5sum -c -
    python scripts/seoul/build-seoul.py south-korea-261202.osm.pbf /path/to/scratch out/seoul --source-url "$source_url" --source-md5 0fdeb3cb48763be36accb538bb48c48f

작업용 디렉터리는 충분한 용량을 가진 빈 디렉터리와 기존 결과를 덮어쓰지 않는 출력
경로를 사용합니다. 빌드는 타일을 다시 읽어 GLB 인덱스와 정점이 정상인지 확인하고
압축 묶음을 순서대로 저장합니다.

[OpenStreetMap 저작권](https://www.openstreetmap.org/copyright) ·
[Geofabrik 대한민국 추출본](https://download.geofabrik.de/asia/south-korea.html) ·
[서울시 차선 관련 정보](https://data.seoul.go.kr/dataList/OA-15537/S/1/datasetView.do) ·
[서울시 신호등 부착대](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do) ·
[서울시 횡단보도·보행등](https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do)

## 2026년 12월 4일 검증

Geofabrik 261202 기준으로 서울시 경계와 25개 구 경계의 합집합이 일치했습니다.
606.319km²를 701개 GLB 타일로 분할하고 12개 압축 묶음을 다시 읽었습니다.
총 삼각형은 5,060,228개이며 건물·건물 부분 171,183개, 차량 도로 원본
선형 80,376개, 보행로 39,737개를 반영했습니다. 원본 OSM 면형 17개는
변환 과정에서 읽지 못했습니다. 57개 구 쌍에서 같은 OSM 도로가 두 구 안에
걸쳐 있었습니다.

별도 서울시 시설 레이어는 550개 GLB 타일입니다. 신호등 부착대 29,387개와
보행등 23,167개를 표현했고, 횡단보도 중심 38,971개도 좌표 목록으로
남겼습니다. 시설 수는 현지 좌표 중복을 제거한 뒤 구 안에 포함된 자료 기준입니다.

마포–서대문, 서대문–은평, 성동–동대문, 서초–강남, 송파–강동, 구로–금천의
격리 OpenDRIVE 6개에서 8개 방향의 CARLA 웨이포인트 연결을 확인했습니다.
실차의 동특성 검증과 시 전체 신호 주기는 별도 시험 범위입니다.

Copernicus GLO-30의 표면고도를 기초 지도와 같은 좌표로 변환했습니다. 25개 구의
30m 격자 673,711개 중 673,035개에 유효한 고도가 있고 676개는 결측입니다.
DSM 래스터에는 지표와 건물·식생 높이가 혼재하며, 이 버전에서는 도로 물리에
적용하는 대신 별도 표고 참고 자료로 저장했습니다.
[Copernicus GLO-30](https://registry.opendata.aws/copernicus-dem/)

서울시 차선 표본 42,635개 중 46.3%가 도로 표면에 있었고 2m 이내 73.3%, 5m 이내 91.2%였습니다. 25개 구의 565 타일에 도로 표면과 정합된 지상 노란 중앙선 16,777구간, 865.6km를 별도 GLB 레이어로 만들었습니다.

25개 구에 서울시 백색 실선·점선도 별도 레이어로 제작했습니다. 지상 도로와 맞는
568개 타일을 사용합니다. 측량 선형을 도로 표면으로 자르고 고가 도로와 겹치는
부분을 제외했습니다. 백색·노란색 레이어를 다시 읽어 각 삼각형 중심이 해당 타일의
지상 도로 표면에 닿는지 검사했습니다.
