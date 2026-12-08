
import os
import json
import uuid
import requests
import qrcode

from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

# ==========================================
# CONFIGURACION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")
MONTO = float(os.getenv("MONTO_ESPERADO", "15000"))

ARCHIVO_OPERACIONES = BASE_DIR / "operaciones.json"

if not ACCESS_TOKEN:
    raise RuntimeError("Falta MP_ACCESS_TOKEN en .env")


# ==========================================
# GENERAR IDENTIFICADOR UNICO
# ==========================================

referencia = (
    "LAV-"
    + datetime.now().strftime("%Y%m%d%H%M%S")
    + "-"
    + uuid.uuid4().hex[:8].upper()
)

print("===================================")
print(" GENERADOR DE QR POR OPERACION")
print("===================================")
print("Referencia:", referencia)
print("Importe: $", MONTO)


# ==========================================
# CREAR PREFERENCIA
# ==========================================

url = "https://api.mercadopago.com/checkout/preferences"

headers = {
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "Content-Type": "application/json"
}

datos = {
    "items": [
        {
            "title": "Servicio de lavado",
            "quantity": 1,
            "unit_price": MONTO,
            "currency_id": "ARS"
        }
    ],
    "external_reference": referencia
}

print("\nCreando preferencia de pago...")

respuesta = requests.post(
    url,
    headers=headers,
    json=datos,
    timeout=20
)

if not respuesta.ok:
    print("Error de Mercado Pago:", respuesta.status_code)
    print(respuesta.text)
    respuesta.raise_for_status()

preferencia = respuesta.json()

LINK_PAGO = (
    preferencia.get("sandbox_init_point")
    or preferencia["init_point"]
)

# ==========================================
# GUARDAR OPERACION
# ==========================================

if ARCHIVO_OPERACIONES.exists():
    with open(ARCHIVO_OPERACIONES, "r", encoding="utf-8") as archivo:
        operaciones = json.load(archivo)
else:
    operaciones = {}

operaciones[referencia] = {
    "preference_id": preferencia["id"],
    "external_reference": referencia,
    "amount": MONTO,
    "status": "pending",
    "payment_id": None,
    "created_at": datetime.now().isoformat()
}

archivo_temporal = ARCHIVO_OPERACIONES.with_suffix(".tmp")

with open(archivo_temporal, "w", encoding="utf-8") as archivo:
    json.dump(operaciones, archivo, indent=4)

os.replace(archivo_temporal, ARCHIVO_OPERACIONES)


# ==========================================
# GENERAR QR
# ==========================================

qr = qrcode.make(LINK_PAGO)

qr.save(BASE_DIR / "codigo_qr.png")

print("\nPreferencia creada correctamente.")
print("ID preferencia:", preferencia["id"])
print("Referencia:", referencia)
print("QR generado: codigo_qr.png")
print("\nOperacion registrada correctamente.")
