"""MycoMap Vision v1 client: identify one observation from its photos.

Contract: https://github.com/BiodiverseLabs/mycomap-vision/blob/main/docs/api.md
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

from faststack.inat.http import ApiError, HttpClient
from faststack.inat.inat_client import inat_taxon_name

log = logging.getLogger(__name__)

BASE_URL = "https://vision.mycomap.org/api/v1"
MAX_PHOTOS = 10
MAX_LIFE_PHOTOS = 5  # /identify/life takes fewer


@dataclass
class Candidate:
    rank: str
    name: str
    confidence: Optional[float]
    score: Optional[float]
    confident: bool
    reference_records: Optional[int] = None
    common_name: str = ""
    taxon_id: Optional[int] = None  # iNaturalist's, when the service gives it
    from_inat: bool = False  # iNaturalist's computer vision suggests it, not MycoMap

    @property
    def confidence_pct(self) -> int:
        return int(round((self.confidence or 0.0) * 100))


@dataclass
class PerPhoto:
    """One photo's own answer, from the ``per_photo`` block."""

    index: int
    gate_verdict: Optional[str]
    top_genus: Optional[str]
    top_genus_confidence: Optional[float]
    top_species: Optional[str]
    combined_genus_position: Optional[int]  # where the combined top genus ranks here
    photo_type: Optional[str] = None  # specimen, habitat, micrograph, ... (when tagged)

    @property
    def counts(self) -> bool:
        """A clear fungus photo of the specimen itself; habitat shots, slips,
        micrographs and gated-out photos say nothing about grouping."""
        if self.gate_verdict is not None and self.gate_verdict != "fungus":
            return False
        if self.photo_type and self.photo_type != "specimen":
            return False
        return bool(self.top_genus)


@dataclass
class Disagreement:
    """Photos whose own top genus is not the card's: likely two organisms."""

    combined_genus: str
    outliers: list[tuple[int, str]]  # (photo index, that photo's genus)

    def groups(self, all_indices: list[int]) -> list[list[int]]:
        """Partition photo indices by genus; non-counting photos follow their
        nearest counting neighbour in order."""
        genus_of = {i: g for i, g in self.outliers}
        assigned: dict[int, str] = {}
        for i in all_indices:
            assigned[i] = genus_of.get(i, self.combined_genus)
        return _runs_by_label(all_indices, assigned)


def _runs_by_label(order: list[int], label: dict[int, str]) -> list[list[int]]:
    buckets: dict[str, list[int]] = {}
    for i in order:
        buckets.setdefault(label[i], []).append(i)
    return list(buckets.values())


@dataclass
class VisionResult:
    """What the card shows: the headline answer plus every rank's candidates."""

    answer_rank: Optional[str]
    answer_name: Optional[str]
    answer_confidence: Optional[float]
    species: list[Candidate] = field(default_factory=list)
    genus: list[Candidate] = field(default_factory=list)
    family: list[Candidate] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    gate_message: Optional[str] = None
    gate_verdict: Optional[str] = None
    model_version: str = ""
    photos_scored: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    per_photo: list[PerPhoto] = field(default_factory=list)
    # Keys of the photos sent, in the order Vision indexes them (set by the caller).
    photo_keys: list[str] = field(default_factory=list)
    # From /identify/life: general names of plants, animals and so on, not
    # MycoMap's DNA-trained model. It states no percentages.
    life: bool = False
    # Names iNaturalist's computer vision is confident of and the life answer
    # doesn't give, and a line on what it said. Never filled in by themselves.
    inat_names: list[Candidate] = field(default_factory=list)
    inat_note: str = ""

    @property
    def not_a_fungus(self) -> bool:
        """The fungus model says these photos are for /identify/life."""
        return not self.life and (
            self.gate_verdict == "not_fungus" or bool(self.raw.get("other_life"))
        )

    @property
    def top_genus(self) -> Optional[str]:
        if self.answer_rank == "species" and self.answer_name:
            return self.answer_name.split()[0]
        if self.genus:
            return self.genus[0].name
        if self.species:
            return self.species[0].name.split()[0]
        return None

    def disagreement(
        self, min_confidence: float = 0.35, min_position: int = 3
    ) -> Optional[Disagreement]:
        """Photos that Vision scores as a different genus than the card.

        A photo counts as an outlier when its own top genus differs from the
        card's, it is reasonably sure of it, and the card's genus is not even
        in that photo's top ``min_position``. One such photo among several is
        normal (an odd angle); it is reported only when there are at least
        two photos on the other side, or the card holds just two photos.
        """
        combined = self.top_genus
        if not combined:
            return None
        counting = [p for p in self.per_photo if p.counts]
        outliers = []
        for p in counting:
            if p.top_genus == combined:
                continue
            if (p.top_genus_confidence or 0.0) < min_confidence:
                continue
            pos = p.combined_genus_position
            if pos is not None and pos <= min_position:
                continue
            outliers.append((p.index, p.top_genus))
        if not outliers:
            return None
        agreeing = len(counting) - len(outliers)
        if agreeing == 0:
            return None  # every photo disagrees with the combined answer: no split
        if len(outliers) < 2 and len(counting) > 2:
            return None
        return Disagreement(combined_genus=combined, outliers=outliers)

    @property
    def suggested_name(self) -> str:
        """Vision's top name: the confident answer, else the best species,
        else the best genus."""
        if self.answer_name:
            return self.answer_name
        if self.life:
            # Unsure: the likely genus. The species listed are only the
            # closest names, below what the photos support.
            return self.genus[0].name if self.genus else ""
        if self.species:
            return self.species[0].name
        if self.genus:
            return self.genus[0].name
        if self.family:
            return self.family[0].name
        return ""

    @property
    def suggested_rank(self) -> str:
        if self.answer_rank:
            return self.answer_rank
        if self.life:
            return "genus" if self.genus else ""
        if self.species:
            return "species"
        if self.genus:
            return "genus"
        if self.family:
            return "family"
        return ""

    def choices(self) -> list[Candidate]:
        """Every candidate, species first, for the pick list; iNaturalist's last."""
        return (
            list(self.species)
            + list(self.genus)
            + list(self.family)
            + list(self.inat_names)
        )


