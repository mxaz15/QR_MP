
import os
import requests
import qrcode

from dotenv import load_dotenv

load_dotenv()

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")
MONTO = 15000

if not ACCESS_TOKEN:
    raise RuntimeError("No se encontró MP_ACCESS_TOKEN en .env")

# Crear preferencia de pago
url = "https://api.mercadopago.com/checkout/preferences"

headers = {
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "Content-Type": "application/json"
}

datos = {
    "items": [
        {
            "title": "Servicio de prueba",
            "quantity": 1,
            "unit_price": MONTO,
            "currency_id": "ARS"
        }
    ]
}

print("Creando preferencia de pago...")

respuesta = requests.post(
    url,
    headers=headers,
    json=datos,
    timeout=20
)

respuesta.raise_for_status()

preferencia = respuesta.json()

# Obtener enlace de Checkout
LINK_PAGO = preferencia["init_point"]

print("Preferencia creada correctamente.")
print("ID:", preferencia["id"])
print("Enlace:", LINK_PAGO)

# Generar QR
qr = qrcode.make(LINK_PAGO)
qr.save("codigo_qr.png")

print("QR generado correctamente.")
print("Importe: $", MONTO)
