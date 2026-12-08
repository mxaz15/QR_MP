
import os
import json
import time
import requests

from decimal import Decimal
from pathlib import Path
from dotenv import load_dotenv

# ==========================================
# CONFIGURACIÓN
# ==========================================

load_dotenv()

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")
MONTO_ESPERADO = Decimal(os.getenv("MONTO_ESPERADO", "15000"))
INTERVALO = int(os.getenv("INTERVALO_CONSULTA", "5"))

API_URL = "https://api.mercadopago.com/v1/payments/search"

ARCHIVO_ESTADO = Path("pagos_procesados.json")

if not ACCESS_TOKEN:
    raise RuntimeError("Falta configurar MP_ACCESS_TOKEN")


# ==========================================
# PERSISTENCIA LOCAL DE PAGOS PROCESADOS
# ==========================================

def cargar_pagos():

    if ARCHIVO_ESTADO.exists():
        with open(ARCHIVO_ESTADO, "r") as archivo:
            return set(json.load(archivo))

    return None


def guardar_pagos(pagos):

    with open(ARCHIVO_ESTADO, "w") as archivo:
        json.dump(sorted(pagos), archivo, indent=4)


# ==========================================
# CONSULTAR MERCADO PAGO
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
# FILTRAR PAGOS APROBADOS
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
# PROGRAMA PRINCIPAL
# ==========================================

def main():

    print("===================================")
    print(" SISTEMA DE VALIDACION DE PAGOS")
    print("===================================")

    print(f"Importe esperado: ${MONTO_ESPERADO}")
    print("Consultando Mercado Pago...")

    pagos_procesados = cargar_pagos()

    # Primera ejecución: establecer una referencia
    # para no activar el sistema por pagos anteriores.

    if pagos_procesados is None:

        pagos_iniciales = consultar_pagos()

        if pagos_iniciales is None:
            raise RuntimeError(
                "No se pudo inicializar la consulta"
            )

        pagos_procesados = {
            str(pago["id"])
            for pago in filtrar_pagos(pagos_iniciales)
        }

        guardar_pagos(pagos_procesados)

        print("Referencia inicial establecida.")
        print("Esperando nuevos pagos...")

    while True:

        pagos = consultar_pagos()

        if pagos is not None:

            pagos_validos = filtrar_pagos(pagos)

            for pago in pagos_validos:

                payment_id = str(pago["id"])

                if payment_id not in pagos_procesados:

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

                    # En el futuro:
                    # activar_salida_esp32()

        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
