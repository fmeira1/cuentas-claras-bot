"""El libro de cuentas: un Google Sheet con una fila por movimiento y una cuenta por persona.

Signo del monto, siempre desde el dueño del bot:
    positivo = la persona le debe al dueño
    negativo = el dueño le debe a la persona
"""
import base64
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import quote

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from comprobante import norm

API = "https://sheets.googleapis.com/v4/spreadsheets/"
EPOCA = date(1899, 12, 30)
COLUMNAS = ["Fecha", "Persona", "Tipo", "Detalle", "Cantidad", "Precio", "Monto", "Operación", "Cargó", "Nota", "Id"]
F_FECHA, F_PERSONA, F_DETALLE, F_MONTO, F_OPERACION, F_ID = 0, 1, 3, 6, 7, 10


class ErrorLibro(Exception):
    """Error que se le puede mostrar tal cual al usuario."""


class ClienteGoogle:
    """Cliente mínimo de la API de Sheets con una cuenta de servicio."""

    def __init__(self, credencial, planilla_id):
        self.cred = json.loads(Path(credencial).read_text(encoding="utf-8"))
        self.id, self.tok, self.vence = planilla_id, None, 0

    def _token(self):
        if time.time() < self.vence - 60:
            return self.tok

        def b64(b):
            return base64.urlsafe_b64encode(b).rstrip(b"=")
        ahora = int(time.time())
        cuerpo = b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + b64(json.dumps({
            "iss": self.cred["client_email"], "scope": "https://www.googleapis.com/auth/spreadsheets",
            "aud": "https://oauth2.googleapis.com/token", "iat": ahora, "exp": ahora + 3600}).encode())
        clave = serialization.load_pem_private_key(self.cred["private_key"].encode(), None)
        firma = clave.sign(cuerpo, padding.PKCS1v15(), hashes.SHA256())
        r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": (cuerpo + b"." + b64(firma)).decode()})
        if not r.ok:
            raise ErrorLibro(f"Google rechazó la credencial ({r.status_code}).")
        d = r.json()
        self.tok, self.vence = d["access_token"], time.time() + d["expires_in"]
        return self.tok

    def _pedir(self, metodo, url, **kw):
        r = requests.request(metodo, API + self.id + url, timeout=30,
                             headers={"Authorization": "Bearer " + self._token()}, **kw)
        if r.status_code in (403, 404):
            raise ErrorLibro("No puedo abrir la planilla: ¿la compartiste como Editor con "
                             + self.cred["client_email"] + "?")
        if not r.ok:
            raise ErrorLibro(f"Google Sheets respondió {r.status_code}: {r.text[:200]}")
        return r.json()

    def hojas(self):
        d = self._pedir("GET", "?fields=sheets.properties(sheetId,title)")
        return {h["properties"]["title"]: h["properties"]["sheetId"] for h in d["sheets"]}

    def valores(self, rango):
        return self._pedir("GET", f"/values/{quote(rango)}?valueRenderOption=UNFORMATTED_VALUE").get("values", [])

    def agregar(self, rango, filas):
        # RAW: lo que se leyó de una foto se guarda como texto y nunca se ejecuta como fórmula
        self._pedir("POST", f"/values/{quote(rango)}:append?valueInputOption=RAW&insertDataOption=OVERWRITE",
                    json={"values": filas})

    def actualizar(self, pedidos):
        return self._pedir("POST", ":batchUpdate", json={"requests": pedidos})


@dataclass
class Persona:
    nombre: str
    alias: list = field(default_factory=list)
    telegram: int = 0


