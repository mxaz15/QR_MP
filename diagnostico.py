
import json
from pathlib import Path
from collections import Counter

BASE_DIR = Path(__file__).resolve().parent

archivos = [
    "config.json",
    "maquinas.json",
    "operaciones.json"
]

datos = {}

print("\n========== DIAGNOSTICO ==========\n")

# Comprobar que los JSON se puedan leer
for nombre in archivos:

    ruta = BASE_DIR / nombre

    try:
        with open(ruta, "r", encoding="utf-8") as archivo:
            datos[nombre] = json.load(archivo)

        print(f"[OK] {nombre}: JSON válido")

    except Exception as error:
        print(f"[ERROR] {nombre}: {error}")
        raise SystemExit(1)

# Mostrar configuración
config = datos["config.json"]

print("\n--- CONFIGURACION ---")
print("Monto:", config["mercadopago"]["monto"])
print(
    "Vigencia:",
    config["verificacion"]["vigencia_operacion_minutos"],
    "minutos"
)
print(
    "Duración reserva:",
    config["reservas"]["duracion_reserva_minutos"],
    "minutos"
)

# Mostrar máquinas
print("\n--- MAQUINAS ---")

maquinas = datos["maquinas.json"]["maquinas"]

for maquina in maquinas:
    print(
        maquina["box_id"],
        "| Estado:", maquina["estado"],
        "| Referencia:", maquina.get("external_reference")
    )

# Resumen de estados de máquinas
print("\nResumen de máquinas:")
print(dict(Counter(m["estado"] for m in maquinas)))

# Mostrar operaciones
print("\n--- OPERACIONES ---")

operaciones = datos["operaciones.json"]

for operacion in operaciones:
    print(
        operacion.get("external_reference"),
        "| Box:", operacion.get("box_id"),
        "| Estado:", operacion.get("status")
    )

print("\nResumen de operaciones:")
print(
    dict(
        Counter(
            op.get("status", "sin_estado")
            for op in operaciones
        )
    )
)

print("\n========== FIN DIAGNOSTICO ==========")
