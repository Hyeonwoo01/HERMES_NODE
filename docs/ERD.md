# 데이터 구조 (ERD)

프로그램이 다루는 데이터와 그 관계를 정리한 문서입니다. **디스크에 저장하는 표는 감사 기록 `audit_events` 하나뿐**입니다.
환자 정보와 병원 목록은 서버 메모리에만 두고 표로 저장하지 않습니다.

| 데이터 | 두는 곳 | 사라지는 때 | 절 |
|---|---|---|---|
| 감사 기록 | SQLite 파일. `AUDIT_DB_PATH`를 설정하지 않은 공개 데모는 서버 메모리 | 파일은 계속 남음. 메모리는 창을 닫고 몇 분 안에 사라짐 | 1 |
| 환자, 병원, 추천 결과 | 서버 메모리, 브라우저 세션마다 따로 | 로그아웃하면 바로, 창을 닫으면 몇 분 안에 | 2 |
| 계정 | 배포 환경의 Secrets | 관리자가 지울 때 | 3 |
| 공개 데이터 실험의 스냅샷 | GitHub Actions 아티팩트 (`.json.gz`) | 60일 뒤 | 4 |

그림에서 `PK`는 한 건을 구별하는 값, `FK`는 다른 상자를 가리키는 값입니다.

## 1. 감사 기록

### 1.1 저장하는 표

```mermaid
erDiagram
    audit_events {
        INTEGER seq PK "1부터 1씩 증가"
        REAL t "기록 시각 (유닉스 초)"
        TEXT case_id "환자 번호. 로그인처럼 환자와 무관하면 -"
        TEXT event "이벤트 종류"
        TEXT payload "이벤트 전체 (JSON)"
        TEXT prev_hash "앞 행의 hash. 첫 행은 0이 64개"
        TEXT hash "SHA-256(prev_hash + payload)"
    }
```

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

```mermaid
erDiagram
    case_opened ||--o{ recommendation : "추천이 바뀔 때마다"
    recommendation ||--o{ options : "최대 3곳"
    recommendation ||--o{ select_override_escalation : "보고 결정"
    recommendation ||--o{ designation_request : "요청 자료를 만들 때"
    select_override_escalation ||--o| contact_outcome : "통화 결과"

    case_opened {
        text mode "추천 방식"
        text user "확인한 사람"
        text study_participant "평가 때만"
        text study_scenario "평가 때만"
    }
    recommendation {
        text mode
        text pathway "의심 질환"
        int ktas "중증도"
        bool escalate "의료지도 확인 필요"
        list safety_flags "켜진 안전 규칙"
        float latency_ms "계산 시간"
    }
    options {
        int rank
        text hospital FK
        float cost "비용 점수"
        float accept_score "수용 점수 (미검증)"
        text confidence "high, moderate, low"
    }
    select_override_escalation {
        text hospital FK "의료지도면 없음"
        int recommended_rank "추천 순위"
        text override_reason "고른 이유"
        text mode
        text user
    }
    contact_outcome {
        text hospital FK
        bool accepted "받기로 했는지"
        text reason "거절 이유"
        int recommended_rank
    }
    designation_request {
        text reason "요청 사유"
        list candidates "후보 병원 번호"
        text user
    }
```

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

```mermaid
erDiagram
    IntakeResult ||--|{ ExtractedField : "항목 11개"
    IntakeResult |o--o| CaseRecord : "의료진이 확인하면"
    Origin ||--o{ CaseRecord : "보내는 병원"
    Pathway ||--o{ CaseRecord : "의심 질환"
    Pathway }o--|{ Capability : "꼭 필요한 역량"

    IntakeResult {
        str note "의뢰 메모 원문"
        list red_flags "위험 신호"
        list notes "부정, 과거력처럼 확인할 문맥"
        str source "읽은 방식 (규칙, LLM)"
    }
    ExtractedField {
        str name PK "항목 이름"
        any value "제안 값. 모르면 비움"
        str status "extracted, missing, invalid"
        float confidence "0에서 1"
        str evidence "근거 원문"
        tuple span "원문에서의 위치"
        str message "비워 둔 이유"
    }
    CaseRecord {
        str case_id PK
        str origin_id FK
        str pathway FK
        int age
        str sex "male, female"
        int ktas "1에서 5"
        float onset_min "확인할 때 발병 후 지난 분"
        int sbp "수축기 혈압"
        int hr "맥박"
        int spo2 "산소포화도"
        int dbp "이완기 혈압 (선택)"
        int rr "호흡수 (선택)"
        int gcs "의식 (선택)"
        list red_flags
        str note
        str confirmed_by "확인한 사람"
        datetime confirmed_at "확인한 시각"
    }
    Origin {
        str id PK
        str name
        float x "km 좌표"
        float y
    }
    Pathway {
        str key PK "stroke 등 7개"
        str label
        set required "필요한 역량"
        tuple keywords "메모에서 찾는 표현"
    }
    Capability {
        str key PK "CTA, NICU 등 16개"
        str label
    }
```

메모 없이 직접 입력하면 `IntakeResult` 없이 `CaseRecord`를 만듭니다. 어느 쪽이든 `build_case()`가 값의 범위를 다시 검사합니다.

### 2.2 추천

