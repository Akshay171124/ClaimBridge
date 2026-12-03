"""Regenerate the synthetic sample files in this folder.

All names, IDs, NPIs and bank numbers are fictitious. The generator computes
ISA padding and SE/GE/IEA counts so the envelopes are always valid.

  python samples/generate_samples.py
"""

from pathlib import Path

HERE = Path(__file__).parent


def isa(sender: str, receiver: str, date6: str, time4: str, control: str) -> str:
    fields = [
        "ISA", "00", " " * 10, "00", " " * 10,
        "ZZ", sender.ljust(15), "ZZ", receiver.ljust(15),
        date6, time4, "^", "00501", control.zfill(9), "0", "T", ":",
    ]
    segment = "*".join(fields)
    assert len(segment) == 105, len(segment)
    return segment


def interchange(sender, receiver, date8, time4, isa_ctrl, gs_id, gs_ctrl, version, st_id, body):
    st = [f"ST*{st_id}*0001" + (f"*{version}" if st_id == "837" else "")]
    transaction = st + body
    transaction.append(f"SE*{len(transaction) + 1}*0001")
    segments = [
        isa(sender, receiver, date8[2:], time4, isa_ctrl),
        f"GS*{gs_id}*{sender}*{receiver}*{date8}*{time4}*{gs_ctrl}*X*{version}",
        *transaction,
        f"GE*1*{gs_ctrl}",
        f"IEA*1*{isa_ctrl.zfill(9)}",
    ]
    return "~\n".join(segments) + "~\n"


CLAIMS_837P = [
    "BHT*0019*00*BATCH1001*20261105*0930*CH",
    "NM1*41*2*SUNRISE FAMILY MEDICINE*****46*SFM001",
    "PER*IC*BILLING OFFICE*TE*2075550100",
    "NM1*40*2*ACME HEALTH PLAN*****46*ACME01",
    "HL*1**20*1",
    "PRV*BI*PXC*207Q00000X",
    "NM1*85*2*SUNRISE FAMILY MEDICINE*****XX*1234567893",
    "N3*100 MAIN ST",
    "N4*PORTLAND*ME*04101",
    "REF*EI*123456789",
    # Subscriber 1 (patient is the subscriber): two claims
    "HL*2*1*22*0",
    "SBR*P*18*GRP7788******CI",
    "NM1*IL*1*DOE*JANE****MI*MBR100200",
    "N3*12 OAK ST",
    "N4*PORTLAND*ME*04102",
    "DMG*D8*19800101*F",
    "NM1*PR*2*ACME HEALTH PLAN*****PI*ACME01",
    "CLM*PCN1001*250***11:B:1*Y*A*Y*Y",
    "REF*EA*MRN12345",
    "HI*ABK:J069*ABF:R509",
    "LX*1",
    "SV1*HC:99213*150*UN*1***1:2",
    "DTP*472*D8*20261101",
    "LX*2",
    "SV1*HC:87880*100*UN*1***1",
    "DTP*472*D8*20261101",
    "CLM*PCN1002*320***11:B:1*Y*A*Y*Y",
    "REF*EA*MRN12345",
    "HI*ABK:M5450",
    "LX*1",
    "SV1*HC:72148*320*UN*1***1",
    "DTP*472*D8*20261102",
    # Subscriber 2: two claims, the second never gets a remittance
    "HL*3*1*22*0",
    "SBR*P*18*GRP7788******CI",
    "NM1*IL*1*ROE*RICHARD****MI*MBR300400",
    "DMG*D8*19720315*M",
    "NM1*PR*2*ACME HEALTH PLAN*****PI*ACME01",
    "CLM*PCN1003*180***11:B:1*Y*A*Y*Y",
    "REF*EA*MRN67890",
    "HI*ABK:I10*ABF:R0789",
    "LX*1",
    "SV1*HC:99214*130*UN*1***1:2",
    "DTP*472*D8*20261103",
    "LX*2",
    "SV1*HC:93000*50*UN*1***1",
    "DTP*472*D8*20261103",
    "CLM*PCN1004*95***11:B:1*Y*A*Y*Y",
    "REF*EA*MRN67890",
    "HI*ABK:I10",
    "LX*1",
    "SV1*HC:99212*95*UN*1***1",
    "DTP*472*D8*20261028",
]

