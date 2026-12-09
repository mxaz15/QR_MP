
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
ARCHIVO_MAQUINAS = BASE_DIR / "maquinas.json"
ARCHIVO_ENV = BASE_DIR / ".env"

load_dotenv(ARCHIVO_ENV)

ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")

app = Flask(__name__)

# Evita escrituras simultáneas sobre operaciones.json
lock_operaciones = threading.RLock()

# Evita escrituras simultáneas sobre maquinas.json
lock_maquinas = threading.RLock()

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




def obtener_duracion_reserva():
    """
    Obtiene la duración de la reserva desde config.json.
    """

    config = cargar_configuracion()

    minutos = config.get(
        "reservas", {}
    ).get("duracion_reserva_minutos", 2)

    minutos = int(minutos)

    if minutos <= 0:
        raise ValueError(
            "duracion_reserva_minutos debe ser mayor que cero."
        )

    return minutos



def reservar_maquina(
    box_id,
    request_id,
    referencia,
    reservada_hasta
):
    """
    Reserva un box si está disponible.

    Devuelve True si pudo reservarlo.
    Devuelve False si ya está reservado u ocupado.
    """

    with lock_maquinas:

        datos = cargar_maquinas()

        maquina = next(
            (
                m for m in datos["maquinas"]
                if m.get("box_id", "").strip().upper() == box_id
            ),
            None
        )

        if maquina is None:
            raise ValueError(
                f"No existe el box {box_id} en maquinas.json."
            )

        if maquina.get("estado") != "disponible":
            return False

        maquina["estado"] = "reservada"
        maquina["request_id"] = request_id
        maquina["external_reference"] = referencia
        maquina["reservada_hasta"] = (
            reservada_hasta.isoformat()
        )

        guardar_maquinas(datos)

        return True




def liberar_reserva_maquina(referencia):
    """
    Libera una máquina únicamente si está reservada
    por la referencia indicada.
    """

    with lock_maquinas:

        datos = cargar_maquinas()

        maquina = next(
            (
                m for m in datos["maquinas"]
                if m.get("external_reference") == referencia
            ),
            None
        )

        if maquina is None:
            return False

        # No liberar una máquina ocupada.
        if maquina.get("estado") != "reservada":
            return False

        maquina["estado"] = "disponible"
        maquina["request_id"] = None
        maquina["external_reference"] = None
        maquina["reservada_hasta"] = None

        guardar_maquinas(datos)

        return True

# --------------------------------------------------
# OPERACIONES.JSON
# --------------------------------------------------



def maquina_disponible(box_id):
    """
    Devuelve True exclusivamente si el box está disponible.
    Los estados reservada y ocupada bloquean nuevos pagos.
    """

    with lock_maquinas:

        datos = cargar_maquinas()

        maquinas = datos["maquinas"]

        maquina = next(
            (
                m for m in maquinas
                if m.get("box_id", "").strip().upper() == box_id
            ),
            None
        )

        if maquina is None:
            raise ValueError(
                f"No existe el box {box_id} en maquinas.json."
            )

        estado = maquina.get("estado")

        if estado not in (
            "disponible",
            "reservada",
            "ocupada"
        ):
            raise ValueError(
                f"Estado inválido para {box_id}: {estado}"
            )

        return estado == "disponible"

def marcar_maquina_ocupada(referencia):
    """
    Cambia una máquina de reservada a ocupada
    únicamente si coincide la external_reference.

    Es idempotente: si ya está ocupada por esa
    referencia, devuelve True.
    """

    with lock_maquinas:

        datos = cargar_maquinas()

        maquina = next(
            (
                m for m in datos["maquinas"]
                if m.get("external_reference") == referencia
            ),
            None
        )

        if maquina is None:
            return False

        # Ya fue ocupada por esta operación.
        if maquina.get("estado") == "ocupada":
            return True

        # Solo se permite pasar de reservada a ocupada.
        if maquina.get("estado") != "reservada":
            return False

        maquina["estado"] = "ocupada"

        # Conservamos external_reference para identificar
        # qué operación aprobada ocupó esta máquina.
        maquina["request_id"] = None
        maquina["reservada_hasta"] = None

        guardar_maquinas(datos)

        return True

