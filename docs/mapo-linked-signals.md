# 마포구 연속 신호 교차로 검증

마포구 OpenDRIVE와 서울시 C-ITS 교차로 및 차로 자료를 같은 좌표계에 놓고 비교했습니다. 경계 주변을 포함한 OpenDRIVE 교차로 5,113곳과 도로 47,347개에서 주행 차로 연결 20,864개, 기타 차로 연결 12,287개를 확인했습니다. 참조가 끊긴 연결은 0개입니다. 서울시 자료에서 마포구 경계 안의 교차로 중심점은 148개이며, 모델의 교차로와 일대일로 가까이 놓인 후보는 21개입니다. 후보 기준은 중심 간 12m 이하, 차순위 후보와의 거리 차이 20m 이상입니다. 후보끼리 같은 차로를 따라 바로 이어지는 방향별 쌍 4개와 차로 경로 38개를 찾았습니다. [서울시 C-ITS 교차로](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10144) · [차로](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10145) · [신호 연결](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10146) · [차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

## 두 교차로를 잇는 기준 차량 주행

CARLA 0.9.15에서 원본 신호 식별자와 차로 연결을 유지한 두 구간을 생성해 BasicAgent 기준 차량을 주행시켰습니다. 두 구간의 신호등 액터 65개는 모두 고유 ID, 교차로 소속, 원본 차로 연결이 일치했습니다. 차량 몸체의 회전한 경계 상자를 0.05초마다 검사했습니다. 원본 차로 경계는 0.125m 이하 간격으로 표본화했고 수치 허용 오차 0.05m를 적용했습니다.

| 구간 | 확인한 신호등 | 이동 거리 · 시간 | 적색 정지선 앞 범퍼 여유 | 차로 밖 몸체 · 접촉 · 적색 통과 |
| --- | ---: | --- | --- | --- |
| 성산2교 → 중동초교사거리 | 31/31 | 140.49m · 41.00초 | 4.35m · 3.76m | 0/818틱 · 0회 · 0회 |
| 창전사거리 → 광흥창역 | 34/34 | 165.58m · 47.35초 | 4.10m · 4.30m | 0/945틱 · 0회 · 0회 |

성산2교의 초기 절차 생성 메시에서는 교차 차로 표면이 직진 차로를 최대 0.512m 덮어 차량이 걸렸습니다. 재실험에서 차로 폭 확장만 끄면 접촉 774회에서 768회로 줄었고 차량은 다시 멈췄습니다. 교차로 높이 평활화를 켜면 최대 돌출이 0.126m로 낮아지고 접촉은 0회로 줄었습니다. 0.20m를 넘는 돌출 표본은 101개에서 0개로 줄었습니다. 변경은 해당 CARLA 절차 생성 설정에 적용했습니다. [CARLA 0.9.15 메시 생성 코드](https://github.com/carla-simulator/carla/blob/0.9.15/LibCarla/source/carla/road/Map.cpp)

교차로 안에서 CARLA의 최근접 3D 차로 조회는 중첩된 차로 ID를 반환하기도 했습니다. 성산 구간에서 해당 순간 차량 중심은 계획 차로 중심에서 최대 0.075m, 독막로 구간에서는 최대 0.029m 떨어져 있었습니다. 독막로 기본 경로 계획기가 추가한 갈림길 두 곳은 기록에 보존했고, 기준 차량에는 CARLA `Waypoint.next`가 확인한 네 연결의 차로 중심 경로를 주었습니다. 각 연결점의 수평 틈은 2.0–2.2mm였습니다. 두 주행의 최대 차로 중심 편차는 각각 0.201m와 0.030m입니다.

## 세 신호를 잇는 성산 구간

최대 1,500m의 차로 연결을 찾아 인접한 4개 방향별 교차로 쌍에서 중간 교차로를 포함하는 120개 방향별 경로로 검증을 확장했습니다. 그중 54개 경로는 공개 자료와 대응한 교차로를 3곳 이상 통과합니다. 집계 거리는 출발 접근로 끝 이후부터 마지막 교차로의 출구 도로 끝까지입니다.

강북청년창업센터에서 성산2교와 중동초교사거리로 이어지는 시험 지도에 신호 교차로 3곳과 그 사이 교차로 3곳을 유지했습니다. `Waypoint.next`에서 12개 차로 이어짐을 모두 확인했고 연결점 수평 틈은 최대 0.033m였습니다. 네이티브 신호 39개는 모두 원본 ID와 차로가 일치했습니다. 기준 차량은 세 정지선에 정지한 뒤 547.70m를 이동해 148.60초에 도착했습니다. 접촉과 적색 통과는 각각 0회였지만, 차로 밖 몸체가 2,969틱 중 113틱에서 관측돼 전체 차로 유지 기준에는 실패했습니다. 가장 큰 차로 중심 편차 1.196m는 성산2교 회전 연결로 `108843`에서 나왔습니다. [성산 세 신호 재현 경로](../data/mapo-signal-tests/seongsan-north-chain.json)

같은 지도에서 기준 차량의 경로 추종을 비교했습니다. 10·8km/h에서 중심 편차는 감소했으나, 차로 밖에 머문 시간은 늘었습니다. 속도를 14km/h로 유지하면서 CARLA 기준 차량의 최소 목표점 거리만 3.0m에서 1.4m로 낮춘 경우, 차로 밖 몸체는 113틱에서 47틱으로 줄었고 최대 편차는 1.196m에서 0.597m로 낮아졌습니다. 동일한 실제 차량 경계 상자를 원본 곡선 차로 중앙의 207개 위치에 정렬하면 모두 차로 폭에 들어갔습니다.

| 기준 차량 조건 | 차로 밖 몸체 틱 | 최대 차로 중심 편차 | 최대 차로 밖 몸체 면적 |
| --- | ---: | ---: | ---: |
| 14km/h · 기본 목표점 거리 | 113 / 2,969 | 1.196m | 2.413㎡ |
| 10km/h · 기본 목표점 거리 | 144 / 4,103 | 1.054m | 1.789㎡ |
| 8km/h · 기본 목표점 거리 | 174 / 5,106 | 0.987m | 1.485㎡ |
| 14km/h · 1.4m 목표점 거리 기본값 | 47 / 2,974 | 0.597m | 0.206㎡ |
| 14km/h · 0.65m 목표점 거리 기본값 | 0 / 2,975 | 0.385m | 0㎡ |

모든 조건에서 세 적색 정지와 도착을 확인했고 접촉과 적색 통과는 각각 0회였습니다. 목표점 제거 거리 기본값을 1.4m에서 0.65m로 바꾼 조건은 몸체 이탈이 없어야 하는 기준도 충족했습니다. 39개 신호 액터와 원본 연결이 일치했고, 정지선 앞 범퍼 여유는 4.03m, 4.48m, 3.86m였습니다. 547.77m를 이동해 148.90초에 도착했습니다. 겹치는 다른 차로가 최근접 라벨로 반환된 횟수는 37→23틱이었으며, 같은 위치에서 계획 차로 중심과 차체 경계를 별도로 측정했습니다. [성산 기준 차량 정확 차체 검증](../data/mapo-signal-tests/seongsan-north-precise-turn-verification.json)

## 상암 디지털미디어시티 공개 신호 추가 검증

공개 교차로 좌표가 가까운 원본 교차로 중 네이티브 신호가 빠진 후보 43곳을 찾았습니다. 후보는 도시 기록의 신호 연결 4개 이상, 모델 중심과 6m 이하, 차순위와 20m 이상 차이, 기존 모델 신호까지 30m 초과를 충족했습니다. 상암 디지털미디어시티 `3600`과 모델 교차로 `2465`는 1.62m 차이였으며, 직진하는 네 개선 후보 접근로에서 서울시 차로 노드가 각각 0.73–2.68m 떨어져 있었습니다. [서울시 C-ITS 교차로 및 좌표](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10144) · [공개 신호 그룹](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10146) · [차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

상암산로와 월드컵북로가 만나는 시험 지도에 C-ITS 직진 그룹 50·60·70·80을 각각 네이티브 조명 액터로 연결했습니다. 별도 OpenDRIVE에서 액터를 추가하고 제거하는 왕복 검사를 수행해 원본 도로와 연결 요소의 동일성을 확인했습니다. 조명의 치수와 도로 위 설치 위치는 시험 지도 규격을 적용했습니다. 현재 모델은 해당 접근로에 방향당 한 차로를 표현합니다.

네이티브 액터 0→4개와 차로 연결 4/4개를 검증했습니다. 서로 직교하는 두 기준 차량을 통과시켰고, 적색 접근 차량은 정지선 앞 4.11m에 정지했습니다. 교차 차량은 8.65초에, 기준 차량은 신호가 녹색으로 바뀐 뒤 16.05초에 통과를 마쳤습니다. 최소 차량 중심 간격은 15.24m였고 접촉, 적색 통과, 차로 밖 몸체는 모두 0회였습니다. 두 차량 각각 320틱의 몸체를 검사했습니다. [상암 직진 접근로 재현 기준](../data/mapo-signal-tests/sangam-dmc-through-approaches.json) · [두 차량 재현 경로](../data/mapo-signal-tests/sangam-dmc-reference-vehicles.json)

### 상암산로 직진 두 차로

DMC 남서쪽 직진 그룹 70에 등록된 서울시 차로 3→45와 2→46을 별도 시험 지도에 연결했습니다. 원본 도로 `80311`과 `80312`, 교차로 연결로 `98900`을 사용했습니다. 기존 3.20m 차로 폭을 유지했고, 공개 중심점 사이 간격으로 계산한 두 번째 차로의 양 끝 폭은 2.71–2.91m입니다. 차로 중심을 만드는 데 사용한 네 공개 지점과의 편차는 기존 0.73–6.43m에서 최대 0.000005m로 줄었습니다. 이 수치는 모델을 맞춘 네 지점의 계산 잔차입니다. 두 차로에서 네이티브 연결은 모두 확인됐고 이어지는 도로 사이 틈은 최대 2.0mm였습니다. [서울시 C-ITS 차로](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10145) · [신호 연결](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10146) · [차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

2021년 서울시 차선 지도에서 새 차로를 나누는 선은 접근로 95점 중 30점, 출구 99점 중 38점이 1.25m 이내였습니다. 접근로에는 점선과 차로 변경을 제한하는 실선이 섞여 있었습니다. 확인 범위 밖에는 차선 표시 유형을 추가하지 않았습니다. [서울시 실측 차선과 비교](mapo-district.md#서울시-실측-차선과-비교)

초기 차량 시험에서는 적색 명령을 내린 직후 한 틱에서 아직 녹색이 읽혀 정지 동작을 평가할 수 없었습니다. 적색이 두 번째 틱에 확인된 뒤 차량을 출발시킨 재시험에서, 두 BasicAgent 차량은 정지선 앞 3.89m와 3.65m에 멈췄습니다. 두 차량은 녹색에 약 51m 주행했고 접촉과 적색 통과는 각각 0회였습니다. 안쪽 차로의 차체 이탈은 0/355틱, 바깥쪽은 30/355틱이었습니다. 동일한 경계 상자를 연결로 중심에 정렬해 117개 위치를 표본화했을 때 차로별 차체 이탈은 0곳이었습니다. 실제 주행의 이탈 구간은 연결로 초반 약 1.65–5.76m였습니다.

동일한 시험 지도와 차량, 목표 속도 12km/h, 신호 조건에서 기준 차량의 경로 목표점 제거 거리 기본값만 3.0m에서 1.4m로 낮췄습니다. 바깥 차로의 차체 이탈이 30/355틱에서 0/355틱으로 줄었고 안쪽은 0/355틱을 유지했습니다. 바깥 차로 최대 중심 편차는 0.349→0.208m이고, 최대 이탈 면적은 0.058→0㎡입니다. 두 차량은 적색에 정차한 뒤 녹색에 각각 17.80초와 17.75초에 경로를 마쳤습니다. 차량 간 최소 차체 거리는 0.760→0.750m였으며 접촉과 적색 통과는 모두 0회였습니다. 이 비교의 제어기는 CARLA BasicAgent입니다. [두 차로의 전후 검증 기록](../data/mapo-signal-tests/sangam-dmc-two-lane-verification.json) · [CARLA 0.9.15 기준 차량의 목표점 제거 거리](https://github.com/carla-simulator/carla/blob/0.9.15/PythonAPI/carla/agents/navigation/local_planner.py)

## 상암 네 방향 관측 신호 재생과 성암로 주행

상암 일대 공개 파일에서 교차로 10곳의 신호 관측 8,102건을 보존했습니다. 디지털미디어시티의 1,020건에서는 직진 네 방향 네이티브 등화에 대응하는 완전한 적·황·녹 관측 구간 78개를 계산했습니다. 2026년 12월 2일 08:02:05 KST부터 180초를 재생해 초기 상태 네 개와 전환 16개를 확인했습니다. 3,601틱의 네 액터 상태 14,404회가 모두 일치했고 직교하는 네 접근로 쌍에서 녹색 동시 표본은 0개였습니다. 이 실험은 신호 상태를 검증했습니다. [서울시 합성 SPaT 원본](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10382) · [상암 네 방향 재생 시간표](../data/mapo-signal-tests/sangam-dmc-2026-12-02-replay.json)

성암로의 상암MBC→상암SBS→성암삼거리에도 공개 직진 그룹을 별도 시험 지도에 옮겼습니다. 네이티브 신호 0→6개를 확인했고 6개 모두 차로가 일치했습니다. 기준 경로의 연결 6개는 끝점 수평 틈이 최대 0.0021m였습니다. 세 적색 정지선 앞 3.72m, 4.16m, 3.50m에서 각각 정지했고, 신호 변경 후 547.67m를 이동해 149.0초에 마쳤습니다. 차로 밖 몸체 0/2,977틱, 접촉 0회, 적색 통과 0회였으며 최대 중심 편차는 0.065m였습니다. 이 주행은 실험에서 제어한 신호를 사용했습니다. [성암로 공개 직진 접근로](../data/mapo-signal-tests/seongam-ro-through-approaches.json) · [성암로 재현 경로](../data/mapo-signal-tests/seongam-ro-three-signals.json)

같은 방향의 세 도시 신호가 연속으로 관측된 2026년 12월 2일 08:12:01 KST부터 177초를 재생했습니다. 북서쪽 직진 신호의 초기 상태 및 전환 19개와 액터 재조회 1,164회가 모두 기록과 일치했습니다. 기준 차량 목표 속도는 18km/h였으며 MBC와 SBS에서 각각 정지선 앞 3.71m, 3.67m에서 정지했습니다. 세 정지선을 8.70초, 128.15초, 167.90초에 모두 녹색으로 통과했습니다. 성암삼거리에서는 도착할 때 녹색이었습니다. 174.55초에 547.62m 주행을 마쳤고, 차로 밖 몸체는 0/3,491틱, 접촉과 적색 통과는 0회였습니다. [성암로 실제 관측 재생 시간표](../data/mapo-signal-tests/seongam-ro-2026-12-02-replay.json)

### 공개 접근로 차로 수 비교

서울시 차로 경로의 첫 위치를 네이티브 진행축에 비교했습니다. 상암 디지털미디어시티 네 접근로에는 위치가 구분되는 등록 차로 중심점 17개가 있었고, 원본 모델에는 4개 차로가 있었습니다. 등록 차로 중심점 간 간격은 2.96–3.32m였습니다. 성암로 시험의 여섯 접근로에서는 기록 17개가 현재 모델의 6개 차로에 대응했고, 중심점 간 간격은 2.89–4.24m였습니다. 이 비교는 관측 지점의 차로 배치를 보여주며 앞선 주행 시험은 원본 한 차로 모델을 사용했습니다. [서울시 C-ITS 차로 및 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147) · [차로 등록 정보](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10145)

## 상암 DMC 카메라의 신호등 계측

상암산로 접근 방향에서 같은 조명 액터를 RGB·의미 분할·거리 카메라로 동기 촬영했습니다. 첫 촬영은 높이 0m의 액터 중심을 겨눠 머리 부분이 검사 구역에 포함되지 않았습니다. 네이티브 발광부 중심 높이 5.57m로 카메라를 옮긴 재측정에서는 같은 머리 부분의 의미 분할 201픽셀과 거리 중앙값 16.474m가 세 상태에서 일치했습니다.

RGB 기본 후처리에서 포화된 녹색의 대표 픽셀은 `(239, 255, 220)`이었고, 녹색 색조 임계값을 충족한 픽셀은 0개였습니다. 각 상태에서 다른 두 상태보다 밝기가 20단계 이상 증가한 픽셀은 적·황·녹 순서로 23·22·23개였습니다. 그 픽셀들의 중간 행은 127·134·142로 서로 겹치지 않았습니다. 접근 방향의 스냅샷에서는 켜진 램프의 위치가 세 상태를 구분했고, 반대편에서는 그 기준을 충족하지 못했습니다. 아래 이미지는 원본 480×270 스냅샷의 발광부를 5배 확대한 것입니다. [원본 CARLA OpenDRIVE 조명 구현](https://github.com/carla-simulator/carla/blob/0.9.15/Unreal/CarlaUE4/Plugins/Carla/Source/Carla/Traffic/TrafficLightManager.cpp)

같은 노출의 RGB와 의미 분할에서 활성 광점을 선택하고, 동기 깊이와 카메라 보정값으로 월드 좌표에 역투영했습니다. 68개 점의 적·황·녹 높이 중앙값은 5.901m, 5.580m, 5.226m입니다. 세 높이 구간은 서로 겹치지 않으며 네이티브 램프 상자 안에 들어갔습니다. 점 파일의 `signal_phase` 값 0·1·2는 각 촬영의 적·황·녹 상태입니다. 이 실험의 3D 좌표는 시뮬레이터 깊이에서 계산했습니다. [상암 DMC의 3D 신호 점](../data/mapo-signal-tests/sangam-dmc-native-signal-points.ply)

![상암 DMC의 적색, 황색, 녹색에 따라 밝아진 세 램프](media/sangam-dmc-native-signal-heads.png)

같은 카메라 위치에서 RGB를 ISO 100, f/1의 수동 노출로 고정했습니다. CARLA 셔터 값 250·1000·4000에서 색조 기준 통과는 각각 0/3, 1/3, 3/3이었습니다. 값 4000에서는 녹색 상태에만 녹색 우세 픽셀 23개가 나타났고, 세 상태에서 램프 의미 분할은 201픽셀로 일치했습니다. 아래 사진은 값 4000에서 촬영한 발광부입니다.

![수동 노출에서 구분된 상암 DMC 적색, 황색, 녹색 램프](media/sangam-dmc-manual-signal-heads.png)

같은 수동 노출의 원본 스냅샷을 면적 평균으로 축소했습니다. 원본 카메라의 수평 시야각은 65°였고 발광부 깊이 중앙값은 16.47m였습니다. 320×180까지는 세 색과 발광점의 상하 위치를 모두 구분했습니다. 240×135에서는 색은 유지됐지만 세 상태의 발광 위치 분리 기준을 충족하지 못했습니다. 아래 수치는 고정 시야각의 동일한 촬영을 축소한 결과입니다. [발광부 축소 검증 원자료](../data/mapo-signal-tests/sangam-dmc-signal-resampling.json)

| 영상 크기 | 세 상태에 공통으로 남은 머리 부분 픽셀 | 구분한 색 | 발광 위치 분리 |
| --- | ---: | ---: | --- |
| 480×270 | 201 | 3/3 | 통과 |
| 384×216 | 125 | 3/3 | 통과 |
| 320×180 | 100 | 3/3 | 통과 |
| 240×135 | 53 | 3/3 | 실패 |
| 160×90 | 16 | 1/3 | 실패 |
| 120×68 | 12 | 0/3 | 실패 |

같은 위치와 방향, 동일한 수동 노출에서 수평 시야각을 직접 바꿔 동기 RGB·의미 분할·깊이를 다시 촬영했습니다. 신호 머리의 깊이 중앙값은 모든 조건에서 16.47m였습니다. 480×270에서 110°는 세 색을 구분했지만 켜진 램프 위치 분리 기준을 충족하지 못했고, 768×432에서는 두 기준을 모두 충족했습니다. 이 비교의 범위는 한 위치에서 정면에 보이는 신호등 한 개입니다. [광각별 동기 스냅샷 검증](../data/mapo-signal-tests/sangam-dmc-wide-camera.json)

| 수평 시야각 | 영상 크기 | 머리 부분 픽셀 | 구분한 색 | 발광 위치 분리 |
| ---: | --- | ---: | ---: | --- |
| 65° | 480×270 | 201 | 3/3 | 통과 |
| 90° | 480×270 | 85 | 3/3 | 통과 |
| 110° | 480×270 | 43 | 3/3 | 실패 |
| 110° | 768×432 | 108 | 3/3 | 통과 |

![상암 DMC의 같은 신호를 세 수평 시야각과 두 해상도로 다시 촬영한 비교](media/sangam-dmc-wide-camera-heads.png)

각 광각 조건의 밝기 변화 픽셀을 동기 깊이와 보정값으로 3D에 옮겼습니다. 110°에서 480×270은 14개 점으로 색별 표본이 4–5개였고, 768×432는 36개 점으로 색별 11–13개였습니다. 110° 고해상도의 색별 3D 중앙점은 65° 기준과 최대 0.021m 차이였고 세 발광부 높이 범위는 서로 겹치지 않았습니다. 두 조건 모두 거리 입력은 CARLA의 깊이 센서에서 가져왔습니다. [광각별 3D 위치 수치](../data/mapo-signal-tests/sangam-dmc-wide-camera-depth.json) · [110° 3D 신호 점 파일](../data/mapo-signal-tests/sangam-dmc-native-110deg-signal-points.ply)

## 서울시 신호 관측 자료

2026년 12월 2일 서울시 합성 SPaT 공개 파일 1,062,644,720바이트를 스트리밍했습니다. ZIP64 디렉터리의 CRC를 38,470,153개 전체 행에 대해 검사한 뒤 오전 08:00–08:16 및 정오 12:00–12:08의 일곱 교차로 관측 5,580건을 보관했습니다. 이 가운데 검증 구간 네 접근로에서 전환 전후의 관측 간격이 2.2초를 넘지 않은 상·하한 구간 38개를 산출했습니다. 성산과 중동의 남동쪽 직진은 시 신호그룹 60, 창전과 광흥창의 동쪽 직진은 그룹 20으로 대응했습니다. 차로 노드가 해당 접근로 중심에서 최대 5.00m 떨어진 범위에서 후보를 확인했습니다. [서울시 T-DATA 합성 SPaT 자료](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10382) · [2026년 12월 2일 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16370)

| 교차로와 직진 방향 | 적색 지속 시간 중앙값 하·상한 | 황색 지속 시간 중앙값 하·상한 | 녹색 지속 시간 중앙값 하·상한 |
| --- | ---: | ---: | ---: |
| 성산2교 남동쪽 | 115.0–117.0초 | 3.0–5.0초 | 49.0–51.0초 |
| 중동초교사거리 남동쪽 | 68.0–70.0초 | 3.0–5.0초 | 96.0–98.0초 |
| 창전사거리 동쪽 | 67.0–69.0초 | 2.0–4.0초 | 88.0–90.0초 |
| 광흥창역 동쪽 | 112.0–114.0초 | 3.0–5.0초 | 42.0–44.0초 |

지속 시간 범위는 마지막 이전 신호 표본과 첫 다음 신호 표본 사이의 관측 오차를 반영합니다. 자료가 끊긴 전환은 집계에서 제외했습니다. 창전사거리 녹색과 광흥창역 적색은 완전한 구간이 각각 한 번 관측되었습니다. 두 기준 차량 시험에서 신호는 차량의 정차 확인에 맞춰 모의 제어했습니다. 아래의 과거 시점 실험에서는 관측된 시간 순서로 기준 차량을 다시 주행시켰습니다.

## 독막로 과거 신호 재생

창전사거리와 광흥창역의 동쪽 접근로에서 서쪽으로 약 272° 방향으로 진행했습니다. 2026년 12월 2일 08:01:02 KST부터 105초 동안, 동쪽 직진 `ET_STSG_STAT_NM`의 실제 기록을 CARLA에 재생했습니다. 원본 파일은 `signalPhaseTimeFusion_20261202.zip`입니다. `TRSM_UTC_TIME`의 유닉스 밀리초와 KST `REG_DT`가 1초 이내 일치했습니다. 신호가 바뀐 첫 표본의 시각을 0.05초 CARLA 틱으로 올림했고, 앞뒤 관측 간격은 최대 1.4초였습니다. [서울시 T-DATA 합성 SPaT 자료](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10382) · [관측 발췌 원본](https://t-data.seoul.go.kr/dataprovide/download.do?id=16370)

두 접근로의 초기 적색과 6개 전환을 2,100틱 동안 재현했습니다. 창전과 광흥창의 녹색은 재생 시작 후 각각 9.40초와 48.80초에 들어왔습니다. 액터 상태 3,808회 재조회가 모두 설정 시각과 일치했습니다. 기준 차량은 두 정지선 앞 4.10m와 4.11m에서 각각 1초간 정지한 뒤 11.05초, 50.45초에 녹색으로 통과했습니다. 동일한 경로의 인위 신호 실험 47.35초에서 과거 신호 재생 62.10초로 통과 시간이 14.75초 늘었습니다. 차량은 165.57m를 이동했고 차로 밖 몸체는 0/1,242틱, 접촉과 적색 통과는 각각 0회였습니다.

이 재생은 두 동쪽 직진 접근로의 관측 시간대를 대상으로 했습니다. 다른 진입 방향, 회전, 보행 등화는 재생 범위 밖으로 두었습니다. [독막로 재생 시간표](../data/mapo-signal-tests/dongmak-2026-12-02-replay.json)

## 마포구 35개 교차로의 공개 직진 신호 확장

기존 신호가 없는 공개 교차로 후보 43곳을 원본 도로 696개와 교차로 연결 421개를 보존한 시험 지도로 추출했습니다. 운행 방향 변화가 30° 이내인 원본 차로 연결 180개를 골라 서울시 차로 노드 및 신호그룹과 비교했습니다. 차로 중심과 노드 사이 최대 거리 6m, 진행 방향 차이 최대 25°를 적용했습니다. 35곳에서 서로 다른 직진 그룹을 두 개 이상 확인했습니다. 선택한 99개 그룹 가운데 28개는 원본 차로 두 개 이상에 연결합니다. [서울시 C-ITS 교차로](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10144) · [차로](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10145) · [신호 연결](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10146) · [차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

| CARLA 0.9.15 시험 조건 | 네이티브 등화 | 제어 교차로 | 확인한 차로 연결 | 개별 적·녹·황 전환 읽기 |
| --- | ---: | ---: | ---: | ---: |
| 원본 기하형상 | 0 | 0 | 0 | — |
| 공개 신호 초기판 | 99 | 35 | 130 / 134 | 차로 연결 확인 후 중단 |
| 두 신호의 정지 위치를 1mm 앞당긴 수정판 | 99 | 35 | 134 / 134 | 99 / 99씩 총 297 / 297 |

두 접근로의 신호가 도로 끝에 거의 붙어 있었고, 네이티브 차로 조회 과정에서 신호의 `s` 값이 단정밀도로 변환되며 해당 구간 끝을 수 µm 넘었습니다. 신호 두 개의 `s`를 각각 1mm 앞당겨 차로 연결 네 개를 복원했습니다. 변경한 숫자를 되돌리면 수정 전 시험 지도와 바이트 단위로 일치합니다. 상태 시험에서는 초기 목록과 틱 진행 후 목록을 확인하고, 차량 없이 각 등화의 적·녹·황 상태를 개별적으로 설정해 다시 읽었습니다. [CARLA 0.9.15 신호 차로 조회](https://github.com/carla-simulator/carla/blob/0.9.15/LibCarla/source/carla/client/TrafficLight.cpp#L81) · [실험별 수치와 해시](../data/mapo-signal-tests/mapo-cits-supplement-verification.json)

구 전체의 별도 압축 OpenDRIVE에서 도로 47,347개와 교차로 5,113개를 유지하면서 신호는 926→1,025개, 제어기 및 교차로와 제어기의 연결은 각각 128→163개로 늘었습니다. 끊긴 신호·제어기 참조는 0개입니다. 보강 요소를 제거한 결과를 원본 XML 요소 전체와 대조했습니다. 구 전체는 XML 구조와 연결을 검증했고, CARLA 신호 액터와 색 전환은 도로 696개로 구성한 격리 지도에서 검증했습니다. 신호등의 실제 크기와 도로 위 설치 위치는 별도 현장 실측이 필요하며, 시험 지도에는 CARLA의 모의 치수와 배치를 사용했습니다. [구 전체 3D 월드와 라이선스](mapo-district.md)

후보 43곳 중 남은 8곳은 조건을 만족한 직진 신호그룹이 한 개씩이었습니다. 월드컵파크9단지입구의 두 번째 그룹은 진입 방향 차이 27.21°와 출구 첫 노드 편차 9.35m가 관측됐고, 월드컵파크11단지의 두 번째 그룹은 진입 첫 노드가 차로 중심에서 6.29m 떨어져 있었습니다. 다른 여섯 곳은 추가 직진 그룹과 대응하는 노드를 현재 접근로 안에서 찾지 못했습니다. 이 지점들을 보강하려면 공개 출구 차로와 회전 연결 또는 현장 정지선 위치까지 대조해야 합니다. [서울시 C-ITS 차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

서울시가 공개한 차량 신호 방향 코드로 35곳의 99개 직진 신호에 대응하는 SPaT 열을 대조했습니다. 첫 차로 노드 방위에서 계산한 열과 68개가 일치했고, 17개는 기존 방위만으로 열이 정해지지 않았으며, 14개는 그 추정 열과 공식 코드의 열이 달랐습니다. 중동교–상암MBC 경로의 여섯 신호는 모두 공식 그룹 60으로 남동쪽 직진입니다. 이 감사는 신호를 읽을 열을 지정하는 데 사용합니다. 각 날짜의 실제 관측 범위는 별도로 점검합니다. [서울시 방향 코드 설명](https://t-data.seoul.go.kr/dataprovide/download.do?id=10000) · [99개 신호 방향 대조 기록](../data/mapo-signal-tests/mapo-spat-direction-code-audit.json)

아래 지도는 서울시 공개 지점 148곳을 보여줍니다. 주황은 기존 모델과 일대일로 대응하는 21곳, 녹색은 새로 신호를 연결한 35곳, 작은 점은 그 외 92곳입니다. 짙은 선은 앞 절에서 기준 차량으로 실측한 주행 경로입니다. 경계 출처는 © OpenStreetMap contributors, 교차로 출처는 서울시 T-DATA입니다.

![마포구의 공개 신호 위치 148곳과 기준 차량 실측 경로](media/mapo-public-signal-coverage.png)

### 새 신호를 잇는 1.5km 이하 경로

새 신호 35곳의 원본 차로 연결을 검색했습니다. 네이티브에서 확인한 신호 연결 134개에 대응하는 공개 직진 연결 137개를 사용했고, 각 방향별 출발지와 목적지에서 해당 연결을 실제로 통과하는 최단 경로를 셌습니다. 길이 1.5km 이하인 경로 411개 중 221개는 새 신호 세 곳 이상을 지나며, 최대 여섯 곳까지 이어집니다. 이전 21곳의 120개 경로는 동일하게 재현됐습니다. 길이는 첫 접근로의 끝 이후부터 마지막 교차로의 출구 도로 끝까지입니다. [경로 연결 감사 코드](../scripts/seoul/audit-mapo-seoul-cits.py)

가장 짧은 6신호 경로는 중동교, 수색역서측, 중소기업DMC타워, 성암삼거리, 상암SBS, 상암MBC를 잇는 1,257.8m 구간입니다. 별도 OpenDRIVE에 도로 135개, 교차로 12곳, 연결 82개와 신호 12개를 유지했습니다. CARLA 0.9.15 오프라인 지도 API에서 경로의 연속 차로 전환 24개와 예정된 신호 접근로 6곳을 확인했습니다. 도로 이음매 사이 최대 틈은 2.04mm였습니다. [시험 경로와 API 결과](../data/mapo-signal-tests/joongdong-sangam-six-signals.json)

이 지도에서 목표 속도 14km/h의 BasicAgent로 여섯 정지선의 적색 정차와 녹색 통과를 확인했습니다. 12개 신호 액터의 ID·그룹·차로가 일치했고 초기 적색과 이후 여섯 녹색 전환에서 84회 상태 조회가 일치했습니다. 여섯 정지선의 앞 범퍼 여유는 4.05–4.16m였습니다. 경로 주행 거리 1,260.17m, 소요 시간 340.30초이며 차체 이탈 0/6,800틱, 접촉 0회, 적색 통과 0회, 최대 차로 중심 편차 0.033m였습니다. 이 실험에서는 적색 정차를 확인한 뒤 녹색으로 바꾸었습니다. [실제 기준 차량 검증 기록](../data/mapo-signal-tests/joongdong-sangam-six-signals-runtime.json)

![중동교부터 상암MBC까지의 원본 차로 중심과 CARLA 기준 차량 주행 경로](media/mapo-joongdong-sangam-six-signals.png)

### 여섯 직진 신호의 과거 관측 가능 범위

서울시 합성 SPaT 원본 `signalPhaseTimeFusion_20261202.zip` 전체 1,062,644,720바이트와 CSV 38,470,153행의 CRC를 확인했습니다. 2026년 12월 2일 08:00–08:16 KST에 여섯 교차로의 직진 방향에서 관측한 적·황·녹 상태는 3,836건입니다. 중동교와 상암MBC의 동쪽 직진 필드는 각각 660건과 601건에서 비어 있었습니다. 두 교차로는 정지선에 가까운 공개 차로 노드의 방위와 네이티브 접근 방향이 남동쪽에 일치했고, 남동쪽 직진 필드는 세 상태를 제공했습니다. [서울시 합성 SPaT 자료](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10382) · [공식 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16370) · [방위와 관측 창 검증](../data/mapo-signal-tests/joongdong-sangam-six-signals-spat-coverage.json)

여섯 접근로에서 연속 관측 간격이 2.2초를 넘지 않는 최장 공통 창은 08:13:00.414–08:14:59.230 KST의 118.816초입니다. 통제 주행은 340.30초가 걸렸으므로 이 시간대에는 전체 역사 재생에 필요한 관측 길이가 확보되지 않았습니다. 전체 역사 재생에는 여섯 방향을 연속으로 관측한 더 긴 시간대가 필요합니다.

합성 SPaT의 검색 범위를 하루 전체로 넓혔습니다. 12월 2일 여섯 접근로의 관측 91,617건에서 최장 공통 창은 08:53:00.417–08:54:59.432 KST의 119.015초였습니다. 상암MBC의 3,203건은 전송과 등록 타임스탬프가 1초 넘게 달라 연속 신호 상태 근거에서 제외했습니다. 12월 1일 공개 원본의 26,657건에서는 최장 공통 창이 58.577초였습니다. 두 날짜 모두 340.30초의 통제 주행을 뒷받침할 길이의 공통 창은 없었습니다. [두 날짜의 압축 원본 해시와 공통 구간](../data/mapo-signal-tests/joongdong-sangam-combined-spat-days.json) · [12월 1일 공식 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16360) · [12월 2일 공식 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16370)

서울시의 12월 2일 신호 상태 원본에서도 같은 방향을 확인했습니다. 공개 ZIP 1,261,279,252바이트와 CSV 74,226,516행의 CRC를 검사했습니다. 여섯 교차로의 179,580개 관측 시각에서 유효한 연속 공통 창은 238.638초까지 늘었습니다. 두 제품에 같은 전송 시각과 장비 ID로 기록된 유효 관측 88,414건의 상태가 모두 일치했습니다. 신호 상태 원본이 이날 합성본의 유효 관측을 모두 포함했고, 두 제품을 합친 최장 공통 창도 238.638초였습니다. [서울시 신호 상태 원본 목록](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10384) · [12월 2일 신호 상태 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16371) · [원본과 합성본의 교집합 검증](../data/mapo-signal-tests/joongdong-sangam-signal-only-20261202-coverage.json)

12월 1일의 신호 상태 ZIP 1,255,659,055바이트와 CSV 73,994,569행도 CRC를 확인했습니다. 180,224개 관측 시각을 검토한 결과, 최장 공통 창은 합성본 58.577초에서 신호 상태 원본 179.109초로 늘었습니다. 여섯 교차로 가운데 하나를 제외해 진단한 결과, 12월 1일 09:07–09:14 KST에는 상암SBS의 약 61초짜리 공백 두 곳이 419.130초의 공통 관측을 끊었습니다. 12월 2일 08:49–08:56 KST에는 수색역 서측의 약 61초짜리 공백 두 곳이 418.872초의 공통 관측을 끊었습니다. 전체 여섯 신호 재생에는 해당 시각을 포함하는 연속 관측 자료가 필요합니다. [12월 1일 신호 상태 ZIP](https://t-data.seoul.go.kr/dataprovide/download.do?id=16361) · [날짜별 신호 공백 검증](../data/mapo-signal-tests/joongdong-sangam-signal-only-20261201-coverage.json)

### 중동교–성암삼거리 네 신호 과거 주행

2026년 12월 2일 08:53:01 KST부터 중동교, 수색역 서측, 중소기업DMC타워, 성암삼거리의 실제 남동쪽 직진 신호를 227초간 재생했습니다. CARLA 0.9.15에서 초기 상태 4개와 전환 28개, 신호 상태 조회 3,072회가 공식 관측 일정과 일치했습니다. 네 교차로의 차로 전환 20곳을 원본 지도에서 확인했고 최대 이음매 틈은 2.04mm였습니다. [실제 과거 신호 주행 기록](../data/mapo-signal-tests/joongdong-sangam-four-signals-historical-runtime.json)

동일한 기준 차량이 수색역 서측 적색에 범퍼 여유 4.16m로 정차했습니다. 네 곳을 각각 5.00초, 54.30초, 106.65초, 198.75초에 녹색으로 통과했습니다. 761.57m를 208.10초에 주행했고 차체 이탈 0/4,162틱, 접촉 0회, 적색 통과 0회였습니다. 최대 차로 중심 편차는 0.032m였습니다.

![서울시 관측의 네 신호 상태와 CARLA 기준 차량 정차·통과 시각](media/mapo-four-signal-historical-timeline.png)

## 재현 자료

| 도구 | 입력과 결과 |
| --- | --- |
| [`audit-mapo-seoul-cits.py`](../scripts/seoul/audit-mapo-seoul-cits.py) | 경계, OpenDRIVE 및 시 CSV에서 차로 연결·교차로 후보 산출 |
| [`extract-mapo-signal-fixture.py`](../scripts/seoul/extract-mapo-signal-fixture.py) | `--controller`를 반복해 OpenDRIVE XML 또는 압축 XML에서 교차로·신호·차로를 작은 시험 지도로 추출 |
| [`smoke-mapo-linked-signals.py`](../scripts/seoul/smoke-mapo-linked-signals.py) | 고유 신호와 차로 연결, 적색 정지, 실제 차량 이동 검증 |
| [`audit-mapo-cits-approaches.py`](../scripts/seoul/audit-mapo-cits-approaches.py) | 공개 차로 노드와 직진 신호그룹의 위치 대응 |
| [`audit-mapo-cits-lane-coverage.py`](../scripts/seoul/audit-mapo-cits-lane-coverage.py) | 등록 차로 중심점과 모델의 접근로 차로 수 비교 |
| [`audit-mapo-spat-direction-codes.py`](../scripts/seoul/audit-mapo-spat-direction-codes.py) | 공식 직진 신호그룹 방향 코드와 첫 차로 노드에서 추정한 SPaT 열 비교 |
| [`stage-mapo-cits-two-lane-link.py`](../scripts/seoul/stage-mapo-cits-two-lane-link.py) 및 [`smoke-mapo-two-lanes.py`](../scripts/seoul/smoke-mapo-two-lanes.py) | 서울시 연결을 반영한 인접 직진 차로 생성 및 두 대의 기준 차량 차체 검사 |
| [`stage-mapo-cits-signal-overlay.py`](../scripts/seoul/stage-mapo-cits-signal-overlay.py) | 확인된 직진 그룹을 원본 지형과 분리된 시험용 OpenDRIVE에 추가 |
| [`stage-mapo-cits-straight-anchors.py`](../scripts/seoul/stage-mapo-cits-straight-anchors.py) | 후보 43곳의 원본 도로에서 직진 차로 연결을 추출 |
| [`repair-mapo-signal-station-rounding.py`](../scripts/seoul/repair-mapo-signal-station-rounding.py) | 네이티브 차로 연결이 빠진 도로 끝 신호를 검증하고 수정 |
| [`export-mapo-cits-district-layer.py`](../scripts/seoul/export-mapo-cits-district-layer.py) 및 [`smoke-mapo-junction.py`](../scripts/seoul/smoke-mapo-junction.py) | 구 전체 파생본의 원본 요소 보존과 격리 지도의 신호 상태·차로 연결을 각각 검증 |
| [`extract-seoul-spat-samples.py`](../scripts/seoul/extract-seoul-spat-samples.py) 및 [`analyze-mapo-spat-phases.py`](../scripts/seoul/analyze-mapo-spat-phases.py) | 공식 ZIP 전체 길이와 CRC를 스트리밍으로 검증. `--column`으로 필요한 열을 선택하고 `.csv.gz`로 압축해 추출한 뒤 상태 지속 시간을 계산 |
| [`audit-mapo-spat-shared-windows.py`](../scripts/seoul/audit-mapo-spat-shared-windows.py) | 각 직진 방향의 연속 관측 창을 교차해 전체 경로의 관측 범위와 가능한 출발 시각을 오프라인으로 계산 |
| [`merge-mapo-spat-archives.py`](../scripts/seoul/merge-mapo-spat-archives.py) | 같은 날짜와 장비의 정확한 전송 시각을 대조해 두 공식 제품의 고유 관측을 합침 |
| [`smoke-mapo-signal-vision.py`](../scripts/seoul/smoke-mapo-signal-vision.py) 및 [`audit-mapo-signal-exposures.py`](../scripts/seoul/audit-mapo-signal-exposures.py) | 네이티브 발광부의 동기 카메라와 램프별 광점 비교 |
| [`audit-mapo-signal-resampling.py`](../scripts/seoul/audit-mapo-signal-resampling.py) | 같은 수동 노출 영상에서 해상도별 색상과 발광 위치 분리 검증 |
| [`compile-mapo-spat-replay.py`](../scripts/seoul/compile-mapo-spat-replay.py) 및 [`smoke-mapo-spat-replay.py`](../scripts/seoul/smoke-mapo-spat-replay.py) | 관측 간격을 검사하고 실제 시간 순서대로 두 접근로의 네이티브 신호를 검증 |

공개한 도로·차로 데이터의 출처는 © OpenStreetMap contributors이며, C-ITS 자료와 관측 시간표의 출처는 서울시 T-DATA입니다. [OpenStreetMap 저작권 및 ODbL](https://www.openstreetmap.org/copyright) · [서울시 T-DATA](https://t-data.seoul.go.kr/)

검증 ZIP에는 사용한 OpenDRIVE, 기준 경로, 원본 신호 연결과 측정 기록, 파일별 SHA-256을 함께 넣었습니다. 마포구 구역 자료와 Unreal 반입 범위는 별도로 문서화했습니다. [마포구 3D 빌드 및 자료 출처](mapo-district.md)
