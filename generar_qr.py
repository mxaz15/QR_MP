
import os
import json
import uuid
import requests
import qrcode

from pathlib import Path
from datetime import datetime, timedelta
from dotenv import load_dotenv

# ==========================================
# CONFIGURACION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")
MONTO = float(os.getenv("MONTO_ESPERADO", "15000"))

VIGENCIA_MINUTOS = 10

ARCHIVO_OPERACIONES = BASE_DIR / "operaciones.json"

if not ACCESS_TOKEN:
    raise RuntimeError("Falta MP_ACCESS_TOKEN en .env")


# ==========================================
# GENERAR IDENTIFICADOR Y VENCIMIENTO
# ==========================================

ahora = datetime.now().astimezone()
vencimiento = ahora + timedelta(minutes=VIGENCIA_MINUTOS)

referencia = (
    "LAV-"
    + ahora.strftime("%Y%m%d%H%M%S")
    + "-"
    + uuid.uuid4().hex[:8].upper()
)

print("===================================")
print(" GENERADOR DE QR POR OPERACION")
print("===================================")
print("Referencia:", referencia)
print("Importe: $", MONTO)
print("Vigencia:", VIGENCIA_MINUTOS, "minutos")
print("Vence:", vencimiento.isoformat())


# ==========================================
# CREAR PREFERENCIA EN MERCADO PAGO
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
    "external_reference": referencia,

    # Vigencia de la preferencia
    "expires": True,
    "expiration_date_from": ahora.isoformat(timespec="milliseconds"),
    "expiration_date_to": vencimiento.isoformat(timespec="milliseconds")
}

print("\nCreando preferencia de pago...")

try:
    respuesta = requests.post(
        url,
        headers=headers,
        json=datos,
        timeout=20
    )

    respuesta.raise_for_status()

except requests.RequestException as error:
    print("Error creando preferencia:", error)

    if error.response is not None:
        print(error.response.text)

    raise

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
    "created_at": ahora.isoformat(),
    "expires_at": vencimiento.isoformat()
}

archivo_temporal = ARCHIVO_OPERACIONES.with_suffix(".tmp")

with open(archivo_temporal, "w", encoding="utf-8") as archivo:
    json.dump(operaciones, archivo, indent=4)

os.replace(archivo_temporal, ARCHIVO_OPERACIONES)


# ==========================================
# GENERAR QR UNICO
# ==========================================

qr = qrcode.make(LINK_PAGO)

nombre_qr = f"qr_{referencia}.png"
ruta_qr = BASE_DIR / nombre_qr

qr.save(ruta_qr)


# ==========================================
# RESULTADO
# ==========================================

print("\nPreferencia creada correctamente.")
print("ID preferencia:", preferencia["id"])
print("Referencia:", referencia)
print("QR generado:", nombre_qr)
print("Vencimiento:", vencimiento.isoformat())
print("\nOperacion registrada correctamente.")
