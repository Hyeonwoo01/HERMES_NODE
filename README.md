# SYNAPSE-H · 응급 전원 의사결정 지원 (합성 데이터 프로토타입)

**병원 간 응급 전원에서 "어느 병원에 먼저 연락할지"를 정리해 주는 사람 감독형 의사결정 지원 프로토타입입니다.**
의뢰 메모를 구조화하고(의료진 확인 필수), 필요한 진료 역량이 있는 병원만 남긴 뒤, 이동 시간·승인 지연·거절 위험·
병원 부하·데이터 불확실성을 함께 고려해 **설명 가능한 상위 3개 후보**를 보여 줍니다. 최종 결정과 연락은 사람이 합니다.

> ⚠️ **데모입니다.** 기본 설정에서는 병원·환자·수용 점수가 모두 가상 예시입니다. 웹 앱 점검 화면의 '병원 목록 (공공데이터)'에서
> 목록을 불러오면 병원 병상·역량은 국립중앙의료원 공공데이터를 쓰지만, 수용률·응답 시간은 가정값이고 수용 점수는 실제
> 데이터로 검증되지 않았습니다.
> 실제 환자 정보를 입력하거나 실제 진료 결정에 사용하지 마세요.

- **Live demo:** [웹 앱](https://hermesnode.streamlit.app/) · [모바일·태블릿 앱](https://synapse-h-mobile.streamlit.app/) — 한동안 접속이 없으면 잠들어 있으니 깨우기 버튼을 누르고 30초쯤 기다리세요
- **사업계획서:** [IYEO 2026 University Division, SYNAPSE-H Business Proposal (Hyeonwoo An)](https://docs.google.com/document/d/1W3od5_7eTV609c6vrIsdqY6yQUMFlZQ2/edit)
- **English:** [summary below](#english-summary)
- **문서:** [프로젝트 요약 (3분)](docs/PROJECT_SUMMARY.md) · [화면 명세서](docs/SCREEN_SPEC.md) · [기술 명세서](docs/TECH_SPEC.md) · [데이터 구조 (ERD)](docs/ERD.md) ·
  [아키텍처·데이터 경계](docs/ARCHITECTURE.md) · [기술 의사결정 기록](docs/DECISIONS.md) · [현장 사용성 검증 계획](docs/VALIDATION_PLAN.md) · [공개 데이터 실험](docs/STUDY_PUBLIC_PROXY.md) · [규제 자가 점검 초안](docs/REGULATORY_ASSESSMENT.md) · [사업계획서 수정 내역](docs/PROPOSAL_REVISIONS.md)

## English summary

**SYNAPSE-H is a human-supervised decision-support prototype for inter-hospital emergency transfers.** When a patient
needs a higher-level hospital, staff usually phone hospitals one by one. SYNAPSE-H suggests *which hospital to call first
and why*; a clinician confirms the data, chooses the hospital and makes the call. It runs on synthetic data by default,
can load the live national emergency-department feed, and is not for clinical use.

- **Intake:** a rule-based extractor turns a referral note into structured fields with evidence highlights. An optional LLM
  extractor (Claude or GPT) is accepted only when its quoted evidence is in the note and agrees with the rules; otherwise
  the field is left for the clinician. Nothing is ranked until a clinician confirms the fields.
- **Ranking:** hard constraints (required capabilities, beds, feed freshness), then a transparent cost of travel time,
  confirmation delay, refusal risk, load and data uncertainty. Shows the top 3 with reasons, and escalates to medical
  control when no hospital fits or a high-acuity patient would travel too far. Pathways include high-risk obstetric
  emergencies (delivery, obstetric surgery and NICU required); long road transfers prompt a helicopter check.
- **Control-room designation:** an amendment to the Emergency Medical Service Act, promulgated on 20 October 2026, lets the
  national and 119 control rooms designate the receiving hospital when none is found quickly. It takes effect on
  21 April 2027. After repeated refusals, too much time, or no capable hospital, the app builds the request: patient
  summary, required capabilities, every refusal and the ranked candidates with reasons.
- **Multi-patient allocation:** bed slots with a crowding penalty, solved with the Hungarian algorithm.
- **Records and standards:** contact outcomes, SBAR handoff, an audit log that separates measured from assumed times, and
  FHIR R5 and KR Core 1.0.2 (R4) bundles that pass the official HL7 validator in CI.
- **Web app:** a four-step page for the staff member arranging the transfer (note, check, call order, confirmation), and a
  separate check area that runs the extractor, the ranking, the FHIR export and a small simulation each time it is opened
  and says which of them work.
- **Optional, enabled through deployment secrets:** the NEMC public emergency-department API, accounts with roles, and an
  append-only audit store with a hash chain.

**Results on synthetic data only:** in a paired digital-twin simulation, first-choice acceptance rose by 5.5 percentage
points (95% CI 5.3–5.7, 10 seeds) over calling the nearest suitable hospital, at the cost of about 0.3 minutes more
travel. On 40 invented notes the rule-based extractor never proposed a wrong value, but left 29% of fields blank on notes
with unfamiliar phrasing. That is not a guarantee for other wording: later checks with new phrasings turned up wrong
proposals (denied warning signs, ranges, a relative's age), which are now left blank or put to the clinician.

**Checked against real public data (9 Dec 2026, 174 emergency departments in five provinces):** feeds were fresh (median
about 4 minutes), but many capability fields were unreported (neuro-ICU beds 95%, NICU 74%). Treating every blank as
"unavailable" left only 3 usable stroke hospitals. A hospital with an unreported bed count now stays on the list, ranked
lower and marked "confirm by phone", while an unreported acceptance flag still excludes it. Replaying the Anseong case on
today's data found 24 hospitals reporting obstetric capability, the nearest 26 km away, yet 25 hospitals refused that
night: reported capability is not acceptance.

**Pre-registered proxy study on real public data (9–23 Dec 2026):** the question, method and decision rule were fixed before
collection began. When the engine's first choice and the nearest suitable hospital differed (122 decisions with a
60-minute follow-up), the engine's choice was still reported as able to take the patient 60 minutes later in 98.4% of cases,
against 86.1% for the nearest hospital (difference 12.3 points, 95% CI 3.5–22.2). By the pre-registered rule, the engine's
choice stayed available longer. It was on average 3.7 minutes further by estimated driving time. This is a proxy based on
what hospitals report, not actual acceptance; it rests on 8 days of data, and there was no difference for stroke.

**Limits:** the acceptance score uses synthetic coefficients and is not a calibrated probability; there is no real
patient or hospital-outcome data, no field or clinical validation, and no regulatory decision yet.

**Roles:** Hyeonwoo An defined the problem, wrote the business plan and requirements, and made the design and validation
decisions. The code was implemented with an AI coding tool (Claude Code); 364 automated tests and CI check the engine and
the main screen flows.
Stack: Python, Streamlit, pandas, NumPy/SciPy, Plotly.

## 화면

웹 앱은 두 부분으로 나뉩니다. 첫 화면은 의료진이 쓰는 **환자 전원**이고, 환자 정보, 내용 확인, 전화 순서, 전원 확정의 네 단계로
진행됩니다. 오른쪽 위의 **점검 화면**은 프로그램이 잘 작동하는지 보는 곳입니다. 열 때마다 메모 읽기, 병원 추천, 표준 문서,
시뮬레이션을 실제로 돌려 상태를 알려 주고, 추천 과정이나 감사 기록 같은 자세한 화면도 여기에서 엽니다.

![환자 전원 화면의 전화 순서 단계. 먼저 전화할 병원과 다음 후보 두 곳](docs/images/transfer.png)

| 점검 화면 | 모바일 앱 (확인, 추천, 통화 결과 기록) |
|---|---|
| ![점검 화면. 기능마다 정상, 살펴보기, 꺼짐 상태를 표시](docs/images/check.png) | ![모바일 앱의 세 단계](docs/images/mobile.png) |

## 1. 해결하려는 문제

이미 전원이 필요하다고 판단된 환자를 받을 수 있는 상급병원을 찾는 과정은 대부분 순차 전화 탐색입니다.
국가응급의료상황실의 2017–2019년 전원 조정 요청 10,222건을 분석한 연구에서 81.2%가 조정에 성공했고, 요청 사유는
의료인력 부족(59.8%)과 중환자실 병상 부족(30.8%)이 대부분이었으며, 지연은 병원 자원 부족과 연관되었습니다
([BMC Emergency Medicine, 2023, doi:10.1186/s12873-023-00782-1](https://doi.org/10.1186/s12873-023-00782-1)).
이 프로젝트는 그중 **정보 정리와 연락 순서**에서 생기는 지연을 줄이는 것을 목표로 하며, 병상·인력 부족 자체는
해결하지 못한다는 점을 전제로 합니다.

2026년 10월에는 경기 안성의 임신 35주 산모가 양수가 터진 뒤 25곳에서 수용을 거절당하고, 신고 약 1시간 20분 뒤에야
150km 떨어진 전주의 병원이 수용해 헬기로 이송된 사례가 보도됐습니다
([한국경제](https://www.hankyung.com/article/2026100897157), [헤럴드경제](https://biz.heraldcorp.com/article/10896545)).
같은 달 13일에는 적정 병원이 신속히 정해지지 않으면 중앙응급의료상황실과 119구급상황관리센터가 이송·수용 병원을
지정할 수 있게 하는 응급의료법 개정안이 국무회의를 통과했습니다 ([중앙일보](https://www.joongang.co.kr/article/25469358)).
개정법은 10월 20일에 공포됐고 2027년 4월 21일부터 시행됩니다
([국가법령정보센터](https://www.law.go.kr/lsInfoP.do?lsiSeq=291315), [의학신문](https://www.bosa.co.kr/news/articleView.html?idxno=3018764)).
이 앱은 그 흐름에 맞춰 산과 응급 경로, 원거리·항공 이송 안내, 상황실 지정 요청 자료를 갖췄습니다.

## 2. 현재 상태 — 구현 · 시뮬레이션 · 미구현

| 구분 | 기능 | 상태 |
|---|---|---|
| ✅ 구현 | 의뢰 메모 → 구조화 필드 추출 (근거 원문 표시, 범위 검사, 부정·과거력·경로 충돌 처리) | 규칙 기반 기본 |
| ✅ 구현 | **LLM 추출기** (Claude 기본·GPT 선택): 근거 원문이 메모에 있고 숫자가 맞을 때만 채택, 규칙 기반과 다르면 사람에게 물음, 실패 시 규칙 기반으로 대체, 식별정보 형식이면 전송 차단 | API 키가 있을 때만 켜짐 · 정확도 실측은 키 설정 후 (아래 §5) |
| ✅ 구현 | 의료진 확인 후에만 추천 실행 (웹·모바일 모두) | |
| ✅ 구현 | 필수 역량·병상·피드 신선도 하드 제약, Top 3 순위와 근거, 의료지도 에스컬레이션 | |
| ✅ 구현 | 임상 경로 7개: 뇌졸중·외상·심근경색·소아·위장관 출혈·화상·**고위험 산과**(분만·응급 산과 수술·NICU 필수) | 필수 역량 규칙은 임상 검토 전 임시값 |
| ✅ 구현 | **상황실 지정 요청 자료**: 거절 3회, 확인 후 30분, 또는 받을 병원 없음일 때 권고하고 환자 요약·필요 역량·거절 이력·후보와 근거를 정리 | 기준은 시행령·상황실 절차 확정 전 임시값. 실제 상황실 시스템 연결 없음 |
| ✅ 구현 | **원거리·항공 이송 안내**: 고위험 환자의 1순위가 도로로 40분을 넘으면 헬기 추정 시간과 함께 항공 이송 검토 표시 | 헬기 시간은 직선거리·속도 가정값 |
| ✅ 구현 | 고위험 환자 이동 가드레일 → 경고가 아니라 의료지도 확인으로 에스컬레이션 | 임계값은 임상 검토 전 placeholder |
| ✅ 구현 | 여러 환자 동시 배정 (병상 용량·쏠림 벌점, 헝가리안 알고리즘) | |
| ✅ 구현 | 연락 결과 기록, 거절 시 재추천, 전원 의뢰 요약(SBAR) 생성 | 실제 전화·병원 시스템 연결 없음 |
| ✅ 구현 | **공공 응급의료 API 연동** (국립중앙의료원: 응급실 가용 병상, CT·MRI, 중증질환 수용 정보, 좌표) | 서비스 키 필요. 없으면 같은 형식의 합성 샘플로 미리보기. 외상센터는 외상센터 목록 조회로 반영. 수용률·응답 시간은 공공데이터에 없어 가정값으로 표시. **실제 키로 5개 시도 174곳 점검 완료** (아래 §5) |
| ✅ 구현 | **로그인·역할 분리** (조회 전용 / 전원 담당 / 감독자, PBKDF2 해시, 반복 실패 잠금) | 계정을 Secrets에 넣을 때만 켜짐. 없으면 공개 데모 |
| ✅ 구현 | **추가 전용 감사 로그** (SQLite, 수정·삭제·덮어쓰기 차단, 해시 체인 무결성 검사) | `AUDIT_DB_PATH` 설정 시. Streamlit Cloud 디스크는 재시작 시 초기화 |
| ✅ 구현 | 감사 지표 (첫 통화 수용률 / 모델 1순위 수용률 분리, 실측 시간 / 가정 시간 분리) | |
| ✅ 구현 | **FHIR R5 번들 + KR Core 1.0.2(R4) 번들**, HL7 공식 validator로 CI에서 검증 (예시 14건 오류 0) | 용어 서버 검증(-tx)은 제외. 2025년 8월에 나온 KR Core 2.0.0으로는 아직 옮기지 않음. 기관 식별자(HIRA)·KCD-8 진단 코드가 필요한 자원은 프로파일을 주장하지 않음 |
| ✅ 구현 | 보정 점검·재학습 파이프라인 (Brier, 보정 기울기·절편, ECE, 시간순 분할, 경로별) | 실제 데이터가 없어 합성 기록으로 작동만 확인 |
| ✅ 구현 | 사용성 비교 연구 도구 (참여자 코드 기록, 기존 방식 관찰지와 비교 요약) | 연구 자체는 미실시 |
| 🧪 시뮬레이션 | 병원 네트워크(8곳), 이동 시간, 피드 지연 | 가상 지역 (공공 데이터 연동 시 실제 병원 목록) |
| 🧪 시뮬레이션 | **수용 점수** — 합성 계수의 로지스틱 기준식 | 실제 수용 확률로 보정·검증되지 않음 |
| 🧪 시뮬레이션 | 디지털 트윈 (가장 가까운 병원 vs Synapse-H, 짝지은 2만 건 × 10 seed) | 정책은 관찰 가능한 정보만 사용 |
| ⬜ 미구현 | 병원 EMR·전원 시스템 연동, 실제 병원 데이터로 학습·보정한 모델 | 데이터·협약 필요 |
| ⬜ 미구현 | 현장 사용성 연구 실시, 임상 검증, 식약처 분류 결정 | [검증 계획](docs/VALIDATION_PLAN.md) · [규제 자가 점검 초안](docs/REGULATORY_ASSESSMENT.md) |

## 3. 추천 방식

1. **확인:** 메모에서 읽은 값은 의료진이 원문과 대조해 확인해야 추천에 쓰입니다. 부정 표현("뇌졸중 배제", "no facial droop")과
   과거력("history of stroke")은 근거에서 빼고 그 사실을 표시합니다. 경로 충돌, 범위나 서로 다른 값, 비율로 적힌 SpO₂(0.96),
   불명확한 발병 시각은 자동 판단하지 않고 사람에게 묻습니다. 경련·항응고제 같은 위험 신호는 확인 화면에서 켜고 끌 수 있습니다.
2. **하드 제약:** 필요한 진료 역량이 없거나, 병상이 없거나, 피드가 60분 넘게 갱신되지 않은 병원은 거리와 무관하게 제외합니다.
3. **비용 순위:** `이동 시간 + 승인 지연 + (1 − 수용 점수) × 재탐색 비용 + 병원 부하 + 불확실성` (분 단위 환산, 가중치 조절 가능).
4. **안전 규칙:** 받을 병원이 없거나, 1순위 신뢰도가 낮거나, 고위험 환자(Pre-KTAS ≤ 2)의 1순위가 가장 가까운 적합 병원보다
   10분 넘게 멀면 의료지도 확인으로 에스컬레이션합니다. 고위험 환자의 1순위가 도로로 40분을 넘으면 항공 이송 검토를 표시합니다.
5. **상황실 지정 요청:** 고위험 환자가 3번 거절당했거나, 확인 후 30분이 지났거나, 받을 병원이 없으면 중앙응급의료상황실·
   119구급상황관리센터에 보낼 지정 요청 자료를 만듭니다. 지정은 상황실이 판단하며, 요청은 감사 로그에 남습니다.
6. **동시 배정:** 병원을 병상 슬롯으로 펼치고, 같은 병원에 몰릴수록 벌점을 더해 모든 환자 비용 합이 최소인 조합을 찾습니다.
   중증도가 높은 환자의 지연을 더 무겁게 계산합니다.

선택 이유와 한계는 [기술 의사결정 기록](docs/DECISIONS.md)에 정리했습니다.

## 4. 합성 디지털 트윈 결과

`python scripts/run_twin_experiment.py`로 재현됩니다. 실행 환경과 파라미터는 [`results/twin_baseline.json`](results/twin_baseline.json)에 저장됩니다.
Synapse-H 정책은 앱이 관찰할 수 있는 정보(과거 수용률, 오래될 수 있는 보고 부하)만 앱과 같은 기준식으로 사용하며,
실제 수용을 좌우하는 지역 혼잡 충격과 설명되지 않는 변동은 볼 수 없습니다.

| 지표 (2만 짝지은 에피소드) | 가장 가까운 적합 병원 | Synapse-H | 차이 (10 seed, 95% CI) |
|---|---|---|---|
| 1순위 수용률 | 64.1% | 69.9% | +5.5%p [+5.3, +5.7] |
| 평균 승인 시간 | 6.77분 | 6.31분 | −0.45분 [−0.46, −0.43] |
| 평균 이송 시간 | 16.50분 | 16.82분 | +0.31분 [+0.31, +0.31] |

두 정책의 값은 seed 2026으로 한 번 실행한 결과이고 차이는 10개 seed의 평균이라, 두 값을 직접 뺀 것(1순위 수용률은 +5.8%p)과 조금 다릅니다.

거절 위험을 줄이는 대신 이송 시간이 조금 늘어나는 교환 관계입니다. 전체 표: [`results/twin_baseline.md`](results/twin_baseline.md)

가정을 하나씩 바꿨을 때의 결과는 `python scripts/run_twin_sensitivity.py`로 재현됩니다. 전체 표:
[`results/twin_sensitivity.md`](results/twin_sensitivity.md)

이 결과는 계산적 타당성만 보여 줍니다. 사망률·임상 효과·실제 병원 행태를 추정하지 않으며, 신뢰구간은 시뮬레이션 난수 변동만
반영합니다. 사업계획서 v2.1에는 이 결과를 Table 9에, 가정을 바꾼 결과를 Table 37에 실었습니다.

## 5. 테스트와 품질 검증

```bash
pip install -r requirements-dev.txt
pytest --cov=synapse_h          # 엔진·화면 테스트 + 커버리지
python -m pyflakes synapse_h app tests scripts application_mobile.py
```

GitHub Actions가 push·PR마다 Python 3.12/3.13에서 린트, 테스트 364개(엔진 커버리지 90% 미만이면 실패), 트윈 재현,
추출기 비교, 보정 파이프라인을 실행하고, 별도 작업에서 HL7 공식 FHIR validator로 R5 번들과 KR Core 1.0.2(R4) 번들을 검증합니다.
테스트가 다루는 실패 상황: 필수 항목 누락, 범위 밖 값, 부정·과거력·경로 충돌, 피드 지연·확인 불가 피드, 받을 병원 없음,
모든 후보 거절 후 재추천, 병상 용량 초과 방지, 고위험 환자 가드레일, FHIR 참조 오류, 지표 계산(미해결 케이스 포함),
LLM이 원문에 없는 근거·틀린 숫자를 낸 경우, LLM 거절·응답 오류, 식별정보가 든 메모, 공공데이터의 '정보미제공'·인증 오류,
권한 없는 기능 사용, 반복 로그인 실패, 감사 로그 수정·삭제 시도와 파일 변조, NICU 없는 병원의 산과 환자 수용,
연속 거절 뒤 지정 요청, 부정된 위험 신호, 범위·여러 값·보호자 나이가 적힌 메모, 오래 열어 둔 병원 목록, 케이스 번호 중복,
너무 긴 메모, 로그아웃 뒤에 남는 환자 정보, 계정 설정 파일의 오타.
웹·모바일 화면은 메모 입력, 확인, 추천, 통화 결과 기록까지의 흐름과 역할별 권한을 자동으로 눌러 봅니다.

**추출기 비교** (`python scripts/compare_extractors.py`, 합성 메모 40건 × 필수 8개 필드):

| 메모 | 규칙 기반 정답 | 잘못된 값 제안 | 비워 둠 (사람이 입력) |
|---|---|---|---|
| 규칙과 함께 만든 30건 | 99.2% | 0 | 2 |
| 표현을 바꾼 10건 | 71.2% | 0 | 23 |

규칙 기반은 이 40건에서 틀린 값을 제안하지 않았고, 표현을 바꾼 메모에서는 많이 비워 뒀습니다. 다른 표현에서도 틀리지 않는다는
보장은 아닙니다. 2026년 12월에 새 표현으로 점검했을 때는 부정된 위험 신호("경련 없음"), 범위로 적힌 값("Pre-KTAS 2~3"),
보호자의 나이를 환자 값으로 읽는 오류가 나와 고쳤습니다. 이제 뜻이 분명하지 않으면 비워 두고 이유를 보여 주며, 위험 신호는
의료진이 확인 화면에서 켜고 끕니다. 고친 사례는 `tests/test_intake_safety.py`에 남겼습니다. LLM 추출기는 API 키를 넣고
`--llm`으로 같은 표에 추가해 측정합니다 (아직 측정하지 않았습니다).

### 실제 공공데이터로 확인한 것 (2026-12-09)

국립중앙의료원 OpenAPI로 경기·서울·충남·충북·전북 응급의료기관 174곳을 받아 점검했습니다
(보고서: [처음 실행](results/live_data_2026-12-09_run3.md), [처리 방식 변경 후](results/live_data_2026-12-09_run6.md)).

- **갱신은 빠릅니다.** 172곳이 15분 안에 갱신했고 갱신 경과 중앙값은 약 4분입니다.
- **빈칸이 많습니다.** 신경계 중환자실 병상은 95%, NICU(저체중출생아 집중치료) 74%, 응급 분만 67%가 '정보미제공'이었습니다.
  빈칸을 모두 '없음'으로 처리하면 뇌졸중 경로의 후보가 거의 사라져서, 보고되지 않은 **병상 수** 항목은 제외 대신
  '통화로 확인' 후보로 남기고 순위를 낮추도록 바꿨습니다. 중증질환 수용 항목('불가'·정보미제공)은 그대로 제외합니다.
- **지역 차이가 큽니다.** 산과 3종(분만·산과수술·NICU)을 모두 보고한 병원이 서울 23곳, 충남 2곳, 충북 0곳이었습니다.
- **안성 산모 사례를 지금 데이터로 다시 돌리면** 받을 수 있는 병원이 23–24곳(실행마다)이고 1순위는 순천향대 천안병원(직선 26km)입니다.
  실제 사건에서는 25곳이 모두 거절했습니다. 병원이 '가능'으로 보고한 것과 실제 수용은 다르다는 뜻이며, 수용 점수를 실제
  수용·거절 기록으로 보정하기 전에는 순위를 확정적으로 쓰면 안 되는 이유입니다 (사건은 새벽, 점검은 오후 데이터입니다).
- **경로별로 다시 돌린 결과 (안성 출발):**

  | 경로 | 후보 | 그중 통화 확인 필요 | 1순위 |
  |---|---|---|---|
  | 뇌졸중 | 75 | 72 | 평택 굿모닝병원 (통화 확인 필요) |
  | 심근경색 | 76 | 22 | 평택 굿모닝병원 |
  | 중증 외상 | 7 | 2 | 단국대병원 (천안, 통화 확인 필요) |
  | 상부위장관 출혈 | 89 | 26 | 평택 굿모닝병원 |
  | 고위험 산과 | 24 | 0 | 순천향대 천안병원 |

  뇌졸중은 빈칸을 '없음'으로 처리하면 확인 없이 쓸 수 있는 병원이 3곳뿐이고, 바꾼 뒤에도 후보 대부분이 신경계 중환자실을
  통화로 확인해야 합니다. 공공데이터만으로는 뇌졸중 수용 준비를 확정할 수 없다는 뜻이라, 통화 확인 단계는 빼면 안 됩니다.
  외상은 같은 서비스의 외상센터 목록 조회로 외상센터 10곳을 반영했습니다.

### 공개 데이터 대리 지표 실험 결과 (2026-12-09 ~ 12-23)

엔진 1순위가 가장 가까운 적합 병원보다 30·60분 뒤에도 받을 수 있는 상태로 더 오래 남는지를, 30분 간격으로 받은 실제 공공데이터로
비교했습니다. 질문·방법·판단 기준은 데이터를 보기 전에 [사전 등록 문서](docs/STUDY_PUBLIC_PROXY.md)에 고정했고, 비교할 수 있는 결정이
아직 0건이던 12월 15일에 수집 방식과 메시지 규칙을 한 번 고쳤습니다. 표는 30분·60분 뒤 스냅샷이 있는 결정만 센 것입니다.

| 결정 묶음 | 시점 | 결정 수 | 엔진 1순위 | 가장 가까운 병원 | 차이 (95% CI) |
|---|---|---|---|---|---|
| **두 방식이 다른 병원을 고른 결정 (주 지표)** | 60분 뒤 | 122 | 98.4% | 86.1% | **+12.3%p [+3.5, +22.2]** |
| 두 방식이 다른 병원을 고른 결정 | 30분 뒤 | 241 | 99.2% | 91.3% | +7.9%p [+3.3, +12.4] |
| 모든 결정 | 60분 뒤 | 390 | 97.4% | 93.6% | +3.8%p [+1.1, +6.9] |

- **판정:** 구간의 아래쪽이 0보다 커서, 미리 정한 기준대로 "엔진 선택이 대리 지표에서 더 오래 유지됐다"입니다.
- **대가:** 다른 병원을 고른 경우 엔진 쪽 병원까지 도로로 평균 3.7분 더 걸립니다(추정값). 결정의 68.7%에서는 두 방식이 같은 병원을
  골랐습니다.
- **경로별 (보조 지표, 60분 뒤):** 심근경색, 위장관 출혈, 고위험 산과는 엔진 쪽이 더 오래 남았고, 외상은 구간의 아래쪽이 0에 닿았으며,
  뇌졸중은 두 방식이 94.9%로 같았습니다.
- **이 결과가 말하지 않는 것:** 실제 수용률, 이송 시간 단축, 환자의 결과입니다. '받을 수 있는 상태'는 병원이 보고한 병상과 수용 항목으로
  판단했습니다. 비교할 수 있는 날이 8일뿐이라 실제 불확실성은 표의 구간보다 클 수 있습니다.

경로별·시간대별 표와 수집 기록: [`results/proxy_study_2026-12-24.md`](results/proxy_study_2026-12-24.md)

## 6. 실행

Python 3.12 이상, 저장소 최상위 폴더에서 실행하세요. 의존성 버전은 배포 환경과 같게 고정되어 있습니다.

```bash
python3 -m venv .venv && source .venv/bin/activate    # Windows: python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app/streamlit_app.py        # 웹 앱 (환자 전원, 점검 화면)
streamlit run application_mobile.py       # 모바일·태블릿 앱 (설정 없는 한 화면)
```

Streamlit Community Cloud 배포: share.streamlit.io → Create app → 저장소 `main`, Main file path에
`app/streamlit_app.py` 또는 `application_mobile.py`. 리뷰어가 볼 수 있게 하려면 앱 **Share** 설정을 Public으로 두세요.

**선택 기능은 Secrets로 켭니다** ([`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example) 참고, 실제 파일은 커밋하지 않음).
아무것도 넣지 않으면 지금처럼 키 없는 공개 합성 데모입니다.

| 기능 | 넣을 값 |
|---|---|
| LLM 추출기 | `ANTHROPIC_API_KEY` (또는 `LLM_PROVIDER="openai"` + `OPENAI_API_KEY`, `OPENAI_MODEL`). 하루에 읽는 메모 수는 `LLM_DAILY_LIMIT` (기본 50) |
| 공공 응급의료 데이터 | `DATA_GO_KR_SERVICE_KEY` (data.go.kr 활용 신청 후 Decoding 키) |
| 로그인·역할 | `[auth.users.<아이디>]` 아래 `name`, `role`, `password_hash` (`python scripts/make_password_hash.py`로 생성) |
| 영구 감사 로그 | `AUDIT_DB_PATH` (SQLite 파일 경로) |

**실제 공공데이터로 점검하기.** 여러 시도의 실제 응급의료기관 데이터를 받아 데이터 품질(갱신 지연, '정보미제공' 비율)을
확인하고, 2026년 10월 안성 산모 사례(임신 35주, 조기양막파수)를 지금 보고된 데이터로 다시 돌려 엔진이 어느 병원을
추천하는지 봅니다. 당일 새벽 상황을 재현하는 것은 아닙니다.

1. data.go.kr에서 '국립중앙의료원_전국 응급의료기관 정보 조회 서비스' 활용 신청 → 마이페이지의 **Decoding** 키 확인
2. GitHub 저장소 Settings → Secrets and variables → Actions → `DATA_GO_KR_SERVICE_KEY`로 저장
3. Actions → **Live data check** → Run workflow. 결과는 실행 요약과 `live-data-report` 아티팩트로 나옵니다

내 컴퓨터에서 돌릴 때는 키를 환경변수 `DATA_GO_KR_SERVICE_KEY`에 넣고 `python scripts/live_data_check.py`를 실행합니다
(`--sample`은 키 없이 합성 응답으로 동작만 확인).

## 7. 저장소 구조

| 경로 | 내용 |
|---|---|
| `synapse_h/intake.py`, `synapse_h/note_context.py` | 구조화 추출, 범위 검증, 부정·과거력·충돌 처리, 의료진 확인 후 케이스 생성 |
| `synapse_h/llm.py`, `synapse_h/llm_intake.py` | LLM 호출 단일 진입점(Claude·GPT), LLM 추출기와 원문·규칙 교차 검증 |
| `synapse_h/intake_eval.py`, `evals/intake_notes.json` | 추출기 평가용 합성 메모와 채점 |
| `synapse_h/capabilities.py` | 임상 경로별 필수 역량 (하드 제약) |
| `synapse_h/readiness.py` | 수용 점수 기준식(합성 계수), 피드 신선도 가중, 신뢰도 라벨 |
| `synapse_h/optimizer.py` | 순위·근거·안전 규칙·에스컬레이션, 다중 환자 전역 배정 |
| `synapse_h/audit.py` | 감사 이벤트와 지표 (실측 / 가정 분리) |
| `synapse_h/audit_store.py`, `synapse_h/auth.py` | 추가 전용 SQLite 감사 저장소(해시 체인), 계정·역할·권한 |
| `synapse_h/public_feed.py` | 국립중앙의료원 응급의료 OpenAPI 연동과 병원 데이터 변환 (`samples/`에 합성 응답) |
| `synapse_h/live_check.py` | 실제 공공데이터 품질 점검과 경로별·안성 사례 재실행 |
| `synapse_h/proxy_study.py` | 공개 데이터 대리 지표 실험 (스냅샷 기록, 엔진 vs 가장 가까운 병원 비교) |
| `synapse_h/handoff.py` | 전원 의뢰 요약(SBAR) |
| `synapse_h/designation.py` | 상황실 이송병원 지정 요청 기준과 요청 자료 |
| `synapse_h/fhir.py` | FHIR R5 번들, KR Core 1.0.2(R4) 번들, 구조 자체 점검, R5 스키마 검증 |
| `synapse_h/calibration.py`, `synapse_h/usability.py` | 수용 점수 보정 점검·재학습, 사용성 연구 요약 |
| `synapse_h/twin.py` | 디지털 트윈, 민감도 분석, 반복 실험 신뢰구간 |
| `synapse_h/finance.py` | 사업계획 매출 역산, 월별 현금 연결표 |
| `app/` | 웹 앱. `views/transfer.py`가 환자 전원 화면, `views/check.py`가 점검 홈이고 나머지 `views/`는 점검 화면에서 여는 자세한 화면 8개. `layout.py`는 메뉴와 공통 모양, `guard.py`는 입력 제한과 로그아웃 |
| `application_mobile.py` | 모바일·태블릿 앱 |
| `scripts/` | 트윈 재현과 민감도 계산, 추출기 비교, 보정 점검, 사용성 분석, 실데이터 점검, FHIR 예시 내보내기, 비밀번호 해시 생성 |
| `tests/` | 엔진 테스트와 웹·모바일 화면 테스트(`test_app.py`) |
| `docs/`, `results/` | 문서, 시뮬레이션과 실제 데이터 실험의 결과 |

## 8. 역할 분담과 주요 판단

개인 프로젝트입니다.

- **직접 한 일:** 문제 정의, 사업계획서, 요구사항, 설계 결정, 검증 기준 설정, 결과 검토
- **AI 코딩 도구(Claude Code)에 맡긴 일:** 코드 구현. 핵심 동작과 주요 화면 흐름은 자동 테스트 364개와 CI로 확인합니다.

**제가 내린 주요 판단**

- 설정 없는 모바일 앱을 만들면서 빠졌던 **의료진 확인 단계를 안전 원칙에 따라 되살림** — 추출 결과가 확인 없이 추천으로 가는 경로를 없앰
- 외부 검토를 받아 **지표 정의를 바로잡음** — 첫 통화 수용률과 모델 1순위 수용률을 분리하고, 실측 시간과 가정 시간을 분리
- **시뮬레이션의 정보 누수를 고침** — 예측기가 실제로는 알 수 없는 값을 보던 문제를 고치자 성능이 +6.2%p에서 +5.5%p로 낮아졌지만, 재현 가능한 수치를 택함
- 실제 데이터 없이 **"확률"이라고 부르지 않기로 함** — 화면·로그·문서 모두 "수용 점수(미검증)"로 통일
- 고위험 환자의 원거리 배정을 **경고가 아니라 의료지도 확인으로 넘기도록** 안전 규칙을 강화
- **LLM 결과를 그대로 믿지 않도록 함** — 근거 원문이 메모에 있어야 하고, 규칙 기반과 다르면 사람이 고르며, 실패하면 규칙 기반으로 돌아감
- 공공데이터에 없는 값(수용률·응답 시간)을 **가정값이라고 화면에 표시**하고, 실제 데이터 점검 결과에 따라 중증질환 수용
  항목의 '정보미제공'은 제외, 미보고 병상 수는 '통화로 확인' 후보로 처리
- 2026년 10월 산모 이송 사례와 응급의료법 개정을 보고 **산과 경로와 상황실 지정 요청을 추가** — 앱이 병상 부족을 해결하지 못한다는
  한계는 그대로 두고, 탐색을 일찍 끝내고 지정 판단에 필요한 근거를 남기는 쪽으로 범위를 정함
