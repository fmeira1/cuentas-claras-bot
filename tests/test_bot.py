"""Todos los nombres y números de estas pruebas son inventados."""
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import pytest
import requests

import bot as B
from articulos import leer_articulos, leer_linea
from comprobante import Comprobante, Yo, interpretar, leer_monto
from libro import COLUMNAS, EPOCA, Libro

PRECIOS = [("Remera estampada", 12000), ("Taza / jarro", 8500), ("Llavero simple", 1800), ("Llavero doble", 2500),
           ("Caja con nombre", 8750), ("Caja sin nombre", 8250)]
HOY = date(2026, 12, 18)
YO = Yo("Juan Carlos Gomez")


# ---------- lectura ----------
@pytest.mark.parametrize("t,v", [
    ("80.ooo", 80000), ("53.ooooo", 53000), ("16.22718", 16227.18), ("12.500 00", 12500), ("20.000,00", 20000),
    ("6.ooo,oo", 6000), ("300", 300), ("1.234.567,5", 1234567.5), ("47000", 47000)])
def test_monto(t, v):
    assert leer_monto(t) == v


BILLETERA = ["Comprobante de transferencia", "Lunes, 14 de diciembre de 2026 a las 12:52 hs", "$ 6.000", "Motivo: Varios",
             "Maria Laura Perez", "CUIT/CUIL: 27-11111111-4", "CVU: 0000000000000000000001", "Para", "Juan Carlos Gomez",
             "CUIT/CUIL: 20-22222222-3", "Número de operación", "100000000001"]
BANCO = ["Datos de transferencia", "Para", "Juan Carlos Gomez", "CUIL/CUIT:", "20222222223", "Desde", "PEREZ MARIA LAURA",
         "CUIL/CUIT:", "27111111114", "Monto:", "$ 10.000", "NO de operación:", "AAAA1111BBBB2222CCCC33", "Fecha y hora:",
         "14/12/2026 -13:53 h"]


def test_formatos():
    c = interpretar(BILLETERA, YO, HOY)
    assert (c.monto, c.fecha, c.otro, c.entrante, c.operacion) == (
        6000, date(2026, 12, 14), "Maria Laura Perez", True, "100000000001")
    c = interpretar(BANCO, YO, HOY)
    assert (c.monto, c.otro, c.entrante, c.operacion) == (10000, "Perez Maria Laura", True, "AAAA1111BBBB2222CCCC33")


def test_sentido_inverso_y_apellido_cortado():
    assert interpretar(BILLETERA, Yo("Maria Laura Perez"), HOY).entrante is False
    cortado = [x.replace("Gomez", "Gome") for x in BILLETERA]
    c = interpretar(cortado, YO, HOY)
    assert c.entrante and c.otro == "Maria Laura Perez"


def test_no_es_comprobante():
    assert not interpretar(["Menú del día", "Milanesa $ 9.000"], YO, HOY).es_comprobante


@pytest.mark.parametrize("t,c,d,p", [
    ("3 remeras 12000", 3, "remeras", 12000), ("3 remeras", 3, "remeras", 12000), ("3 remeras = 36000", 3, "remeras", 12000),
    ("3 remeras total 36.000", 3, "remeras", 12000), ("2 x tazas a $8.500 c/u", 2, "tazas", 8500),
    ("2 cajas c/n", 2, "cajas c/n", 8750), ("5 llaveros", 5, "llaveros", None), ("asado 25000", 1, "asado", 25000)])
def test_articulo(t, c, d, p):
    x = leer_linea(t, PRECIOS)
    assert (x.cantidad, x.detalle, x.precio) == (c, d, p)


def test_notas_no_son_articulos():
    for t in ("pagó lo de 2025", "para la cuota", "15/12 a la tarde", "2.5 kg"):
        assert leer_articulos(t, PRECIOS, exigir_cantidad=True)[0] == []


# ---------- bot ----------
class Nube:
    """Imita lo justo de Google Sheets."""

    def __init__(s):
        s.h = {"Movimientos": [COLUMNAS], "Precios": [["Producto", "Precio"]] + [list(x) for x in PRECIOS],
               "Personas": [["Nombre", "Alias", "Id"], ["Ana", "", ""], ["Beto", "Roberto Diaz, Kiosco Sur", "55"]]}
        s.falla, s.altas = None, 0

    def hojas(s):
        return {k: i for i, k in enumerate(s.h)}

    def valores(s, r):
        return [list(f) for f in s.h[r.split("!")[0]][1:]]

    def agregar(s, r, filas):
        if s.falla == "antes":
            s.falla = None
            raise requests.Timeout()
        s.h[r.split("!")[0]] += [list(f) for f in filas]
        s.altas += 1
        if s.falla == "despues":
            s.falla = None
            raise requests.Timeout()

    def actualizar(s, ps):
        for p in ps:
            k, v = next(iter(p.items()))
            if k == "deleteDimension":
                r = v["range"]
                del s.h[list(s.h)[r["sheetId"]]][r["startIndex"]:r["endIndex"]]
            else:
                st = v["start"]
                s.h[list(s.h)[st["sheetId"]]][st["rowIndex"]][st["columnIndex"]] = \
                    v["rows"][0]["values"][0]["userEnteredValue"]["stringValue"]


