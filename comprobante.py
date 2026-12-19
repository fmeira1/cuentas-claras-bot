"""Interpreta las lineas de texto de un comprobante de transferencia argentino."""
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date
from difflib import SequenceMatcher
from typing import Optional

MESES = {m: i + 1 for i, m in enumerate(
    "ene feb mar abr may jun jul ago sep oct nov dic".split())}
MESES["set"] = 9

ETIQ_ORIGEN = {"de", "desde", "origen", "envia", "cuenta origen", "ordenante", "remitente"}
ETIQ_DESTINO = {"para", "destino", "recibe", "destinatario", "cuenta destino",
                "titular cuenta destino", "beneficiario"}
# palabras que nunca aparecen en el nombre de una persona
NO_NOMBRE = set("""mercado pago pagos cuenta cuentas banco galicia santander macro bna naranja personal pay
 comprobante transferencia transferencias transferiste enviaste enviada enviado recibida dinero disponible
 numero operacion codigo referencia coelsa id motivo motiva varios concepto importe monto fecha hora hs
 origen destino para desde recibe envia destinatario titular alias cvu cbu cuit cuil cuitcuil caja ahorro
 datos informacion plazo acreditacion ejecucion debitado aprobado relacionadas acciones devolver
 muchas gracias mago asistente descarga app hace mensaje audio bancario billetera argentina bbva uala
 brubank inmediato recuerde consultar imprimir este servicio dni provincia nacion supervielle modo
 transaccion identificacion sri srl sa saldo tu mercadolibre libre compartir listo exitosa realizada
 supermercado factura total detalle vos por con en no""".split())


def sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", sin_acentos(s).lower())).strip()


@dataclass
class Yo:
    nombre: str

    def es(self, linea):
        palabras = norm(linea).split()
        mias = norm(self.nombre).split()
        # el apellido puede venir cortado o con una letra mal leida ('Juan Carlos Gome')
        return (len(mias) >= 2 and mias[0] in palabras
                and any(SequenceMatcher(None, mias[-1], p).ratio() >= 0.85 for p in palabras))


@dataclass
class Comprobante:
    es_comprobante: bool = False
    monto: Optional[float] = None
    fecha: Optional[date] = None
    otro: Optional[str] = None          # la otra persona
    entrante: Optional[bool] = None     # True: me transfirieron; False: transferi yo
    operacion: Optional[str] = None

    @property
    def completo(self):
        return bool(self.es_comprobante and self.monto and self.fecha and self.otro
                    and self.entrante is not None and self.operacion)

    def completar(self, b):
        cambios = {k: getattr(b, k) for k in ("monto", "fecha", "otro", "operacion")
                   if getattr(self, k) is None and getattr(b, k) is not None}
        # la direccion depende de haber visto a las dos partes: gana la lectura que las vio
        if self.entrante is None or (self.otro is None and b.otro is not None):
            cambios["entrante"] = b.entrante
        return replace(self, es_comprobante=self.es_comprobante or b.es_comprobante, **cambios)


def leer_monto(texto):
    """'80.ooo' -> 80000, '53.00000' -> 53000 (coma perdida), '16.22718' -> 16227.18"""
    t = re.sub(r"[oO]", "0", texto)
    t = re.sub(r"[lI|]", "1", t)
    t = re.sub(r"\s+(\d{2})$", r",\1", t.strip())       # centavos chiquitos: '12.500 00'
    t = t.replace(" ", "").strip(".,")
    if not re.fullmatch(r"\d[\d.,]*", t):
        return None
    centavos = 0
    m = re.fullmatch(r"(.+),(\d{1,2})", t)
    if m:
        t, centavos = m.group(1), int(m.group(2).ljust(2, "0"))
    elif m := re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)(\d{2})", t):
        t, centavos = m.group(1), int(m.group(2))
    elif m := re.fullmatch(r"(\d+)\.(\d{2})", t):
        t, centavos = m.group(1), int(m.group(2))
    entero = re.sub(r"[.,]", "", t)
    return int(entero) + centavos / 100 if entero else None


def _monto(lineas):
    for l in lineas:
        m = re.search(r"\$\s*([\doOlI][\doOlI.,]*(?:\s\d{2}(?!\d))?)", l)
        # 'CA $ N° 1234567' y 'CTA $ 012-345678/9' son cuentas, no montos
        if m and not re.search(r"\b(CA|CC|CTA|Ahorro)\s*\$", l, re.I):
            v = leer_monto(m.group(1))
            if v:
                return v
    return None