@dataclass
class Usage:
    used: int
    limit: Optional[int]
    period: str
    resets_at: str
    plan: str = ""

    @property
    def text(self) -> str:
        if self.limit is None:
            return f"{self.used} this period (unlimited)"
        return f"{self.used} / {self.limit} this period"


def client_ref_for(paths: Sequence[Path]) -> str:
    """Stable id for a set of files so a re-run within 24 h isn't counted twice."""
    h = hashlib.sha1()
    for p in sorted(str(x) for x in paths):
        h.update(p.encode("utf-8", errors="replace"))
        h.update(b"\0")
    return "fs-" + h.hexdigest()[:40]


class MycoMapVisionClient:
    def __init__(self, token: str, http: HttpClient, base_url: str = BASE_URL):
        self._token = token.strip()
        self._http = http
        self._base = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def usage(self) -> Usage:
        data = self._http.request("GET", f"{self._base}/usage", headers=self._headers())
        return parse_usage(data if isinstance(data, dict) else {})

    def identify(
        self,
        photos: Sequence[tuple[str, bytes]],
        *,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        observed_on: Optional[str] = None,
        client_ref: Optional[str] = None,
        top_k: int = 5,
    ) -> VisionResult:
        """``photos`` are (filename, jpeg_bytes), already shrunk (1024 px)."""
        if not photos:
            raise ValueError("identify() needs at least one photo")
        photos = list(photos)[:MAX_PHOTOS]
        fields: dict[str, Any] = {"top_k": top_k}
        if latitude is not None and longitude is not None:
            fields["latitude"] = f"{latitude:.6f}"
            fields["longitude"] = f"{longitude:.6f}"
        if observed_on:
            fields["observed_on"] = observed_on
        if client_ref:
            fields["client_ref"] = client_ref[:64]
        files = [("photos", (name, data, "image/jpeg")) for name, data in photos]
        data = self._http.request(
            "POST",
            f"{self._base}/identify",
            headers=self._headers(),
            multipart=(fields, files),
            timeout=300,
        )
        return parse_result(data if isinstance(data, dict) else {})

    def identify_life(
        self,
        photos: Sequence[tuple[str, bytes]],
        *,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        region: Optional[str] = None,
        client_ref: Optional[str] = None,
    ) -> VisionResult:
        """Names for anything living that is not a fungus (docs/life.md).

        ``region``, a US state's or Canadian province's two-letter code, is
        what the service weighs the names with; it does not read the
        coordinates so far. Asks for iNaturalist's second opinion
        too: MycoMap sends up to three of the photos to iNaturalist's computer
        vision with the iNaturalist account linked to the key owner's MycoMap
        account.
        """
        if not photos:
            raise ValueError("identify_life() needs at least one photo")
        fields: dict[str, Any] = {"second_opinion": "true"}
        if latitude is not None and longitude is not None:
            fields["latitude"] = f"{latitude:.6f}"
            fields["longitude"] = f"{longitude:.6f}"
        if region:
            fields["region"] = region
        if client_ref:
            fields["client_ref"] = client_ref[:64]
        files = [
            ("photos", (name, data, "image/jpeg"))
            for name, data in list(photos)[:MAX_LIFE_PHOTOS]
        ]

        def ask() -> Any:
            return self._http.request(
                "POST",
                f"{self._base}/identify/life",
                headers=self._headers(),
                multipart=(fields, files),
                timeout=300,
            )

        try:
            data = ask()
        except ApiError as exc:
            if exc.status != 400 or "region" not in exc.detail or not region:
                raise
            # A place its list does not have: the names without it.
            del fields["region"]
            data = ask()
        return parse_life_result(data if isinstance(data, dict) else {})


