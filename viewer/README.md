# 서울 3D 탐험

서울 25개 구의 GLB, 흰 차선, 노란 중앙선과 신호 시설을 한 HTML에 담습니다.
다운로드한 HTML을 브라우저에서 열면 지도 자체는 외부 요청 없이 작동합니다.
기본 위치는 마포구 상암동입니다. 오른쪽 지도 또는 상단 자치구 목록을 이용해
이동할 수 있습니다.

- W, A, S, D로 수평 이동합니다.
- 방향키 또는 마우스 드래그로 바라보는 방향을 조절합니다.
- Q와 E로 높이를 조절하고 Shift로 빠르게 이동합니다.
- R을 누르면 선택한 구의 시작 위치로 돌아갑니다.
- 휴대폰에서는 방향 버튼을 눌러 이동하고 장면을 손가락으로 밀어 시점을 돌립니다.
- 상승·하강 버튼으로 높이를 바꾸고 지도 버튼에서 거리·상공 시점과 지도 레이어를 선택합니다.

지도 데이터는 [서울 25개 구 빌드](../docs/seoul-25-districts.md)에서 준비합니다.
빌드에는 Node.js와 Python의 pyproj, shapely가 필요합니다. 뷰어는 WebGL과 브라우저의
gzip 압축 해제 기능을 사용합니다.

    npm --prefix viewer ci
    npm --prefix viewer run build
    python viewer/build.py --scene path/to/seoul --bundle-js viewer/viewer.bundle.js --three-license viewer/node_modules/three/LICENSE --centerlines path/to/seoul-surveyed-centerline-overlay.zip --white path/to/seoul-surveyed-white-lane-overlay.zip --signals path/to/seoul-municipal-facilities.zip --output Seoul-3D.html

웹에 올릴 때는 같은 명령에서 `--hosted --output dist/index.html`을 사용합니다.
`dist/tiles/`을 함께 배포하면 현재 위치 주변 타일만 브라우저가 불러옵니다.

## 서울 거리와 교통 시뮬레이션

지도 메뉴의 **교차로 이동**은 선택한 구의 가까운 시험 지점으로 이동합니다.
차량은 녹색에 통과하고 적색에 정지선에서 대기합니다. 차량이 건너는 구역을
비운 뒤 보행자가 횡단합니다. 지도 메뉴에서 가로수나 교통 시뮬레이션을 숨길
수 있습니다. 신호 주기, 사람과 차량은 이 뷰어의 시뮬레이션 설정입니다.

서울시 2026년 가로수 자료의 좌표를 공통 좌표로 바꾸어 25개 구에 배치합니다.
수종에 따라 수관 모양과 색을 나누고 높이는 시각화를 위한 근사값을 사용합니다.
신호 시나리오는 실제 위치와 면형이 일치하는 횡단보도, 주변 서울시 신호 부착대,
지상의 OSM 양방향 도로를 대조해 구성합니다.

    PYTHONPATH=scripts/seoul python viewer/build-streetscape.py --world path/to/seoul --trees path/to/trees.xlsx --paint path/to/surveyed-crosswalk-overlay.zip --facilities path/to/seoul-municipal-facilities.zip --crosswalk-polygons path/to/A004_A.zip --crosswalk-locations path/to/crosswalk-locations.xlsx --output path/to/streetscape
    node --test viewer/traffic-motion.test.js

앞선 뷰어 빌드 명령에 `--crosswalks path/to/surveyed-crosswalk-overlay.zip`,
`--trees path/to/streetscape/seoul-street-trees.zip`, `--traffic path/to/streetscape/traffic-scenes.json`을
추가하면 교통 시나리오와 거리 레이어가 반영됩니다.

[서울시 가로수 위치](https://data.seoul.go.kr/dataList/OA-22904/S/1/datasetView.do) ·
[서울시 횡단보도 면 자료](https://data.seoul.go.kr/dataList/OA-15554/F/1/datasetView.do) ·
[서울시 신호등 부착대](https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do)

지도와 건물 위치는 OSM, 시내 도로 표시와 신호 시설은 서울시 공개 데이터에
기반합니다. 도로의 지상층 중심 메시를 탐험하는 카메라를 제공하며 지도에서
확정한 차량 물리나 신호 일정은 각각의 실험에서 검증합니다.

[OpenStreetMap 저작권](https://www.openstreetmap.org/copyright) ·
[서울 열린데이터광장](https://data.seoul.go.kr/)
