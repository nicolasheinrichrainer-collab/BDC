"""Moteur : ajoute un tampon sur certaines pages et un paraphe dans les cases
« Paraphe Vendeur » d'un bon de commande PDF (format Spoticar).

Dépendances : pdfplumber, pypdf, reportlab, pillow
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber
from PIL import Image
from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

# Libellés des cadres où poser le tampon, par ordre de priorité.
STAMP_LABELS = [
    "Cachet et Signature du Vendeur",
    "Cachet de l'Apporteur d'Affaires",
    "Cachet du Vendeur",
]


@dataclass
class Box:
    x0: float
    top: float
    x1: float
    bottom: float

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.bottom - self.top


@dataclass
class PageReport:
    page: int
    paraphe: str = ""  # "case", "défaut" ou ""
    tampon: str = ""   # libellé du cadre utilisé, "défaut" ou ""


@dataclass
class Options:
    stamp_pages: list[int] = field(default_factory=lambda: [1, 21, 44, 55])
    stamp_image: bytes | None = None
    paraphe_text: str = "AR"
    paraphe_image: bytes | None = None
    paraphe_all_pages: bool = True       # parapher aussi les pages sans case
    stamp_scale: float = 0.95            # part de la zone libre occupée par le tampon
    paraphe_color: tuple = (0.05, 0.1, 0.45)


def _norm(s: str) -> str:
    return re.sub(r"[’'`]", "'", s).lower()


def _find_phrase(words, phrase):
    """Retourne la liste des mots (dicts pdfplumber) qui forment la phrase."""
    target = _norm(phrase).split()
    toks = [_norm(w["text"]) for w in words]
    n = len(target)
    for i in range(len(toks) - n + 1):
        if toks[i:i + n] == target:
            return words[i:i + n]
    return None


def _rects(page):
    out = [Box(r["x0"], r["top"], r["x1"], r["bottom"]) for r in page.rects]
    # Certains cadres sont dessinés en traits : on les ignore, les rects suffisent ici.
    return out


def find_paraphe_box(page) -> Box | None:
    words = page.extract_words()
    hit = _find_phrase(words, "Paraphe Vendeur")
    if not hit:
        return None
    label = Box(hit[0]["x0"], min(w["top"] for w in hit), hit[-1]["x1"], max(w["bottom"] for w in hit))
    cy = (label.top + label.bottom) / 2
    best = None
    for r in _rects(page):
        if r.x0 >= label.x1 - 2 and r.top - 4 <= cy <= r.bottom + 4 and 15 < r.width < 120 and 8 < r.height < 60:
            if best is None or r.x0 < best.x0:
                best = r
    if best:
        return best
    # pas de rectangle trouvé : on vise juste à droite du libellé
    return Box(label.x1 + 6, label.top - 12, label.x1 + 46, label.bottom + 2)


def find_stamp_area(page) -> tuple[Box, str] | None:
    words = page.extract_words()
    rects = _rects(page)
    for lab in STAMP_LABELS:
        hit = _find_phrase(words, lab)
        if not hit:
            continue
        lx0 = hit[0]["x0"]
        ltop = min(w["top"] for w in hit)
        lbot = max(w["bottom"] for w in hit)
        cont = [r for r in rects
                if r.x0 - 3 <= lx0 and r.x1 + 3 >= hit[-1]["x1"]
                and r.top - 3 <= ltop and r.bottom + 3 >= lbot and r.width > 80]
        if not cont:
            continue
        box = min(cont, key=lambda r: r.width * r.height)
        # zone libre : du haut du cadre jusqu'au libellé (si le libellé est en bas)
        if ltop - box.top > box.bottom - lbot:
            area = Box(box.x0 + 4, box.top + 3, box.x1 - 4, ltop - 2)
        else:
            area = Box(box.x0 + 4, lbot + 2, box.x1 - 4, box.bottom - 3)
        return area, lab
    return None


def _fit(img_w, img_h, area: Box, scale: float):
    ratio = min(area.width / img_w, area.height / img_h) * scale
    w, h = img_w * ratio, img_h * ratio
    x = area.x0 + (area.width - w) / 2
    top = area.top + (area.height - h) / 2
    return x, top, w, h


def process(pdf_bytes: bytes, opts: Options) -> tuple[bytes, list[PageReport]]:
    # Les pages doivent appartenir au writer (obligatoire avec pypdf >= 7)
    writer = PdfWriter(clone_from=io.BytesIO(pdf_bytes))
    reports: list[PageReport] = []

    stamp_img = Image.open(io.BytesIO(opts.stamp_image)).convert("RGBA") if opts.stamp_image else None
    par_img = Image.open(io.BytesIO(opts.paraphe_image)).convert("RGBA") if opts.paraphe_image else None
    last_par_box: Box | None = None

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as plumb:
        for idx, (ppage, wpage) in enumerate(zip(plumb.pages, writer.pages)):
            num = idx + 1
            rep = PageReport(num)
            mb = wpage.mediabox
            ox, oy = float(mb.left), float(mb.bottom)
            pw, ph = float(mb.width), float(mb.height)

            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(pw, ph))
            drew = False

            def to_y(top, h):  # coordonnées pdfplumber (depuis le haut) -> reportlab
                return ph - top - h

            # --- tampon ---
            if stamp_img is not None and num in opts.stamp_pages:
                found = find_stamp_area(ppage)
                if found:
                    area, lab = found
                    rep.tampon = lab
                else:
                    area = Box(pw * 0.55, ph * 0.12, pw * 0.92, ph * 0.22)
                    rep.tampon = "défaut"
                x, top, w, h = _fit(*stamp_img.size, area, opts.stamp_scale)
                c.drawImage(ImageReader(stamp_img), x, to_y(top, h), w, h, mask="auto")
                drew = True

            # --- paraphe ---
            box = find_paraphe_box(ppage)
            if box:
                rep.paraphe = "case"
                last_par_box = box
            elif opts.paraphe_all_pages:
                # même position que la case « Paraphe Vendeur » habituelle (bas de page)
                x0 = last_par_box.x0 if last_par_box else 432
                x1 = last_par_box.x1 if last_par_box else 471
                box = Box(x0, ph - 43, x1, ph - 21)
                rep.paraphe = "défaut"
            if box:
                inner = Box(box.x0 + 2, box.top + 2, box.x1 - 2, box.bottom - 2)
                if par_img is not None:
                    x, top, w, h = _fit(*par_img.size, inner, 1.0)
                    c.drawImage(ImageReader(par_img), x, to_y(top, h), w, h, mask="auto")
                elif opts.paraphe_text.strip():
                    txt = opts.paraphe_text.strip()
                    c.setFillColorRGB(*opts.paraphe_color)
                    size = min(inner.height * 0.8, 14)
                    while size > 4 and c.stringWidth(txt, "Helvetica", size) > inner.width:
                        size -= 0.5
                    c.setFont("Helvetica", size)
                    cx = inner.x0 + inner.width / 2
                    cy = ph - (inner.top + inner.height / 2) - size * 0.35
                    c.drawCentredString(cx, cy, txt)
                drew = True

            c.save()
            if drew:
                overlay = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
                if ox or oy:
                    wpage.merge_transformed_page(overlay, Transformation().translate(ox, oy))
                else:
                    wpage.merge_page(overlay)
            reports.append(rep)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), reports


def parse_pages(text: str) -> list[int]:
    """'1, 21, 44-46' -> [1, 21, 44, 45, 46]"""
    pages = set()
    for part in re.split(r"[,; ]+", text.strip()):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.update(range(int(a), int(b) + 1))
        else:
            pages.add(int(part))
    return sorted(pages)