```mermaid
erDiagram
    Recommendation ||--o{ RankedOption : "상위 3곳"
    Recommendation ||--o{ Excluded : "제외한 병원"
    Hospital ||--o{ RankedOption : "후보"
    Hospital ||--o{ Excluded : "제외"
    RankedOption ||--|| Readiness : "수용 점수"

    Hospital {
        str id PK "H1에서 H8, 또는 hpid"
        str name
        str tier "기관 등급"
        float x "km 좌표"
        float y
        set capabilities "있는 역량"
        set unverified "보고하지 않은 역량"
        int beds_available "가용 병상"
        float hist_accept_rate "과거 수용률"
        float load "부하, 0에서 1"
        float confirm_delay_min "전원 데스크 응답 (분)"
        float feed_age_min "갱신 뒤 지난 분"
        str updated_at "제공 기관의 갱신 시각"
        str source "값의 출처"
        tuple assumed "가정값 목록"
        dict notes "질환별 근거 문구"
    }
    Recommendation {
        CaseRecord case FK
        bool escalate
        str escalation_reason
        str why_top "1순위인 이유"
        list safety_flags
        str model_version
        float latency_ms
    }
    RankedOption {
        int rank PK
        Hospital hospital FK
        float travel_min "이동 시간"
        dict terms "항목별 비용 5개"
        float cost "비용 합"
        float expected_time_min "승인과 이송 예상"
        str reason
        list warnings
    }
    Readiness {
        float accept_prob "수용 점수 (미검증)"
        float low
        float high
        float uncertainty
        str confidence "high, moderate, low"
        bool stale "15분 넘게 지남"
        float freshness_weight
    }
    Excluded {
        Hospital hospital FK
        str reason
    }
```

### 2.3 결과와 여러 환자 배정

```mermaid
erDiagram
    CaseRecord ||--o{ Recommendation : "거절될 때마다 다시 계산"
    CaseRecord ||--o| Transfer : "전원 결과"
    CaseRecord ||--o{ Assignment : "여러 환자 배정"
    Hospital |o--o{ Transfer : "받은 병원"
    Hospital |o--o{ Assignment : "배정한 병원"

    Transfer {
        str case_id PK
        str origin FK
        str hospital FK "의료지도면 없음"
        str status "수용, 에스컬레이션"
    }
    Assignment {
        CaseRecord case FK
        Hospital hospital FK "의료지도면 없음"
        float cost
        float weighted_cost "중증도를 곱한 비용"
        int individual_rank "혼자일 때 순위"
        float travel_min
        float accept_prob
    }
```

- 병원의 `capabilities`와 `unverified`에는 2.1의 `Capability` 키가 들어갑니다. 필요한 역량이 두 곳에 모두 없으면 후보에서 뺍니다.
- `Transfer`는 클래스가 아니라 지역 상황판의 전원 기록에 쓰는 한 줄(dict)입니다.
- 공공데이터를 불러오면 `Hospital`과 `Origin`만 실제 응급의료기관으로 바뀌고, 나머지 구조는 같습니다.

## 3. 계정

`[auth.users.<아이디>]`에 넣은 값입니다. 역할별로 할 수 있는 일은 [기술 명세서](TECH_SPEC.md#7-계정과-권한)에 있습니다.

```mermaid
erDiagram
    users }o--|| roles : "역할 하나"
    roles ||--|{ permissions : "할 수 있는 일"
    users {
        text username PK "로그인 아이디"
        text name "화면에 보이는 이름"
        text role FK
        text password_hash "PBKDF2-SHA256, 60만 번"
    }
    roles {
        text role PK "viewer, coordinator, supervisor"
        text label "조회 전용, 전원 담당, 감독자"
    }
    permissions {
        text permission PK "confirm_case 등 8개"
    }
```

## 4. 공개 데이터 실험의 스냅샷

[공개 데이터 실험](STUDY_PUBLIC_PROXY.md)에서 30분마다 받은 공공데이터를 파일 하나에 담은 것입니다. 병원 공개 정보만 있고
환자 정보는 없습니다.

```mermaid
erDiagram
    snapshot ||--|{ hospitals : "응급의료기관"
    snapshot ||--|{ origins : "출발지 3곳"
    snapshot ||--o{ messages : "병원이 올린 안내"
    hospitals ||--o{ messages : "hpid"

    snapshot {
        text t PK "받은 시각 (ISO 8601)"
        list notes "불러오며 남긴 메모"
    }
    hospitals {
        text id PK "기관 코드 hpid"
        text name
        text tier
        float x
        float y
        list capabilities
        list unverified
        int beds
        float load
        float feed_age_min
        text region "시도"
    }
    origins {
        text id PK "ANSEONG, SEOUL, CHEONGJU"
        text name
        float x
        float y
    }
    messages {
        text hpid FK
        text symTypCod "안내 종류 코드"
        text symBlkSttDtm "시작 시각"
        text symBlkEndDtm "끝 시각"
        text sym_etc "그 밖의 sym 항목"
    }
```

코드: [`proxy_study.py`](../synapse_h/proxy_study.py)

## 5. 번호 규칙

| 번호 | 규칙 |
|---|---|
| 환자 `case_id` | 웹 앱은 `A-1061`, 모바일 앱은 `M-2001`부터. 이름이나 등록번호와 연결되지 않는 가명 번호 |
| 병원 `id` | 가상 지역은 `H1`–`H8`, 공공데이터는 기관 코드 `hpid` |
| 보내는 병원 `id` | 가상 지역은 `O1`–`O3`, 공공데이터는 `hpid` |
