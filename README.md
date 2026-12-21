# Cuentas claras

English · [Español](README.es.md)

A Telegram bot that keeps track of who owes whom, with one or several people. Send it a bank transfer receipt: it reads it on your own PC, shows you what it understood and, once you confirm, writes it to a Google Sheet and replies with the updated balance.

The bot talks in Spanish and is tuned for Argentine bank and wallet receipts.

```
You:  [receipt photo]  2 remeras 12000
Bot:  ⬇️ Ana Maria Lopez te pasó $47.000
      Fecha: 15/12/2026
      Operación: 100000000001
      🧾 2 × remeras a $12.000 = $24.000
      👤 Cuenta: Ana
      Efecto: -$23.000 a favor de Ana
      [✅ Anotar a Ana]  [🔄 Es al revés]  [👤 Personas]  [❌ No va]
```

(The data in the example is made up.)

## What it does

- **Reads receipts** from a photo or a PDF: amount, date, the other person, whether the money came in or went out, and the transaction number.
- **Several people:** one account each. It figures out whose receipt it is from the name on it, from aliases, or from what you picked last time.
- **Guests:** each person can send their own receipts and expenses. Nothing is recorded until you approve it, and they only see their own balance.
- **Charges as text:** `3 remeras 12000` (unit price), `3 remeras = 36000` (total), or just `3 remeras` if it's listed in the Precios sheet.
- **Duplicates:** warns you if a transaction is already recorded or looks like another one.
- **Fixes and undo:** reply to its message with the right value.

## How it works

| File | Role |
|---|---|
| `bot.py` | Conversation, buttons, approvals and state (SQLite) |
| `lectura.py`, `ocr.ps1` | Image or PDF to text, with the OCR built into Windows |
| `comprobante.py` | Text to data, with rules |
| `articulos.py` | Charges typed by hand |
| `libro.py` | Google Sheets through the REST API |

Design decisions:

- **Rules instead of an LLM.** An amount has to be read or asked for, never made up. If something is missing, the bot asks.
- **Local OCR.** The receipt goes through Telegram but never through an external OCR service, and it's deleted from the PC after being read.
- **No duplicates.** Each proposal has an id that's stored in the sheet. If the network drops while writing, retrying won't record it twice.
- **Text read from a receipt is never run as a formula** in the sheet.

## Setup

Requires Windows 10 or 11 with the Spanish language pack (for the OCR) and Python 3.11 or later.

1. `pip install -r requirements.txt`
2. Create a bot with [@BotFather](https://t.me/BotFather).
3. In Google Cloud, enable the **Google Sheets API**, create a service account and download its JSON key as `credencial-google.json` in this folder.
4. Create an empty spreadsheet and share it as Editor with the service account's email.
5. Copy `.env.ejemplo` to `.env` and fill it in. To get your id, start the bot and send it `/id`.
6. `python bot.py --crear` builds the sheets, `python bot.py --probar` checks the connections and `python bot.py` starts it.

To start it with Windows, put a shortcut to `iniciar.vbs` in the Startup folder. `detener.ps1` stops it.

## Usage

| Command | |
|---|---|
| `/nueva Ana` | Creates an account |
| `/vincular Ana 12345` | Lets Ana send her receipts (`/id` gives her the number) |
| `/saldo` | Shows the balances |
| `#ana` in a message | Picks the account |

Positive balance: the person owes you. Negative: you owe them.

## Limitations

- Built for Argentine receipts. It may fail with a bank it hasn't seen, which is why it always asks for confirmation.
- The PC has to be on. Telegram keeps pending messages for up to 24 hours.

## Tests

`pip install pytest` and `python -m pytest`. They use made-up data and don't connect to the internet.
