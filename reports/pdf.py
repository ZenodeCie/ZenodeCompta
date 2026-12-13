"""Rapport financier A4, avec annexe des pièces justificatives."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path

from django.utils import timezone
from fpdf import FPDF
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from treasury.models import Organization

from .statements import claim_amount

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT = FONT_DIR / "DejaVuSans.ttf"
FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"

INK = (20, 16, 22)
PURPLE = (92, 57, 104)
MUTED = (110, 96, 118)
WHITE = (255, 255, 255)
ZEBRA = (245, 240, 247)
INCOME = (30, 110, 72)
EXPENSE = (150, 64, 52)

IMAGE_SUFFIXES = {"jpg", "jpeg", "png", "webp"}
UNREADABLE = "Cette pièce n'a pas pu être intégrée."


def money(value):
    quantized = Decimal(value).quantize(Decimal("0.01"))
    sign = "−" if quantized < 0 else ""
    whole, frac = f"{abs(quantized):.2f}".split(".")
    groups = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    return f"{sign}{' '.join(reversed(groups))},{frac} €"


def percent_fr(value):
    return f"{Decimal(value):.1f}".replace(".", ",") + " %"


def fr_date(day):
    if day is None:
        return ""
    return day.strftime("%d/%m/%Y")


def report_filename(label):
    cleaned = "".join(
        char if char.isascii() and (char.isalnum() or char in "-_") else "-" for char in label
    )
    cleaned = cleaned.strip("-") or "exercice"
    return f"rapport-{cleaned}.pdf"


class Doc(FPDF):
    def __init__(self, running_title=""):
        super().__init__(format="A4", unit="mm")
        self.running_title = running_title
        self.set_auto_page_break(auto=True, margin=16)
        self.set_margins(15, 16, 15)
        self.add_font("DejaVu", "", str(FONT))
        self.add_font("DejaVu", "B", str(FONT_BOLD))

    def header(self):
        if self.page_no() == 1 or not self.running_title:
            return
        self.set_font("DejaVu", "", 8)
        self.set_text_color(*MUTED)
        self.cell(0, 6, self.running_title, new_x="LMARGIN", new_y="NEXT")
        self.ln(1)
        self.set_text_color(*INK)

    @property
    def content_width(self):
        return self.w - self.l_margin - self.r_margin


def _output(doc):
    return bytes(doc.output())


def _clip(doc, text, width):
    text = " ".join(str(text or "").split())
    if doc.get_string_width(text) <= width - 1.2:
        return text
    ellipsis = "…"
    while text and doc.get_string_width(text + ellipsis) > width - 1.2:
        text = text[:-1]
    return (text + ellipsis) if text else ellipsis


def _section(doc, title):
    if doc.get_y() > doc.page_break_trigger - 24:
        doc.add_page()
    doc.ln(3)
    doc.set_font("DejaVu", "B", 14)
    doc.set_text_color(*PURPLE)
    doc.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    doc.set_draw_color(196, 155, 203)
    y = doc.get_y()
    doc.line(doc.l_margin, y, doc.w - doc.r_margin, y)
    doc.ln(3)
    doc.set_text_color(*INK)


def _paragraph(doc, text, size=10):
    doc.set_font("DejaVu", "", size)
    doc.set_text_color(*INK)
    doc.multi_cell(doc.content_width, 5, text, new_x="LMARGIN", new_y="NEXT")
    doc.ln(1)


def _muted(doc, text):
    doc.set_font("DejaVu", "", 9)
    doc.set_text_color(*MUTED)
    doc.multi_cell(doc.content_width, 5, text, new_x="LMARGIN", new_y="NEXT")
    doc.set_text_color(*INK)
    doc.ln(1)


def _table(doc, headers, rows, widths, aligns=None):
    if not rows:
        return
    aligns = aligns or ["L"] * len(headers)
    line_h = 6

    def paint_header():
        doc.set_font("DejaVu", "B", 8)
        doc.set_fill_color(*PURPLE)
        doc.set_text_color(*WHITE)
        for text, width in zip(headers, widths, strict=True):
            doc.cell(width, 7, _clip(doc, text, width), fill=True)
        doc.ln()
        doc.set_text_color(*INK)

    paint_header()
    doc.set_font("DejaVu", "", 8)
    for index, row in enumerate(rows):
        if doc.get_y() + line_h > doc.page_break_trigger:
            doc.add_page()
            paint_header()
            doc.set_font("DejaVu", "", 8)
        fill = index % 2 == 0
        if fill:
            doc.set_fill_color(*ZEBRA)
        for text, width, align in zip(row, widths, aligns, strict=True):
            doc.cell(width, line_h, _clip(doc, text, width), align=align, fill=fill)
        doc.ln()
    doc.ln(2)


def _amount_or_blank(value):
    if not value:
        return ""
    return money(value)


def _cover(doc, report, include_receipts):
    organization = Organization.get()
    name = organization.name or "Association"
    year = report.fiscal_year
    doc.add_page()
    doc.set_font("DejaVu", "", 11)
    doc.set_text_color(*PURPLE)
    doc.cell(0, 8, "Zenode Compta", new_x="LMARGIN", new_y="NEXT")
    doc.ln(6)
    doc.set_text_color(*INK)
    doc.set_font("DejaVu", "B", 22)
    doc.multi_cell(doc.content_width, 10, name, new_x="LMARGIN", new_y="NEXT")
    doc.ln(2)
    doc.set_font("DejaVu", "", 13)
    doc.set_text_color(*PURPLE)
    doc.cell(0, 7, "Rapport financier", new_x="LMARGIN", new_y="NEXT")
    doc.set_font("DejaVu", "B", 16)
    doc.cell(0, 8, f"Exercice {year.label}", new_x="LMARGIN", new_y="NEXT")
    doc.set_font("DejaVu", "", 11)
    doc.set_text_color(*INK)
    state = "Exercice clôturé" if year.is_closed else "Exercice en cours"
    doc.cell(
        0,
        6,
        f"Du {fr_date(year.start_date)} au {fr_date(year.end_date)} · {state}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    doc.set_text_color(*MUTED)
    doc.cell(
        0,
        6,
        f"Édité le {fr_date(timezone.localdate())}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    doc.ln(6)
    doc.set_text_color(*INK)
    _kpi(doc, report)
    doc.ln(4)
    _paragraph(
        doc,
        f"{report.transaction_count} opération(s) · "
        f"justificatifs {percent_fr(report.receipt_rate)} · "
        f"pointage {percent_fr(report.reconciled_rate)} · "
        f"{report.receipt_count} pièce(s).",
    )
    if include_receipts and report.receipt_count:
        _muted(
            doc,
            "Les pièces justificatives sont jointes à la fin de ce document, "
            "dans l'ordre du journal.",
        )
    elif report.receipt_count:
        _muted(doc, "Cette version ne contient pas les pièces justificatives.")
    else:
        _muted(doc, "Aucune pièce justificative n'est attachée aux opérations de l'exercice.")


def _kpi(doc, report):
    statement = report.statement
    figures = [
        ("Recettes", money(statement.total_income), INCOME),
        ("Dépenses", money(statement.total_expenses), EXPENSE),
        ("Résultat", money(statement.result), INCOME if statement.result >= 0 else EXPENSE),
        (
            f"Trésorerie au {fr_date(report.fiscal_year.end_date)}",
            money(report.closing_treasury),
            INK,
        ),
    ]
    width = doc.content_width / 2 - 2
    start_x = doc.l_margin
    start_y = doc.get_y()
    for index, (label, value, color) in enumerate(figures):
        column = index % 2
        row = index // 2
        x = start_x + column * (width + 4)
        y = start_y + row * 18
        doc.set_xy(x, y)
        doc.set_font("DejaVu", "", 8)
        doc.set_text_color(*MUTED)
        doc.cell(width, 5, label)
        doc.set_xy(x, y + 5)
        doc.set_font("DejaVu", "B", 12)
        doc.set_text_color(*color)
        doc.cell(width, 8, value)
    doc.set_xy(start_x, start_y + 38)
    doc.set_text_color(*INK)


def _income_section(doc, report):
    _section(doc, "Compte de résultat")
    statement = report.statement
    _paragraph(
        doc,
        "Recettes et dépenses de l'exercice, hors virements internes. "
        "Les abandons de frais ne passent pas par la trésorerie.",
    )
    if report.income_shares:
        _table(
            doc,
            ["Recettes", "Montant", "Part"],
            [[row.name, money(row.amount), percent_fr(row.share)] for row in report.income_shares],
            [110, 35, 35],
            ["L", "R", "R"],
        )
    else:
        _muted(doc, "Aucune recette.")
    if report.expense_shares:
        _table(
            doc,
            ["Dépenses", "Montant", "Part"],
            [[row.name, money(row.amount), percent_fr(row.share)] for row in report.expense_shares],
            [110, 35, 35],
            ["L", "R", "R"],
        )
    else:
        _muted(doc, "Aucune dépense.")
    _paragraph(
        doc,
        f"Total des recettes {money(statement.total_income)} · "
        f"total des dépenses {money(statement.total_expenses)} · "
        f"résultat {money(statement.result)}.",
    )
    if statement.waived_claims:
        _paragraph(
            doc,
            f"Abandons de frais (dons des bénévoles, hors trésorerie) : "
            f"{money(statement.total_waived)}.",
        )


def _treasury_section(doc, report):
    _section(doc, "Situation de trésorerie")
    _paragraph(
        doc,
        f"Solde d'ouverture {money(report.opening_treasury)} · "
        f"solde de clôture {money(report.closing_treasury)} · "
        f"variation {money(report.treasury_variation)}.",
    )
    _table(
        doc,
        ["Compte", "Ouverture", "Recettes", "Dépenses", "Virements", "Clôture"],
        [
            [
                row.account.name,
                money(row.opening),
                money(row.income),
                money(row.expenses),
                money(row.net_transfers),
                money(row.closing),
            ]
            for row in report.accounts
        ],
        [40, 28, 28, 28, 28, 28],
        ["L", "R", "R", "R", "R", "R"],
    )
    for row in report.accounts:
        _section(doc, f"Relevé — {row.account.name}")
        _muted(
            doc,
            f"Ouverture {money(row.opening)} · clôture {money(row.closing)}",
        )
        if row.statement.lines:
            _table(
                doc,
                ["Date", "Libellé", "Recette", "Dépense", "Solde"],
                [
                    [
                        fr_date(line.date),
                        line.label,
                        _amount_or_blank(line.credit),
                        _amount_or_blank(line.debit),
                        money(line.balance),
                    ]
                    for line in row.statement.lines
                ],
                [24, 76, 26, 26, 28],
                ["L", "L", "R", "R", "R"],
            )
        else:
            _muted(doc, "Aucun mouvement sur cet exercice.")


def _months_section(doc, report):
    _section(doc, "Évolution mensuelle")
    _table(
        doc,
        ["Mois", "Recettes", "Dépenses", "Résultat"],
        [
            [month.label, money(month.income), money(month.expenses), money(month.result)]
            for month in report.months
        ],
        [60, 40, 40, 40],
        ["L", "R", "R", "R"],
    )
    previous = report.previous
    if previous is None:
        _muted(doc, "Pas d'exercice immédiatement précédent : comparaison N-1 indisponible.")
        return
    _section(doc, f"Comparaison avec {previous.fiscal_year.label}")
    _table(
        doc,
        ["", previous.fiscal_year.label, report.fiscal_year.label, "Écart"],
        [
            [
                "Recettes",
                money(previous.total_income),
                money(report.statement.total_income),
                money(report.income_delta),
            ],
            [
                "Dépenses",
                money(previous.total_expenses),
                money(report.statement.total_expenses),
                money(report.expense_delta),
            ],
            [
                "Résultat",
                money(previous.result),
                money(report.statement.result),
                money(report.result_delta),
            ],
        ],
        [40, 46, 46, 48],
        ["L", "R", "R", "R"],
    )


def _journal_section(doc, report):
    _section(doc, "Journal des opérations")
    if not report.journal:
        _muted(doc, "Aucune opération sur cet exercice.")
    _table(
        doc,
        ["Date", "Compte", "Libellé", "Catégorie", "Recette", "Dépense"],
        [
            [
                fr_date(entry.date),
                entry.account.name,
                entry.label,
                entry.category.name,
                money(entry.amount) if entry.is_income else "",
                "" if entry.is_income else money(entry.amount),
            ]
            for entry in report.journal
        ],
        [22, 30, 48, 32, 24, 24],
        ["L", "L", "L", "L", "R", "R"],
    )
    _section(doc, "Virements internes")
    _muted(doc, "Ces mouvements ne modifient ni les recettes ni les dépenses.")
    if not report.transfers:
        _muted(doc, "Aucun virement interne.")
    _table(
        doc,
        ["Date", "Débit", "Crédit", "Libellé", "Montant"],
        [
            [
                fr_date(transfer.date),
                transfer.from_account.name,
                transfer.to_account.name,
                transfer.label,
                money(transfer.amount),
            ]
            for transfer in report.transfers
        ],
        [24, 38, 38, 46, 34],
        ["L", "L", "L", "L", "R"],
    )


def _claims_section(doc, report):
    _section(doc, "Notes de frais")
    if not report.claim_buckets and not report.open_claims:
        _muted(doc, "Aucune note de frais réglée sur cet exercice, et aucune note encore ouverte.")
    for bucket in report.claim_buckets:
        _paragraph(doc, f"{bucket.label} · {bucket.count} · {money(bucket.amount)}")
        _table(
            doc,
            ["N°", "Demandeur", "Objet", "Date", "Montant"],
            [
                [
                    claim.number,
                    claim.requester_display,
                    claim.title,
                    fr_date(claim.settled_on),
                    money(claim_amount(claim)),
                ]
                for claim in bucket.claims
            ],
            [22, 40, 58, 26, 34],
            ["L", "L", "L", "L", "R"],
        )
    if report.open_claims:
        _paragraph(
            doc,
            f"Encore ouvertes (hors exercice réglé) : {len(report.open_claims)} · "
            f"{money(report.open_claims_amount)}.",
        )
        _table(
            doc,
            ["N°", "Demandeur", "Objet", "Statut", "Montant"],
            [
                [
                    claim.number,
                    claim.requester_display,
                    claim.title,
                    claim.get_status_display(),
                    money(claim_amount(claim)),
                ]
                for claim in report.open_claims
            ],
            [22, 40, 52, 36, 30],
            ["L", "L", "L", "L", "R"],
        )


def _control_table(doc, entries, empty):
    if not entries:
        _muted(doc, empty)
        return
    _table(
        doc,
        ["Date", "Libellé", "Compte", "Montant"],
        [
            [fr_date(entry.date), entry.label, entry.account.name, money(entry.amount)]
            for entry in entries
        ],
        [24, 80, 42, 34],
        ["L", "L", "L", "R"],
    )


def _controls_section(doc, report):
    _section(doc, "Contrôles")
    _paragraph(doc, "Opérations sans justificatif")
    _control_table(doc, report.missing, "Toutes les opérations ont un justificatif.")
    _paragraph(doc, "Opérations non pointées")
    _control_table(doc, report.unreconciled, "Toutes les opérations sont pointées.")


def _recurring_section(doc, report):
    _section(doc, "Paiements réguliers actifs")
    _muted(doc, "Échéances encore en cours. Ce n'est pas un budget prévisionnel.")
    if not report.recurring:
        _muted(doc, "Aucun paiement régulier actif.")
    _table(
        doc,
        ["Libellé", "Compte", "Montant", "Fréquence", "Prochaine"],
        [
            [
                payment.label,
                payment.account.name,
                money(payment.amount),
                payment.get_frequency_display(),
                fr_date(payment.next_date),
            ]
            for payment in report.recurring
        ],
        [52, 36, 30, 34, 28],
        ["L", "L", "R", "L", "L"],
    )


def _narrative(report, include_receipts):
    year = report.fiscal_year
    organization = Organization.get()
    title = f"{organization.name or 'Association'} — Exercice {year.label}"
    doc = Doc(title)
    _cover(doc, report, include_receipts)
    _income_section(doc, report)
    _treasury_section(doc, report)
    _months_section(doc, report)
    _journal_section(doc, report)
    _claims_section(doc, report)
    _controls_section(doc, report)
    _recurring_section(doc, report)
    if include_receipts:
        _section(doc, "Annexe — pièces justificatives")
        if report.receipt_count:
            _muted(doc, "Chaque pièce est précédée d'une page de garde.")
        else:
            _muted(doc, "Aucune pièce à joindre.")
    return _output(doc)


def _suffix(receipt):
    name = receipt.original_name or receipt.file.name or ""
    return Path(name).suffix.lower().lstrip(".")


def _read_receipt(receipt):
    try:
        with receipt.file.open("rb") as handle:
            return handle.read()
    except OSError:
        return None


def _jpeg(data):
    image = Image.open(BytesIO(data))
    image.load()
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        image = background
    elif image.mode != "RGB":
        image = image.convert("RGB")
    output = BytesIO()
    image.save(output, format="JPEG", quality=85)
    output.seek(0)
    return output


def _load_pdf(data):
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and reader.decrypt("") == 0:
        raise PdfReadError("encrypted")
    if not reader.pages:
        raise PdfReadError("empty")
    _ = reader.pages[0].mediabox
    return reader


def _slip(transaction, receipt, message, image=None):
    doc = Doc("")
    doc.add_page()
    doc.set_text_color(*PURPLE)
    doc.set_font("DejaVu", "B", 16)
    doc.cell(0, 10, "Pièce justificative", new_x="LMARGIN", new_y="NEXT")
    doc.set_text_color(*INK)
    doc.set_font("DejaVu", "", 11)
    kind = "Recette" if transaction.is_income else "Dépense"
    lines = [
        f"Opération du {fr_date(transaction.date)}",
        transaction.label,
        f"{transaction.account.name} · {kind} {money(transaction.amount)}",
        f"Fichier : {receipt.original_name or receipt.file.name}",
    ]
    if transaction.payee:
        lines.insert(2, f"Tiers : {transaction.payee}")
    for line in lines:
        doc.multi_cell(doc.content_width, 6, line, new_x="LMARGIN", new_y="NEXT")
    doc.ln(2)
    if image is not None:
        top = doc.get_y() + 2
        height = doc.h - 18 - top
        if height > 20:
            doc.image(
                image,
                x=doc.l_margin,
                y=top,
                w=doc.content_width,
                h=height,
                keep_aspect_ratio=True,
            )
        else:
            doc.set_text_color(*EXPENSE)
            doc.multi_cell(doc.content_width, 6, UNREADABLE, new_x="LMARGIN", new_y="NEXT")
    elif message:
        doc.set_text_color(*MUTED if message != UNREADABLE else EXPENSE)
        doc.multi_cell(doc.content_width, 6, message, new_x="LMARGIN", new_y="NEXT")
    return _output(doc)


def _receipt_parts(report):
    parts = []
    for transaction in report.journal:
        for receipt in transaction.receipts.all():
            try:
                parts.extend(_documents_for(transaction, receipt))
            except (OSError, PdfReadError, UnidentifiedImageError, ValueError):
                parts.append(_slip(transaction, receipt, UNREADABLE))
    return parts


def _documents_for(transaction, receipt):
    data = _read_receipt(receipt)
    if data is None:
        return [_slip(transaction, receipt, "Le fichier est introuvable.")]
    suffix = _suffix(receipt)
    if suffix in IMAGE_SUFFIXES:
        try:
            image = _jpeg(data)
        except (UnidentifiedImageError, OSError, ValueError):
            return [_slip(transaction, receipt, UNREADABLE)]
        return [_slip(transaction, receipt, "", image=image)]
    if suffix == "pdf":
        try:
            reader = _load_pdf(data)
        except (PdfReadError, ValueError, OSError):
            return [_slip(transaction, receipt, UNREADABLE)]
        return [_slip(transaction, receipt, "Le document original suit."), reader]
    return [_slip(transaction, receipt, UNREADABLE)]


def _append(writer, part):
    if isinstance(part, PdfReader):
        writer.append(part)
        return
    writer.append(PdfReader(BytesIO(part)))


def _merge(parts):
    writer = PdfWriter()
    for part in parts:
        _append(writer, part)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _overlay(width, height, number, total):
    doc = Doc("")
    doc.set_auto_page_break(auto=False)
    doc.add_page(format=(width, height))
    doc.set_font("DejaVu", "", 8)
    doc.set_text_color(*MUTED)
    doc.set_y(max(2, height - 10))
    doc.cell(0, 5, f"{number} / {total}", align="C")
    return _output(doc)


def _stamp(payload):
    reader = PdfReader(BytesIO(payload))
    total = len(reader.pages)
    writer = PdfWriter(clone_from=reader)
    for index, page in enumerate(writer.pages, start=1):
        box = page.mediabox
        width = float(box.width) * 25.4 / 72
        height = float(box.height) * 25.4 / 72
        overlay = PdfReader(BytesIO(_overlay(width, height, index, total))).pages[0]
        page.merge_page(overlay)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def render_fiscal_pdf(report, *, include_receipts=True):
    parts = [_narrative(report, include_receipts)]
    if include_receipts:
        parts.extend(_receipt_parts(report))
    return _stamp(_merge(parts))
