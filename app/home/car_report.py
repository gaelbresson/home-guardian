"""Rapport PDF du relevé annuel des recharges, à transmettre à la copropriété.

Une page : en-tête (identité saisie, exercice), récapitulatif (charges, énergie, coût, versé, solde),
détail mois par mois, puis la méthode de calcul et les prix du kWh appliqués.
"""

import calendar
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import car

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
INK, MUTE, LINE, SOFT, ACCENT = (colors.HexColor(c) for c in ("#17202b", "#5f6b7a", "#d5dbe2", "#f3f6f9", "#1f5fbf"))


def _month(m, short=False):
    name = MOIS[int(m[5:]) - 1]
    return f"{name[:4] + '.' if short and len(name) > 5 else name} {m[:4]}"


def _num(v, d=2):
    if v is None:
        return "—"
    s = f"{v:,.{d}f}".replace(",", " ").replace(".", ",")
    return s


def _eur(v):
    return "—" if v is None else _num(v, 2) + " €"


def build(end_year, frm=None, to=None):
    led = car.ledger()
    y = next((x for x in led["years"] if x["end_year"] == end_year), None)
    y = y and car.select(y, frm, to)
    if not y:
        return None
    ss = getSampleStyleSheet()
    base = ParagraphStyle("b", parent=ss["Normal"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
    small = ParagraphStyle("s", parent=base, fontSize=8, leading=10.5, textColor=MUTE, spaceAfter=3)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=16, leading=20, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=10, spaceAfter=5, textColor=ACCENT)
    right = ParagraphStyle("r", parent=small, alignment=TA_RIGHT)

    months = y["months"]
    first, last = months[0]["month"], months[-1]["month"]
    out = []
    out.append(Paragraph("Relevé des recharges du véhicule électrique", h1))
    pending = "" if y["complete"] else ' — <font color="#b45309">période en cours, montants provisoires</font>'
    out.append(Paragraph(f"{'Période' if y.get('partial_range') else 'Exercice'} du 1<super>er</super> {_month(first)} au {calendar.monthrange(int(last[:4]), int(last[5:]))[1]} {_month(last)}{pending}", base))
    if led["header"]:
        out.append(Paragraph(led["header"].replace("&", "&amp;").replace("<", "&lt;"), base))
    out.append(Paragraph(f"Établi le {datetime.now().strftime('%d/%m/%Y')}", small))

    # --- récapitulatif
    bal = y["balance"]
    bal_label = "Reste à payer" if bal > 0 else "Trop versé" if bal < 0 else "Solde"
    recap = [["Recharges", f"{y['total_count']}", "Coût de l'électricité (TTC)", _eur(y["total_cost"])],
             ["Énergie consommée", f"{_num(y['total_kwh'])} kWh", "Montants versés", _eur(y["total_paid"])],
             ["Prix moyen du kWh", f"{_num(y['avg_price'], 4)} €" if y.get("avg_price") else "—", bal_label, _eur(abs(bal))]]
    t = Table(recap, colWidths=[38 * mm, 42 * mm, 52 * mm, 42 * mm])
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9.5), ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("TEXTCOLOR", (0, 0), (0, -1), MUTE), ("TEXTCOLOR", (2, 0), (2, -1), MUTE),
        ("FONT", (1, 0), (1, -1), "Helvetica-Bold", 10), ("FONT", (3, 0), (3, -1), "Helvetica-Bold", 10),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("BACKGROUND", (2, 2), (3, 2), colors.HexColor("#fff4e5") if bal > 0 else colors.HexColor("#e8f5ec")),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8)]))
    out += [Paragraph("Récapitulatif", h2), t]

    # --- détail mensuel
    rows = [["Mois", "Recharges", "Énergie (kWh)", "Prix du kWh", "Coût TTC", "Versé", "Source"]]
    for r in months:
        src = {"manual": "relevé fourni", "renault": "relevé Renault"}.get(r["source"], "—")
        rows.append([_month(r["month"]).capitalize(), "—" if r["count"] is None else str(r["count"]), _num(r["kwh"]),
                     "—" if r["price"] is None else _num(r["price"], 4) + " €" + (" *" if r.get("price_stale") and r["kwh"] is not None else ""),
                     _eur(r["cost"]), _eur(r.get("paid")), src])
    rows.append(["Total", str(y["total_count"]), _num(y["total_kwh"]), "", _eur(y["total_cost"]), _eur(y["total_paid"]), ""])
    t = Table(rows, colWidths=[32 * mm, 20 * mm, 26 * mm, 24 * mm, 24 * mm, 22 * mm, 26 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9), ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, SOFT]),
        ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9), ("LINEABOVE", (0, -1), (-1, -1), 1, INK),
        ("ALIGN", (1, 0), (5, -1), "RIGHT"), ("TEXTCOLOR", (6, 1), (6, -1), MUTE), ("FONT", (6, 1), (6, -2), "Helvetica", 8),
        ("LINEBELOW", (0, 1), (-1, -2), 0.3, LINE), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    out += [Paragraph("Détail mensuel", h2), t]

    # --- méthode et prix appliqués
    periods = [p for i, p in enumerate(led["prices"]) if p["from"] <= last and
               (i + 1 == len(led["prices"]) or led["prices"][i + 1]["from"] > first)]
    plines = " · ".join(f"à partir de {_month(p['from'])} : {_num(p['price'], 4)} €/kWh" for p in periods)
    notes = [f"Énergie consommée : pour les mois relevés automatiquement, énergie reçue par la batterie (relevé constructeur) "
             f"majorée de {_num(led['uplift'])} % pour tenir compte des pertes de charge ; pour les autres mois, relevé fourni.",
             "Coût : énergie du mois × prix du kWh du tarif réglementé EDF « Tarif Bleu », option Base, TTC (compteur 3 à 6 kVA), "
             "en vigueur au 1<super>er</super> du mois. L'abonnement n'est pas compris.",
             f"Prix appliqués : {plines}."]
    if any(r.get("price_stale") and r["kwh"] is not None for r in months):
        notes.append("* Prix à confirmer : mois postérieur au dernier barème connu.")
    out += [Paragraph("Méthode de calcul", h2)] + [Paragraph(n, small) for n in notes]

    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(MUTE)
        canvas.drawString(18 * mm, 10 * mm, "Document généré par home-guardian")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                            title=f"Relevé des recharges {first[:4]}-{last[:4]}", author="home-guardian")
    doc.build(out, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
