"""ClaimBridge command line.

  claimbridge run --claims samples/837p_sample.x12 --remit samples/835_sample.x12 \\
                  --adt samples/adt_registrations.hl7 --out out --as-of 2026-12-03
  claimbridge verify-audit out/audit.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import pipeline
from .assistant import DenialAssistant
from .security import AccessDenied, AuditIntegrityError, AuditLog, FieldCipher, Pseudonymizer, User
from .x12 import X12Error


def _keys() -> tuple[FieldCipher, Pseudonymizer, bool]:
    try:
        return FieldCipher.from_env(), Pseudonymizer.from_env(), False
    except KeyError:
        return FieldCipher.generate(), Pseudonymizer.generate(), True


def _read(paths: list[str]) -> list[str]:
    return [Path(p).read_text(encoding="utf-8") for p in paths]


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")


def cmd_run(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    audit_path = out / "audit.jsonl"
    audit_path.unlink(missing_ok=True)
    audit = AuditLog(audit_path)
    cipher, pseudo, ephemeral = _keys()
    if ephemeral:
        print("warning: CLAIMBRIDGE_KEYS / CLAIMBRIDGE_PSEUDONYM_KEY not set; using throwaway dev keys")

    user = User(id=args.user, role=args.role)
    try:
        result = pipeline.run(
            _read(args.claims), _read(args.remit), _read(args.adt or []), user,
            cipher=cipher, pseudo=pseudo, audit=audit,
            as_of=date.fromisoformat(args.as_of) if args.as_of else date.today(),
            timely_filing_days=args.timely_filing_days,
        )
    except AccessDenied as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except X12Error as exc:
        print(f"error: invalid X12 input: {exc}", file=sys.stderr)
        return 1

    assistant = DenialAssistant()
    worklist = []
    for item in result.queue.list(user):
        entry = item.as_dict()
        claim = result.claim_for_key(pseudo, item.claim_key)
        if claim is not None and item.codes:
            entry["assistant_summary"] = assistant.explain(item, claim)
        worklist.append(entry)
    _write_json(out / "worklist.json", worklist)
    _write_json(out / "encrypted_patients.json", result.encrypted_patients)

    try:
        _write_json(out / "fhir_bundle.json", pipeline.export_fhir(result, user, audit))
        _write_json(out / "reconciliation.json", pipeline.export_reconciliation(result, user, audit))
    except AccessDenied:
        print(f"note: role '{user.role}' cannot export PHI; FHIR and reconciliation files skipped")

    _print_summary(result)
    audit.verify()
    print(f"\nWrote outputs to {out}/ ({len(audit.entries)} audit entries, chain verified)")
    return 0


def _print_summary(result: pipeline.PipelineOutput) -> None:
    billed = sum((r.billed for r in result.results if r.claim), start=Decimal("0"))
    paid = sum((r.paid for r in result.results), start=Decimal("0"))
    denied = sum((r.denied for r in result.results), start=Decimal("0"))
    print(f"Claims: {len(result.claims)}  Remittances: {len(result.remittances)}  "
          f"Registrations: {len(result.patients)}")
    print(f"Billed ${billed}  Paid ${paid}  Denied ${denied}")
    for status, count in sorted(Counter(r.status.value for r in result.results).items()):
        print(f"  {status:<24}{count}")
    priorities = Counter(i.priority for i in result.work_items)
    print("Work queue: " + ", ".join(f"{p} {priorities[p]}" for p in ("HIGH", "MEDIUM", "LOW")))


def cmd_verify(args: argparse.Namespace) -> int:
    try:
        AuditLog.verify_file(args.path)
    except AuditIntegrityError as exc:
        print(f"FAILED: {exc}")
        return 1
    print("Audit chain intact")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="claimbridge", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="ingest, reconcile and export")
    run.add_argument("--claims", nargs="+", required=True, help="X12 837P files")
    run.add_argument("--remit", nargs="+", required=True, help="X12 835 files")
    run.add_argument("--adt", nargs="*", help="HL7 v2 ADT files")
    run.add_argument("--out", default="out")
    run.add_argument("--as-of", help="reconciliation date, YYYY-MM-DD (default today)")
    run.add_argument("--timely-filing-days", type=int, default=90)
    run.add_argument("--user", default="cli")
    run.add_argument("--role", default="admin")
    run.set_defaults(func=cmd_run)

    verify = sub.add_parser("verify-audit", help="verify an audit log's hash chain")
    verify.add_argument("path")
    verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
