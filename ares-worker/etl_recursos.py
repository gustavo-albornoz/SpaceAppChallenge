"""
ETL de recursos del DTM de Jezero. NO reprocesa las pendientes (eso es etl_mars.py, ~1 h):
solo agrega datos nuevos.

    python etl_recursos.py rocas       # rocas grandes -> obstaculos_movilidad + rocas_grilla
    python etl_recursos.py refugios    # refugios_radiacion (blindaje topográfico)
    python etl_recursos.py minerales   # minerales_poi desde CRISM (carpeta crism/)
    python etl_recursos.py cobertura   # dtm_cobertura (celdas con datos, para el ruteo)

    Agregá --prueba para procesar sin escribir en la base (solo muestra estadísticas).

Convención de geometrías (igual que obstaculos_movilidad): se guardan en METROS de la
proyección del DTM (+proj=eqc +R=3396190) con SRID 4326 en la columna. El backend las
pasa a grados al consultar (ST_Scale por degrees(1/R)).

Cada etapa es re-ejecutable: borra lo que cargó antes y lo vuelve a cargar.
"""
import argparse
import glob
import math
import os
import re
import time

import numpy as np
import psycopg2
import rasterio
from psycopg2.extras import execute_values
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.windows import Window
from shapely import to_wkb
from shapely.geometry import Point, shape

DB = dict(host="localhost", port=5432, dbname="ares_db", user="astronauta", password="misionmars")
TIFF = "JEZ_hirise_soc_006_DTM_MOLAtopography_DeltaGeoid_1m_Eqc_latTs0_lon0_blend40.tif"
CARPETA_CRISM = "crism"
NIVELES_GRILLA_M = [4, 16, 64, 256]   # los mismos que usa el backend

# ---------------------------------------------------------------- rocas
# Una roca es un "bulto" que sobresale del terreno que la rodea. El terreno de fondo se
# estima con la altura media en una ventana de (2*RADIO+1) m; en una pendiente pareja la
# media coincide con el centro, así que las laderas no dan falsos positivos.
# Ojo: el DTM tiene postes cada 1 m pero resolución efectiva de ~3 m, así que solo se
# detectan rocas de ~2-3 m de diámetro para arriba (las que importan para el rover).
ROCA_RADIO_FONDO_PX = 10      # ventana de 21 x 21 m
ROCA_ALTURA_MIN_M = 1.0       # sobresale al menos 1 m del entorno
ROCA_AREA_MIN_M2 = 3          # descarta ruido de 1-2 píxeles
ROCA_AREA_MAX_M2 = 150        # más grande ya es una loma / cresta, no una roca
BLOQUE = 2048

# ---------------------------------------------------------------- refugios
# La radiación (rayos cósmicos galácticos) llega de todo el cielo. Un lugar protege si el
# terreno tapa parte del cielo: pie de escarpes, cañadones, cráteres chicos. Se calcula la
# fracción de cielo bloqueada por el horizonte en 16 direcciones sobre el DTM a 8 m.
REF_RES_M = 8
REF_DIRECCIONES = 16
REF_RADIO_M = 320             # hasta dónde se busca el horizonte
REF_PENDIENTE_MAX = 15        # el rover tiene que poder estacionar ahí
REF_BLOQUEO_MEDIO = 0.12      # fracción del cielo tapada (~p93 del DTM)
REF_BLOQUEO_ALTO = 0.18       # (~p99)
REF_AREA_MIN_M2 = 6 * REF_RES_M * REF_RES_M

# ---------------------------------------------------------------- minerales
# Parámetros de resumen de CRISM (Viviano-Beck et al. 2014) presentes en los productos
# MTRDR "SU". Umbrales conservadores; la etapa imprime percentiles para ajustarlos.
# (nombre de banda, umbral, mineral, valor científico base 1-10)
INDICADORES_CRISM = [
    ("MIN2295_2480", 0.010, "carbonato_mg", 9),
    ("BD2250",       0.010, "silice_hidratada", 8),
    ("D2300",        0.020, "filosilicato_fe_mg", 8),
    ("BD1900_2",     0.015, "mineral_hidratado", 5),
    ("OLINDEX3",     0.100, "olivina", 5),
    ("LCPINDEX2",    0.020, "piroxeno_bajo_calcio", 3),
    ("HCPINDEX2",    0.020, "piroxeno_alto_calcio", 3),
]
MIN_AREA_PX_CRISM = 4          # ~4 píxeles de 18 m
DEDUP_M = 60                   # junta detecciones del mismo mineral a < 60 m


