"""Write data/sample_roster.xlsx: our own one-invitation example roster in the brief's input
format (sheets Creators and Invitations, same columns). Used by the tests, the demo and the README.

    python -m scripts.make_sample_roster
"""
from pathlib import Path

from openpyxl import Workbook

OUT = Path(__file__).resolve().parents[1] / "data" / "sample_roster.xlsx"


def build() -> Workbook:
    wb = Workbook()
    cr = wb.active
    cr.title = "Creators"
    cr.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
    cr.append(["C001", "Riya Kapoor", "riya.kapoor@example.com", "Skincare", 10000, 14000])
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    inv.append(["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", "manager@example.com"])
    return wb


def build_broken() -> Workbook:
    """A roster with typical mistakes, to show the rejection path."""
    wb = Workbook()
    cr = wb.active
    cr.title = "Creators"
    cr.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee"])
    cr.append(["C001", "Riya Kapoor", "riya.kapoor@example.com", "Skincare", 10000, 14000])
    cr.append(["C002", "Aman Shah", "", "Haircare", 8000, 12000])               # no email
    cr.append(["C003", "Neha Iyer", "neha.iyer@example.com", "Wellness", 16000, 12000])  # standard above max
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    inv.append(["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", "manager@example.com"])
    inv.append(["INV-002", "C002", "Glow Serum Launch", "1 Reel", "2026-12-15", "manager@example.com"])
    inv.append(["INV-003", "C003", "Glow Serum Launch", "2 Stories", "2026-12-15", ""])          # no manager email
    inv.append(["INV-004", "C999", "Glow Serum Launch", "1 Reel", "2026-12-15", "manager@example.com"])  # unknown creator
    return wb


if __name__ == "__main__":
    build().save(OUT)
    build_broken().save(OUT.with_name("broken_roster.xlsx"))
    print(f"wrote {OUT} and broken_roster.xlsx")
