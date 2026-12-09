
from datetime import datetime, timedelta, timezone

from servidor import (
    maquina_disponible,
    reservar_maquina,
    marcar_maquina_ocupada,
    liberar_maquina,
    cargar_maquinas
)

BOX = "BOX01"

REFERENCIA = "PRUEBA-MAQUINAS-001"
REQUEST_ID = "PRUEBA-REQUEST-001"

print("\n========== PRUEBA DE MAQUINAS ==========\n")

try:

    # 1. Verificar disponibilidad inicial
    print("1. Verificando disponibilidad...")

    assert maquina_disponible(BOX) is True

    print("[OK] BOX01 disponible")

    # 2. Reservar máquina
    print("\n2. Reservando máquina...")

    reservada_hasta = (
        datetime.now(timezone.utc) + timedelta(minutes=2)
    )

    resultado = reservar_maquina(
        BOX,
        REQUEST_ID,
        REFERENCIA,
        reservada_hasta
    )

    assert resultado is True

    print("[OK] BOX01 reservada")

    # 3. Intentar reservar nuevamente
    print("\n3. Intentando una segunda reserva...")

    resultado = reservar_maquina(
        BOX,
        "OTRO-REQUEST",
        "OTRA-REFERENCIA",
        reservada_hasta
    )

    assert resultado is False

    print("[OK] Segunda reserva rechazada")

    # 4. Verificar que no esté disponible
    assert maquina_disponible(BOX) is False

    print("[OK] Máquina bloqueada para nuevos pagos")

    # 5. Pasar de reservada a ocupada
    print("\n4. Marcando máquina como ocupada...")

    resultado = marcar_maquina_ocupada(REFERENCIA)

    assert resultado is True

    print("[OK] BOX01 ocupada")

    # 6. Liberación manual
    print("\n5. Liberando máquina manualmente...")

    resultado = liberar_maquina(BOX)

    assert resultado is True

    print("[OK] BOX01 liberada")

    # 7. Verificar estado final
    assert maquina_disponible(BOX) is True

    print("[OK] BOX01 nuevamente disponible")

    print("\n========== PRUEBA FINALIZADA ==========")

except Exception as error:

    print("\n[ERROR EN PRUEBA]", error)

    # Intentar dejar BOX01 disponible si quedó reservada.
    try:
        datos = cargar_maquinas()

        maquina = next(
            m for m in datos["maquinas"]
            if m["box_id"] == BOX
        )

        if (
            maquina.get("estado") == "reservada"
            and maquina.get("external_reference") == REFERENCIA
        ):
            from servidor import liberar_reserva_maquina
            liberar_reserva_maquina(REFERENCIA)

    except Exception as error_limpieza:
        print("[ERROR DE LIMPIEZA]", error_limpieza)
