"""Streamlit : tampon + paraphe automatiques sur les bons de commande PDF.

Lancer :  pip install -r requirements.txt
          streamlit run app.py
"""
import io
import zipfile
from pathlib import Path

import pdfplumber
import streamlit as st

from stamper import Options, parse_pages, process

HERE = Path(__file__).parent
DEFAULT_STAMP = HERE / "tampon.png"

st.set_page_config(page_title="Tampon & paraphe PDF", page_icon="🖋️", layout="wide")
st.title("🖋️ Tampon & paraphe automatiques")
st.caption("Ajoute le tampon sur les pages choisies et paraphe chaque case « Paraphe Vendeur ».")

# ---------- Réglages ----------
with st.sidebar:
    st.header("Réglages")

    st.subheader("Tampon")
    pages_txt = st.text_input("Pages à tamponner", "1, 21, 44, 55",
                              help="Ex. : 1, 21, 44, 55  ou  1, 20-22")
    stamp_file = st.file_uploader("Image du tampon (PNG/JPG)", type=["png", "jpg", "jpeg"],
                                  help="Vide = tampon par défaut (tampon.png)")
    stamp_scale = st.slider("Taille du tampon dans le cadre", 0.5, 1.0, 0.95, 0.05)

    st.subheader("Paraphe")
    mode = st.radio("Type de paraphe", ["Texte", "Image"], horizontal=True)
    paraphe_text, paraphe_img = "AR", None
    if mode == "Texte":
        paraphe_text = st.text_input("Initiales", "AR")
    else:
        f = st.file_uploader("Image du paraphe (PNG transparent conseillé)", type=["png", "jpg", "jpeg"])
        paraphe_img = f.getvalue() if f else None
    all_pages = st.checkbox("Parapher aussi les pages sans case (en bas à droite)", value=True)

    if stamp_file:
        stamp_bytes = stamp_file.getvalue()
    elif DEFAULT_STAMP.exists():
        stamp_bytes = DEFAULT_STAMP.read_bytes()
    else:
        stamp_bytes = None
    if stamp_bytes:
        st.image(stamp_bytes, caption="Tampon utilisé", width=200)
    else:
        st.warning("Aucun tampon : ajoute une image.")

# ---------- Fichiers ----------
pdfs = st.file_uploader("Bons de commande PDF", type=["pdf"], accept_multiple_files=True)

if not pdfs:
    st.info("Dépose un ou plusieurs PDF pour commencer.")
    st.stop()

try:
    stamp_pages = parse_pages(pages_txt)
except ValueError:
    st.error("Liste de pages invalide.")
    st.stop()

if mode == "Image" and not paraphe_img:
    st.warning("Ajoute l'image du paraphe dans la barre latérale.")
    st.stop()

opts = Options(
    stamp_pages=stamp_pages,
    stamp_image=stamp_bytes,
    paraphe_text=paraphe_text,
    paraphe_image=paraphe_img,
    paraphe_all_pages=all_pages,
    stamp_scale=stamp_scale,
)

results = []
for f in pdfs:
    try:
        out, reports = process(f.getvalue(), opts)
        results.append((f.name, out, reports))
    except Exception as e:  # noqa: BLE001
        st.error(f"{f.name} : erreur — {e}")

if not results:
    st.stop()


def out_name(name: str) -> str:
    stem = name[:-4] if name.lower().endswith(".pdf") else name
    return f"{stem}_AR.pdf"


# ---------- Téléchargement ----------
if len(results) > 1:
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, out, _ in results:
            z.writestr(out_name(name), out)
    st.download_button("⬇️ Tout télécharger (ZIP)", zbuf.getvalue(), "bons_tamponnes.zip",
                       "application/zip", type="primary")

for name, out, reports in results:
    with st.expander(f"📄 {name} — {len(reports)} pages", expanded=len(results) == 1):
        n_case = sum(r.paraphe == "case" for r in reports)
        n_def = sum(r.paraphe == "défaut" for r in reports)
        stamped = [r for r in reports if r.tampon]
        c1, c2, c3 = st.columns(3)
        c1.metric("Paraphes dans une case", n_case)
        c2.metric("Paraphes position par défaut", n_def)
        c3.metric("Tampons posés", len(stamped))

        missing = [p for p in stamp_pages if p > len(reports)]
        if missing:
            st.warning(f"Pages absentes du document : {missing}")
        not_found = [r.page for r in stamped if r.tampon == "défaut"]
        if not_found:
            st.warning(f"Cadre « Cachet » non trouvé (tampon posé en position par défaut) : pages {not_found}")
        if stamped:
            st.write("Tampons : " + " · ".join(f"p.{r.page} → {r.tampon}" for r in stamped))

        st.download_button("⬇️ Télécharger le PDF", out, out_name(name), "application/pdf",
                           key=f"dl_{name}", type="primary" if len(results) == 1 else "secondary")

        # Aperçu
        preview_pages = sorted({1, *[p for p in stamp_pages if p <= len(reports)]})
        sel = st.multiselect("Aperçu des pages", list(range(1, len(reports) + 1)),
                             default=preview_pages, key=f"pv_{name}")
        if sel:
            with pdfplumber.open(io.BytesIO(out)) as pdf:
                cols = st.columns(min(len(sel), 4))
                for i, p in enumerate(sel):
                    img = pdf.pages[p - 1].to_image(resolution=70).original
                    cols[i % len(cols)].image(img, caption=f"Page {p}")