def conectar():
    return psycopg2.connect(**DB)


def insertar_geoms(cur, sql, filas, plantilla):
    """filas: tuplas cuyo último elemento es una geometría shapely (en metros)."""
    filas = [(*f[:-1], to_wkb(f[-1], hex=True)) for f in filas]
    execute_values(cur, sql, filas, template=plantilla, page_size=5000)


# ---------------------------------------------------------------- cobertura
COB_NIVELES_M = [16]          # el nivel que usa el A* del backend
COB_FRACCION_MIN = 0.5


# =================================================================== ROCAS
def suma_ventana(a, r):
    """Suma de a en una ventana (2r+1)^2 centrada, vía imagen integral. Mismo shape que a."""
    k = 2 * r + 1
    p = np.pad(a, r).astype("float64")
    s = np.zeros((p.shape[0] + 1, p.shape[1] + 1))
    s[1:, 1:] = p.cumsum(0).cumsum(1)
    return s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]


def detectar_rocas_bloque(src, col, fila, w, h):
    r = ROCA_RADIO_FONDO_PX
    # Ventana con margen para que el fondo esté bien calculado en los bordes del bloque.
    c0, f0 = max(0, col - r), max(0, fila - r)
    c1, f1 = min(src.width, col + w + r), min(src.height, fila + h + r)
    z = src.read(1, window=Window(c0, f0, c1 - c0, f1 - f0)).astype("float32")
    valido = z > -1e30                                   # nodata = -3.4e38
    zf = np.where(valido, z, 0)

    n = suma_ventana(valido, r)
    fondo = suma_ventana(zf, r) / np.maximum(n, 1)
    lleno = n >= (2 * r + 1) ** 2 * 0.9                  # ignora bordes de nodata
    roca = valido & lleno & ((z - fondo) > ROCA_ALTURA_MIN_M)

    # Recortar al bloque sin margen.
    ys, xs = fila - f0, col - c0
    roca = roca[ys:ys + h, xs:xs + w]
    if not roca.any():
        return []
    t = src.window_transform(Window(col, fila, w, h))
    out = []
    for g, _ in shapes(roca.astype("uint8"), mask=roca, transform=t):
        p = shape(g)
        if ROCA_AREA_MIN_M2 <= p.area <= ROCA_AREA_MAX_M2:
            out.append(p)
    return out


def construir_rocas_grilla(cur):
    """rocas_grilla: misma estructura que obstaculos_grilla pero solo con rocas, para que el
    mapa pueda pintarlas de otro color también con zoom lejano. Se reconstruye entera."""
    cur.execute("""CREATE TABLE IF NOT EXISTS rocas_grilla (
                       celda_m int NOT NULL, ix int NOT NULL, iy int NOT NULL, densidad real NOT NULL,
                       PRIMARY KEY (celda_m, ix, iy))""")
    cur.execute("TRUNCATE rocas_grilla")
    for L in NIVELES_GRILLA_M:
        cur.execute("""
            INSERT INTO rocas_grilla (celda_m, ix, iy, densidad)
            SELECT %(L)s, ix, iy, sum(a) / (%(L)s * %(L)s)::float8
            FROM (
                SELECT ix, iy, ST_Area(ST_Intersection(r.geom,
                           ST_MakeEnvelope(ix * %(L)s, iy * %(L)s, (ix + 1) * %(L)s, (iy + 1) * %(L)s, 4326))) AS a
                FROM rocas_detectadas r
                CROSS JOIN LATERAL generate_series(floor(ST_XMin(r.geom) / %(L)s)::int,
                                                   floor(ST_XMax(r.geom) / %(L)s)::int) AS ix
                CROSS JOIN LATERAL generate_series(floor(ST_YMin(r.geom) / %(L)s)::int,
                                                   floor(ST_YMax(r.geom) / %(L)s)::int) AS iy
            ) t
            GROUP BY ix, iy
            HAVING sum(a) > 0
        """, {"L": L})
        print(f"   rocas_grilla {L} m: {cur.rowcount} celdas")


