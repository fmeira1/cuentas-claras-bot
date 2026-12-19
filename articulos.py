"""Interpreta cargos en texto: '3 remeras 12000', '3 remeras = 36000', 'asado 25000'."""
import re
from dataclasses import dataclass
from typing import Optional

from comprobante import norm, leer_monto

ABREV = [(r"\bc\s*/\s*n\b", "con nombre"), (r"\bs\s*/\s*n\b", "sin nombre")]
VACIAS = {"de", "del", "la", "el", "los", "las", "para", "un", "una", "y", "a"}


@dataclass
class Articulo:
    cantidad: int
    detalle: str
    precio: Optional[float]           # unitario
    precio_de_lista: bool = False

    @property
    def total(self):
        return None if self.precio is None else self.cantidad * self.precio


def _raiz(p):
    """singular aproximado: cajas -> caja, dobles y doble -> dobl, azules -> azul"""
    if len(p) > 3 and p.endswith("s"):
        p = p[:-1]
    return p[:-1] if len(p) > 4 and p.endswith("e") else p


def _claves(texto):
    for pat, r in ABREV:
        texto = re.sub(pat, r, texto, flags=re.I)
    texto = re.sub(r"\(.*?\)", " ", texto)
    return {_raiz(p) for p in norm(texto).split() if p not in VACIAS}


def buscar_precio(detalle, precios):
    """precios: [(producto, precio)]. Devuelve precio solo si hay un unico mejor candidato."""
    pedido = _claves(detalle)
    cands = []
    for prod, precio in precios:
        opciones = [_claves(o) for o in re.split(r"\s/\s", prod)]
        for o in opciones:
            if o and o <= pedido:                 # todo el producto esta nombrado en el pedido
                cands.append((len(o), precio))
    if not cands:                                 # 'remera' -> 'Remera estampada' si es la unica
        parciales = {precio for prod, precio in precios
                     if pedido and any(_claves(o) & pedido for o in re.split(r"\s/\s", prod))}
        return parciales.pop() if len(parciales) == 1 else None
    tope = max(c[0] for c in cands)
    mejores = {p for n, p in cands if n == tope}
    return mejores.pop() if len(mejores) == 1 else None


RE_PRECIO = re.compile(
    r"^(?P<d>.*?\D)\s*(?P<igual>=|\btotal\b)?\s*(?:\ba\b|\bx\b|@)?\s*\$?\s*"
    r"(?P<p>\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{3,7}(?:,\d{1,2})?)\s*(?:c/u|cada uno|cada una|pesos)?\s*$", re.I)


def leer_linea(linea, precios=(), exigir_cantidad=False):
    linea = linea.strip(" \t-•*")
    m = re.match(r"^(\d{1,3})\s*(?:x\s+)?(?=[^\d\s.,/])(.+)$", linea, re.I)
    con_cantidad = bool(m)
    cant, resto = (int(m[1]), m[2].strip()) if m else (1, linea)
    if exigir_cantidad and not con_cantidad:
        return None
    if cant == 0 or not re.search(r"[a-zA-Z]{3}", resto):
        return None
    p = RE_PRECIO.match(resto)
    if p:
        detalle = re.sub(r"(\s+(a|x|total)|\s*[=@$])+\s*$", "", p["d"].strip(), flags=re.I).strip(" ,:-")
        valor = leer_monto(p["p"])
        if not re.search(r"[a-zA-Z]{3}", detalle) or not valor:
            return None
        total = p["igual"] or re.search(r"(=|\btotal)\s*\$?\s*$", p["d"], re.I)
        return Articulo(cant, detalle, valor / cant if total else valor)
    precio = buscar_precio(resto, precios)
    if precio is not None:
        return Articulo(cant, resto, precio, True)
    return Articulo(cant, resto, None) if con_cantidad else None


def leer_articulos(texto, precios=(), exigir_cantidad=False):
    """Devuelve (articulos, lineas que no son articulos)."""
    articulos, notas = [], []
    for l in re.split(r"\n|;|\s\+\s", texto or ""):
        if l.strip():
            p = leer_linea(l, precios, exigir_cantidad)
            (articulos if p else notas).append(p or l.strip())
    return articulos, notas
