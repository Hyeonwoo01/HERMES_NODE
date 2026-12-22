"""High-risk obstetric pathway, long-distance prompt and control-room designation requests."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from synapse_h.audit import AuditLog
from synapse_h.capabilities import required_capabilities
from synapse_h.data import SCENARIOS, air_minutes, default_network, origins, travel_minutes
from synapse_h.designation import DESIGNATION_RULES, designation_due, designation_request, format_request
from synapse_h.intake import RuleBasedExtractor, build_case
from synapse_h.optimizer import rank_destinations
from synapse_h.public_feed import load_region, sample_client

OB_NOTE = next(s["note"] for s in SCENARIOS if s["id"] == "obstetric")


def ob_case(origin="O3"):
    vals = {k: f.value for k, f in RuleBasedExtractor().extract(OB_NOTE).fields.items()}
    return build_case("OB-1", origin, vals, OB_NOTE, ["임신"])


def test_obstetric_note_is_recognised_and_needs_delivery_surgery_and_nicu():
    res = RuleBasedExtractor().extract(OB_NOTE)
    assert res.fields["pathway"].value == "obstetric" and res.can_proceed
    assert required_capabilities("obstetric") == {"obstetric_delivery", "obstetric_surgery", "NICU"}
    negated = RuleBasedExtractor().extract("29세 여성, 임신 아님. 토혈과 흑색변. 혈압 100/60, 맥박 110, SpO2 97%. "
                                           "Pre-KTAS 3. 발생 30분 전.")
    assert negated.fields["pathway"].value == "gi_bleed"


def test_hospitals_without_nicu_are_excluded_even_when_close():
    rec = rank_destinations(ob_case(), default_network(), origins()["O3"])
    assert [o.hospital.id for o in rec.options] == ["H3"]
    reasons = {e.hospital.id: e.reason for e in rec.excluded}
    assert "신생아 중환자실" in reasons["H1"]  # delivery and surgery, but no NICU


def test_long_road_transfer_prompts_air_transfer_without_escalating():
    net, org = default_network(), origins()["O3"]
    rec = rank_destinations(ob_case(), net, org)
    top = rec.options[0]
    assert top.travel_min > 40 and "long_transfer" in rec.safety_flags
    assert any("항공 이송" in w for w in top.warnings) and not rec.escalate
    assert air_minutes(org, top.hospital) < travel_minutes(org, top.hospital)
    low = build_case("L-1", "O3", dict(age=30, sex="female", pathway="obstetric", ktas=3, onset_min=60,
                                       sbp=120, hr=80, spo2=99))
    assert "long_transfer" not in rank_destinations(low, net, org).safety_flags


def test_public_feed_maps_obstetric_acceptance_flags():
    snap = load_region(sample_client(), "가상도")
    by = {h.id: h for h in snap.hospitals}
    assert {"obstetric_delivery", "obstetric_surgery", "NICU"} <= by["X9000003"].capabilities
    assert "NICU" not in by["X9000001"].capabilities  # MKioskTy15 = N
    assert "산부인과 응급 분만 수용" in snap.unknown["X9000002"]  # 정보미제공 -> not granted


def test_designation_is_advised_after_refusals_time_or_no_candidate():
    net, org = default_network(), origins()["O3"]
    rec = rank_destinations(ob_case(), net, org)
    assert designation_due(rec, 0, 5) == ""
    assert "거절" in designation_due(rec, DESIGNATION_RULES["after_refusals"], 5)
    assert "미확정" in designation_due(rec, 0, DESIGNATION_RULES["after_minutes"] + 1)
    nobody = rank_destinations(ob_case(), net, org, refused={"H3"})
    assert not nobody.options and "거절" in designation_due(nobody, 1, 1)  # it had one, which refused
    assert "거절" in nobody.escalation_reason and "이송병원 지정" in nobody.escalation_reason
    nothing = rank_destinations(ob_case(), [h for h in net if h.id != "H3"], org)
    assert not nothing.options and "갖춘 병원이 지역 네트워크에 없음" in designation_due(nothing, 0, 1)
    assert "거절" not in nothing.escalation_reason
    calm = build_case("C-1", "O1", dict(age=50, sex="male", pathway="gi_bleed", ktas=3, onset_min=60,
                                        sbp=120, hr=80, spo2=99))
    assert designation_due(rank_destinations(calm, net, origins()["O1"]), 5, 90) == ""  # not severe


def test_request_lists_refusals_candidates_and_is_audited():
    net, org = default_network(), origins()["O1"]
    case = build_case("ST-1", "O1", dict(age=72, sex="male", pathway="stroke", ktas=2, onset_min=43,
                                         sbp=160, dbp=90, hr=92, spo2=96))
    log = AuditLog()
    log.case_opened(case.case_id, "visible", "kim", at=0)
    for i, hid in enumerate(["H1", "H2", "H3"]):
        log.decision(case.case_id, hid, 1, at=60 * i + 10)
        log.contact_outcome(case.case_id, hid, False, "가용 병상 없음", at=60 * i + 50)
    tr = log.traces()[0]
    rec = rank_destinations(case, net, org, refused={"H1", "H2", "H3"})
    reason = designation_due(rec, 3, 3.0)
    req = designation_request(rec, "북부 지역병원 A", tr.contacts, {h.id: h for h in net}, reason, 3.0, "kim")
    assert [r["hospital"] for r in req["refusals"]] == ["Hanul Regional Center", "Mirae Medical Center",
                                                         "Seobu University Hospital"]
    assert req["required_capabilities"] and req["patient"]["pre_ktas"] == 2
    text = format_request(req)
    assert "이송병원 지정 요청" in text and "가용 병상 없음" in text and "참고용" in text
    log.designation_request(case.case_id, reason, [o.hospital.id for o in rec.options], "kim", at=300)
    assert log.metrics()["designation_requests"] == 1 and log.metrics()["cases"] == 1


def test_request_after_every_capable_hospital_refused():
    org = origins()["O3"]
    confirmed = datetime(2026, 10, 13, 1, 0, tzinfo=timezone.utc)
    case = replace(ob_case(), confirmed_at=confirmed)
    rec = rank_destinations(case, default_network(), org, refused={"H3"})
    contacts = [{"hospital": "H3", "accepted": False, "reason": "가용 병상 없음", "t": confirmed.timestamp()}]
    req = designation_request(rec, org.name, contacts, {h.id: h for h in default_network()},
                              designation_due(rec, 1, 60), 60, now=confirmed + timedelta(minutes=60))
    text = format_request(req)
    assert req["patient"]["onset_min"] == case.onset_min + 60  # an hour of calls later, not the minutes entered then
    assert f"발병 {case.onset_min + 60:.0f}분 전" in text and "11:00 작성" in text  # 02:00 UTC in Korea
    assert "적합 병원이 모두 거절함" in text and "적합 병원 없음" not in text


def test_unreported_bed_counts_keep_a_hospital_as_a_call_first_candidate():
    net, org = default_network(), origins()["O1"]
    stroke = build_case("S-1", "O1", dict(age=72, sex="male", pathway="stroke", ktas=2, onset_min=43,
                                          sbp=160, dbp=90, hr=92, spo2=96))
    # H1 stops reporting neuro-ICU beds; H2 reports none available (a real "no").
    net = [replace(h, capabilities=h.capabilities - {"neuro_ICU"}, unverified=frozenset({"neuro_ICU"}))
           if h.id == "H1" else replace(h, capabilities=h.capabilities - {"neuro_ICU"}) if h.id == "H2" else h
           for h in net]
    rec = rank_destinations(stroke, net, org, top_k=99)
    ids = [o.hospital.id for o in rec.options]
    assert "H1" in ids and "H2" not in ids
    h1 = next(o for o in rec.options if o.hospital.id == "H1")
    assert any("통화로 확인" in w for w in h1.warnings)
    base = rank_destinations(stroke, default_network(), org, top_k=99)
    assert h1.cost > next(o for o in base.options if o.hospital.id == "H1").cost  # ranked lower than when reported
    assert ("unverified_capability" in rec.safety_flags) == (rec.options[0].hospital.id == "H1")


def test_public_feed_marks_missing_bed_counts_as_unverified():
    snap = load_region(sample_client(), "가상도")
    by = {h.id: h for h in snap.hospitals}
    assert "neuro_ICU" in by["X9000004"].unverified  # hvcc empty in the sample
    assert "neuro_ICU" not in by["X9000005"].unverified  # hvcc 0 is a reported "none available"
    assert "NICU" not in by["X9000002"].unverified  # acceptance flags stay strict
