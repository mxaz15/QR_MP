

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
MONTO_ESPERADO = Decimal(os.getenv("MONTO_ESPERADO", "15000"))
INTERVALO = int(os.getenv("INTERVALO_CONSULTA", "5"))

API_URL = "https://api.mercadopago.com/v1/payments/search"

ARCHIVO_ESTADO = BASE_DIR / "pagos_procesados.json"

if not ACCESS_TOKEN:
    raise RuntimeError("Falta configurar MP_ACCESS_TOKEN en .env")


# ==========================================
# PERSISTENCIA DE PAGOS
# ==========================================

def cargar_pagos():

    if not ARCHIVO_ESTADO.exists():
        return None

    with open(ARCHIVO_ESTADO, "r", encoding="utf-8") as archivo:
        datos = json.load(archivo)

    # Compatibilidad con el formato anterior: una lista de IDs
    if isinstance(datos, list):
        return set(str(x) for x in datos)

    return set(
        str(x) for x in datos.get("processed_payment_ids", [])
    )


def guardar_pagos(pagos):

    datos = {
        "processed_payment_ids": sorted(pagos)
    }

    archivo_temporal = ARCHIVO_ESTADO.with_suffix(".tmp")

    with open(archivo_temporal, "w", encoding="utf-8") as archivo:
        json.dump(datos, archivo, indent=4)

    # Reemplazo atómico del archivo anterior
    os.replace(archivo_temporal, ARCHIVO_ESTADO)


# ==========================================
# CONSULTA A MERCADO PAGO
# ==========================================

def consultar_pagos():

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    params = {
        "sort": "date_last_updated",
        "criteria": "desc",
        "range": "date_last_updated",
        "begin_date": "NOW-1HOURS",
        "end_date": "NOW",
        "status": "approved",
        "limit": 50,
        "offset": 0
    }

    try:

        response = requests.get(
            API_URL,
            headers=headers,
            params=params,
            timeout=15
        )

        response.raise_for_status()

        return response.json().get("results", [])

    except requests.RequestException as error:

        print(f"Error consultando Mercado Pago: {error}")

        return None


# ==========================================
# FILTRADO DE PAGOS
# ==========================================

def filtrar_pagos(pagos):

    resultados = []

    for pago in pagos:

        monto = Decimal(str(pago.get("transaction_amount", 0)))

        if (
            pago.get("status") == "approved"
            and pago.get("currency_id") == "ARS"
            and monto == MONTO_ESPERADO
        ):

            resultados.append(pago)

    return resultados


# ==========================================
# PROCESAMIENTO DE PAGOS
# ==========================================

def procesar_pago(pago, pagos_procesados):

    payment_id = str(pago["id"])

    # Evitar procesar dos veces el mismo pago
    if payment_id in pagos_procesados:
        return

    # Guardar primero el ID para evitar duplicaciones
    pagos_procesados.add(payment_id)

    guardar_pagos(pagos_procesados)

    print("\n*******************************")
    print(" NUEVO PAGO APROBADO")
    print("*******************************")

    print(f"ID: {payment_id}")
    print(f"Importe: ${pago['transaction_amount']}")
    print(f"Estado: {pago['status']}")
    print(f"Fecha: {pago.get('date_approved')}")

    print("RESULTADO: PAGO VALIDADO")
    print("*******************************\n")


# ==========================================
# PROGRAMA PRINCIPAL
# ==========================================

def main():

    print("===================================")
    print(" SISTEMA DE VALIDACION DE PAGOS")
    print("===================================")

    print(f"Importe esperado: ${MONTO_ESPERADO}")
    print("Consultando Mercado Pago...")

    pagos_procesados = cargar_pagos()

    # Primera ejecución: establecer referencia inicial
    if not pagos_procesados:

        pagos_iniciales = consultar_pagos()

        if pagos_iniciales is None:
            raise RuntimeError("No se pudo consultar Mercado Pago")

        pagos_procesados = {
            str(pago["id"])
            for pago in filtrar_pagos(pagos_iniciales)
        }

        guardar_pagos(pagos_procesados)

        print("Referencia inicial establecida.")
        print("Esperando nuevos pagos...")

    else:

        print(f"Pagos previamente registrados: {len(pagos_procesados)}")
        print("Esperando nuevos pagos...")

    # Consulta continua
    while True:

        pagos = consultar_pagos()

        if pagos is not None:

            pagos_validos = filtrar_pagos(pagos)

            for pago in pagos_validos:
                procesar_pago(pago, pagos_procesados)

        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