class TG:
    def __init__(s):
        s.log, s.n = [], 100

    def __call__(s, m, _espera=0, **d):
        s.log.append((m, d))
        s.n += 1
        return {"message_id": s.n}

    def bajar(s, f, ruta):
        ruta.write_bytes(b"x")

    def ult(s, m, chat=None):
        return [d for k, d in s.log if k == m and chat in (None, d.get("chat_id"))][-1]


@pytest.fixture
def e(tmp_path, monkeypatch):
    n, t = Nube(), TG()
    b = B.Bot({"MI_NOMBRE": "Juan Carlos Gomez", "USUARIOS": "7"}, t, Libro(n), B.Estado(tmp_path / "e.db"))
    b.c = Comprobante(True, 47000, date(2026, 12, 15), "Ana Maria Lopez", True, "100000000001")
    monkeypatch.setattr(B, "leer_archivo", lambda r, y: b.c)
    yield b, n, t
    b.es.db.close()


def msg(t=None, foto=False, de=7, rep=None, tipo="private"):
    m = {"message_id": 1, "date": 1797600000, "from": {"id": de, "first_name": "X"}, "chat": {"id": de, "type": tipo}}
    if foto:
        m["photo"], m["caption"] = [{"file_id": "a"}], t or ""
    else:
        m["text"] = t
    if rep:
        m["reply_to_message"] = {"message_id": rep}
    return {"update_id": 1, "message": m}


def botones(t):
    d = [d for _, d in t.log if d.get("reply_markup")][-1]
    return {x["text"]: x["callback_data"] for f in d["reply_markup"]["inline_keyboard"] for x in f}


def toque(t, texto, de=7):
    data = next(v for k, v in botones(t).items() if texto in k)
    assert len(data.encode()) <= 64                      # límite de Telegram
    return {"update_id": 2, "callback_query": {"id": "q", "data": data, "from": {"id": de},
                                               "message": {"chat": {"id": de}}}}


def movs(n):
    return n.h["Movimientos"][1:]


def test_comprobante_con_cargo_y_deshacer(e):
    b, n, t = e
    b.atender(msg("2 remeras\npara el cumple", True))
    assert n.altas == 0 and "Cuenta: Ana" in t.ult("sendMessage")["text"]      # nada se escribe sin confirmar
    b.atender(toque(t, "Anotar a Ana"))
    assert [f[1:7] for f in movs(n)] == [["Ana", "Cargo a favor", "remeras", 2, 12000, 24000],
                                         ["Ana", "Pago recibido", "Ana Maria Lopez", "", "", -47000]]
    assert movs(n)[1][0] == (date(2026, 12, 15) - EPOCA).days and movs(n)[1][7] == "100000000001"
    assert "Le debés $23.000 a Ana" in t.ult("editMessageText")["text"]
    b.atender(toque(t, "Deshacer"))
    assert movs(n) == []


def test_deshacer_no_toca_filas_de_otros(e):
    b, n, t = e
    b.atender(msg("asado 25000 #ana"))
    b.atender(toque(t, "Anotar"))
    des = toque(t, "Deshacer")
    b.atender(msg("nafta 9000 #beto"))
    b.atender(toque(t, "Anotar"))
    b.atender(des)
    assert [f[1] for f in movs(n)] == ["Beto"]


def test_alias_etiqueta_y_desconocido(e):
    b, n, t = e
    b.c.otro = "Roberto Carlos Diaz"
    b.atender(msg(None, True))
    assert "Cuenta: Beto" in t.ult("sendMessage")["text"]
    b.atender(msg("#ana", True))
    assert "Cuenta: Ana" in t.ult("sendMessage")["text"]
    b.atender(msg("asado 5000 #carla"))
    assert "/nueva Carla" in t.ult("sendMessage")["text"]


def test_elige_persona_y_la_recuerda(e):
    b, n, t = e
    b.c.otro = "Zulema Torres"
    b.atender(msg(None, True))
    assert "Ana" in botones(t) and "Beto" in botones(t) and not any("Anotar" in k for k in botones(t))
    b.atender(toque(t, "Beto"))
    b.atender(toque(t, "Anotar a Beto"))
    b.c.operacion = "100000000002"
    b.atender(msg(None, True))
    assert "Cuenta: Beto" in t.ult("sendMessage")["text"]


