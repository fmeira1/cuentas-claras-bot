"""Bot de Telegram que lleva cuentas entre personas a partir de comprobantes de transferencia."""
import json
import logging
import logging.handlers
import re
import secrets
import socket
import sqlite3
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

import requests

from articulos import leer_articulos
from comprobante import Comprobante, Yo, leer_monto, norm
from lectura import leer_archivo
from libro import ClienteGoogle, ErrorLibro, Libro

AQUI = Path(__file__).parent
log = logging.getLogger("bot")

AYUDA = """Mandame:
• La foto o el PDF de un comprobante de transferencia.
• Un cargo por texto: "3 remeras 12000" (precio por unidad) o "3 remeras = 36000" (total).
• Un comprobante con texto: los renglones que empiezan con una cantidad son cargos y el resto queda como nota.
• Con "#ana" en el texto elegís la cuenta.

Para corregir, respondé a mi mensaje con el monto ("47000"), "fecha 5/12", "nombre Ana Gómez", otro cargo o una nota.

/saldo: todas las cuentas
/nueva Ana: crear una cuenta
/vincular Ana 12345: que Ana pueda mandar sus comprobantes (el número se lo da /id)
/id: tu número de usuario"""
AYUDA_INVITADO = """Mandame la foto o el PDF de un comprobante, o un cargo por texto ("2 pizzas 9000"). Lo paso a aprobar y te aviso.

/saldo: cómo está tu cuenta"""


def plata(v):
    s = f"{abs(v):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if v < 0 else "") + "$" + (s[:-3] if s.endswith(",00") else s)


def cargar_config(ruta=AQUI / ".env"):
    if not ruta.exists():
        raise SystemExit("Falta el archivo .env (copiá .env.ejemplo).")
    cfg = {}
    for l in ruta.read_text(encoding="utf-8-sig").splitlines():
        if "=" in l and not l.lstrip().startswith("#"):
            k, v = l.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"')
    faltan = [k for k in ("TELEGRAM_TOKEN", "PLANILLA_ID", "MI_NOMBRE") if not cfg.get(k)]
    if faltan:
        raise SystemExit("Falta completar en .env: " + ", ".join(faltan))
    return cfg


class Telegram:
    def __init__(self, token):
        self._t = token

    def __call__(self, metodo, _espera=60, **datos):
        try:
            r = requests.post(f"https://api.telegram.org/bot{self._t}/{metodo}", json=datos, timeout=_espera)
            d = r.json()
        except (requests.RequestException, ValueError) as e:
            # el error original incluye la URL con el token: no se registra
            raise ConnectionError(f"Telegram {metodo}: {type(e).__name__}") from None
        if not d.get("ok"):
            raise RuntimeError(f"Telegram {metodo}: {d.get('error_code')} {d.get('description')}")
        return d["result"]

    def bajar(self, file_id, destino):
        ruta = self("getFile", file_id=file_id)["file_path"]
        try:
            r = requests.get(f"https://api.telegram.org/file/bot{self._t}/{ruta}", timeout=60)
            r.raise_for_status()
        except requests.RequestException as e:
            raise ConnectionError(f"Telegram descarga: {type(e).__name__}") from None
        destino.write_bytes(r.content)


