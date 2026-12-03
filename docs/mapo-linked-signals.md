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

## 상암 디지털미디어시티 공개 신호 추가 검증

공개 교차로 좌표가 가까운 원본 교차로 중 네이티브 신호가 빠진 후보 43곳을 찾았습니다. 후보는 도시 기록의 신호 연결 4개 이상, 모델 중심과 6m 이하, 차순위와 20m 이상 차이, 기존 모델 신호까지 30m 초과를 충족했습니다. 상암 디지털미디어시티 `3600`과 모델 교차로 `2465`는 1.62m 차이였으며, 직진하는 네 개선 후보 접근로에서 서울시 차로 노드가 각각 0.73–2.68m 떨어져 있었습니다. [서울시 C-ITS 교차로 및 좌표](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10144) · [공개 신호 그룹](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10146) · [차로 노드](https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10147)

상암산로와 월드컵북로가 만나는 시험 지도에 C-ITS 직진 그룹 50·60·70·80을 각각 네이티브 조명 액터로 연결했습니다. 별도 OpenDRIVE에서 액터를 추가하고 제거하는 왕복 검사를 수행해 원본 도로와 연결 요소의 동일성을 확인했습니다. 조명의 치수와 도로 위 설치 위치는 시험 지도 규격을 적용했습니다. 현재 모델은 해당 접근로에 방향당 한 차로를 표현합니다.

네이티브 액터 0→4개와 차로 연결 4/4개를 검증했습니다. 서로 직교하는 두 기준 차량을 통과시켰고, 적색 접근 차량은 정지선 앞 4.11m에 정지했습니다. 교차 차량은 8.65초에, 기준 차량은 신호가 녹색으로 바뀐 뒤 16.05초에 통과를 마쳤습니다. 최소 차량 중심 간격은 15.24m였고 접촉, 적색 통과, 차로 밖 몸체는 모두 0회였습니다. 두 차량 각각 320틱의 몸체를 검사했습니다. [상암 직진 접근로 재현 기준](../data/mapo-signal-tests/sangam-dmc-through-approaches.json) · [두 차량 재현 경로](../data/mapo-signal-tests/sangam-dmc-reference-vehicles.json)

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

## 재현 자료

| 도구 | 입력과 결과 |
| --- | --- |
| [`audit-mapo-seoul-cits.py`](../scripts/seoul/audit-mapo-seoul-cits.py) | 경계, OpenDRIVE 및 시 CSV에서 차로 연결·교차로 후보 산출 |
| [`extract-mapo-signal-fixture.py`](../scripts/seoul/extract-mapo-signal-fixture.py) | `--controller`를 반복해 원본 교차로·신호·차로를 작은 시험 지도로 추출 |
| [`smoke-mapo-linked-signals.py`](../scripts/seoul/smoke-mapo-linked-signals.py) | 고유 신호와 차로 연결, 적색 정지, 실제 차량 이동 검증 |
| [`audit-mapo-cits-approaches.py`](../scripts/seoul/audit-mapo-cits-approaches.py) | 공개 차로 노드와 직진 신호그룹의 위치 대응 |
| [`stage-mapo-cits-signal-overlay.py`](../scripts/seoul/stage-mapo-cits-signal-overlay.py) | 확인된 직진 그룹을 원본 지형과 분리된 시험용 OpenDRIVE에 추가 |
| [`extract-seoul-spat-samples.py`](../scripts/seoul/extract-seoul-spat-samples.py) 및 [`analyze-mapo-spat-phases.py`](../scripts/seoul/analyze-mapo-spat-phases.py) | 공개 ZIP 전체 길이와 CRC 검증, 소량 CSV 추출 및 지속 시간 계산 |
| [`compile-mapo-spat-replay.py`](../scripts/seoul/compile-mapo-spat-replay.py) 및 [`smoke-mapo-spat-replay.py`](../scripts/seoul/smoke-mapo-spat-replay.py) | 관측 간격을 검사하고 실제 시간 순서대로 두 접근로의 네이티브 신호를 검증 |

공개한 도로·차로 데이터의 출처는 © OpenStreetMap contributors이며, C-ITS 자료와 관측 시간표의 출처는 서울시 T-DATA입니다. [OpenStreetMap 저작권 및 ODbL](https://www.openstreetmap.org/copyright) · [서울시 T-DATA](https://t-data.seoul.go.kr/)

검증 ZIP에는 사용한 OpenDRIVE, 기준 경로, 원본 신호 연결과 측정 기록, 파일별 SHA-256을 함께 넣었습니다. 마포구 구역 자료와 Unreal 반입 범위는 별도로 문서화했습니다. [마포구 3D 빌드 및 자료 출처](mapo-district.md)