def test_nueva_persona_y_cambio(e):
    b, n, t = e
    b.atender(msg(None, True))
    q = toque(t, "Personas")
    b.atender(msg("/nueva Carla"))
    b.atender(q)
    b.atender(toque(t, "Carla"))
    b.atender(toque(t, "Anotar a Carla"))
    assert movs(n)[0][1] == "Carla"
    b.atender(msg("/nueva carla"))
    assert "ya existe" in t.ult("sendMessage")["text"]
    b.atender(msg("/nueva =HYPERLINK(1)"))
    assert len(n.h["Personas"]) == 4


def test_al_reves(e):
    b, n, t = e
    b.atender(msg("asado 25000 #ana"))
    b.atender(toque(t, "al revés"))
    b.atender(toque(t, "Anotar"))
    assert movs(n)[0][2] == "Cargo en contra" and movs(n)[0][6] == -25000
    b.atender(msg(None, True))
    b.atender(toque(t, "al revés"))
    b.atender(toque(t, "Anotar"))
    assert movs(n)[1][2] == "Pago enviado" and movs(n)[1][6] == 47000


def test_invitado_necesita_aprobacion(e):
    b, n, t = e
    b.atender(msg("2 pizzas 9000", de=55))
    assert "Beto mandó esto" in t.ult("sendMessage", 7)["text"] and "apruebe" in t.ult("sendMessage", 55)["text"]
    b.atender(toque(t, "Anotar", de=55))                 # el invitado no puede aprobarse solo
    assert n.altas == 0
    b.atender(toque(t, "Anotar"))
    assert movs(n)[0][1:7] == ["Beto", "Cargo en contra", "pizzas", 2, 9000, -18000]
    assert "Juan te debe $18.000" in t.ult("sendMessage", 55)["text"]
    b.atender(msg("asado 5000 #ana", de=55))             # ni cargar en la cuenta de otro
    assert "Cuenta: Beto" in t.ult("sendMessage", 7)["text"]
    b.atender(toque(t, "No va"))
    assert "no aprobó" in t.ult("sendMessage", 55)["text"]
    b.atender(msg("/nueva Hacker", de=55))
    assert len(n.h["Personas"]) == 3


def test_invitado_solo_ve_su_saldo(e):
    b, n, t = e
    for x in ("asado 25000 #ana", "nafta 9000 #beto"):
        b.atender(msg(x))
        b.atender(toque(t, "Anotar"))
    b.atender(msg("/saldo", de=55))
    assert t.ult("sendMessage", 55)["text"] == "Le debés $9.000 a Juan"
    b.atender(msg("/saldo"))
    assert "Ana te debe $25.000" in t.ult("sendMessage", 7)["text"] and "Te deben $34.000" in t.ult("sendMessage", 7)["text"]


def test_vincular(e):
    b, n, t = e
    b.atender(msg("/vincular Ana 123456"))
    b.atender(msg("/saldo", de=123456))
    assert "a mano" in t.ult("sendMessage", 123456)["text"]


def test_repetidos(e):
    b, n, t = e
    b.atender(msg(None, True))
    q1 = toque(t, "Anotar")
    b.atender(msg(None, True))
    q2 = toque(t, "Anotar")
    for q in (q1, q1, q2):
        b.atender(q)
    assert n.altas == 1
    b.atender(q2)
    assert n.altas == 2
    b.c.operacion = None
    b.atender(msg(None, True))
    assert "se parece a" in t.ult("sendMessage")["text"]


@pytest.mark.parametrize("cuando", ["antes", "despues"])
def test_corte_de_red_no_duplica(e, cuando):
    b, n, t = e
    b.atender(msg(None, True))
    q = toque(t, "Anotar")
    n.falla = cuando
    b.atender(q)
    b.atender(q)
    assert len(movs(n)) == 1 and "Anotado" in t.ult("editMessageText")["text"]


def test_correcciones(e):
    b, n, t = e
    b.c.monto = None
    b.atender(msg(None, True))
    assert "No pude leer el monto" in t.ult("sendMessage")["text"]
    for x in ("47.500", "fecha 1/12/2026", "nombre Ana Lopez", "2 tazas", "del viaje"):
        b.atender(msg(x, rep=101))
    b.atender(toque(t, "Anotar"))
    m = movs(n)
    assert m[0][6] == 17000 and m[1][3] == "Ana Lopez" and m[1][6] == -47500 and m[1][9] == "del viaje"


def test_desconocidos_y_grupos(e):
    b, n, t = e
    b.atender(msg("asado 5000", de=8))
    b.atender(msg("asado 5000", tipo="group"))
    assert t.log == []


def test_sin_duenio_solo_responde_id(e):
    b, n, t = e
    b.duenios = []
    b.atender(msg("2 pizzas 9000", de=55))
    assert t.log == []
    b.atender(msg("/id", de=55))
    assert re.search("55", t.ult("sendMessage")["text"])


def test_crear_respeta_lo_existente():
    q = Libro(None).armar_hojas({"Movimientos": 1, "Personas": 2})
    assert [x["addSheet"]["properties"]["title"] for x in q if "addSheet" in x] == ["Resumen", "Precios"]
