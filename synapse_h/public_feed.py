"""Adapter for the National Emergency Medical Center OpenAPI (공공데이터포털).

Service: 국립중앙의료원_전국 응급의료기관 정보 조회 서비스
(https://www.data.go.kr/data/15000563/openapi.do, base URL
``https://apis.data.go.kr/B552657/ErmctInfoInqireService``). Five operations are used:

* ``getEgytListInfoInqire`` — facility list with coordinates (Q0 = 시도, Q1 = 시군구)
* ``getEmrrmRltmUsefulSckbdInfoInqire`` — real-time available beds and equipment
  (STAGE1 = 시도, STAGE2 = 시군구)
* ``getSrsillDissAceptncPosblInfoInqire`` — severe-disease acceptance flags
  (MKioskTy1..28; the 27-group table of the V13 guide)
* ``getStrmListInfoInqire`` — trauma-centre list
* ``getEmrrmSrsillDissMsgInqire`` — messages posted by hospitals (used by the proxy study only)

Field meanings follow the provider's guide (V13) as cross-checked in two
independent open-source clients; confirm against the latest guide before
operational use.

What the public data does NOT contain is labelled as an assumption on every
hospital it produces: historical acceptance rate and transfer-desk response
time. Travel time is estimated from straight-line distance. Unknown capability
flags ("정보미제공", empty) are treated as not available. An unreported bed count
keeps the hospital as a candidate to confirm by phone, ranked lower.
"""

from __future__ import annotations

import http.client
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .models import Hospital, Origin

BASE_URL = "https://apis.data.go.kr/B552657/ErmctInfoInqireService"
OPS = {
    "directory": "getEgytListInfoInqire",
    "beds": "getEmrrmRltmUsefulSckbdInfoInqire",
    "severe": "getSrsillDissAceptncPosblInfoInqire",
    "trauma": "getStrmListInfoInqire",  # 외상센터 목록정보 조회
    "messages": "getEmrrmSrsillDissMsgInqire",  # 응급실 및 중증질환 메시지 조회 (hospital-posted blocks)
}
KST = ZoneInfo("Asia/Seoul")
SOURCE_LABEL = "국립중앙의료원 응급의료정보 OpenAPI"
SAMPLES = Path(__file__).parent / "samples"

# Values the public data does not provide. Shown on every live hospital.
ASSUMED_ACCEPT_RATE = 0.70
ASSUMED_CONFIRM_MIN = 6.0
ASSUMED_LOAD = 0.5
ASSUMPTIONS = ("과거 수용률 0.70 (공공데이터에 없음 — 가정값)",
               "전원 데스크 응답 6분 (가정값)",
               "이동 시간은 직선거리 기반 추정")

SEVERE_LABELS = {
    "MKioskTy1": "[재관류중재술] 심근경색", "MKioskTy2": "[재관류중재술] 뇌경색",
    "MKioskTy3": "[뇌출혈수술] 거미막하출혈", "MKioskTy4": "[뇌출혈수술] 거미막하출혈 외",
    "MKioskTy11": "[응급내시경] 성인 위장관", "MKioskTy19": "[중증화상] 전문치료",
    "MKioskTy15": "[저체중출생아] 집중치료", "MKioskTy16": "[산부인과응급] 분만", "MKioskTy17": "[산부인과응급] 산과수술",
}

