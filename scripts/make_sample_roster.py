"""Write data/sample_roster.xlsx: our own one-invitation example roster in the brief's input
format (sheets Creators and Invitations, same columns). Used by the tests, the demo and the README.

    python -m scripts.make_sample_roster
"""
from pathlib import Path

from openpyxl import Workbook

OUT = Path(__file__).resolve().parents[1] / "data" / "sample_roster.xlsx"


def build_plain() -> Workbook:
    """The same one-invitation roster WITHOUT a creator_demand column (creators don't reply by themselves)."""
    wb = build()
    ws = wb["Creators"]
    ws.delete_cols(7)
    return wb


def build() -> Workbook:
    wb = Workbook()
    cr = wb.active
    cr.title = "Creators"
    cr.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee", "creator_demand"])
    cr.append(["C001", "Riya Kapoor", "riya.kapoor@example.com", "Skincare", 10000, 14000, "12000"])
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    inv.append(["INV-001", "C001", "Glow Serum Launch", "1 Reel and 2 Stories", "2026-12-15", "manager@example.com"])
    return wb


DEMO = [  # name, niche, standard, max, creator_demand (what the automatic creator does)
    ("Riya Kapoor", "Skincare", 10000, 14000, "yes"),
    ("Aman Shah", "Haircare", 8000, 12000, "11000"),
    ("Neha Iyer", "Skincare", 12000, 16000, "22000, min 16000"),
    ("Kabir Mehta", "Wellness", 9000, 12000, "25000"),
    ("Sana Qureshi", "Skincare", 10000, 14000, "Yes! But I'd need 3 months exclusivity in return."),
    ("Arjun Nair", "Grooming", 7000, 10000, "Happy to, 9k. Can you also use the reel in your ads?"),
    ("Meera Joshi", "Makeup", 11000, 15000, "stop emailing"),
    ("Ishaan Gupta", "Fitness", 6000, 9000, "no reply"),
    ("Tara Menon", "Skincare", 10000, 14000, "14000"),
    ("Vikram Rao", "Lifestyle", 9000, 13000, "no"),
    ("Ananya Das", "Skincare", 8000, 11000, "maybe"),
    ("Rohan Pillai", "Grooming", 7500, 10000, "10001"),
    ("Zoya Khan", "Makeup", 12000, 18000, "15000"),
    ("Dev Malhotra", "Fitness", 6000, 8000, "5000"),
    ("Kavya Reddy", "Skincare", 10000, 14000, "Can I do 1 reel instead of 1 reel + 2 stories?"),
    ("Nikhil Bose", "Lifestyle", 9000, 12000, "haan bhai, 11k mein kar dunga"),
    ("Pooja Sinha", "Skincare", 10000, 14000, "18000, min 13000"),
    ("Aditya Kulkarni", "Grooming", 8000, 11000, "no reply"),
    ("Fatima Sheikh", "Makeup", 11000, 15000, "yes"),
    ("Karan Bedi", "Wellness", 9000, 12000, "Sure, 10k + GST"),
]


def build_demo() -> Workbook:
    """20 creators whose demands cover every negotiation path in the brief."""
    wb = Workbook()
    cr = wb.active
    cr.title = "Creators"
    cr.append(["creator_id", "name", "email", "niche", "standard_fee", "max_fee", "creator_demand"])
    inv = wb.create_sheet("Invitations")
    inv.append(["invite_id", "creator_id", "campaign", "deliverables", "post_deadline", "manager_email"])
    for i, (name, niche, std, mx, demand) in enumerate(DEMO, 1):
        cid = f"C{i:03d}"
        email = name.lower().replace(" ", ".") + "@example.com"
        cr.append([cid, name, email, niche, std, mx, demand])
        inv.append([f"INV-{i:03d}", cid, "Glow Serum Launch", "1 Reel and 2 Stories", "2027-01-15", "brand.manager@glowleaf.in"])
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
    build_demo().save(OUT.with_name("demo_roster_20.xlsx"))
    build_plain().save(OUT.with_name("plain_roster.xlsx"))
    print(f"wrote {OUT} and broken_roster.xlsx")
