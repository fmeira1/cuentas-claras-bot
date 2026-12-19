"""Saca texto de comprobantes (imagen o PDF) con OCR local. Nada sale de la PC."""
import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from comprobante import interpretar

AQUI = Path(__file__).parent
MAX_LADO = 2500  # el OCR de Windows rechaza imagenes mas grandes (~2600 px)


def ocr(imagenes):
    """Lista de imagenes PIL -> lista de listas de lineas."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp).resolve()
        rutas = []
        for i, im in enumerate(imagenes):
            ruta = tmp / f"{i}.png"
            im.save(ruta)
            rutas.append(str(ruta))
        lista, salida = tmp / "lista.txt", tmp / "salida.json"
        lista.write_text("\n".join(rutas), encoding="utf-8")
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(AQUI / "ocr.ps1"), "-Lista", str(lista), "-Salida", str(salida)],
            capture_output=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode or not salida.exists():
            raise RuntimeError("Fallo el OCR de Windows: " + r.stderr.decode("cp850", "replace")[:300])
        datos = json.loads(salida.read_text(encoding="utf-8-sig"))
    out = []
    for ruta in rutas:
        v = datos.get(ruta) or []
        out.append([v] if isinstance(v, str) else list(v))
    return out


def _preparar(im, escala=1.0):
    im = ImageOps.exif_transpose(im).convert("RGB")
    escala = min(escala, MAX_LADO / max(im.size))
    if abs(escala - 1) > 0.01:
        im = im.resize((round(im.width * escala), round(im.height * escala)), Image.LANCZOS)
    return im


def leer_imagen(im, yo):
    """Lee a tamano normal y, si falta algo, reintenta ampliada y completa los huecos."""
    c = interpretar(ocr([_preparar(im)])[0], yo)
    if c.completo:
        return c
    c2 = interpretar(ocr([_preparar(im, 2.0)])[0], yo)
    return c.completar(c2)


def leer_archivo(ruta, yo):
    ruta = Path(ruta)
    if ruta.suffix.lower() != ".pdf":
        with Image.open(ruta) as im:
            return leer_imagen(im, yo)
    import fitz
    with fitz.open(ruta) as doc:
        if doc.page_count == 0:
            raise ValueError("PDF vacio")
        pagina = doc[0]
        lineas = [l.strip() for l in pagina.get_text().splitlines() if l.strip()]
        c = interpretar(lineas, yo)
        if c.completo:
            return c
        pix = pagina.get_pixmap(dpi=200)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return c.completar(leer_imagen(im, yo))