def etapa_rocas(prueba):
    with rasterio.open(TIFF) as src:
        bloques = [(c, f) for f in range(0, src.height, BLOQUE) for c in range(0, src.width, BLOQUE)]
        if prueba:   # solo un bloque cerca del centro del DTM
            cc, fc = src.width // 2 // BLOQUE * BLOQUE, src.height // 2 // BLOQUE * BLOQUE
            bloques = [(cc, fc)]

        conn = None if prueba else conectar()
        if conn:
            with conn, conn.cursor() as cur:
                cur.execute("""CREATE TABLE IF NOT EXISTS rocas_detectadas (
                                   id serial PRIMARY KEY, geom geometry(Polygon, 4326))""")
                # Limpieza de una corrida anterior (si la hubo).
                print("Buscando rocas de una corrida anterior (escanea la tabla, ~30 s)...")
                cur.execute("SELECT EXISTS (SELECT 1 FROM obstaculos_movilidad WHERE tipo_peligro = 'roca_grande')")
                if cur.fetchone()[0]:
                    print("   había rocas cargadas: se quitan de obstaculos_movilidad")
                    cur.execute("DELETE FROM obstaculos_movilidad WHERE tipo_peligro = 'roca_grande'")
                cur.execute("TRUNCATE rocas_detectadas RESTART IDENTITY")

        total, t0 = 0, time.time()
        areas = []
        for i, (c, f) in enumerate(bloques, 1):
            w, h = min(BLOQUE, src.width - c), min(BLOQUE, src.height - f)
            rocas = detectar_rocas_bloque(src, c, f, w, h)
            total += len(rocas)
            areas += [p.area for p in rocas]
            if conn and rocas:
                with conn, conn.cursor() as cur:   # commit por bloque
                    insertar_geoms(cur, "INSERT INTO rocas_detectadas (geom) VALUES %s",
                                   [(p,) for p in rocas], "(ST_SetSRID(ST_GeomFromWKB(decode(%s, 'hex')), 4326))")
            print(f"[{i}/{len(bloques)}] bloque ({c}, {f}): {len(rocas)} rocas  "
                  f"(total {total}, {time.time() - t0:.0f} s)")

    if areas:
        a = np.array(areas)
        print(f"\nÁreas de roca (m²): mediana {np.median(a):.0f}, p90 {np.percentile(a, 90):.0f}, máx {a.max():.0f}")
    if not conn:
        print("\n--prueba: no se escribió nada en la base.")
        return

    with conn, conn.cursor() as cur:
        print("Construyendo rocas_grilla...")
        construir_rocas_grilla(cur)
        print("Copiando a obstaculos_movilidad...")
        cur.execute("""INSERT INTO obstaculos_movilidad (tipo_peligro, geom)
                       SELECT 'roca_grande', geom FROM rocas_detectadas""")
        print(f"   {cur.rowcount} rocas insertadas")
    conn.close()


# =================================================================== REFUGIOS
def fraccion_cielo_bloqueada(z, res):
    """Para cada celda, fracción media del cielo tapada por el horizonte (0 = cielo abierto)."""
    alto, ancho = z.shape
    pasos = int(REF_RADIO_M / res)
    bloqueo = np.zeros_like(z)
    for d in range(REF_DIRECCIONES):
        ang = 2 * math.pi * d / REF_DIRECCIONES          # 0 = norte, sentido horario
        tan_max = np.zeros_like(z)
        vistos = set()
        for k in range(1, pasos + 1):
            di = int(round(-k * math.cos(ang)))          # filas crecen hacia el sur
            dj = int(round(k * math.sin(ang)))
            if (di, dj) in vistos:
                continue
            vistos.add((di, dj))
            dist = res * math.hypot(di, dj)
            vecino = np.full_like(z, np.nan)
            vecino[max(0, -di):alto - max(0, di), max(0, -dj):ancho - max(0, dj)] = \
                z[max(0, di):alto - max(0, -di), max(0, dj):ancho - max(0, -dj)]
            tan_max = np.fmax(tan_max, (vecino - z) / dist)   # fmax ignora los NaN
        bloqueo += tan_max / np.sqrt(1 + tan_max ** 2)        # sin(ángulo del horizonte)
    return bloqueo / REF_DIRECCIONES