# capability -> (source field, kind, label). kind "flag": Y/N field; "count": available beds > 0.
CAPABILITY_SOURCES: dict[str, tuple[str, str, str]] = {
    "CT": ("hvctayn", "flag", "CT 가용"),
    "CTA": ("hvctayn", "flag", "CT 가용 (CTA는 CT 가용으로 근사)"),
    "MRI": ("hvmriayn", "flag", "MRI 가용"),
    "thrombectomy": ("MKioskTy2", "flag", "뇌경색 재관류중재술 수용"),
    "cath_lab": ("MKioskTy1", "flag", "심근경색 재관류중재술 수용"),
    "endoscopy": ("MKioskTy11", "flag", "성인 위장관 응급내시경 수용"),
    "burn_unit": ("MKioskTy19", "flag", "중증화상 전문치료 수용"),
    "obstetric_delivery": ("MKioskTy16", "flag", "산부인과 응급 분만 수용"),
    "obstetric_surgery": ("MKioskTy17", "flag", "산부인과 응급 산과수술 수용"),
    "NICU": ("MKioskTy15", "flag", "저체중출생아 집중치료 수용"),
    "neuro_ICU": ("hvcc", "count", "신경계 중환자실 가용 병상"),
    "ICU": ("hvicc", "count", "일반 중환자실 가용 병상"),
    "OR": ("hvoc", "count", "수술실 가용"),
    "pediatric_ED": ("hv28", "count", "응급실 소아 병상 가용"),
}
# Capabilities granted from a list rather than a per-hospital field: trauma centres come from the
# trauma-centre list operation; PICU is not in this service and needs a regional designation list.
NOT_IN_API = {"PICU": "소아 중환자실"}
LIST_LABELS = {"trauma_surgery": "외상센터 목록", "PICU": "지역 지정 목록 (소아 중환자실)"}

PATHWAY_EVIDENCE = {
    "stroke": ("thrombectomy", "neuro_ICU", "CTA"),
    "stemi": ("cath_lab", "ICU"),
    "gi_bleed": ("endoscopy", "ICU"),
    "burn": ("burn_unit", "ICU"),
    "trauma": ("trauma_surgery", "OR", "ICU", "CT"),
    "pediatric": ("pediatric_ED", "CT"),
    "obstetric": ("obstetric_delivery", "obstetric_surgery", "NICU"),
}

Fetch = Callable[[str, dict], str]


class PublicFeedError(RuntimeError):
    pass


def _clean(v) -> str:
    return (v or "").replace("\xa0", " ").strip()


def flag(v) -> bool | None:
    s = _clean(v)
    if s in ("Y", "가능"):
        return True
    if s in ("N", "N1", "불가", "불가능"):
        return False
    return None  # "정보미제공", empty, anything unexpected


def to_int(v) -> int | None:
    s = _clean(v)
    try:
        return int(float(s))
    except ValueError:
        return None


