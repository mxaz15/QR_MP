
import json
import os
import secrets
import threading
import uuid
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect

# --------------------------------------------------
# RUTAS Y CONFIGURACION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent

ARCHIVO_CONFIG = BASE_DIR / "config.json"
ARCHIVO_OPERACIONES = BASE_DIR / "operaciones.json"
ARCHIVO_ENV = BASE_DIR / ".env"

load_dotenv(ARCHIVO_ENV)

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")

app = Flask(__name__)

# Evita escrituras simultáneas sobre operaciones.json
lock_operaciones = threading.RLock()

URL_MP = "https://api.mercadopago.com/checkout/preferences"


# --------------------------------------------------
# CONFIGURACION
# --------------------------------------------------

def cargar_configuracion():
    with open(ARCHIVO_CONFIG, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


def obtener_box(box_id):
    config = cargar_configuracion()

    for box in config.get("boxes", []):
        if box.get("id") == box_id and box.get("activo", False):
            return box

    return None


def obtener_monto():
    config = cargar_configuracion()
    monto = Decimal(str(config["mercadopago"]["monto"]))

    if monto <= 0:
        raise ValueError("El monto configurado debe ser mayor que cero.")

    return monto


# --------------------------------------------------
# OPERACIONES.JSON
# --------------------------------------------------

def cargar_operaciones():
    if not ARCHIVO_OPERACIONES.exists():
        return []

    with open(ARCHIVO_OPERACIONES, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


def guardar_operaciones(operaciones):
    archivo_temporal = ARCHIVO_OPERACIONES.with_suffix(".tmp")

    with open(archivo_temporal, "w", encoding="utf-8") as archivo:
        json.dump(operaciones, archivo, indent=4, ensure_ascii=False)

    os.replace(archivo_temporal, ARCHIVO_OPERACIONES)


# --------------------------------------------------
# MERCADO PAGO
# --------------------------------------------------

def crear_preferencia(box, monto, referencia):

    if not ACCESS_TOKEN:
        raise RuntimeError("No se encontró MP_ACCESS_TOKEN en el archivo .env")

    datos = {
        "items": [
            {
                "title": f"Servicio de lavado - {box['nombre']}",
                "quantity": 1,
                "currency_id": "ARS",
                "unit_price": float(monto)
            }
        ],
        "external_reference": referencia
    }

    encabezados = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    respuesta = requests.post(
        URL_MP,
        json=datos,
        headers=encabezados,
        timeout=20
    )

    respuesta.raise_for_status()

    resultado = respuesta.json()

    url_pago = (
        resultado.get("sandbox_init_point")
        or resultado.get("init_point")
    )

    if not url_pago:
        raise RuntimeError("Mercado Pago no devolvió una URL de pago.")

    return resultado, url_pago


def buscar_pagos(referencia, created_at):
    """
    Busca los pagos asociados a una external_reference.
    No utiliza un rango fijo de 24 horas.
    """

    if not ACCESS_TOKEN:
        raise RuntimeError("No se encontró MP_ACCESS_TOKEN en .env")

    # Convertir la fecha de creación a UTC.
    fecha_inicio = datetime.fromisoformat(
        created_at.replace("Z", "+00:00")
    )

    if fecha_inicio.tzinfo is None:
        fecha_inicio = fecha_inicio.replace(tzinfo=timezone.utc)

    # Margen de un minuto para evitar diferencias de reloj.
    from datetime import timedelta
    fecha_inicio -= timedelta(minutes=1)

    fecha_fin = datetime.now(timezone.utc)

    parametros = {
        "sort": "date_created",
        "criteria": "desc",
        "external_reference": referencia,
        "range": "date_created",
        "begin_date": fecha_inicio.isoformat(timespec="milliseconds"),
        "end_date": fecha_fin.isoformat(timespec="milliseconds"),
        "limit": 50,
        "offset": 0
    }

    encabezados = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    respuesta = requests.get(
        "https://api.mercadopago.com/v1/payments/search",
        headers=encabezados,
        params=parametros,
        timeout=20
    )

    respuesta.raise_for_status()

    datos = respuesta.json()

    # Verificación adicional de la referencia.
    pagos = [
        pago for pago in datos.get("results", [])
        if pago.get("external_reference") == referencia
    ]

    return pagos



def validar_pago(pago, operacion):
    """
    Verifica que el pago aprobado corresponda
    exactamente con la operación registrada.
    """

    if pago.get("status") != "approved":
        return False, "El pago no está aprobado."

    if pago.get("external_reference") != operacion["external_reference"]:
        return False, "La referencia externa no coincide."

    if pago.get("currency_id") != operacion["currency_id"]:
        return False, "La moneda no coincide."

    try:
        importe_pago = Decimal(str(pago.get("transaction_amount")))
        importe_esperado = Decimal(str(operacion["amount"]))
    except Exception:
        return False, "No se pudo interpretar el importe."

    if importe_pago != importe_esperado:
        return False, "El importe del pago no coincide."

    return True, "Pago validado correctamente."


def actualizar_operacion(referencia, cambios):
    """
    Actualiza una operación protegiendo el archivo JSON.
    """

    with lock_operaciones:

        operaciones = cargar_operaciones()

        for operacion in operaciones:

            if operacion["external_reference"] == referencia:

                # Evitar modificar una operación que ya fue procesada.
                if operacion.get("status") != "pending":
                    return

                operacion.update(cambios)
                guardar_operaciones(operaciones)

                return


def verificar_operacion(operacion):
    """
    Consulta Mercado Pago y procesa los pagos aprobados.
    """

    referencia = operacion["external_reference"]

    pagos = buscar_pagos(
        referencia,
        operacion["created_at"]
    )

    pagos_aprobados = [
        pago for pago in pagos
        if pago.get("status") == "approved"
    ]

    # CASO 1: No hay pagos aprobados.
    if not pagos_aprobados:
        return

    # CASO 2: Hay más de un pago aprobado.
    if len(pagos_aprobados) > 1:

        identificadores = [
            str(pago.get("id"))
            for pago in pagos_aprobados
        ]

        actualizar_operacion(
            referencia,
            {
                "status": "multiple_approved",
                "payment_ids": identificadores,
                "review_reason": (
                    "Se detectaron varios pagos aprobados "
                    "para la misma operación."
                )
            }
        )

        print(
            "\n[ALERTA] PAGOS DUPLICADOS"
            f"\nReferencia: {referencia}"
            f"\nPagos: {identificadores}"
        )

        return

    # CASO 3: Existe exactamente un pago aprobado.
    pago = pagos_aprobados[0]

    valido, motivo = validar_pago(pago, operacion)

    if not valido:

        actualizar_operacion(
            referencia,
            {
                "status": "review_required",
                "payment_id": str(pago.get("id")),
                "review_reason": motivo
            }
        )

        print(
            "\n[REVISION MANUAL]"
            f"\nReferencia: {referencia}"
            f"\nMotivo: {motivo}"
        )

        return

    # CASO 4: Pago aprobado y validado.
    actualizar_operacion(
        referencia,
        {
            "status": "approved",
            "payment_id": str(pago.get("id")),
            "approved_at": pago.get("date_approved"),
            "payment_status_detail": pago.get("status_detail")
        }
    )

    print(
        "\n===================================="
        "\n       PAGO APROBADO"
        "\n===================================="
        f"\nBox: {operacion['box_nombre']}"
        f"\nReferencia: {referencia}"
        f"\nImporte: ${operacion['amount']:.2f}"
        f"\nPayment ID: {pago.get('id')}"
        "\n====================================\n"
    )


def ejecutar_verificacion():
    """
    Obtiene una copia de las operaciones pendientes
    y consulta cada una individualmente.
    """

    with lock_operaciones:

        operaciones = cargar_operaciones()

        pendientes = [
            operacion.copy()
            for operacion in operaciones
            if operacion.get("status") == "pending"
        ]

    for operacion in pendientes:

        try:
            verificar_operacion(operacion)

        except requests.RequestException as error:

            print(
                f"[ERROR API] "
                f"{operacion['external_reference']}: {error}"
            )

        except Exception as error:

            print(
                f"[ERROR VERIFICADOR] "
                f"{operacion['external_reference']}: {error}"
            )


def hilo_verificador():

    config = cargar_configuracion()

    intervalo = config.get(
        "verificacion", {}
    ).get("intervalo_consulta", 5)

    print(
        f"\n[VERIFICADOR] Iniciado. "
        f"Intervalo: {intervalo} segundos."
    )

    while True:

        try:
            ejecutar_verificacion()

        except Exception as error:
            print("[ERROR GENERAL DEL VERIFICADOR]", error)

        time.sleep(intervalo)


def iniciar_verificador():

    hilo = threading.Thread(
        target=hilo_verificador,
        name="VerificadorMercadoPago",
        daemon=True
    )

    hilo.start()



# --------------------------------------------------
# PAGINA PRINCIPAL
# --------------------------------------------------

@app.route("/", methods=["GET"])
def inicio():

    box_id = request.args.get("box", "").strip().upper()

    box = obtener_box(box_id)

    if not box:
        return render_template(
            "error.html",
            mensaje="El box solicitado no existe o está deshabilitado."
        ), 404

    monto = obtener_monto()

    # Identificador único de este formulario.
    request_id = str(uuid.uuid4())

    return render_template(
        "pago.html",
        box=box,
        monto=monto,
        request_id=request_id
    )


# --------------------------------------------------
# INICIAR PAGO
# --------------------------------------------------

@app.route("/iniciar-pago", methods=["POST"])
def iniciar_pago():

    box_id = request.form.get("box_id", "").strip().upper()
    request_id = request.form.get("request_id", "").strip()

    box = obtener_box(box_id)

    if not box:
        return render_template(
            "error.html",
            mensaje="El box no existe o está deshabilitado."
        ), 404

    try:
        uuid.UUID(request_id)
    except ValueError:
        return render_template(
            "error.html",
            mensaje="Solicitud inválida. Volvé a escanear el QR."
        ), 400

    monto = obtener_monto()

    # Evita que un doble clic cree dos operaciones para el mismo formulario.
    with lock_operaciones:

        operaciones = cargar_operaciones()

        existente = next(
            (
                op for op in operaciones
                if op.get("request_id") == request_id
            ),
            None
        )

        if existente:
            if existente.get("init_point"):
                return redirect(existente["init_point"])

            return render_template(
                "error.html",
                mensaje="La solicitud ya está siendo procesada. Esperá unos segundos."
            ), 409

        referencia = (
            "LAV-"
            + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            + "-"
            + secrets.token_hex(4).upper()
        )

        operacion = {
            "request_id": request_id,
            "external_reference": referencia,
            "box_id": box_id,
            "box_nombre": box["nombre"],
            "amount": float(monto),
            "currency_id": "ARS",
            "status": "creating",
            "preference_id": None,
            "init_point": None,
            "payment_id": None,
            "created_at": datetime.now(timezone.utc).isoformat()
        }

        operaciones.append(operacion)
        guardar_operaciones(operaciones)

    # La llamada a Mercado Pago se hace fuera del lock.
    # Así otros boxes pueden iniciar sus operaciones en paralelo.

    
    detalle_error = ""

    try:
        resultado, url_pago = crear_preferencia(
            box,
            monto,
            referencia
        )

        with lock_operaciones:

            operaciones = cargar_operaciones()

            for op in operaciones:
                if op["external_reference"] == referencia:
                    op["preference_id"] = resultado.get("id")
                    op["init_point"] = url_pago
                    op["status"] = "pending"
                    break

            guardar_operaciones(operaciones)

        return redirect(url_pago)

    except requests.RequestException as error:

        detalle_error = str(error)

        mensaje = (
            "No se pudo comunicar con Mercado Pago. "
            "Revisá la conexión e intentá nuevamente."
        )

        print("Error de Mercado Pago:", detalle_error)

    except Exception as error:

        detalle_error = str(error)

        mensaje = (
            "No se pudo generar el pago. "
            "Contactá al personal del lavadero."
        )

        print("Error:", detalle_error)

    with lock_operaciones:

        operaciones = cargar_operaciones()

        for op in operaciones:
            if op["external_reference"] == referencia:
                op["status"] = "creation_error"
                op["error"] = detalle_error
                break

        guardar_operaciones(operaciones)

    return render_template(
        "error.html",
        mensaje=mensaje
    ), 500



# --------------------------------------------------
# INICIO DEL SERVIDOR
# --------------------------------------------------

if __name__ == "__main__":

    config = cargar_configuracion()

    # Iniciar verificador de pagos en segundo plano.
    iniciar_verificador()

    host = config["servidor"].get("host", "127.0.0.1")
    puerto = config["servidor"].get("puerto", 5000)

    print("\n====================================")
    print(" SISTEMA DE PAGOS - LAVADERO")
    print("====================================")
    print(f"Servidor: http://{host}:{puerto}")
    print("Servidor iniciado. Esperando clientes...\n")

    app.run(
        host=host,
        port=puerto,
        debug=False,
        use_reloader=False
    )