def cargar_operaciones():
    if not ARCHIVO_OPERACIONES.exists():
        return []

    with open(ARCHIVO_OPERACIONES, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


def cargar_maquinas():
    """
    Lee maquinas.json y devuelve su contenido.
    """

    with lock_maquinas:

        if not ARCHIVO_MAQUINAS.exists():
            raise FileNotFoundError(
                "No se encontró maquinas.json."
            )

        with open(
            ARCHIVO_MAQUINAS,
            "r",
            encoding="utf-8"
        ) as archivo:

            datos = json.load(archivo)

        maquinas = datos.get("maquinas")

        if not isinstance(maquinas, list):
            raise ValueError(
                "maquinas.json no contiene una lista válida."
            )

        return datos


def guardar_maquinas(datos):
    """
    Guarda maquinas.json mediante escritura atómica.
    """

    with lock_maquinas:

        archivo_temporal = ARCHIVO_MAQUINAS.with_suffix(".tmp")

        with open(
            archivo_temporal,
            "w",
            encoding="utf-8"
        ) as archivo:

            json.dump(
                datos,
                archivo,
                indent=4,
                ensure_ascii=False
            )

        os.replace(
            archivo_temporal,
            ARCHIVO_MAQUINAS
        )


def guardar_operaciones(operaciones):
    archivo_temporal = ARCHIVO_OPERACIONES.with_suffix(".tmp")

    with open(archivo_temporal, "w", encoding="utf-8") as archivo:
        json.dump(operaciones, archivo, indent=4, ensure_ascii=False)

    os.replace(archivo_temporal, ARCHIVO_OPERACIONES)


def liberar_maquina(box_id):
    """
    Libera manualmente una máquina ocupada.

    Devuelve True si pudo liberarla.
    Devuelve False si no existe o no está ocupada.
    """

    with lock_maquinas:

        datos = cargar_maquinas()

        maquina = next(
            (
                m for m in datos["maquinas"]
                if m.get("box_id", "").strip().upper() == box_id
            ),
            None
        )

        if maquina is None:
            return False

        if maquina.get("estado") != "ocupada":
            return False

        maquina["estado"] = "disponible"
        maquina["request_id"] = None
        maquina["external_reference"] = None
        maquina["reservada_hasta"] = None

        guardar_maquinas(datos)

        return True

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
    Controla la vigencia configurable de cada operación
    y actualiza el estado de la máquina.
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

        if fecha_aprobacion and fecha_aprobacion.tzinfo is None:
            fecha_aprobacion = fecha_aprobacion.replace(
                tzinfo=timezone.utc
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

        # CASO 3: Pago aprobado y validado dentro del plazo.
        # Primero cambiar la máquina a ocupada.

        try:

            maquina_ocupada = marcar_maquina_ocupada(
                referencia
            )

        except Exception as error:

            maquina_ocupada = False

            print(
                "\n[ERROR CRITICO] No se pudo actualizar "
                "el estado de la máquina."
                f"\nReferencia: {referencia}"
                f"\nError: {error}"
            )

        if not maquina_ocupada:

            actualizar_operacion(
                referencia,
                {
                    "status": "review_required",
                    "payment_id": str(pago.get("id")),
                    "review_reason": (
                        "El pago fue aprobado y validado, "
                        "pero no se pudo confirmar la ocupación "
                        "de la máquina. Requiere revisión manual."
                    )
                }
            )

            print(
                "\n[REVISION MANUAL] ERROR AL OCUPAR MAQUINA"
                f"\nReferencia: {referencia}"
            )

            return

        # La máquina ya está ocupada.
        # Ahora registrar la operación como aprobada.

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
            "\nMaquina: OCUPADA"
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
        # no cerrar ni liberar la reserva.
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

    # CASO 6: Operación ya vencida.
    # Si no hay pagos que requieran revisión,
    # intentar liberar la reserva.

    if estado_actual == "expired":

        try:

            liberada = liberar_reserva_maquina(referencia)

            if liberada:
                print(
                    "\n[RESERVA LIBERADA]"
                    f"\nReferencia: {referencia}"
                )

        except Exception as error:

            print(
                "\n[ERROR LIBERANDO RESERVA]"
                f"\nReferencia: {referencia}"
                f"\nError: {error}"
            )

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

        # Liberar la reserva de la máquina.
        try:

            liberada = liberar_reserva_maquina(referencia)

            if liberada:
                print(
                    "[RESERVA LIBERADA]"
                    f"\nBox: {operacion.get('box_nombre')}"
                )

        except Exception as error:

            print(
                "[ERROR LIBERANDO RESERVA]"
                f"\nReferencia: {referencia}"
                f"\nError: {error}"
            )





def ejecutar_verificacion():
    """
    Verifica operaciones pendientes y controla pagos tardíos
    de operaciones vencidas durante las últimas 24 horas.

    Devuelve estadísticas de cada ciclo de verificación.
    """

    with lock_operaciones:

        operaciones = cargar_operaciones()

        ahora = datetime.now(timezone.utc)

        pendientes = []
        vencidas_seguimiento = []

        for operacion in operaciones:

            estado = operacion.get("status")

            if estado == "pending":
                pendientes.append(operacion.copy())

            elif estado == "expired":

                fecha_vencimiento = operacion.get("expired_at")

                if not fecha_vencimiento:
                    continue

                try:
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

                    if 0 <= horas_transcurridas <= 24:
                        vencidas_seguimiento.append(operacion.copy())

                except (ValueError, TypeError) as error:
                    print(
                        f"[ERROR FECHA] "
                        f"{operacion.get('external_reference')}: {error}"
                    )

    # Consultar Mercado Pago fuera del lock
    operaciones_a_verificar = (
        pendientes + vencidas_seguimiento
    )

    errores = 0

    for operacion in operaciones_a_verificar:

        referencia = operacion.get(
            "external_reference",
            "Referencia desconocida"
        )

        try:
            verificar_operacion(operacion)

        except requests.RequestException as error:

            errores += 1

            print(
                f"[ERROR API] {referencia}: {error}"
            )

        except Exception as error:

            errores += 1

            print(
                f"[ERROR VERIFICADOR] {referencia}: {error}"
            )

    return {
        "pendientes": len(pendientes),
        "vencidas_seguimiento": len(vencidas_seguimiento),
        "consultadas": len(operaciones_a_verificar),
        "errores": errores
    }




def mostrar_resumen_operaciones():
    """
    Muestra un resumen de las operaciones almacenadas
    al iniciar el servidor.
    """

    with lock_operaciones:
        operaciones = cargar_operaciones()

    # Contabilizar operaciones por estado
    pendientes = sum(
        1 for op in operaciones
        if op.get("status") in ("creating", "pending")
    )

    aprobadas = sum(
        1 for op in operaciones
        if op.get("status") == "approved"
    )

    vencidas = sum(
        1 for op in operaciones
        if op.get("status") == "expired"
    )

    revision_manual = sum(
        1 for op in operaciones
        if op.get("status") in (
            "review_required",
            "multiple_approved"
        )
    )

    rechazadas = sum(
        1 for op in operaciones
        if op.get("status") in ("rejected", "cancelled")
    )

    total = len(operaciones)

    print("\n====================================")
    print("    RECUPERACION DE OPERACIONES")
    print("====================================")
    print(f"Total de operaciones: {total}")
    print(f"Operaciones pendientes: {pendientes}")
    print(f"Operaciones aprobadas: {aprobadas}")
    print(f"Operaciones vencidas: {vencidas}")
    print(f"Requieren revision manual: {revision_manual}")
    print(f"Rechazadas o canceladas: {rechazadas}")
    print("====================================\n")



def hilo_verificador():

    config = cargar_configuracion()

    intervalo = config.get(
        "verificacion", {}
    ).get("intervalo_consulta", 5)

    intervalo = max(1, float(intervalo))

    # Mostrar inicio del verificador
    print("\n")
    print("====================================")
    print("       VERIFICADOR DE PAGOS")
    print("====================================")
    print(f"Intervalo de consulta: {intervalo:g} segundos")
    print("Iniciando verificación...")
    print("====================================")

    ultimo_aviso = time.monotonic()
    resultado = ejecutar_verificacion()

    print(f"Operaciones pendientes: {resultado['pendientes']}")
    print(
        f"Operaciones vencidas en seguimiento: "
        f"{resultado['vencidas_seguimiento']}"
    )
    print(f"Operaciones recuperadas para consultar: {resultado['consultadas']}")
    print("====================================")

    while True:

        try:

            resultado = ejecutar_verificacion()

            # Mostrar estadísticas del primer ciclo
            if ultimo_aviso == 0:
                pass

        except Exception as error:

            print(
                f"[ERROR GENERAL DEL VERIFICADOR] {error}"
            )

            resultado = {
                "pendientes": 0,
                "vencidas_seguimiento": 0,
                "consultadas": 0,
                "errores": 1
            }

        # Mostrar estado de funcionamiento cada 30 segundos
        ahora_monotonic = time.monotonic()

        if ahora_monotonic - ultimo_aviso >= 30:

            hora = datetime.now().astimezone().strftime("%H:%M:%S")

            print(
                f"\n[{hora}] VERIFICADOR FUNCIONANDO"
            )

            print(
                f"Operaciones pendientes: "
                f"{resultado['pendientes']}"
            )

            print(
                f"Operaciones vencidas en seguimiento: "
                f"{resultado['vencidas_seguimiento']}"
            )

            print(
                f"Operaciones consultadas: "
                f"{resultado['consultadas']}"
            )

            if resultado["errores"] > 0:
                print(
                    f"Errores en el ciclo: {resultado['errores']}"
                )
            else:
                print("Sin errores en el último ciclo.")

            ultimo_aviso = ahora_monotonic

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

    try:
        disponible = maquina_disponible(box_id)

    except Exception as error:

        print("[ERROR ESTADO MAQUINA]", error)

        return render_template(
            "error.html",
            mensaje="No se pudo verificar el estado de la máquina. "
                    "Contactá al personal del lavadero."
        ), 500

    monto = obtener_monto()

    request_id = str(uuid.uuid4())

    return render_template(
        "pago.html",
        box=box,
        monto=monto,
        request_id=request_id,
        maquina_ocupada=not disponible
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

    referencia = (
        "LAV-"
        + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        + "-"
        + secrets.token_hex(4).upper()
    )

    ahora = datetime.now(timezone.utc)
    duracion_reserva = obtener_duracion_reserva()
    reservada_hasta = ahora + timedelta(
        minutes=duracion_reserva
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
        "created_at": ahora.isoformat(),
        "reservation_expires_at": reservada_hasta.isoformat()
    }

    # Registrar la operación y reservar el box.
    # El orden de los bloqueos es siempre:
    # lock_operaciones -> lock_maquinas.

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
                mensaje="La solicitud ya está siendo procesada. "
                        "Esperá unos segundos."
            ), 409

        try:

            reservada = reservar_maquina(
                box_id,
                request_id,
                referencia,
                reservada_hasta
            )

        except Exception as error:

            print("[ERROR RESERVA MAQUINA]", error)

            return render_template(
                "error.html",
                mensaje="No se pudo verificar o reservar la máquina. "
                        "Contactá al personal del lavadero."
            ), 500

        if not reservada:

            return render_template(
                "pago.html",
                box=box,
                monto=monto,
                request_id=request_id,
                maquina_ocupada=True
            ), 409

        operaciones.append(operacion)

        try:
            guardar_operaciones(operaciones)

        except Exception as error:

            # Si no se pudo registrar la operación,
            # liberar la reserva para evitar un bloqueo.
            try:
                liberar_reserva_maquina(referencia)
            except Exception as error_liberacion:
                print(
                    "[ERROR LIBERANDO RESERVA]",
                    error_liberacion
                )

            print("[ERROR GUARDANDO OPERACION]", error)

            return render_template(
                "error.html",
                mensaje="No se pudo registrar la operación. "
                        "Contactá al personal del lavadero."
            ), 500

    # Crear preferencia fuera de los bloqueos.
    # Otros boxes pueden procesar pagos en paralelo.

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

    # Registrar el error y liberar la reserva.
    with lock_operaciones:

        operaciones = cargar_operaciones()

        for op in operaciones:

            if op["external_reference"] == referencia:

                op["status"] = "creation_error"
                op["error"] = detalle_error

                break

        guardar_operaciones(operaciones)

    try:

        liberar_reserva_maquina(referencia)

    except Exception as error:

        print(
            "[ERROR LIBERANDO RESERVA]",
            error
        )

    return render_template(
        "error.html",
        mensaje=mensaje
    ), 500


@app.route("/liberar-maquina/<box_id>", methods=["POST"])
def ruta_liberar_maquina(box_id):

    box_id = box_id.strip().upper()

    try:

        liberada = liberar_maquina(box_id)

        if not liberada:

            return {
                "ok": False,
                "mensaje": (
                    f"No se pudo liberar {box_id}. "
                    "Verificá que exista y esté ocupada."
                )
            }, 409

        return {
            "ok": True,
            "mensaje": f"{box_id} está disponible."
        }, 200

    except Exception as error:

        print(
            f"[ERROR LIBERANDO {box_id}] {error}"
        )

        return {
            "ok": False,
            "mensaje": "Error interno al liberar la máquina."
        }, 500

# --------------------------------------------------
# INICIO DEL SERVIDOR
# --------------------------------------------------


if __name__ == "__main__":

    config = cargar_configuracion()

    # Mostrar resumen de operaciones anteriores
    mostrar_resumen_operaciones()

    # Iniciar verificador automático
    iniciar_verificador()

    app.run(
        host=config["servidor"]["host"],
        port=config["servidor"]["puerto"],
        debug=False,
        use_reloader=False
    )
