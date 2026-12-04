# 차량 환경과 수동 주행 기록

수동 운전자와 자율주행 정책 모두 같은 CARLA 환경에 정규화된 조향·엑셀·브레이크를 전달한다. 환경이 차량 물리와 등화를 적용한 뒤 한 틱을 전진시켜 다음 카메라 관측, 조향각, 적용된 회생 감속과 사건 정보를 돌려준다. 전기차 구성은 선택 사항이다. 모터 출력, 충전 한계와 배터리 온도를 계산하며 외기·노면·속도·제동에 따른 타이어와 브레이크 디스크 온도를 반영한다. 타이어와 디스크는 각각 하나의 대표 온도를 사용한다.

## 조작을 학습 데이터로 수집

`python -m seoul_driving_env.manual --carla-port 2000 --output out/manual-01`은 수동 조작을 같은 환경에 적용한다. 녹화 파일은 다음 정보를 저장한다.

| 정보 | 배열 |
| --- | --- |
| 조향·엑셀·브레이크 명령 | `demonstrated_actions` |
| 동일 틱의 외부 카메라 8대 프레임과 순서 | `rgb`, `camera_names`, `ticks` |
| 차량과 시뮬레이션 상태 | `simulated_frame`, `dt_s`, `nav`, `measured_speed_mps`, `steering_angle_deg`, `regenerative_decel_mps2` |
| 배터리·열·토크 등 전기차 상태 | `electric_state`, `electric_state_fields` |

`ticks`는 카메라 묶음과 같은 시점의 행동·상태 행을 가리킨다. 해당 행의 조작은 저장된 관측을 받은 직후 적용된다. 카메라가 없는 틱의 조작·상태도 저장한다. 모델의 모방학습에서는 이 관측과 행동을 짝지어 사용한다. 현재 모델의 `--imitation` 초기화는 조향 명령을 사용하며, 엑셀과 브레이크 명령도 녹화 파일에서 이용할 수 있다.

## 물리 검증

`python -m seoul_driving_env.benchmark_electric out/electric-check`는 CARLA 서버 없이 같은 23m/s에서 저온, 정상 온도, 과열 조건을 비교한다. 순정 수치 모델의 정지 거리는 각각 31.94m, 26.99m, 45.36m였다. CARLA 통합 테스트와 반복 주행 결과는 별도 실험 기록에 남긴다.