class Estado:
    """Propuestas en disco, para que los botones sigan andando después de un reinicio."""

    def __init__(self, ruta):
        self.db = sqlite3.connect(ruta)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS propuesta(id TEXT PRIMARY KEY, chat INT, msg INT, estado TEXT, datos TEXT);
            CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
            UPDATE propuesta SET estado='pendiente' WHERE estado='escribiendo';""")
        self.db.commit()

    def kv(self, k, v=None):
        if v is not None:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (k, str(v)))
            self.db.commit()
        f = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return f and f[0]

    def guardar(self, p):
        self.db.execute("INSERT OR REPLACE INTO propuesta VALUES(?,?,?,?,?)",
                        (p["id"], p["chat"], p["msg"], p["estado"], json.dumps(p["datos"])))
        self.db.commit()

    def _uno(self, donde, *a):
        f = self.db.execute("SELECT id,chat,msg,estado,datos FROM propuesta WHERE " + donde, a).fetchone()
        return f and dict(id=f[0], chat=f[1], msg=f[2], estado=f[3], datos=json.loads(f[4]))

    def por_id(self, i):
        return self._uno("id=?", i)

    def por_mensaje(self, chat, msg):
        return self._uno("chat=? AND msg=?", chat, msg)


class Bot:
    def __init__(self, cfg, tg, libro, estado):
        self.tg, self.li, self.es = tg, libro, estado
        self.yo = Yo(cfg["MI_NOMBRE"])
        self.apodo = cfg.get("MI_APODO") or cfg["MI_NOMBRE"].split()[0]
        self.duenios = [int(x) for x in re.findall(r"\d+", cfg.get("USUARIOS", ""))]

    # ---------- entrada ----------
    def atender(self, u):
        if cb := u.get("callback_query"):
            if cb["from"]["id"] in self.duenios and cb.get("message"):
                self.boton(cb)
            return
        m = u.get("message")
        if not m or m["chat"]["type"] != "private" or "from" not in m:
            return
        texto = (m.get("text") or m.get("caption") or "").strip()
        if texto == "/id":
            return self.decir(m, f"Tu número de usuario es {m['from']['id']}")
        try:
            invitado = None
            if m["from"]["id"] not in self.duenios:
                invitado = self.duenios and next(
                    (p for p in self.li.personas() if p.telegram == m["from"]["id"]), None)
                if not invitado:
                    return
            if m.get("photo") or m.get("document"):
                self.archivo(m, texto, invitado)
            elif texto.startswith("/saldo"):
                self.decir(m, self.saldo_de(invitado.nombre, True) if invitado else self.texto_saldos())
            elif not texto or texto.startswith("/"):
                self.comando(m, texto, invitado)
            else:
                rep = m.get("reply_to_message")
                p = rep and not invitado and self.es.por_mensaje(m["chat"]["id"], rep["message_id"])
                self.corregir(m, p, texto) if p else self.cargo(m, texto, invitado)
        except ErrorLibro as e:
            self.decir(m, f"⚠️ {e}")

    def decir(self, m, texto, **kw):
        return self.tg("sendMessage", chat_id=m["chat"]["id"], text=texto, **kw)

    def comando(self, m, texto, invitado):
        if invitado:
            return self.decir(m, AYUDA_INVITADO)
        if n := re.fullmatch(r"/nueva\s+(.+)", texto):
            return self.decir(m, f"👤 Listo, creé la cuenta de {self.li.nueva_persona(n[1])}.")
        if n := re.fullmatch(r"/vincular\s+(.+?)\s+(\d{5,15})", texto):
            return self.decir(m, f"🔗 {self.li.vincular(n[1], int(n[2]))} ya puede mandarme comprobantes. "
                                 "Vos los aprobás antes de que se anoten.")
        self.decir(m, AYUDA)

    def archivo(self, m, texto, invitado):
        if m.get("photo"):
            fid, suf = m["photo"][-1]["file_id"], ".jpg"
        else:
            d = m["document"]
            suf = {"application/pdf": ".pdf", "image/jpeg": ".jpeg", "image/png": ".png",
                   "image/webp": ".webp"}.get(d.get("mime_type"))
            if not suf:
                return self.decir(m, "Solo leo fotos (JPG, PNG) y PDF.")
            if d.get("file_size", 0) > 19_000_000:
                return self.decir(m, "El archivo es muy grande. Mandame una captura.")
            fid = d["file_id"]
        with tempfile.TemporaryDirectory() as tmp:       # el comprobante no queda guardado
            ruta = Path(tmp) / ("comprobante" + suf)
            self.tg.bajar(fid, ruta)
            try:
                c = leer_archivo(ruta, self.yo)
            except Exception:
                log.exception("no pude leer un archivo")
                return self.decir(m, "No pude abrir ese archivo. Probá con una captura.")
        if not c.es_comprobante:
            return self.decir(m, "No parece un comprobante de transferencia. Si lo es, mandá una captura más clara.")
        texto, etiqueta = self.etiqueta(texto)
        arts, notas = leer_articulos(texto, self.li.precios() if texto else (), exigir_cantidad=True)
        comp = dict(monto=c.monto, fecha=c.fecha and c.fecha.isoformat(), otro=c.otro, entrante=c.entrante,
                    operacion=c.operacion)
        self.proponer(m, comp, arts, notas, etiqueta, invitado)

    def cargo(self, m, texto, invitado):
        texto, etiqueta = self.etiqueta(texto)
        arts, notas = leer_articulos(texto, self.li.precios())
        if not arts:
            return self.decir(m, 'No entendí. Un cargo se escribe así: "3 remeras 12000". Más en /ayuda.')
        self.proponer(m, None, arts, notas, etiqueta, invitado)

    @staticmethod
    def etiqueta(texto):
        """Separa '#ana' o '#ana_gomez' del resto del texto."""
        m = re.search(r"#(\w+)", texto)
        return (re.sub(r"[ \t]*#\w+", "", texto).strip(), m[1].replace("_", " ")) if m else (texto, None)

    # ---------- propuesta ----------
    @staticmethod
    def comp(d):
        c = d["comp"]
        return c and Comprobante(True, c["monto"], c["fecha"] and date.fromisoformat(c["fecha"]),
                                 c["otro"], c["entrante"], c["operacion"])

    def proponer(self, m, comp, arts, notas, etiqueta, invitado):
        # lo que carga un invitado es un gasto que hizo él: lo debe el dueño
        d = dict(comp=comp, arts=[vars(a) for a in arts], a_favor=not invitado, nota=" · ".join(notas),
                 quien=m["from"].get("first_name", ""), dia=datetime.fromtimestamp(m["date"]).date().isoformat(),
                 persona=None, elegir=None, invitado=m["chat"]["id"] if invitado else None)
        personas = self.li.personas()
        if invitado:
            d["persona"] = invitado.nombre
        elif etiqueta:
            d["persona"] = next((p.nombre for p in personas if norm(p.nombre) == norm(etiqueta)), None) \
                or self.li.sugerir(etiqueta, personas)
            if not d["persona"]:
                return self.decir(m, f"No existe la cuenta de {etiqueta}. Creala con /nueva {etiqueta.title()}")
        else:
            d["persona"] = self.li.sugerir(comp and comp["otro"], personas)
            if not d["persona"] and len(personas) == 1:
                d["persona"] = personas[0].nombre
        if not personas:
            return self.decir(m, "Todavía no hay cuentas. Creá la primera con /nueva y el nombre.")
        if not d["persona"]:
            d["elegir"] = [p.nombre for p in personas]
        p = dict(id=secrets.token_hex(4), chat=self.duenios[0] if invitado else m["chat"]["id"], msg=0,
                 estado="pendiente", datos=d)
        self.revisar_repetido(p)
        texto, botones = self.mostrar(p)
        if invitado:
            texto = f"📨 {invitado.nombre} mandó esto:\n\n{texto}"
        kw = {} if invitado else {"reply_parameters": {"message_id": m["message_id"],
                                                       "allow_sending_without_reply": True}}
        p["msg"] = self.tg("sendMessage", chat_id=p["chat"], text=texto, reply_markup=botones, **kw)["message_id"]
        self.es.guardar(p)
        if invitado:
            self.decir(m, f"Recibido. Se lo pasé a {self.apodo} para que lo apruebe y te aviso.")

    def revisar_repetido(self, p):
        c = self.comp(p["datos"])
        seguro, filas = self.li.parecidos(c) if c else (False, [])
        p["datos"].update(seguro=seguro, parecidas=filas[:3])
        return seguro

    @staticmethod
    def falta(d):
        c = d["comp"]
        if c and not c["monto"]:
            return "No pude leer el monto. Respondé a este mensaje con el número."
        if c and c["entrante"] is None:
            return "No sé si la plata entró o salió: elegilo abajo."
        for a in d["arts"]:
            if a["precio"] is None:
                return f"¿A cuánto cada uno, \"{a['detalle']}\"? Respondé a este mensaje con el precio."
        return None

    def mostrar(self, p, pie=None):
        d, i, t = p["datos"], p["id"], []
        c, per = self.comp(d), d["persona"]
        if c:
            monto = plata(c.monto) if c.monto else "un monto que no pude leer"
            quien = c.otro or "Alguien (no leí el nombre)"
            t.append(f"💸 Transferencia de {monto} · {quien}" if c.entrante is None else
                     f"⬇️ {quien} te pasó {monto}" if c.entrante else
                     f"⬆️ Le pasaste {monto} a {c.otro or 'alguien'}")
            t.append("Fecha: " + (c.fecha.strftime("%d/%m/%Y") if c.fecha else "no la leí, pongo la de hoy ⚠️"))
            if c.operacion:
                t.append(f"Operación: {c.operacion}")
        for a in d["arts"]:
            t.append(f"🧾 {a['cantidad']} × {a['detalle']}" + (
                ": falta el precio" if a["precio"] is None else
                f" a {plata(a['precio'])} = {plata(a['cantidad'] * a['precio'])}"
                + (" (precio de lista)" if a["precio_de_lista"] else "")))
        if d["nota"]:
            t.append(f"📝 {d['nota']}")
        falta = self.falta(d)
        if per:
            t.append(f"👤 Cuenta: {per}")
            if not falta:
                v = sum(f["monto"] for f in self.filas(p))
                t.append(f"Efecto: {plata(v)} " + ("a tu favor" if v > 0 else "a favor de " + per)
                         if abs(v) >= 0.01 else "Efecto: queda igual")
        if pie:
            return "\n".join(t + ["", pie]), None
        if d["parecidas"]:
            t.append(("\n🔁 Esta operación ya está cargada: " if d["seguro"] else "\n🔁 Ojo, se parece a: ")
                     + "; ".join(d["parecidas"]))

        def b(txt, acc, extra=""):
            return {"text": txt, "callback_data": f"{acc}:{i}:{extra}"}
        filas = []
        if falta:
            t.append("\n" + falta)
        if d["elegir"]:
            t.append("\n¿En qué cuenta va? Si no está, creala con /nueva y volvé a tocar el botón de personas.")
            bs = [b(n, "per", k) for k, n in enumerate(d["elegir"][:30])]
            filas += [bs[k:k + 3] for k in range(0, len(bs), 3)]
        elif per and not falta:
            filas.append([b(f"✅ Anotar a {per}", "ok")])
        if c and c.entrante is None:
            filas.append([b("⬇️ Entró", "ent"), b("⬆️ Salió", "sal")])
        fila = []
        if (c and c.entrante is not None) or not c:
            fila.append(b("🔄 Es al revés", "rev"))
        if not d["invitado"]:
            fila.append(b("👤 Personas", "cam"))
        filas.append(fila + [b("❌ No va", "no")])
        return "\n".join(t), {"inline_keyboard": filas}

    def redibujar(self, p, pie=None, botones=None):
        texto, b = self.mostrar(p, pie)
        kw = {"reply_markup": botones or b} if (botones or b) else {}
        try:
            self.tg("editMessageText", chat_id=p["chat"], message_id=p["msg"], text=texto, **kw)
        except RuntimeError as e:
            if "not modified" not in str(e):
                raise

    def corregir(self, m, p, texto):
        if p["estado"] != "pendiente":
            return self.decir(m, "Eso ya está cerrado. Si lo anoté mal, tocá Deshacer y mandalo de nuevo.")
        d = p["datos"]
        num = re.fullmatch(r"(?:monto|precio)?\s*:?\s*\$?\s*(\d[\d.]*(?:,\d{1,2})?)", texto, re.I)
        fec = re.fullmatch(r"fecha\s*:?\s*(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?", texto, re.I)
        nom = re.fullmatch(r"nombre\s*:?\s*(.+)", texto, re.I)
        if num:
            v = leer_monto(num[1])
            sin_precio = [a for a in d["arts"] if a["precio"] is None]
            if not v:
                return self.decir(m, "El monto tiene que ser mayor a cero.")
            if sin_precio and not (d["comp"] and not d["comp"]["monto"]):
                sin_precio[0]["precio"] = v
            elif d["comp"]:
                d["comp"]["monto"] = v
            elif len(d["arts"]) == 1:
                d["arts"][0].update(precio=v, precio_de_lista=False)
            else:
                return self.decir(m, "Hay varios cargos: tocá No va y mandalos de nuevo con el precio.")
        elif fec:
            a = int(fec[3] or date.today().year)
            try:
                f = date(a + 2000 if a < 100 else a, int(fec[2]), int(fec[1]))
                if not fec[3] and f > date.today():      # 'fecha 28/12' escrito en enero
                    f = f.replace(year=f.year - 1)
            except ValueError:
                return self.decir(m, "Esa fecha no existe.")
            if d["comp"]:
                d["comp"]["fecha"] = f.isoformat()
            else:
                d["dia"] = f.isoformat()
        elif nom and d["comp"]:
            d["comp"]["otro"] = nom[1].strip()
        else:
            arts, notas = leer_articulos(texto, self.li.precios(), exigir_cantidad=True)
            d["arts"] += [vars(a) for a in arts]
            d["nota"] = " · ".join(filter(None, [d["nota"], *notas]))
        self.revisar_repetido(p)
        self.es.guardar(p)
        self.redibujar(p)

    # ---------- botones ----------
    def boton(self, cb):
        acc, i, extra = (cb.get("data", "").split(":") + ["", ""])[:3]
        p, aviso = self.es.por_id(i), ""
        try:
            aviso = self.accion(cb, p, acc, extra) or ""
        except ErrorLibro as e:
            aviso = str(e)
        except requests.RequestException:
            aviso = "No pude conectarme con Google. Probá de nuevo."
        try:
            self.tg("answerCallbackQuery", callback_query_id=cb["id"], text=aviso[:190], show_alert=bool(aviso))
        except RuntimeError:                             # el toque venció (PC apagada)
            if aviso:
                self.decir(cb["message"], aviso)

    def accion(self, cb, p, acc, extra):
        if not p or p["chat"] != cb["message"]["chat"]["id"]:
            return "No encuentro esa propuesta."
        d = p["datos"]
        if acc == "des" and p["estado"] == "anotada":
            self.li.deshacer(p["id"])
            p["estado"] = "deshecha"
            self.es.guardar(p)
            self.redibujar(p, "↩️ Deshecho.\n" + self.saldo_o_aviso(d["persona"]))
            return self.avisar(p, "↩️ Se deshizo algo que habías mandado.")
        if p["estado"] != "pendiente":
            return "Eso ya está cerrado."
        if acc == "ok":
            return self.anotar(p)
        if acc == "no":
            p["estado"] = "descartada"
            self.es.guardar(p)
            self.redibujar(p, "❌ No lo anoté.")
            return self.avisar(p, f"❌ {self.apodo} no aprobó lo que mandaste.")
        if acc in ("ent", "sal") and d["comp"]:
            d["comp"]["entrante"] = acc == "ent"
        elif acc == "rev" and d["comp"]:
            d["comp"]["entrante"] = not d["comp"]["entrante"]
        elif acc == "rev":
            d["a_favor"] = not d["a_favor"]
        elif acc == "cam" and not d["invitado"]:
            d["persona"], d["elegir"] = None, [x.nombre for x in self.li.personas()]
        elif acc == "per" and d["elegir"] and extra.isdigit() and int(extra) < len(d["elegir"]):
            d["persona"], d["elegir"] = d["elegir"][int(extra)], None
        self.es.guardar(p)
        self.redibujar(p)

    def avisar(self, p, texto):
        if p["datos"]["invitado"]:
            try:
                self.tg("sendMessage", chat_id=p["datos"]["invitado"], text=texto)
            except RuntimeError:                         # bloqueó el bot: no es un problema
                log.warning("no pude avisarle a un invitado")

    def filas(self, p):
        d, out = p["datos"], []
        c, dia = self.comp(d), date.fromisoformat(d["dia"])
        base = dict(persona=d["persona"], cargo=d["quien"], id=p["id"])
        for a in d["arts"]:
            total = a["cantidad"] * a["precio"]
            out.append(dict(base, fecha=dia, tipo="Cargo a favor" if d["a_favor"] else "Cargo en contra",
                            detalle=a["detalle"], cantidad=a["cantidad"], precio=a["precio"],
                            monto=total if d["a_favor"] else -total, nota="" if c else d["nota"]))
        if c:
            out.append(dict(base, fecha=c.fecha or dia, tipo="Pago recibido" if c.entrante else "Pago enviado",
                            detalle=c.otro or "sin nombre en el comprobante",
                            monto=-c.monto if c.entrante else c.monto, operacion=c.operacion, nota=d["nota"]))
        return out

    def anotar(self, p):
        d = p["datos"]
        if self.falta(d) or not d["persona"]:
            return "Todavía falta un dato."
        # un intento anterior pudo haber escrito aunque se cortara la respuesta
        if not (d.get("intento") and self.li.existe(p["id"])):
            avisado = d["seguro"]
            if self.revisar_repetido(p) and not avisado:
                self.es.guardar(p)
                self.redibujar(p)
                return "Esa operación ya está cargada. Si igual querés anotarla, tocá de nuevo."
            d["intento"], p["estado"] = True, "escribiendo"
            self.es.guardar(p)
            try:
                self.li.agregar(self.filas(p))
            except (ErrorLibro, requests.RequestException) as e:
                p["estado"] = "pendiente"
                self.es.guardar(p)
                log.error("no pude escribir: %s", type(e).__name__)
                return str(e) if isinstance(e, ErrorLibro) else \
                    "No pude confirmar con Google. Tocá de nuevo: si ya se anotó, no lo duplico."
        p["estado"] = "anotada"
        self.es.guardar(p)
        self.redibujar(p, "✅ Anotado.\n" + self.saldo_o_aviso(d["persona"]),
                       {"inline_keyboard": [[{"text": "↩️ Deshacer", "callback_data": f"des:{p['id']}:"}]]})
        return self.avisar(p, "✅ Aprobado.\n" + self.saldo_o_aviso(d["persona"], True))

    # ---------- saldos ----------
    def frase(self, nombre, v, invitado=False):
        otro = self.apodo if invitado else nombre
        if abs(v) < 0.01:
            return f"Están a mano con {otro}" if not invitado else f"Estás a mano con {otro}"
        if invitado:
            v = -v
        return f"{otro} te debe {plata(v)}" if v > 0 else f"Le debés {plata(-v)} a {otro}"

    def saldo_de(self, nombre, invitado=False):
        return self.frase(nombre, self.li.saldos().get(nombre, 0.0), invitado)

    def saldo_o_aviso(self, nombre, invitado=False):
        try:
            return self.saldo_de(nombre, invitado)
        except (ErrorLibro, requests.RequestException):
            return "No pude leer el saldo ahora; probá /saldo."

    def texto_saldos(self):
        s = self.li.saldos()
        if not s:
            return "Todavía no hay cuentas. Creá la primera con /nueva y el nombre."
        t = [self.frase(n, v) for n, v in sorted(s.items(), key=lambda x: -x[1])]
        if len(s) > 1:
            t += ["", f"Te deben {plata(sum(v for v in s.values() if v > 0))} · "
                      f"debés {plata(-sum(v for v in s.values() if v < 0) + 0.0)}"]
        return "\n".join(t)

    # ---------- ciclo ----------
    def correr(self):
        espera = 1
        while True:
            try:
                for u in self.tg("getUpdates", _espera=100, timeout=50, offset=int(self.es.kv("offset") or 0),
                                 allowed_updates=["message", "callback_query"]):
                    for intento in range(3):
                        try:
                            self.atender(u)
                            break
                        except (ConnectionError, requests.RequestException) as e:
                            log.warning("sin conexion: %s", type(e).__name__)
                            time.sleep(5 * (intento + 1))
                        except Exception:
                            log.exception("error atendiendo un mensaje")
                            break
                    self.es.kv("offset", u["update_id"] + 1)
                espera = 1
            except (ConnectionError, RuntimeError) as e:
                log.warning("%s", e)
                time.sleep(espera)
                espera = min(espera * 2, 60)


def main():
    h = logging.handlers.RotatingFileHandler(AQUI / "bot.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[h] + ([logging.StreamHandler()] if sys.stderr else []),
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    cfg = cargar_config()
    cred = AQUI / (cfg.get("GOOGLE_CREDENCIAL") or "credencial-google.json")
    if not cred.exists():
        raise SystemExit(f"Falta el archivo {cred.name} (ver README.md).")
    libro = Libro(ClienteGoogle(cred, cfg["PLANILLA_ID"]))
    if "--crear" in sys.argv:
        print("Hojas creadas." if libro.crear() else "Las hojas ya existían: no cambié nada.")
        return
    cerrojo = socket.socket()                            # un solo bot a la vez
    try:
        cerrojo.bind(("127.0.0.1", int(cfg.get("PUERTO_CERROJO") or 47614)))
    except OSError:
        raise SystemExit("El bot ya está corriendo.")
    bot = Bot(cfg, Telegram(cfg["TELEGRAM_TOKEN"]), libro, Estado(AQUI / "estado.db"))
    if "--probar" in sys.argv:
        print("Telegram OK: @" + bot.tg("getMe")["username"])
        print("Planilla OK. " + bot.texto_saldos())
        return
    if not bot.duenios:
        log.warning("USUARIOS está vacío: solo respondo a /id")
    log.info("bot iniciado")
    bot.correr()


if __name__ == "__main__":
    try:
        main()
    except (ErrorLibro, ConnectionError, RuntimeError, requests.RequestException) as e:
        log.error("%s", e)
        raise SystemExit(1)
    except SystemExit as e:                              # sin ventana, el motivo queda en bot.log
        if isinstance(e.code, str):
            log.error("%s", e.code)
        raise