REMIT_835 = [
    "BPR*I*255*C*ACH*CCP*01*999999999*DA*000111222*1999999999**01*999999998*DA*000333444*20261120",
    "TRN*1*EFT20261120A*1999999999",
    "DTM*405*20261119",
    "N1*PR*ACME HEALTH PLAN",
    "N3*1 INSURANCE WAY",
    "N4*HARTFORD*CT*06101",
    "PER*BL*PROVIDER SERVICES*TE*8005550199",
    "N1*PE*SUNRISE FAMILY MEDICINE*XX*1234567893",
    "LX*1",
    # Paid: contractual write-down plus deductible and coinsurance
    "CLP*PCN1001*1*250*175*50*12*ACMECLM0001*11*1",
    "NM1*QC*1*DOE*JANE****MI*MBR100200",
    "DTM*232*20261101",
    "SVC*HC:99213*150*105**1",
    "DTM*472*20261101",
    "CAS*CO*45*15",
    "CAS*PR*1*30",
    "SVC*HC:87880*100*70**1",
    "DTM*472*20261101",
    "CAS*CO*45*10",
    "CAS*PR*2*20",
    # Denied: no prior authorization for the MRI
    "CLP*PCN1002*4*320*0*0*12*ACMECLM0002*11*1",
    "NM1*QC*1*DOE*JANE****MI*MBR100200",
    "DTM*232*20261102",
    "SVC*HC:72148*320*0**1",
    "DTM*472*20261102",
    "CAS*CO*197*320",
    "LQ*HE*M62",
    # Partial denial: ECG bundled into the office visit
    "CLP*PCN1003*1*180*80*20*12*ACMECLM0003*11*1",
    "NM1*QC*1*ROE*RICHARD****MI*MBR300400",
    "DTM*232*20261103",
    "SVC*HC:99214*130*80**1",
    "DTM*472*20261103",
    "CAS*CO*45*30",
    "CAS*PR*3*20",
    "SVC*HC:93000*50*0**1",
    "DTM*472*20261103",
    "CAS*CO*97*50",
    "LQ*HE*M15",
]

ADT = (
    "MSH|^~\\&|SUNRISE_EHR|SUNRISE|CLAIMBRIDGE|CB|20261101083000||ADT^A04^ADT_A01|MSG0001|P|2.5.1\n"
    "EVN|A04|20261101083000\n"
    "PID|1||MRN12345^^^SUNRISE^MR~MBR100200^^^ACME^MB||DOE^JANE^A||19800101|F|||"
    "12 OAK ST^^PORTLAND^ME^04102||(207)555-0142\n"
    "PV1|1|O|CLINIC^^^SUNRISE||||1234567893^SMITH^ALAN^^^^MD\n"
    "MSH|^~\\&|SUNRISE_EHR|SUNRISE|CLAIMBRIDGE|CB|20261103091500||ADT^A04^ADT_A01|MSG0002|P|2.5.1\n"
    "EVN|A04|20261103091500\n"
    "PID|1||MRN67890^^^SUNRISE^MR~MBR300400^^^ACME^MB||ROE^RICHARD||19720315|M|||"
    "40 PINE ST^^SOUTH PORTLAND^ME^04106||(207)555-0177\n"
    "PV1|1|O|CLINIC^^^SUNRISE||||1234567893^SMITH^ALAN^^^^MD\n"
)

if __name__ == "__main__":
    (HERE / "837p_sample.x12").write_text(
        interchange("SFM001", "ACME01", "20261105", "0930", "101", "HC", "1001",
                    "005010X222A1", "837", CLAIMS_837P)
    )
    (HERE / "835_sample.x12").write_text(
        interchange("ACME01", "SFM001", "20261120", "1200", "201", "HP", "2001",
                    "005010X221A1", "835", REMIT_835)
    )
    (HERE / "adt_registrations.hl7").write_text(ADT)
    print("Samples written to", HERE)
