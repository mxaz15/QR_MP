
import json
import qrcode

from pathlib import Path
from urllib.parse import urlencode

# ==========================================
# CONFIGURACION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

ARCHIVO_CONFIG = BASE_DIR / "config.json"
CARPETA_QR = BASE_DIR / "qrs_boxes"

# Dirección pública del servidor.
# Durante el desarrollo utilizaremos localhost.
URL_BASE = "http://127.0.0.1:5000"


# ==========================================
# CARGAR CONFIGURACION
# ==========================================

def cargar_configuracion():

    if not ARCHIVO_CONFIG.exists():
        raise FileNotFoundError("No existe config.json")

    with open(ARCHIVO_CONFIG, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


# ==========================================
# GENERAR QR DE CADA BOX
# ==========================================

def generar_qrs():

    config = cargar_configuracion()

    boxes = config.get("boxes", [])

    if not boxes:
        raise ValueError("No hay boxes configurados.")

    CARPETA_QR.mkdir(exist_ok=True)

    print("===================================")
    print(" GENERADOR DE QR POR BOX")
    print("===================================")

    cantidad = 0

    for box in boxes:

        if not box.get("activo", False):
            continue

        box_id = box["id"]
        nombre = box["nombre"]

        # Construir dirección individual
        parametros = urlencode({
            "box": box_id
        })

        url_qr = f"{URL_BASE}/?{parametros}"

        # Generar imagen QR
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=4
        )

        qr.add_data(url_qr)
        qr.make(fit=True)

        imagen = qr.make_image(
            fill_color="black",
            back_color="white"
        )

        nombre_archivo = f"{box_id}.png"

        ruta = CARPETA_QR / nombre_archivo

        imagen.save(ruta)

        cantidad += 1

        print("\nBox:", nombre)
        print("Identificador:", box_id)
        print("URL:", url_qr)
        print("Archivo:", ruta)

    print("\n===================================")
    print("GENERACION FINALIZADA")
    print("QR generados:", cantidad)
    print("===================================")


# ==========================================
# PROGRAMA PRINCIPAL
# ==========================================

if __name__ == "__main__":
    generar_qrs()
