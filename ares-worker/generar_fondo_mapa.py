"""
Genera la imagen de fondo del mapa (hillshade del DTM de Jezero) y los bounds en
grados para el ImageOverlay de Leaflet.

La imagen sale del MISMO .tif que usó etl_mars.py, así que coincide exacto con los
polígonos de obstaculos_movilidad (misma proyección, mismos bounds, misma conversión
metros -> grados que hace el backend: grados = metros / R * 180 / pi).

Uso (desde ares-worker, con el venv activado):
    python generar_fondo_mapa.py               # 4096 px de lado mayor
    python generar_fondo_mapa.py 8192          # más detalle, más pesado

Salida:
    crater.png  -> copiar a la carpeta public/ del frontend
    bounds      -> se imprimen por consola, listos para pegar en imageBounds
"""
import math
import sys
import warnings

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.errors import NotGeoreferencedWarning

TIFF = "JEZ_hirise_soc_006_DTM_MOLAtopography_DeltaGeoid_1m_Eqc_latTs0_lon0_blend40.tif"
SALIDA = "crater.png"
R_MARTE = 3396190.0          # mismo radio que el DTM (+proj=eqc +R=3396190) y el backend
MAX_PX = int(sys.argv[1]) if len(sys.argv) > 1 else 4096
AZIMUT_SOL = 315             # sol desde el noroeste (convención cartográfica)
ALTURA_SOL = 45
EXAGERACION_Z = 2.0          # >1 resalta más el relieve


def metros_a_grados(m):
    return math.degrees(m / R_MARTE)


def main():
    with rasterio.open(TIFF) as src:
        b = src.bounds
        print(f"DTM: {src.width} x {src.height} px, CRS: {src.crs}")

        # Lectura decimada: GDAL promedia los píxeles al leer, nunca se carga el
        # raster completo en RAM.
        escala = max(src.width, src.height) / MAX_PX
        w = max(1, round(src.width / escala))
        h = max(1, round(src.height / escala))
        print(f"Leyendo a {w} x {h} px (1 px = {escala:.1f} m aprox.)...")
        z = src.read(1, out_shape=(h, w), masked=True,
                     resampling=Resampling.average).astype("float32")

    res_x = (b.right - b.left) / w
    res_y = (b.top - b.bottom) / h
    alt = np.where(np.ma.getmaskarray(z), np.nan, z.filled(0)) * EXAGERACION_Z

    # Hillshade. Las filas van de norte a sur, por eso se invierte dy.
    dy, dx = np.gradient(alt, res_y, res_x)
    dy = -dy
    pendiente = np.arctan(np.hypot(dx, dy))
    aspecto = np.arctan2(-dx, -dy)
    az, el = np.radians(AZIMUT_SOL), np.radians(ALTURA_SOL)
    hs = (np.sin(el) * np.cos(pendiente)
          + np.cos(el) * np.sin(pendiente) * np.cos(az - aspecto))

    sin_dato = np.isnan(hs)
    hs = np.clip(np.nan_to_num(hs), 0, 1)

    # Estirar el contraste usando los percentiles 1-99 de los píxeles válidos.
    validos = hs[~sin_dato]
    if validos.size:
        lo, hi = np.percentile(validos, [1, 99])
        if hi > lo:
            hs = np.clip((hs - lo) / (hi - lo), 0, 1)

    gris = (hs * 255).astype("uint8")
    alfa = np.where(sin_dato, 0, 255).astype("uint8")   # nodata transparente

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with rasterio.open(SALIDA, "w", driver="PNG", width=w, height=h,
                           count=4, dtype="uint8") as dst:
            dst.write(gris, 1)
            dst.write(gris, 2)
            dst.write(gris, 3)
            dst.write(alfa, 4)

    sur, oeste = metros_a_grados(b.bottom), metros_a_grados(b.left)
    norte, este = metros_a_grados(b.top), metros_a_grados(b.right)

    print(f"\nImagen guardada: {SALIDA}  ->  copiala a public/ del frontend")
    print("\nPegá esto en el componente del mapa:\n")
    print("const imageBounds = [")
    print(f"  [{sur:.7f}, {oeste:.7f}], // [Sur, Oeste]")
    print(f"  [{norte:.7f}, {este:.7f}], // [Norte, Este]")
    print("];")
    print(f"// centro: [{(sur + norte) / 2:.7f}, {(oeste + este) / 2:.7f}]")


if __name__ == "__main__":
    main()
