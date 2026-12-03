"""X12 interchange tokenizer and envelope validator.

X12 files declare their own delimiters inside the fixed-width ISA segment, so
nothing is hardcoded: the element separator is ISA character 4, the
repetition separator is ISA11 (5010 only), the component separator is ISA16
and the segment terminator is the character right after ISA16.

Envelope rules enforced here:
  ISA13 == IEA02, IEA01 == number of GS groups
  GS06  == GE02,  GE01  == number of ST transactions in the group
  ST02  == SE02,  SE01  == segment count from ST through SE inclusive
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

ISA_LENGTH = 106  # 105 characters of ISA plus the segment terminator
_ELEMENT_POS = 3
_REPETITION_POS = 82
_COMPONENT_POS = 104
_TERMINATOR_POS = 105
# Positions of the 16 element separators inside a well-formed ISA.
_SEPARATOR_POSITIONS = (3, 6, 17, 20, 31, 34, 50, 53, 69, 76, 81, 83, 89, 99, 101, 103)


class X12Error(ValueError):
    """Raised for malformed interchanges or envelope violations."""


@dataclass(frozen=True)
class Delimiters:
    element: str
    component: str
    segment: str
    repetition: str | None


@dataclass
class Segment:
    tag: str
    elements: list[str]  # elements[0] is the tag, so elements[1] is XX01
    delimiters: Delimiters

    def get(self, index: int, default: str = "") -> str:
        if 0 <= index < len(self.elements):
            return self.elements[index]
        return default

    def components(self, index: int) -> list[str]:
        value = self.get(index)
        return value.split(self.delimiters.component) if value else []

    def __str__(self) -> str:
        return self.delimiters.element.join(self.elements)


@dataclass
class Transaction:
    set_id: str  # ST01, e.g. 837 or 835
    control_number: str  # ST02
    implementation: str  # ST03, e.g. 005010X222A1
    segments: list[Segment]  # body only, excluding ST and SE


@dataclass
class FunctionalGroup:
    functional_id: str  # GS01, e.g. HC (claims) or HP (remittance)
    sender: str
    receiver: str
    control_number: str
    version: str
    transactions: list[Transaction] = field(default_factory=list)


@dataclass
class Interchange:
    sender: str
    receiver: str
    control_number: str
    usage: str  # ISA15: T = test, P = production
    delimiters: Delimiters
    groups: list[FunctionalGroup] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def transactions(self, set_id: str | None = None) -> list[Transaction]:
        found = [t for g in self.groups for t in g.transactions]
        return [t for t in found if set_id is None or t.set_id == set_id]


def detect_delimiters(text: str) -> Delimiters:
    text = text.lstrip()
    if not text.startswith("ISA"):
        raise X12Error("Interchange must begin with an ISA segment")
    if len(text) < ISA_LENGTH:
        raise X12Error("Input is shorter than a complete ISA segment")
    element = text[_ELEMENT_POS]
    if any(text[pos] != element for pos in _SEPARATOR_POSITIONS):
        raise X12Error("ISA is not fixed-width (expected 106 characters with 16 separators)")
    version = text[84:89]
    repetition = text[_REPETITION_POS] if version >= "00501" else None
    return Delimiters(
        element=element,
        component=text[_COMPONENT_POS],
        segment=text[_TERMINATOR_POS],
        repetition=repetition,
    )


def tokenize(text: str) -> tuple[Delimiters, list[Segment]]:
    delimiters = detect_delimiters(text)
    segments = []
    for raw in text.lstrip().split(delimiters.segment):
        raw = raw.strip("\r\n\t ")
        if not raw:
            continue
        elements = raw.split(delimiters.element)
        segments.append(Segment(tag=elements[0], elements=elements, delimiters=delimiters))
    return delimiters, segments


def parse_interchange(text: str, strict: bool = True) -> Interchange:
    """Tokenize and validate an interchange.

    With strict=True any envelope error raises X12Error listing every problem
    found; with strict=False the errors are returned on Interchange.errors.
    """
    delimiters, segments = tokenize(text)
    isa = segments[0]
    interchange = Interchange(
        sender=isa.get(6).strip(),
        receiver=isa.get(8).strip(),
        control_number=isa.get(13),
        usage=isa.get(15),
        delimiters=delimiters,
    )
    errors = interchange.errors
    group: FunctionalGroup | None = None
    transaction: Transaction | None = None
    st_index = 0
    iea_seen = False

    for index, seg in enumerate(segments[1:], start=1):
        tag = seg.tag
        if tag == "GS":
            if group is not None:
                errors.append(f"GS {seg.get(6)} opened before GS {group.control_number} was closed")
            group = FunctionalGroup(
                functional_id=seg.get(1),
                sender=seg.get(2),
                receiver=seg.get(3),
                control_number=seg.get(6),
                version=seg.get(8),
            )
            interchange.groups.append(group)
        elif tag == "ST":
            if group is None:
                errors.append("ST found outside a functional group")
                continue
            transaction = Transaction(
                set_id=seg.get(1), control_number=seg.get(2), implementation=seg.get(3), segments=[]
            )
            st_index = index
        elif tag == "SE":
            if transaction is None or group is None:
                errors.append("SE found without a matching ST")
                continue
            actual = index - st_index + 1
            if seg.get(1) != str(actual):
                errors.append(
                    f"SE01 for transaction {transaction.control_number} says {seg.get(1)} "
                    f"segments, counted {actual}"
                )
            if seg.get(2) != transaction.control_number:
                errors.append(
                    f"SE02 {seg.get(2)} does not match ST02 {transaction.control_number}"
                )
            group.transactions.append(transaction)
            transaction = None
        elif tag == "GE":
            if group is None:
                errors.append("GE found without a matching GS")
                continue
            if seg.get(1) != str(len(group.transactions)):
                errors.append(
                    f"GE01 for group {group.control_number} says {seg.get(1)} transactions, "
                    f"counted {len(group.transactions)}"
                )
            if seg.get(2) != group.control_number:
                errors.append(f"GE02 {seg.get(2)} does not match GS06 {group.control_number}")
            group = None
        elif tag == "IEA":
            iea_seen = True
            if seg.get(1) != str(len(interchange.groups)):
                errors.append(
                    f"IEA01 says {seg.get(1)} groups, counted {len(interchange.groups)}"
                )
            if seg.get(2) != interchange.control_number:
                errors.append(
                    f"IEA02 {seg.get(2)} does not match ISA13 {interchange.control_number}"
                )
        elif transaction is not None:
            transaction.segments.append(seg)
        else:
            errors.append(f"Segment {tag} found outside a transaction")

    if transaction is not None:
        errors.append(f"Transaction {transaction.control_number} has no SE")
    if group is not None:
        errors.append(f"Group {group.control_number} has no GE")
    if not iea_seen:
        errors.append("Interchange has no IEA")
    if strict and errors:
        raise X12Error("; ".join(errors))
    return interchange


def to_decimal(value: str, field_name: str = "amount") -> Decimal:
    if value == "":
        return Decimal("0")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise X12Error(f"Invalid {field_name}: {value!r}") from exc


def to_date(value: str) -> date | None:
    """Parse CCYYMMDD (D8 format). Returns None for blank input."""
    if not value:
        return None
    try:
        return datetime.strptime(value[:8], "%Y%m%d").date()
    except ValueError as exc:
        raise X12Error(f"Invalid date: {value!r}") from exc
