
import json
import os
import secrets
import threading
import uuid
import time
import sys
from datetime import datetime, timezone, timedelta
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


def obtener_vigencia_operacion():
    """
    Obtiene la vigencia máxima de una operación
    desde config.json.
    """

    config = cargar_configuracion()

    minutos = config.get(
        "verificacion", {}
    ).get("vigencia_operacion_minutos", 10)

    minutos = int(minutos)

    if minutos <= 0:
        raise ValueError(
            "vigencia_operacion_minutos debe ser mayor que cero."
        )

    return minutos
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

    # Fecha y hora de creación y vencimiento
    ahora = datetime.now().astimezone()
    vigencia = obtener_vigencia_operacion()
    vencimiento = ahora + timedelta(minutes=vigencia)

    datos = {
        "items": [
            {
                "title": f"Servicio de lavado - {box['nombre']}",
                "quantity": 1,
                "currency_id": "ARS",
                "unit_price": float(monto)
            }
        ],
        "external_reference": referencia,

        # Vigencia de la preferencia: 10 minutos
        "expires": True,
        "expiration_date_from": ahora.isoformat(timespec="milliseconds"),
        "expiration_date_to": vencimiento.isoformat(timespec="milliseconds")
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



def consultar_preferencia(preference_id):
    """Consulta el estado de una preferencia en Mercado Pago."""

    token = os.getenv("MP_ACCESS_TOKEN")

    if not token:
        raise Exception("No se encontró MP_ACCESS_TOKEN en .env")

    url = f"https://api.mercadopago.com/checkout/preferences/{preference_id}"

    headers = {
        "Authorization": f"Bearer {token}"
    }

    respuesta = requests.get(
        url,
        headers=headers,
        timeout=15
    )

    respuesta.raise_for_status()

    return respuesta.json()



def conciliar_operaciones_pendientes():

    archivo_operaciones = BASE_DIR / "operaciones.json"

    print("\n====================================")
    print(" CONCILIACION DE OPERACIONES")
    print("====================================")

    with lock_operaciones:
        try:
            with open(archivo_operaciones, "r", encoding="utf-8") as archivo:
                operaciones = json.load(archivo)
        except Exception as e:
            print(f"Error leyendo operaciones.json: {e}")
            return

        pendientes = [
            op.copy()
            for op in operaciones
            if op.get("status") == "pending"
        ]

    print(f"Operaciones pendientes encontradas: {len(pendientes)}")

    for operacion in pendientes:

        referencia = operacion.get("external_reference")
        created_at = operacion.get("created_at")
        preference_id = operacion.get("preference_id")

        print("\n------------------------------------")
        print(f"Box: {operacion.get('box_nombre', operacion.get('box_id'))}")
        print(f"Referencia: {referencia}")
        print(f"Importe esperado: ${operacion.get('amount')}")

        # Consultar pagos
        try:
            pagos = buscar_pagos(referencia, created_at)

            if isinstance(pagos, dict):
                pagos = pagos.get("results", [])

            pagos = [
                pago for pago in pagos
                if pago.get("external_reference") == referencia
            ]

            print(f"Pagos encontrados: {len(pagos)}")

            for pago in pagos:
                print(f"  Payment ID: {pago.get('id')}")
                print(f"  Estado: {pago.get('status')}")
                print(f"  Detalle: {pago.get('status_detail')}")
                print(f"  Importe: ${pago.get('transaction_amount')}")
                print(f"  Moneda: {pago.get('currency_id')}")

        except Exception as e:
            print(f"Error consultando pagos: {e}")

        # Consultar preferencia
        try:
            if preference_id:
                
                preferencia = consultar_preferencia(preference_id)

                print("\nEstado de la preferencia:")
                print(f"  Preference ID: {preference_id}")
                print(f"  Hora local actual: {datetime.now().astimezone().isoformat()}")
                print(f"  Date created: {preferencia.get('date_created')}")
                print(f"  Expires: {preferencia.get('expires')}")
                print(f"  Expiration from: {preferencia.get('expiration_date_from')}")
                print(f"  Expiration to: {preferencia.get('expiration_date_to')}")
                print(f"  Preference expired: {preferencia.get('preference_expired')}")


        except Exception as e:
            print(f"Error consultando preferencia: {e}")

    print("\n====================================")
    print(" FIN DE LA CONCILIACION")
    print(" No se modificó operaciones.json")
    print("====================================")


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

    Las operaciones vencidas solamente pueden pasar
    a revisión manual.
    """

    with lock_operaciones:

        operaciones = cargar_operaciones()

        for operacion in operaciones:

            if operacion["external_reference"] == referencia:

                estado_actual = operacion.get("status")

                # Operaciones pendientes:
                # permiten las transiciones habituales.
                if estado_actual == "pending":
                    operacion.update(cambios)

                # Operaciones vencidas:
                # solamente pueden pasar a revisión manual.
                elif estado_actual == "expired":

                    if cambios.get("status") != "review_required":
                        return

                    operacion.update(cambios)

                else:
                    return

                guardar_operaciones(operaciones)

                return



def verificar_operacion(operacion):
    """
    Consulta Mercado Pago y procesa los pagos.
    Controla la vigencia configurable de cada operación.
    """

    referencia = operacion["external_reference"]
    estado_actual = operacion.get("status", "pending")

    # Obtener vigencia configurada
    vigencia = obtener_vigencia_operacion()

    fecha_creacion = datetime.fromisoformat(
        operacion["created_at"]
    )

    if fecha_creacion.tzinfo is None:
        fecha_creacion = fecha_creacion.replace(
            tzinfo=timezone.utc
        )

    fecha_limite = fecha_creacion + timedelta(minutes=vigencia)
    ahora = datetime.now(timezone.utc)

    # Consultar pagos de Mercado Pago
    pagos = buscar_pagos(
        referencia,
        operacion["created_at"]
    )

    if isinstance(pagos, dict):
        pagos = pagos.get("results", [])

    # Verificar referencia exacta
    pagos = [
        pago for pago in pagos
        if pago.get("external_reference") == referencia
    ]

    pagos_aprobados = [
        pago for pago in pagos
        if pago.get("status") == "approved"
    ]

    # CASO 1: Varios pagos aprobados
    if len(pagos_aprobados) > 1:

        identificadores = [
            str(pago.get("id"))
            for pago in pagos_aprobados
        ]

        nuevo_estado = (
            "review_required"
            if estado_actual == "expired"
            else "multiple_approved"
        )

        actualizar_operacion(
            referencia,
            {
                "status": nuevo_estado,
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

    # CASO 2: Existe exactamente un pago aprobado
    if len(pagos_aprobados) == 1:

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

        # Si la operación ya estaba vencida,
        # nunca habilitar automáticamente el box.
        if estado_actual == "expired":

            actualizar_operacion(
                referencia,
                {
                    "status": "review_required",
                    "payment_id": str(pago.get("id")),
                    "review_reason": (
                        "Se detectó un pago aprobado "
                        "asociado a una operación ya vencida. "
                        "Requiere revisión manual."
                    )
                }
            )

            print(
                "\n[ALERTA] PAGO TARDIO"
                f"\nReferencia: {referencia}"
                f"\nPayment ID: {pago.get('id')}"
            )

            return

        # Verificar cuándo fue aprobado el pago
        fecha_aprobacion = pago.get("date_approved")

        fecha_aprobacion = (
            datetime.fromisoformat(
                fecha_aprobacion.replace("Z", "+00:00")
            )
            if fecha_aprobacion
            else None
        )

        if (
            fecha_aprobacion is None
            or fecha_aprobacion > fecha_limite
        ):

            actualizar_operacion(
                referencia,
                {
                    "status": "review_required",
                    "payment_id": str(pago.get("id")),
                    "review_reason": (
                        "Pago aprobado fuera de la vigencia "
                        "configurada o sin fecha de aprobación "
                        "verificable."
                    )
                }
            )

            print(
                "\n[REVISION MANUAL] PAGO FUERA DE VIGENCIA"
                f"\nReferencia: {referencia}"
                f"\nPayment ID: {pago.get('id')}"
            )

            return

        # CASO 3: Pago aprobado y validado dentro del plazo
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

        return

    # CASO 4: Existe un pago todavía en proceso
    pagos_en_proceso = [
        pago for pago in pagos
        if pago.get("status") in ("pending", "in_process")
    ]

    if pagos_en_proceso:

        if estado_actual == "expired":

            actualizar_operacion(
                referencia,
                {
                    "status": "review_required",
                    "review_reason": (
                        "Se detectó un pago pendiente o en proceso "
                        "asociado a una operación vencida."
                    )
                }
            )

        # Mientras exista un pago en proceso,
        # no cerrar automáticamente la operación.
        return

    # CASO 5: Estados de pago desconocidos
    estados_terminales = {"rejected", "cancelled"}

    estados_desconocidos = [
        pago for pago in pagos
        if pago.get("status") not in estados_terminales
    ]

    if estados_desconocidos:

        actualizar_operacion(
            referencia,
            {
                "status": "review_required",
                "review_reason": (
                    "Se encontraron pagos con estados que "
                    "requieren revisión manual."
                )
            }
        )

        return

    # CASO 6: Operación ya vencida
    if estado_actual == "expired":
        return

    # CASO 7: No hay pagos pendientes ni aprobados.
    # Comprobar si transcurrieron los minutos configurados.
    if ahora >= fecha_limite:

        actualizar_operacion(
            referencia,
            {
                "status": "expired",
                "expired_at": ahora.isoformat(),
                "expiration_reason": (
                    f"Se superó la vigencia de {vigencia} minutos "
                    "sin registrar un pago aprobado o en proceso."
                ),
                "payment_ids": [
                    str(pago.get("id"))
                    for pago in pagos
                ]
            }
        )

        print(
            "\n[OPERACION VENCIDA]"
            f"\nBox: {operacion.get('box_nombre')}"
            f"\nReferencia: {referencia}"
            f"\nVigencia: {vigencia} minutos"
        )



def ejecutar_verificacion():
    """
    Verifica operaciones pendientes y controla pagos tardíos
    de operaciones vencidas durante las últimas 24 horas.
    """

    with lock_operaciones:

        operaciones = cargar_operaciones()

        ahora = datetime.now(timezone.utc)

        pendientes = []

        for operacion in operaciones:

            estado = operacion.get("status")

            if estado == "pending":
                pendientes.append(operacion.copy())

            elif estado == "expired":

                fecha_vencimiento = operacion.get("expired_at")

                if not fecha_vencimiento:
                    continue

                fecha_vencimiento = datetime.fromisoformat(
                    fecha_vencimiento
                )

                if fecha_vencimiento.tzinfo is None:
                    fecha_vencimiento = fecha_vencimiento.replace(
                        tzinfo=timezone.utc
                    )

                horas_transcurridas = (
                    ahora - fecha_vencimiento
                ).total_seconds() / 3600

                if horas_transcurridas <= 24:
                    pendientes.append(operacion.copy())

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

    if "--conciliar" in sys.argv:

        conciliar_operaciones_pendientes()

    else:

        config = cargar_configuracion()

        iniciar_verificador()

        app.run(
            host=config["servidor"]["host"],
            port=config["servidor"]["puerto"],
            debug=False,
            use_reloader=False
        )