class Libro:
    def __init__(self, cliente):
        self.c = cliente

    # ---------- preparación ----------
    def armar_hojas(self, existentes):
        """Cambios para crear las hojas que falten. Nunca toca las que ya existen."""
        def texto(v):
            return {"userEnteredValue": {"stringValue": v}, "userEnteredFormat": {"textFormat": {"bold": True}}}

        def formato(hoja, col, tipo, patron):
            return {"repeatCell": {
                "range": {"sheetId": hoja, "startRowIndex": 1, "startColumnIndex": col, "endColumnIndex": col + 1},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": tipo, "pattern": patron}}},
                "fields": "userEnteredFormat.numberFormat"}}
        plata = '"$"#,##0.00;[Red]-"$"#,##0.00'
        q = []
        for titulo, hid, cols in (("Movimientos", 7101, COLUMNAS), ("Resumen", 7102, []),
                                  ("Personas", 7103, ["Nombre", "Alias (separados por coma)", "Id de Telegram"]),
                                  ("Precios", 7104, ["Producto", "Precio"])):
            if titulo in existentes:
                continue
            q.append({"addSheet": {"properties": {"sheetId": hid, "title": titulo,
                                                  "gridProperties": {"frozenRowCount": 1}}}})
            if cols:
                q.append({"updateCells": {"start": {"sheetId": hid, "rowIndex": 0, "columnIndex": 0},
                                          "rows": [{"values": [texto(c) for c in cols]}],
                                          "fields": "userEnteredValue,userEnteredFormat.textFormat.bold"}})
            if titulo == "Movimientos":
                q += [formato(hid, F_FECHA, "DATE", "dd/mm/yyyy"), formato(hid, 5, "CURRENCY", plata),
                      formato(hid, F_MONTO, "CURRENCY", plata)]
            elif titulo == "Precios":
                q.append(formato(hid, 1, "CURRENCY", plata))
            elif titulo == "Resumen":
                f = ("=QUERY(Movimientos!A:K;\"select B, sum(G) where B is not null group by B "
                     "label B 'Persona', sum(G) 'Saldo (+ te debe / - le debés)'\";1)")
                q += [{"updateCells": {"start": {"sheetId": hid, "rowIndex": 0, "columnIndex": 0},
                                       "rows": [{"values": [{"userEnteredValue": {"formulaValue": f}}]}],
                                       "fields": "userEnteredValue"}},
                      formato(hid, 1, "CURRENCY", plata)]
        return q

    def crear(self):
        q = self.armar_hojas(self.c.hojas())
        if q:
            self.c.actualizar(q)
        return bool(q)

    # ---------- personas ----------
    def personas(self):
        out = []
        for f in self.c.valores("Personas!A2:C"):
            f = list(f) + [""] * (3 - len(f))
            if str(f[0]).strip():
                tel = re.sub(r"\D", "", str(f[2]).removesuffix(".0"))
                out.append(Persona(str(f[0]).strip(), [a.strip() for a in str(f[1]).split(",") if a.strip()],
                                   int(tel or 0)))
        return out

    def buscar(self, nombre):
        return next((p for p in self.personas() if norm(p.nombre) == norm(nombre)), None)

    def nueva_persona(self, nombre):
        nombre = " ".join(nombre.split())
        if not re.fullmatch(r"[^\W\d_][\w .'-]{0,39}", nombre):
            raise ErrorLibro("El nombre tiene que empezar con una letra y tener hasta 40 caracteres.")
        if self.buscar(nombre):
            raise ErrorLibro(f"{nombre} ya existe.")
        self.c.agregar("Personas!A:C", [[nombre, "", ""]])
        return nombre

    def vincular(self, nombre, telegram):
        ids = self.c.hojas()
        for i, f in enumerate(self.c.valores("Personas!A2:C")):
            if f and norm(str(f[0])) == norm(nombre):
                self.c.actualizar([{"updateCells": {
                    "start": {"sheetId": ids["Personas"], "rowIndex": i + 1, "columnIndex": 2},
                    "rows": [{"values": [{"userEnteredValue": {"stringValue": str(telegram)}}]}],
                    "fields": "userEnteredValue"}}])
                return str(f[0])
        raise ErrorLibro(f"No existe {nombre}. Creá la cuenta con /nueva {nombre}")

    def sugerir(self, titular, personas):
        """A qué cuenta corresponde el nombre que figura en un comprobante."""
        if not titular:
            return None
        palabras = set(norm(titular).split())
        puntajes = defaultdict(int)
        for p in personas:
            for n in [p.nombre, *p.alias]:
                t = set(norm(n).split())
                if t and t <= palabras:
                    puntajes[p.nombre] = max(puntajes[p.nombre], len(t))
        if puntajes:
            tope = max(puntajes.values())
            mejores = [n for n, v in puntajes.items() if v == tope]
            if len(mejores) == 1:
                return mejores[0]
        # si no, la última cuenta en la que se anotó algo de ese mismo titular
        vigentes = {p.nombre for p in personas}
        for f in reversed(self._filas()):
            if norm(str(f[F_DETALLE])) == norm(titular) and f[F_PERSONA] in vigentes:
                return f[F_PERSONA]
        return None

    # ---------- movimientos ----------
    def _filas(self):
        return [list(f) + [""] * (len(COLUMNAS) - len(f)) for f in self.c.valores("Movimientos!A2:K")]

    def agregar(self, filas):
        self.c.agregar("Movimientos!A:K", [[
            (f["fecha"] - EPOCA).days, f["persona"], f["tipo"], f["detalle"], f.get("cantidad") or "",
            f.get("precio") or "", round(f["monto"], 2), f.get("operacion") or "", f.get("cargo") or "",
            f.get("nota") or "", f["id"]] for f in filas])

    def existe(self, ident):
        return any(str(f[F_ID]) == ident for f in self._filas())

    def deshacer(self, ident):
        n = [i for i, f in enumerate(self._filas(), 1) if str(f[F_ID]) == ident]
        if not n:
            raise ErrorLibro("No encontré esas filas en la planilla.")
        hoja = self.c.hojas()["Movimientos"]
        self.c.actualizar([{"deleteDimension": {"range": {
            "sheetId": hoja, "dimension": "ROWS", "startIndex": i, "endIndex": i + 1}}} for i in reversed(n)])

    def parecidos(self, c):
        """(es la misma operación, [filas parecidas])"""
        seguro, out = False, []
        for n, f in enumerate(self._filas(), 2):
            if c.operacion and str(f[F_OPERACION]) == c.operacion:
                seguro = True
                out.append(f"fila {n} ({f[F_PERSONA]})")
                continue
            if not (c.monto and c.fecha and isinstance(f[F_MONTO], (int, float)) and isinstance(f[0], (int, float))):
                continue
            if (c.operacion and f[F_OPERACION]) or abs(abs(f[F_MONTO]) - c.monto) >= 0.01:
                continue                                 # dos números de operación distintos: no es la misma
            comun = set(norm(c.otro or "").split()) & set(norm(str(f[F_DETALLE])).split())
            if abs(f[0] - (c.fecha - EPOCA).days) <= 2 and (comun or not c.otro):
                out.append(f"fila {n} ({f[F_PERSONA]}): {f[F_DETALLE]}")
        return seguro, out

    def precios(self):
        return [(str(f[0]), f[1]) for f in self.c.valores("Precios!A2:B")
                if len(f) > 1 and isinstance(f[1], (int, float))]

    def saldos(self):
        s = {p.nombre: 0.0 for p in self.personas()}
        for f in self._filas():
            if f[F_PERSONA] and isinstance(f[F_MONTO], (int, float)):
                s[f[F_PERSONA]] = s.get(f[F_PERSONA], 0.0) + f[F_MONTO]
        return {k: round(v, 2) for k, v in s.items()}