def etapa_refugios(prueba):
    with rasterio.open(TIFF) as src:
        w, h = src.width // REF_RES_M, src.height // REF_RES_M
        print(f"Leyendo DTM a {REF_RES_M} m ({w} x {h})...")
        z = src.read(1, out_shape=(h, w), masked=True, resampling=Resampling.average)
        z = z.astype("float32").filled(np.nan)
        transform = src.transform * src.transform.scale(src.width / w, src.height / h)

    t0 = time.time()
    print("Calculando horizonte...")
    bloqueo = fraccion_cielo_bloqueada(z, REF_RES_M)
    gy, gx = np.gradient(z, REF_RES_M)
    pendiente = np.degrees(np.arctan(np.hypot(gx, gy)))
    valido = ~np.isnan(z) & ~np.isnan(pendiente)
    print(f"   listo en {time.time() - t0:.0f} s")

    b = bloqueo[valido]
    print("Fracción de cielo bloqueada — percentiles 50/90/99/99.9: "
          + " / ".join(f"{np.percentile(b, p):.3f}" for p in (50, 90, 99, 99.9)))

    nivel = np.zeros(z.shape, "uint8")
    apto = valido & (pendiente < REF_PENDIENTE_MAX)
    nivel[apto & (bloqueo >= REF_BLOQUEO_MEDIO)] = 1
    nivel[apto & (bloqueo >= REF_BLOQUEO_ALTO)] = 2

    nombres = {1: "medio", 2: "alto"}
    filas = []
    for g, v in shapes(nivel, mask=nivel > 0, transform=transform):
        p = shape(g)
        if p.area >= REF_AREA_MIN_M2:
            filas.append((nombres[int(v)], p))
    cuenta = {n: sum(1 for f in filas if f[0] == n) for n in nombres.values()}
    print(f"Refugios: {len(filas)} ({cuenta})")

    if prueba:
        print("\n--prueba: no se escribió nada en la base.")
        return
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE refugios_radiacion RESTART IDENTITY")
        insertar_geoms(cur, "INSERT INTO refugios_radiacion (nivel_proteccion, geom) VALUES %s", filas,
                       "(%s, ST_SetSRID(ST_GeomFromWKB(decode(%s, 'hex')), 4326))")
    print("Cargados en refugios_radiacion.")