def parse_items(xml_text: str) -> tuple[list[dict], int]:
    """Items and totalCount of one response page; raises on provider errors."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise PublicFeedError(f"응답이 XML이 아님: {xml_text[:80]!r}") from exc
    reason = root.findtext(".//returnReasonCode")
    if reason:  # gateway-level errors (key not registered, quota exceeded)
        raise PublicFeedError(f"공공데이터포털 오류 {reason}: {_clean(root.findtext('.//returnAuthMsg'))}")
    code = _clean(root.findtext(".//resultCode"))
    if code not in ("00", "0000"):
        raise PublicFeedError(f"resultCode={code} {_clean(root.findtext('.//resultMsg'))}")
    items = [{child.tag: _clean(child.text) for child in item} for item in root.iter("item")]
    total = to_int(root.findtext(".//totalCount")) or len(items)
    return items, total


HEADERS = {"Accept": "application/xml", "User-Agent": "Mozilla/5.0 (compatible; SYNAPSE-H data check)"}


RETRY_DELAYS_S = (2, 5, 10)  # the portal is sometimes slow to complete the TLS handshake


def urllib_fetch(url: str, params: dict, timeout: float = 30.0) -> str:
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers=HEADERS)
    for attempt in range(len(RETRY_DELAYS_S) + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https host)
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            _raise_http(exc)
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            # Includes "Remote end closed connection without response" (RemoteDisconnected).
            if attempt == len(RETRY_DELAYS_S):
                raise
            time.sleep(RETRY_DELAYS_S[attempt])
    raise AssertionError("unreachable")


def _raise_http(exc: "urllib.error.HTTPError") -> None:
    try:
        body = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
        reason = re.search(r"<returnReasonCode>\s*(\d+)", body)
        if reason:
            code = reason.group(1)
            hint = GATEWAY_REASONS.get(code, "공공데이터포털 인증 오류")
        else:
            hint = "공공데이터포털이 요청을 거부했습니다" if exc.code == 403 else "공공데이터포털 응답 오류"
            code = "-"
        raise PublicFeedError(f"HTTP {exc.code}, 사유 코드 {code}: {hint}") from None
    finally:
        exc.close()


# Gateway error codes from the data.go.kr guide (returnReasonCode).
GATEWAY_REASONS = {
    "20": "서비스 접근 거부 — 이 API의 활용신청이 승인되었는지 확인하세요",
    "22": "일일 트래픽 초과 — 내일 다시 실행하세요",
    "30": "등록되지 않은 서비스키 — 마이페이지의 키를 그대로 복사했는지 확인하세요. 승인 직후라면 반영까지 기다린 뒤 다시 실행하세요",
    "31": "활용 기간 만료 — 마이페이지에서 활용 기간을 연장하세요",
    "32": "등록되지 않은 IP — 활용신청에 IP 제한이 있으면 해제하세요",
}


class NEMCClient:
    def __init__(self, service_key: str, fetch: Fetch | None = None, base_url: str = BASE_URL,
                 rows: int = 100, max_pages: int = 10) -> None:
        """``service_key`` from data.go.kr, Decoding or Encoding form (urlencode is applied here).

        A decoded key never contains '%', so a key with '%' is the Encoding form and is decoded
        first; otherwise it would be encoded twice and rejected as unregistered."""
        service_key = service_key.strip()
        if not service_key:
            raise PublicFeedError("서비스 키가 없습니다 (DATA_GO_KR_SERVICE_KEY)")
        self.key = urllib.parse.unquote(service_key) if "%" in service_key else service_key
        self.fetch = fetch or urllib_fetch
        self.base_url = base_url
        self.rows = rows
        self.max_pages = max_pages

    def _all(self, op: str, params: dict, max_pages: int | None = None) -> list[dict]:
        out: list[dict] = []
        for page in range(1, (max_pages or self.max_pages) + 1):
            query = {"serviceKey": self.key, "pageNo": page, "numOfRows": self.rows,
                     **{k: v for k, v in params.items() if v}}
            items, total = parse_items(self.fetch(f"{self.base_url}/{OPS[op]}", query))
            out += items
            if not items or len(out) >= total:
                break
        return out

    def directory(self, sido: str, sigungu: str = "") -> list[dict]:
        return self._all("directory", {"Q0": sido, "Q1": sigungu})

    def beds(self, sido: str, sigungu: str = "") -> list[dict]:
        return self._all("beds", {"STAGE1": sido, "STAGE2": sigungu})

    def severe(self, sido: str, sigungu: str = "") -> list[dict]:
        return self._all("severe", {"STAGE1": sido, "STAGE2": sigungu})

    def trauma_centers(self, sido: str, sigungu: str = "") -> list[dict]:
        return self._all("trauma", {"Q0": sido, "Q1": sigungu})

    def messages(self, sido: str, max_pages: int = 3) -> list[dict]:
        """Hospital-posted messages, e.g. that an ER or a severe-disease service cannot accept now."""
        return self._all("messages", {"Q0": sido}, max_pages=max_pages)


def parse_hvidate(v: str) -> datetime | None:
    try:
        return datetime.strptime(_clean(v), "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


@dataclass
class Snapshot:
    hospitals: list[Hospital]
    origins: dict[str, Origin]
    fetched_at: datetime
    unknown: dict[str, list[str]] = field(default_factory=dict)  # hpid -> fields reported as unknown
    skipped: list[str] = field(default_factory=list)
    source: str = SOURCE_LABEL
    regions: dict[str, str] = field(default_factory=dict)  # hpid -> 시도 it was fetched for
    notes: list[str] = field(default_factory=list)


def _project(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    """Equirectangular projection to km around the centre of the loaded area.

    Distance error stays within a few percent across a few hundred kilometres, which is
    well inside the error of the straight-line travel estimate itself."""
    return ((lon - lon0) * 111.32 * math.cos(math.radians(lat0)), (lat - lat0) * 110.57)


def build_network(directory: list[dict], beds: list[dict], severe: list[dict],
                  now: datetime | None = None,
                  capability_overrides: dict[str, set[str]] | None = None,
                  extra_origins: dict[str, tuple[str, float, float]] | None = None) -> Snapshot:
    """Join the three feeds into Hospital records the ranking engine can use.

    ``extra_origins`` adds referring locations that are not emergency departments
    ({id: (name, lat, lon)}), e.g. where a past case started."""
    now = now or datetime.now(timezone.utc)
    overrides = capability_overrides or {}
    coords = {}
    for d in directory:
        lat, lon = to_float(d.get("wgs84Lat")), to_float(d.get("wgs84Lon"))
        if d.get("hpid") and lat is not None and lon is not None:
            coords[d["hpid"]] = (d, lat, lon)
    if not coords:
        raise PublicFeedError("좌표가 있는 응급의료기관이 없습니다 (지역 이름을 확인하세요)")
    lat0 = sum(c[1] for c in coords.values()) / len(coords)
    lon0 = sum(c[2] for c in coords.values()) / len(coords)
    sev = {s.get("hpid"): s for s in severe}

    hospitals, unknown, skipped, regions = [], {}, [], {}
    for b in beds:
        hpid = b.get("hpid")
        if hpid in regions:  # the same hospital listed for two regions
            continue
        if hpid not in coords:
            skipped.append(f"{b.get('dutyName', hpid)}: 좌표 없음")
            continue
        info, lat, lon = coords[hpid]
        row = {**b, **sev.get(hpid, {})}
        caps, evidence, missing, unverified = set(), {}, [], set()
        for cap, (key, kind, label) in CAPABILITY_SOURCES.items():
            if kind == "flag":
                ok = flag(row.get(key))
                if ok is None:
                    missing.append(label)
                elif ok:
                    caps.add(cap)
                    evidence[cap] = label
            else:
                n = to_int(row.get(key))
                if n is None:  # an unreported bed count: keep as a candidate, confirm by phone
                    missing.append(label)
                    unverified.add(cap)
                elif n > 0:
                    caps.add(cap)
                    evidence[cap] = f"{label} {n}"
        for cap in overrides.get(hpid, set()):
            caps.add(cap)
            evidence[cap] = LIST_LABELS.get(cap, "지역 지정 목록")
        er_beds, er_base = to_int(row.get("hvec")), to_int(row.get("hvs01"))
        if er_beds is None:
            missing.append("응급실 일반 병상")
        load = (1 - max(0, er_beds or 0) / er_base) if er_base else ASSUMED_LOAD
        updated = parse_hvidate(row.get("hvidate", ""))
        age_min = (now - updated).total_seconds() / 60 if updated else 9999.0
        x, y = _project(lat, lon, lat0, lon0)
        notes = {p: "공공데이터: " + ", ".join(evidence[c] for c in cs if c in evidence)
                 for p, cs in PATHWAY_EVIDENCE.items() if any(c in evidence for c in cs)}
        hospitals.append(Hospital(
            hpid, _clean(info.get("dutyName") or b.get("dutyName")), _clean(info.get("dutyEmclsName")) or "응급의료기관",
            round(x, 2), round(y, 2), frozenset(caps),
            beds_available=max(0, er_beds or 0), hist_accept_rate=ASSUMED_ACCEPT_RATE,
            load=round(min(1.0, max(0.0, load)), 2), confirm_delay_min=ASSUMED_CONFIRM_MIN,
            feed_age_min=round(max(0.0, age_min), 1), notes=notes, source=SOURCE_LABEL,
            updated_at=updated.isoformat() if updated else "", assumed=ASSUMPTIONS,
            unverified=frozenset(unverified - caps),
        ))
        regions[hpid] = b.get("_sido", "")
        if missing:
            unknown[hpid] = missing
    origins = {}
    for hpid, (info, lat, lon) in coords.items():
        x, y = _project(lat, lon, lat0, lon0)
        origins[hpid] = Origin(hpid, f"{_clean(info.get('dutyName'))} (의뢰기관)", round(x, 2), round(y, 2))
    for oid, (name, lat, lon) in (extra_origins or {}).items():
        x, y = _project(lat, lon, lat0, lon0)
        origins[oid] = Origin(oid, name, round(x, 2), round(y, 2))
    return Snapshot(hospitals, origins, now, unknown, skipped, regions=regions)


def refresh_feed_ages(hospitals: list[Hospital], now: datetime | None = None) -> None:
    """Age each feed from the provider's update time to ``now``.

    ``feed_age_min`` is computed when a list is loaded; a list left open has to keep ageing, or a hospital
    not heard from for an hour would still be recommended as fresh."""
    now = now or datetime.now(timezone.utc)
    for h in hospitals:
        if h.updated_at:
            h.feed_age_min = round(max(0.0, (now - datetime.fromisoformat(h.updated_at)).total_seconds() / 60), 1)


def to_float(v) -> float | None:
    try:
        return float(_clean(v))
    except ValueError:
        return None


def load_region(client: NEMCClient, sido: str, sigungu: str = "", now: datetime | None = None,
                capability_overrides: dict[str, set[str]] | None = None) -> Snapshot:
    return load_regions(client, [sido], sigungu, now, capability_overrides)


def load_regions(client: NEMCClient, sidos: list[str], sigungu: str = "", now: datetime | None = None,
                 capability_overrides: dict[str, set[str]] | None = None,
                 extra_origins: dict[str, tuple[str, float, float]] | None = None,
                 include_trauma: bool = True) -> Snapshot:
    """Several 시도 in one network, so transfers across provincial borders can be ranked.

    Trauma centres are read from the trauma-centre list; if that call fails the network is
    still built, without trauma capability, and the snapshot says so in ``notes``."""
    directory, beds, severe = [], [], []
    overrides = {k: set(v) for k, v in (capability_overrides or {}).items()}
    notes = []
    for sido in sidos:
        directory += client.directory(sido, sigungu)
        beds += [{**b, "_sido": sido} for b in client.beds(sido, sigungu)]
        severe += client.severe(sido, sigungu)
    if include_trauma:
        try:
            centres = {i["hpid"] for sido in sidos for i in client.trauma_centers(sido, sigungu) if i.get("hpid")}
            for hpid in centres:
                overrides.setdefault(hpid, set()).add("trauma_surgery")
            notes.append(f"외상센터 목록 조회: {len(centres)}곳을 외상 수술 역량으로 반영")
        except (PublicFeedError, OSError) as exc:
            notes.append(f"외상센터 목록을 불러오지 못해 외상 역량 없이 계산: {exc}")
    snap = build_network(directory, beds, severe, now, overrides, extra_origins)
    snap.notes = notes
    return snap


def sample_client() -> NEMCClient:
    """Client that answers from bundled synthetic XML in the provider's format (no network)."""
    files = {op: (SAMPLES / f"nemc_{name}.xml").read_text(encoding="utf-8") for name, op in OPS.items()
             if (SAMPLES / f"nemc_{name}.xml").exists()}

    def fetch(url: str, params: dict) -> str:
        now = datetime.now(KST)
        op = url.rsplit("/", 1)[-1]
        if op not in files:
            raise PublicFeedError(f"샘플 응답 없음: {op}")
        return re.sub(r"NOW-(\d+)", lambda m: (now - timedelta(minutes=int(m.group(1)))).strftime("%Y%m%d%H%M%S"),
                      files[op])

    return NEMCClient("sample", fetch=fetch)
