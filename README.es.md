# Cuentas claras

[English](README.md) · Español

Bot de Telegram para llevar cuentas con una o varias personas. Le mandás el comprobante de una transferencia, lee los datos en tu PC y, cuando confirmás, lo anota en un Google Sheet y te dice cómo queda el saldo.

```
Vos:  [foto del comprobante]  2 remeras 12000
Bot:  ⬇️ Ana Maria Lopez te pasó $47.000
      Fecha: 15/12/2026
      Operación: 100000000001
      🧾 2 × remeras a $12.000 = $24.000
      👤 Cuenta: Ana
      Efecto: -$23.000 a favor de Ana
      [✅ Anotar a Ana]  [🔄 Es al revés]  [👤 Personas]  [❌ No va]
```

(Los datos del ejemplo son inventados.)

## Qué hace

- **Lee comprobantes** en foto o PDF: monto, fecha, la otra persona, si la plata entró o salió y el número de operación.
- **Varias personas:** una cuenta por cada una. Reconoce de quién es por el nombre del comprobante, por sus alias o por lo que elegiste la última vez.
- **Invitados:** cada persona puede mandar sus comprobantes y gastos. Nada se anota hasta que lo aprobás, y solo ve su propio saldo.
- **Cargos por texto:** `3 remeras 12000`, `3 remeras = 36000`, o `3 remeras` si está en la hoja Precios.
- **Repetidos:** avisa si la operación ya está cargada o se parece a otra.
- **Correcciones y deshacer:** respondés a su mensaje con el dato correcto.

## Cómo funciona

| Archivo | Función |
|---|---|
| `bot.py` | Conversación, botones, aprobaciones y estado (SQLite) |
| `lectura.py`, `ocr.ps1` | Imagen o PDF a texto, con el OCR que trae Windows |
| `comprobante.py` | Texto a datos, con reglas |
| `articulos.py` | Cargos escritos a mano |
| `libro.py` | Google Sheets por API REST |

Decisiones:

- **Reglas en lugar de un LLM.** Un monto tiene que leerse o pedirse, nunca inventarse. Si falta un dato, el bot lo pregunta.
- **OCR local.** El comprobante pasa por Telegram, pero no por un servicio de OCR externo, y se borra de la PC después de leerlo.
- **Sin duplicados.** Cada propuesta tiene un id que se guarda en la planilla. Si se corta la red al escribir, reintentar no la carga dos veces.
- **El texto leído nunca se ejecuta como fórmula** en la planilla.

## Instalación

Necesita Windows 10 u 11 con el paquete de idioma español (por el OCR) y Python 3.11 o posterior.

1. `pip install -r requirements.txt`
2. Creá un bot con [@BotFather](https://t.me/BotFather).
3. En Google Cloud, habilitá **Google Sheets API**, creá una cuenta de servicio y descargá su clave JSON como `credencial-google.json` en esta carpeta.
4. Creá una planilla vacía y compartila como Editor con el mail de la cuenta de servicio.
5. Copiá `.env.ejemplo` como `.env` y completalo. Para saber tu id, arrancá el bot y mandale `/id`.
6. `python bot.py --crear` arma las hojas, `python bot.py --probar` verifica las conexiones y `python bot.py` lo arranca.

Para que arranque con Windows, poné un acceso directo a `iniciar.vbs` en la carpeta de Inicio. `detener.ps1` lo frena.

## Uso

| Comando | |
|---|---|
| `/nueva Ana` | Crea una cuenta |
| `/vincular Ana 12345` | Permite que Ana mande sus comprobantes (su número se lo da `/id`) |
| `/saldo` | Muestra los saldos |
| `#ana` en un mensaje | Elige la cuenta |

Saldo positivo: la persona te debe. Negativo: le debés.

## Límites

- Está pensado para comprobantes argentinos. Con un banco que no conoce puede fallar, por eso siempre pide confirmación.
- La PC tiene que estar prendida. Telegram guarda los mensajes pendientes hasta 24 horas.

## Pruebas

`pip install pytest` y `python -m pytest`. Usan datos inventados y no se conectan a internet.
