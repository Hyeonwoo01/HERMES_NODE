# 데이터 구조 (ERD)

프로그램이 다루는 데이터와 그 관계를 정리한 문서입니다. **디스크에 저장하는 표는 감사 기록 `audit_events` 하나뿐**입니다.
환자 정보와 병원 목록은 서버 메모리에만 두고 표로 저장하지 않습니다.

| 데이터 | 두는 곳 | 사라지는 때 | 절 |
|---|---|---|---|
| 감사 기록 | SQLite 파일. `AUDIT_DB_PATH`를 설정하지 않은 공개 데모는 서버 메모리 | 파일은 계속 남음. 메모리는 창을 닫고 몇 분 안에 사라짐 | 1 |
| 환자, 병원, 추천 결과 | 서버 메모리, 브라우저 세션마다 따로 | 로그아웃하면 바로, 창을 닫으면 몇 분 안에 | 2 |
| 계정 | 배포 환경의 Secrets | 관리자가 지울 때 | 3 |
| 공개 데이터 실험의 스냅샷 | GitHub Actions 아티팩트 (`.json.gz`) | 60일 뒤 | 4 |

그림에서 `PK`는 한 건을 구별하는 값, `FK`는 다른 상자를 가리키는 값입니다. 그림을 누르면 크게 볼 수 있고,
원본은 [images/diagrams](images/diagrams)에 Mermaid 파일로 있습니다.

## 1. 감사 기록

### 1.1 저장하는 표

<img src="images/diagrams/erd-1-audit-events.png" width="600" alt="감사 기록을 저장하는 표 audit_events의 열 7개">

- 모든 열은 비워 둘 수 없습니다. `t`, `case_id`, `event`는 `payload`에도 있는 값이고, 표를 바로 조회할 수 있게 열로도 둡니다.
- 트리거 세 개가 고치기(`audit_no_update`), 지우기(`audit_no_delete`), 덮어쓰기(`audit_no_replace`)를 막습니다.
- 앱 밖에서 파일을 고치면 해시나 열 값이 `payload`와 맞지 않습니다. 감사 기록 화면과 점검 홈을 열 때마다 검사해서 달라진
  행을 알려 줍니다. 다만 맨 끝의 행을 통째로 지운 경우는 찾지 못합니다.
- 번호와 해시는 한 트랜잭션 안에서 정하므로, 여러 사람이 동시에 써도 번호가 겹치지 않습니다.

코드: [`audit_store.py`](../synapse_h/audit_store.py)

### 1.2 이벤트에 담는 내용

`payload` 안의 구조입니다. 한 환자의 이벤트는 모두 같은 `case_id`로 이어지고, 일이 일어난 순서대로 쌓입니다. 모든 이벤트는
`seq`, `t`, `timestamp`(UTC), `environment`, `case_id`, `event`, `model_version`을 함께 가지며, 그림에는 이벤트마다
다른 항목만 적었습니다.

<img src="images/diagrams/erd-2-event-payloads.png" width="900" alt="이벤트마다 payload에 담는 항목. 환자 확인, 추천, 선택, 통화 결과, 상황실 지정 요청 순서로 이어짐">

| `event` 값 | 남는 때 |
|---|---|
| `case_opened` | 의료진이 환자 정보를 확인했을 때. 고쳐서 다시 확인하면 한 번 더 남음. `mode`는 `visible`, `shadow`, 모바일 앱의 `synthetic-demo` 가운데 하나 |
| `recommendation` | 추천 목록을 화면에 보여 줬을 때 |
| `select`, `override` | 1순위 병원을 고르면 `select`, 다른 병원을 고르면 `override`이고 이유가 함께 남음 |
| `escalation` | 의료지도에 연락하기로 했을 때 |
| `contact_outcome` | 통화 결과를 눌렀을 때 |
| `designation_request` | 상황실 지정 요청 자료를 만들었을 때 |
| `login`, `logout` | 계정을 쓰는 배포에서 로그인하거나 로그아웃했을 때. `case_id`는 `-`이고 `user`와 (로그인만) `role`이 남음 |

**의뢰 메모, 나이, 성별, 활력징후는 기록에 넣지 않습니다.** 환자에 관한 값은 의심 질환과 중증도만 남습니다. 다만
'추천 과정 자세히' 화면의 오버라이드 사유는 사람이 직접 쓰는 칸이라, 적은 글이 그대로 남습니다.

코드: [`audit.py`](../synapse_h/audit.py)

## 2. 메모리에서 다루는 모델

[`models.py`](../synapse_h/models.py)와 [`intake.py`](../synapse_h/intake.py)의 dataclass입니다. 두 앱이 같은 모델을 씁니다.

### 2.1 메모에서 환자까지

<img src="images/diagrams/erd-3-note-to-case.png" width="900" alt="의뢰 메모에서 읽은 항목을 의료진이 확인하면 환자 기록이 되는 관계">

메모 없이 직접 입력하면 `IntakeResult` 없이 `CaseRecord`를 만듭니다. 어느 쪽이든 `build_case()`가 값의 범위를 다시 검사합니다.

### 2.2 추천

<img src="images/diagrams/erd-4-recommendation.png" width="760" alt="추천 하나에 상위 3곳과 제외한 병원, 병원별 수용 점수가 이어지는 관계">

### 2.3 결과와 여러 환자 배정

<img src="images/diagrams/erd-5-transfer-allocation.png" width="860" alt="환자와 병원에서 전원 기록과 여러 환자 배정 결과가 나오는 관계">

- 병원의 `capabilities`와 `unverified`에는 2.1의 `Capability` 키가 들어갑니다. 필요한 역량이 두 곳에 모두 없으면 후보에서 뺍니다.
- `Transfer`는 클래스가 아니라 지역 상황판의 전원 기록에 쓰는 한 줄(dict)입니다.
- 공공데이터를 불러오면 `Hospital`과 `Origin`만 실제 응급의료기관으로 바뀌고, 나머지 구조는 같습니다.

## 3. 계정

`[auth.users.<아이디>]`에 넣은 값입니다. 역할별로 할 수 있는 일은 [기술 명세서](TECH_SPEC.md#7-계정과-권한)에 있습니다.

<img src="images/diagrams/erd-6-accounts.png" width="460" alt="계정 하나에 역할 하나, 역할마다 권한 여러 개가 이어지는 관계">

## 4. 공개 데이터 실험의 스냅샷

[공개 데이터 실험](STUDY_PUBLIC_PROXY.md)에서 30분마다 받은 공공데이터를 파일 하나에 담은 것입니다. 병원 공개 정보만 있고
환자 정보는 없습니다.

<img src="images/diagrams/erd-7-study-snapshot.png" width="800" alt="스냅샷 하나에 병원, 출발지, 병원이 올린 안내가 들어 있는 구조">

코드: [`proxy_study.py`](../synapse_h/proxy_study.py)

## 5. 번호 규칙

| 번호 | 규칙 |
|---|---|
| 환자 `case_id` | 웹 앱은 `A-1061`, 모바일 앱은 `M-2001`부터. 이름이나 등록번호와 연결되지 않는 가명 번호 |
| 병원 `id` | 가상 지역은 `H1`–`H8`, 공공데이터는 기관 코드 `hpid` |
| 보내는 병원 `id` | 가상 지역은 `O1`–`O3`, 공공데이터는 `hpid` |
