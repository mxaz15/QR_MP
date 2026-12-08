
import os
import json
import time
import requests

from decimal import Decimal
from pathlib import Path
from dotenv import load_dotenv

# ==========================================
# CONFIGURACION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")
INTERVALO = int(os.getenv("INTERVALO_CONSULTA", "5"))

API_URL = "https://api.mercadopago.com/v1/payments/search"

ARCHIVO_OPERACIONES = BASE_DIR / "operaciones.json"

if not ACCESS_TOKEN:
    raise RuntimeError("Falta MP_ACCESS_TOKEN en .env")


# ==========================================
# PERSISTENCIA
# ==========================================

def cargar_operaciones():

    if not ARCHIVO_OPERACIONES.exists():
        raise RuntimeError("No existe operaciones.json")

    with open(ARCHIVO_OPERACIONES, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


def guardar_operaciones(operaciones):

    archivo_temporal = ARCHIVO_OPERACIONES.with_suffix(".tmp")

    with open(archivo_temporal, "w", encoding="utf-8") as archivo:
        json.dump(operaciones, archivo, indent=4)

    os.replace(archivo_temporal, ARCHIVO_OPERACIONES)


# ==========================================
# CONSULTAR UNA OPERACION
# ==========================================

def consultar_operacion(referencia):

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    params = {
        "sort": "date_last_updated",
        "criteria": "desc",
        "range": "date_last_updated",
        "begin_date": "NOW-24HOURS",
        "end_date": "NOW",
        "status": "approved",
        "external_reference": referencia,
        "limit": 50,
        "offset": 0
    }

    try:

        respuesta = requests.get(
            API_URL,
            headers=headers,
            params=params,
            timeout=15
        )

        respuesta.raise_for_status()

        return respuesta.json().get("results", [])

    except requests.RequestException as error:

        print(f"Error consultando referencia {referencia}: {error}")

        return None


# ==========================================
# VALIDAR PAGO
# ==========================================

def validar_pago(pago, referencia, operacion):

    try:
        importe_pago = Decimal(str(pago.get("transaction_amount")))
        importe_esperado = Decimal(str(operacion["amount"]))
    except Exception:
        return False

    return (
        str(pago.get("external_reference")) == referencia
        and pago.get("status") == "approved"
        and pago.get("currency_id") == "ARS"
        and importe_pago == importe_esperado
    )


# ==========================================
# PROCESAR OPERACIONES PENDIENTES
# ==========================================

def procesar_operaciones():

    operaciones = cargar_operaciones()

    for referencia, operacion in operaciones.items():

        # Ignorar operaciones ya aprobadas
        if operacion.get("status") != "pending":
            continue

        print(f"\nConsultando operacion: {referencia}")

        pagos = consultar_operacion(referencia)

        # Si falla la API, intentar nuevamente en el
        # siguiente ciclo sin modificar la operacion
        if pagos is None:
            continue

        pagos_validos = [
            pago for pago in pagos
            if validar_pago(pago, referencia, operacion)
        ]

        if len(pagos_validos) == 0:
            print("Pago todavía no aprobado.")
            continue

        # Si hay más de un pago aprobado para la misma
        # referencia, no aceptar automáticamente.
        if len(pagos_validos) > 1:

            operacion["status"] = "multiple_approved"
            guardar_operaciones(operaciones)

            print("ATENCION: hay varios pagos aprobados")
            print("Requiere revisión manual.")
            continue

        pago = pagos_validos[0]

        # Registrar el pago aprobado
        operacion["status"] = "approved"
        operacion["payment_id"] = str(pago["id"])
        operacion["approved_at"] = pago.get("date_approved")

        guardar_operaciones(operaciones)

        print("\n*******************************")
        print(" PAGO VALIDADO CORRECTAMENTE")
        print("*******************************")
        print(f"Operacion: {referencia}")
        print(f"ID de pago: {pago['id']}")
        print(f"Importe: ${pago['transaction_amount']}")
        print(f"Estado: {pago['status']}")
        print(f"Fecha: {pago.get('date_approved')}")
        print("RESULTADO: OPERACION APROBADA")
        print("*******************************\n")


# ==========================================
# PROGRAMA PRINCIPAL
# ==========================================

def main():

    print("===================================")
    print(" VALIDADOR DE OPERACIONES")
    print("===================================")

    print("Consultando operaciones pendientes...")

    while True:

        try:
            procesar_operaciones()

        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            print(f"Error procesando operaciones: {error}")

        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
