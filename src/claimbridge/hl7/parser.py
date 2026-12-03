"""HL7 v2.x message parser.

Like X12, HL7 v2 declares its own delimiters: MSH-1 is the field separator
(the character right after "MSH") and MSH-2 holds the component, repetition,
escape and subcomponent characters, usually ^~\\&.

Field numbering follows the HL7 convention, so segment.field(3) is PID-3.
MSH is the special case: MSH-1 is the separator itself, which shifts every
MSH field by one compared with a naive split.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from ..models import Address, RegisteredPatient


class HL7Error(ValueError):
    pass


@dataclass(frozen=True)
class Encoding:
    field: str
    component: str
    repetition: str
    escape: str
    subcomponent: str


@dataclass
class HL7Segment:
    tag: str
    fields: list[str]  # fields[0] is the tag; fields[n] is field n
    encoding: Encoding

    def field(self, index: int) -> str:
        return self.fields[index] if 0 <= index < len(self.fields) else ""

    def repetitions(self, index: int) -> list[str]:
        value = self.field(index)
        return value.split(self.encoding.repetition) if value else []

    def component(self, index: int, component: int = 1, repetition: int = 0) -> str:
        reps = self.repetitions(index)
        if repetition >= len(reps):
            return ""
        parts = reps[repetition].split(self.encoding.component)
        if component - 1 >= len(parts):
            return ""
        return unescape(parts[component - 1], self.encoding)


@dataclass
class HL7Message:
    segments: list[HL7Segment]
    encoding: Encoding

    def segment(self, tag: str) -> HL7Segment | None:
        return next((s for s in self.segments if s.tag == tag), None)

    @property
    def message_type(self) -> str:
        msh = self.segment("MSH")
        if msh is None:
            return ""
        event = msh.component(9, 2)
        return f"{msh.component(9, 1)}^{event}" if event else msh.component(9, 1)

    @property
    def control_id(self) -> str:
        msh = self.segment("MSH")
        return msh.field(10) if msh else ""


def unescape(value: str, enc: Encoding) -> str:
    if enc.escape not in value:
        return value
    esc = re.escape(enc.escape)
    replacements = {
        "F": enc.field,
        "S": enc.component,
        "T": enc.subcomponent,
        "R": enc.repetition,
        "E": enc.escape,
    }

    def repl(match: re.Match[str]) -> str:
        code = match.group(1)
        if code in replacements:
            return replacements[code]
        if code.startswith("X") and len(code) > 1:
            try:
                return bytes.fromhex(code[1:]).decode("latin-1")
            except ValueError:
                return match.group(0)
        return match.group(0)

    return re.sub(f"{esc}([^{esc}]+){esc}", repl, value)


def parse_message(text: str) -> HL7Message:
    lines = [ln for ln in re.split(r"\r\n|\r|\n", text.strip()) if ln.strip()]
    if not lines or not lines[0].startswith("MSH"):
        raise HL7Error("HL7 message must begin with an MSH segment")
    header = lines[0]
    if len(header) < 8:
        raise HL7Error("MSH segment is too short to declare delimiters")
    enc = Encoding(
        field=header[3],
        component=header[4],
        repetition=header[5],
        escape=header[6],
        subcomponent=header[7],
    )
    segments = []
    for raw in lines:
        parts = raw.split(enc.field)
        if parts[0] == "MSH":
            # MSH-1 is the field separator and MSH-2 the encoding characters.
            fields = ["MSH", enc.field, *parts[1:]]
        else:
            fields = parts
        segments.append(HL7Segment(tag=fields[0], fields=fields, encoding=enc))
    return HL7Message(segments=segments, encoding=enc)


def parse_messages(text: str) -> list[HL7Message]:
    """Split a file holding several messages, each starting at an MSH line."""
    chunks: list[list[str]] = []
    for line in re.split(r"\r\n|\r|\n", text):
        if line.startswith("MSH"):
            chunks.append([line])
        elif line.strip() and chunks:
            chunks[-1].append(line)
    return [parse_message("\r".join(chunk)) for chunk in chunks]


def _hl7_date(value: str) -> date | None:
    if len(value) < 8:
        return None
    try:
        return datetime.strptime(value[:8], "%Y%m%d").date()
    except ValueError as exc:
        raise HL7Error(f"Invalid HL7 date: {value!r}") from exc


def patient_from_pid(message: HL7Message) -> RegisteredPatient:
    pid = message.segment("PID")
    if pid is None:
        raise HL7Error(f"Message {message.control_id} has no PID segment")

    mrn, member_id = "", ""
    for rep in range(len(pid.repetitions(3))):
        id_type = pid.component(3, 5, rep)  # CX.5 identifier type code
        if id_type == "MR" and not mrn:
            mrn = pid.component(3, 1, rep)
        elif id_type == "MB" and not member_id:
            member_id = pid.component(3, 1, rep)
    if not mrn:
        mrn = pid.component(3, 1)
    if not mrn:
        raise HL7Error(f"Message {message.control_id} has no patient identifier in PID-3")

    return RegisteredPatient(
        mrn=mrn,
        last_name=pid.component(5, 1),
        first_name=pid.component(5, 2),
        middle_name=pid.component(5, 3),
        birth_date=_hl7_date(pid.field(7)),
        sex=pid.field(8),
        address=Address(
            street=pid.component(11, 1),
            city=pid.component(11, 3),
            state=pid.component(11, 4),
            postal_code=pid.component(11, 5),
        ),
        phone=pid.component(13, 1),
        member_id=member_id,
    )