def parse_usage(data: dict[str, Any]) -> Usage:
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else data
    usage = usage or {}
    limit = usage.get("limit")
    return Usage(
        used=int(usage.get("used") or 0),
        limit=int(limit) if limit is not None else None,
        period=str(usage.get("period") or ""),
        resets_at=str(usage.get("resets_at") or ""),
        plan=str(usage.get("plan") or ""),
    )


def _candidates(rank: str, rows: Any) -> list[Candidate]:
    out: list[Candidate] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        out.append(
            Candidate(
                rank=rank,
                name=inat_taxon_name(str(row["name"])),
                confidence=_float(row.get("confidence")),
                score=_float(row.get("score")),
                confident=bool(row.get("confident")),
                reference_records=(
                    int(row["reference_records"])
                    if row.get("reference_records") is not None
                    else None
                ),
            )
        )
    return out


def _float(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def parse_result(data: dict[str, Any]) -> VisionResult:
    ranks = data.get("ranks") if isinstance(data.get("ranks"), dict) else {}
    answer = data.get("answer") if isinstance(data.get("answer"), dict) else {}
    gate = data.get("gate") if isinstance(data.get("gate"), dict) else {}
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    hints = [str(h) for h in data.get("hints") or [] if h]
    per_photo = _per_photo(data.get("per_photo"))
    return VisionResult(
        answer_rank=answer.get("rank"),
        answer_name=inat_taxon_name(str(answer["name"])) if answer.get("name") else None,
        answer_confidence=_float(answer.get("confidence")),
        species=_candidates("species", ranks.get("species")),
        genus=_candidates("genus", ranks.get("genus")),
        family=_candidates("family", ranks.get("family")),
        hints=hints,
        gate_message=gate.get("message"),
        gate_verdict=gate.get("verdict"),
        model_version=str(model.get("version") or ""),
        photos_scored=int(data.get("photos") or 0),
        usage=usage,
        raw=data,
        per_photo=per_photo,
    )


def _life_candidate(row: Any, rank: str, confident: bool) -> Optional[Candidate]:
    if not isinstance(row, dict) or not row.get("name"):
        return None
    try:
        taxon_id = int(row["inat_taxon_id"]) or None
    except (KeyError, TypeError, ValueError):
        taxon_id = None
    return Candidate(
        rank=rank,
        name=inat_taxon_name(str(row["name"])),
        confidence=None,
        score=None,
        confident=confident,
        common_name=str(row.get("common_name") or ""),
        taxon_id=taxon_id,
    )


def _second_opinion(data: dict[str, Any]) -> tuple[list[Candidate], str]:
    """iNaturalist's (names the life answer lacks, line for the card)."""
    said = data.get("second_opinion")
    if not isinstance(said, dict):
        return [], ""  # nobody was asked
    if said.get("status") == "not_connected":
        return [], (
            "iNaturalist's second opinion needs your iNaturalist account "
            "connected on mycomap.org."
        )
    if said.get("status") != "ok":
        return [], "iNaturalist's second opinion was not available."
    names: list[Candidate] = []
    rows = said.get("names")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        c = _life_candidate(row, str(row.get("rank") or ""), False)
        if c is None:
            continue
        c.from_inat = True
        score = _float(row.get("score"))
        c.confidence = score / 100 if score is not None else None
        names.append(c)
    if names:
        listed = ", ".join(
            c.name + (f" ({c.confidence_pct}%)" if c.confidence is not None else "")
            for c in names
        )
        return names, f"iNaturalist suggests: {listed}"
    if said.get("agrees_on") in ("species", "genus"):
        return [], f"iNaturalist agrees on the {said['agrees_on']}."
    return [], "iNaturalist isn't sure either way."


def parse_life_result(data: dict[str, Any]) -> VisionResult:
    """An /identify/life answer in the shape the cards show."""
    row = data.get("answer") if isinstance(data.get("answer"), dict) else {}
    answer = _life_candidate(row, str(row.get("rank") or ""), True)
    likely = data.get("likely_genus")
    likely = likely if isinstance(likely, dict) else {}
    genus = _life_candidate(likely, "genus", bool(likely.get("sure")))
    rows = data.get("suggestions")
    species = [
        c
        for c in (
            _life_candidate(r, "species", False)
            for r in (rows if isinstance(rows, list) else [])
        )
        if c is not None
    ]
    higher: list[Candidate] = []
    if answer is not None:
        if answer.rank == "species":
            species = [answer] + [c for c in species if c.name != answer.name]
        elif answer.rank == "genus":
            genus = answer
        else:
            higher = [answer]
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    inat_names, inat_note = _second_opinion(data)
    return VisionResult(
        answer_rank=answer.rank if answer else None,
        answer_name=answer.name if answer else None,
        answer_confidence=None,
        species=species,
        genus=[genus] if genus else [],
        family=higher,  # family, or whatever higher rank it was sure of
        # The server's own hint is written for API callers.
        gate_message=(
            "This looks like a fungus. Use Identify to compare it with "
            "DNA-verified fungi."
            if data.get("hint")
            else None
        ),
        model_version=str(model.get("name") or ""),
        photos_scored=int(data.get("photos") or 0),
        usage=usage,
        raw=data,
        life=True,
        inat_names=inat_names,
        inat_note=inat_note,
    )


def _per_photo(rows: Any) -> list[PerPhoto]:
    out: list[PerPhoto] = []
    if not isinstance(rows, list):
        return out
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        ranks = row.get("ranks") if isinstance(row.get("ranks"), dict) else {}
        genus_rows = _candidates("genus", ranks.get("genus"))
        species_rows = _candidates("species", ranks.get("species"))
        gate = row.get("gate") if isinstance(row.get("gate"), dict) else {}
        overall = (
            row.get("overall_top") if isinstance(row.get("overall_top"), dict) else {}
        )
        overall_genus = (
            overall.get("genus") if isinstance(overall.get("genus"), dict) else {}
        )
        ptype = row.get("photo_type") if isinstance(row.get("photo_type"), dict) else {}
        position = overall_genus.get("position")
        try:
            position = int(position) if position is not None else None
        except (TypeError, ValueError):
            position = None
        try:
            index = int(row.get("photo", i))
        except (TypeError, ValueError):
            index = i
        out.append(
            PerPhoto(
                index=index,
                gate_verdict=gate.get("verdict"),
                top_genus=genus_rows[0].name if genus_rows else None,
                top_genus_confidence=genus_rows[0].confidence if genus_rows else None,
                top_species=species_rows[0].name if species_rows else None,
                combined_genus_position=position,
                photo_type=ptype.get("type") if ptype else None,
            )
        )
    return out


def describe_error(exc: ApiError) -> str:
    """A sentence for the card."""
    if exc.status in (404, 405):
        return "MycoMap Vision doesn't offer this kind of identification right now."
    if exc.status == 401:
        return "MycoMap Vision rejected the API key. Check it in settings."
    if exc.status == 403 and exc.code == "key_inactive":
        return "This MycoMap Vision key is pending approval, disabled or revoked."
    if exc.status == 429 and exc.code == "quota_exceeded":
        resets = exc.extra.get("resets_at") or "next period"
        return f"MycoMap Vision quota used up; resets {resets}."
    if exc.status == 429:
        wait = f" Try again in {exc.retry_after}s." if exc.retry_after else ""
        return "MycoMap Vision rate limit hit." + wait
    if exc.status == 503 and exc.code == "not_served":
        return "MycoMap Vision can't do this kind of identification right now."
    if exc.status == 503:
        wait = f" (about {exc.retry_after}s)" if exc.retry_after else ""
        return f"MycoMap Vision is busy{wait}; try again shortly."
    if exc.status == 413:
        return "MycoMap Vision refused the upload as too large."
    return f"MycoMap Vision error: {exc}"