# =================================================================== COBERTURA
def etapa_cobertura(prueba):
    """dtm_cobertura: celdas de la grilla global (alineada igual que obstaculos_grilla) que
    tienen datos en el DTM. Solo lee la máscara de nodata; lo usa el backend para no trazar
    rutas por fuera de la franja HiRISE. Una celda es válida si >= COB_FRACCION_MIN de sus
    píxeles tienen dato."""
    with rasterio.open(TIFF) as src:
        b = src.bounds
        res = {}
        for L in COB_NIVELES_M:
            ix0, ix1 = math.floor(b.left / L), math.floor((b.right - 1) / L)
            iy0, iy1 = math.floor(b.bottom / L), math.floor((b.top - 1) / L)
            res[L] = (ix0, iy0, np.zeros((iy1 - iy0 + 1, ix1 - ix0 + 1), "int64"))

        # Índice de celda de cada columna / fila de píxel (centro del píxel).
        x = b.left + np.arange(src.width) + 0.5
        t0 = time.time()
        for f in range(0, src.height, BLOQUE):
            h = min(BLOQUE, src.height - f)
            z = src.read(1, window=Window(0, f, src.width, h))
            valido = (z > -1e30).astype("int32")
            y = b.top - (f + np.arange(h) + 0.5)
            for L, (ix0, iy0, cuenta) in res.items():
                cols = np.floor(x / L).astype(int) - ix0
                filas = np.floor(y / L).astype(int) - iy0
                # Suma por bloques de columnas contiguas con la misma celda y después por filas.
                cortes_c = np.flatnonzero(np.r_[True, np.diff(cols) != 0])
                por_col = np.add.reduceat(valido, cortes_c, axis=1)
                cortes_f = np.flatnonzero(np.r_[True, np.diff(filas) != 0])
                por_celda = np.add.reduceat(por_col, cortes_f, axis=0)
                cuenta[np.ix_(filas[cortes_f], cols[cortes_c])] += por_celda
            print(f"   filas {f + h}/{src.height} ({time.time() - t0:.0f} s)")

    filas_db = []
    for L, (ix0, iy0, cuenta) in res.items():
        iys, ixs = np.nonzero(cuenta >= COB_FRACCION_MIN * L * L)
        print(f"Cobertura {L} m: {len(ixs)} celdas válidas de {cuenta.size}")
        filas_db += [(L, int(ix0 + i), int(iy0 + j)) for i, j in zip(ixs, iys)]

    if prueba:
        print("\n--prueba: no se escribió nada en la base.")
        return
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS dtm_cobertura (
                           celda_m int NOT NULL, ix int NOT NULL, iy int NOT NULL,
                           PRIMARY KEY (celda_m, ix, iy))""")
        cur.execute("TRUNCATE dtm_cobertura")
        execute_values(cur, "INSERT INTO dtm_cobertura (celda_m, ix, iy) VALUES %s", filas_db, page_size=10000)
    print("Cargado en dtm_cobertura.")


# =================================================================== MINERALES
def nombres_bandas(ruta, src):
    desc = [d.strip().upper() if d else "" for d in src.descriptions]
    if all(desc):
        return desc
    # GDAL no siempre expone los nombres: se leen del BAND_NAME del label PDS.
    base = os.path.splitext(ruta)[0]
    for lbl in (base + ".lbl", base + ".LBL", ruta):
        if os.path.exists(lbl):
            with open(lbl, "rb") as fh:
                texto = fh.read(200_000).decode("latin-1")
            m = re.search(r"BAND_NAME\s*=\s*\((.*?)\)", texto, re.S)
            if m:
                return [s.strip().strip('"').strip().upper() for s in m.group(1).split(",")]
    raise RuntimeError(f"No encontré los nombres de bandas de {ruta}")


def etapa_minerales(prueba):
    archivos = sorted(f for f in glob.glob(os.path.join(CARPETA_CRISM, "*"))
                      if f.lower().endswith((".img", ".tif")) and "_su" in os.path.basename(f).lower())
    if not archivos:
        raise SystemExit(f"No hay productos CRISM MTRDR 'SU' (*_su*.img + .lbl) en {CARPETA_CRISM}/")

    with rasterio.open(TIFF) as dtm:
        crs_dtm, lim = dtm.crs, dtm.bounds

    puntos = []   # (mineral, valor, x, y) en metros del DTM
    for ruta in archivos:
        print(f"\n== {os.path.basename(ruta)}")
        with rasterio.open(ruta) as src:
            if src.crs is None:
                print("   sin proyección (¿es el producto 'mtr3' map-projected?): se saltea")
                continue
            bandas = nombres_bandas(ruta, src)
            a_dtm = Transformer.from_crs(src.crs, crs_dtm, always_xy=True)
            for banda, umbral, mineral, valor in INDICADORES_CRISM:
                if banda not in bandas:
                    print(f"   {banda}: no está en el archivo")
                    continue
                d = src.read(bandas.index(banda) + 1, masked=True).astype("float32").filled(np.nan)
                d[(d > 1e3) | (d < -1e3)] = np.nan          # nodata de CRISM (65535, etc.)
                v = d[~np.isnan(d)]
                if not v.size:
                    continue
                print(f"   {banda:13s} p50 {np.percentile(v, 50):+.4f}  p99 {np.percentile(v, 99):+.4f}  "
                      f"max {v.max():+.4f}  -> umbral {umbral}")
                det = np.nan_to_num(d) > umbral
                n = 0
                for g, _ in shapes(det.astype("uint8"), mask=det, transform=src.transform):
                    p = shape(g)
                    if p.area < MIN_AREA_PX_CRISM * abs(src.res[0] * src.res[1]):
                        continue
                    c = p.representative_point()
                    x, y = a_dtm.transform(c.x, c.y)
                    if not (lim.left <= x <= lim.right and lim.bottom <= y <= lim.top):
                        continue
                    pixeles = p.area / abs(src.res[0] * src.res[1])
                    puntos.append((mineral, min(10, valor + (1 if pixeles >= 20 else 0)), x, y))
                    n += 1
                print(f"   {'':13s} {n} zonas de {mineral} dentro del DTM")

    # Deduplicar (observaciones CRISM superpuestas).
    vistos, filas = set(), []
    for mineral, valor, x, y in sorted(puntos, key=lambda p: -p[1]):
        clave = (mineral, round(x / DEDUP_M), round(y / DEDUP_M))
        if clave in vistos:
            continue
        vistos.add(clave)
        filas.append((mineral, valor, Point(x, y)))
    print(f"\nTotal POIs: {len(filas)}")

    if prueba:
        print("--prueba: no se escribió nada en la base.")
        return
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE minerales_poi RESTART IDENTITY")
        insertar_geoms(cur, "INSERT INTO minerales_poi (mineral, valor_cientifico, geom) VALUES %s", filas,
                       "(%s, %s, ST_SetSRID(ST_GeomFromWKB(decode(%s, 'hex')), 4326))")
    print("Cargados en minerales_poi.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("etapa", choices=["rocas", "refugios", "minerales", "cobertura"])
    ap.add_argument("--prueba", action="store_true", help="no escribe en la base")
    args = ap.parse_args()
    {"rocas": etapa_rocas, "refugios": etapa_refugios, "minerales": etapa_minerales,
     "cobertura": etapa_cobertura}[args.etapa](args.prueba)