def _fecha(lineas, hoy):
    t = sin_acentos("\n".join(lineas)).lower()

    def num(s):
        return int(re.sub(r"[il|]", "1", s.replace("o", "0")))

    def armar(d, m, a):
        try:
            f = date(a + 2000 if a < 100 else a, m, d)
        except ValueError:
            return None
        return f if 2015 <= f.year and (f - hoy).days <= 1 else None

    d_ = r"(?<![\w])([\dilo|]{1,2})"
    mes = r"(ene|feb|mar|abr|may|jun|jul|ago|sep|set|oct|nov|dic)[a-z]*"
    for pat in (d_ + r"\s*(?:de\s+)" + mes + r"\.?\s*(?:de|del)?\s*(\d{4})",
                d_ + r"\s*[/-]\s*" + mes + r"\.?\s*[/-]\s*(\d{4})"):
        for m in re.finditer(pat, t):
            try:
                f = armar(num(m[1]), MESES[m[2]], int(m[3]))
            except ValueError:
                continue
            if f:
                return f
    for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)", t):
        f = armar(int(m[1]), int(m[2]), int(m[3]))
        if f:
            return f
    m = re.search(d_ + r"\s*(?:/|de\s+)\s*" + mes, t)    # '21/may - 17:37': sin anio
    if m:
        try:
            d, me = num(m[1]), MESES[m[2]]
        except ValueError:
            return None
        return armar(d, me, hoy.year) or armar(d, me, hoy.year - 1)
    return None


RE_ID = re.compile(r"\d{2}\s*-?\s*\d{8}\s*-?\s*[\dO]\b|\d{2}\.\d{3}\.\d{3}|cu.?[tl].?c?u?.?l?:", re.I)


def _parece_nombre(l):
    if re.search(r"[\d$:@/]", l):
        return False
    p = norm(l).split()
    return (2 <= len(p) <= 6 and not any(x in NO_NOMBRE for x in p)
            and sum(len(x) >= 3 for x in p) >= 2 and l.strip()[0].isupper())


def _personas(lineas, yo):
    """(indice de mi linea, indice de la otra persona)"""
    mio = next((i for i, l in enumerate(lineas) if yo.es(l)), None)
    mejor, punt = None, -1
    for i, l in enumerate(lineas):
        if yo.es(l) or not _parece_nombre(l):
            continue
        p = 0
        if any(RE_ID.search(x) for x in lineas[i + 1:i + 4]):
            p += 3
        ant = norm(lineas[i - 1]) if i else ""
        if ant in ETIQ_ORIGEN | ETIQ_DESTINO or ant in ("origen y destino", "motivo varios"):
            p += 2
        if any("mercado" in norm(x) for x in lineas[i + 1:i + 3]):
            p += 1
        if i + 1 < len(lineas) and norm(lineas[i + 1]).startswith("transferencia "):
            p += 2
        if p > punt:
            mejor, punt = i, p
    return mio, (mejor if punt > 0 else None)


def _direccion(lineas, mio, otro):
    t = norm(" ".join(lineas))
    if mio is None:
        # captura de mi propia app: solo aparece la otra persona
        if "transferencia recibida" in t or "recibiste" in t:
            return True
        if otro is not None and ("enviada" in t or "transferiste" in t or "enviaste" in t):
            return False
        return None
    ant = norm(lineas[mio - 1]) if mio else ""
    if ant in ETIQ_DESTINO:
        return True
    if ant in ETIQ_ORIGEN and otro is not None:
        return False
    if otro is None:
        return True      # solo figuro yo: es alguien transfiriendome
    return otro < mio


def _operacion(lineas):
    def limpio(s):
        return re.sub(r"\s", "", s)
    for i, l in enumerate(lineas):
        n = norm(l)
        if re.search(r"operacion|comprobante$|transaccion|codigo de referencia|coelsa|de paga$|pago$", n):
            for x in lineas[i:i + 4]:
                x = limpio(x)
                if re.fullmatch(r"\d{7,15}", x) and not re.fullmatch(r"(20|23|24|27|30|33)\d{9}", x):
                    return x
    for l in lineas:                                     # id COELSA: 20-22 letras y numeros
        m = re.match(r"[A-Z0-9]{20,23}\b", limpio(l).split("-")[0])
        if m and re.search(r"[A-Z]", m[0]) and re.search(r"\d", m[0]):
            return m[0]
    for l in lineas:                                     # numero suelto (no CUIT ni CVU)
        x = limpio(l)
        if re.fullmatch(r"\d{8,13}", x) and not re.fullmatch(r"(20|23|24|27|30|33)\d{9}", x):
            return x
    return None


def lindo(nombre):
    """'PEREZ MARIA LAURA' -> 'Perez Maria Laura'"""
    n = re.sub(r"^\W+|\W+$", "", nombre)
    return " ".join(p.capitalize() if p.isupper() else p for p in n.split())


def interpretar(lineas, yo, hoy=None):
    hoy = hoy or date.today()
    lineas = [l.strip() for l in lineas if l and l.strip()]
    t = norm(" ".join(lineas))
    senales = sum(bool(re.search(p, t)) for p in (
        r"transfer|enviaste|comprobante", r"\bcvu\b|\bcbu\b|cuit|cuil|coelsa|alias|\b\d{22}\b",
        r"operacion|referencia|transaccion|coelsa|comprobante|transferiste|origen|destino"))
    monto = _monto(lineas)
    mio, otro = _personas(lineas, yo)
    return Comprobante(
        es_comprobante=senales >= 2 and (monto is not None or mio is not None),
        monto=monto, fecha=_fecha(lineas, hoy),
        otro=lindo(lineas[otro]) if otro is not None else None,
        entrante=_direccion(lineas, mio, otro), operacion=_operacion(lineas))
