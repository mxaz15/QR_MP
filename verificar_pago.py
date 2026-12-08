
import os
import json
import time
import requests

from decimal import Decimal
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from datetime import datetime, timedelta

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
# MANEJO DE FECHAS
# ==========================================

def convertir_fecha(fecha):

    if not fecha:
        return None

    try:
        resultado = datetime.fromisoformat(fecha)

        # Compatibilidad con fechas antiguas sin zona horaria
        if resultado.tzinfo is None:
            resultado = resultado.astimezone()

        return resultado

    except (ValueError, TypeError):
        return None


def obtener_vencimiento(operacion):

    vencimiento = convertir_fecha(operacion.get("expires_at"))

    if vencimiento:
        return vencimiento

    # Compatibilidad con operaciones anteriores
    creada = convertir_fecha(operacion.get("created_at"))

    if creada:
        return creada + timedelta(minutes=10)

    return None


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
# PROCESAR OPERACIONES
# ==========================================

def procesar_operaciones():

    operaciones = cargar_operaciones()
    ahora = datetime.now().astimezone()

    for referencia, operacion in operaciones.items():

        estado = operacion.get("status")

        # Solo seguimos controlando pendientes y vencidas.
        # Las aprobadas o revisadas no se reprocesan.
        if estado not in ("pending", "expired"):
            continue

        print(f"\nConsultando operacion: {referencia}")

        pagos = consultar_operacion(referencia)

        # Si falla la API, no modificar el estado.
        if pagos is None:
            continue

        pagos_validos = [
            pago for pago in pagos
            if validar_pago(pago, referencia, operacion)
        ]

        # ------------------------------------------
        # MAS DE UN PAGO APROBADO
        # ------------------------------------------

        if len(pagos_validos) > 1:

            operacion["status"] = "multiple_approved"
            operacion["review_reason"] = (
                "Se encontraron varios pagos aprobados "
                "para la misma referencia."
            )

            guardar_operaciones(operaciones)

            print("ATENCION: multiples pagos aprobados.")
            print("Requiere revision manual.")
            continue

        # ------------------------------------------
        # UN PAGO APROBADO
        # ------------------------------------------

        if len(pagos_validos) == 1:

            pago = pagos_validos[0]

            fecha_pago = convertir_fecha(pago.get("date_approved"))
            vencimiento = obtener_vencimiento(operacion)

            operacion["payment_id"] = str(pago["id"])
            operacion["approved_at"] = pago.get("date_approved")

            # No podemos determinar si fue antes o después
            # del vencimiento.
            if fecha_pago is None or vencimiento is None:

                operacion["status"] = "review_required"
                operacion["review_reason"] = (
                    "No se pudo determinar la fecha del pago "
                    "o el vencimiento de la operacion."
                )

                guardar_operaciones(operaciones)

                print("PAGO APROBADO: requiere revision manual.")
                continue

            # Pago realizado dentro de la vigencia.
            if fecha_pago <= vencimiento:

                operacion["status"] = "approved"
                operacion.pop("review_reason", None)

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

            else:

                operacion["status"] = "review_required"
                operacion["review_reason"] = (
                    "El pago fue aprobado después del vencimiento."
                )

                guardar_operaciones(operaciones)

                print("\n!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
                print(" PAGO APROBADO FUERA DE VIGENCIA")
                print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
                print(f"Operacion: {referencia}")
                print(f"ID de pago: {pago['id']}")
                print(f"Fecha de pago: {fecha_pago.isoformat()}")
                print(f"Vencimiento: {vencimiento.isoformat()}")
                print("RESULTADO: REQUIERE REVISION MANUAL")
                print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n")

            continue

        # ------------------------------------------
        # SIN PAGOS APROBADOS
        # ------------------------------------------

        if estado == "pending":

            vencimiento = obtener_vencimiento(operacion)

            if vencimiento and ahora >= vencimiento:

                operacion["status"] = "expired"

                guardar_operaciones(operaciones)

                print("OPERACION VENCIDA.")
                print("No se detecto ningun pago aprobado.")

            else:
                print("Pago todavia no aprobado.")

        else:
            # Sigue vencida. La mantenemos bajo consulta
            # para detectar posibles pagos tardios.
            print("Operacion vencida. Sin pagos aprobados.")


# ==========================================
# PROGRAMA PRINCIPAL
# ==========================================

def main():

    print("===================================")
    print(" VALIDADOR DE OPERACIONES")
    print("===================================")

    print("Vigencia de QR: 10 minutos")
    print("Consultando operaciones...")

    while True:

        try:
            procesar_operaciones()

        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            print(f"Error procesando operaciones: {error}")

        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
