import rasterio
from rasterio.windows import Window
from rasterio.features import shapes
import geopandas as gpd
from shapely.geometry import shape
from sqlalchemy import create_engine
import numpy as np

DB_URL = "postgresql+psycopg2://astronauta:misionmars@localhost:5432/ares_db"
engine = create_engine(DB_URL)

def procesar_obstaculos_masivos(ruta_tiff):
    print(f"Abriendo mapa masivo: {ruta_tiff}")
    
    with rasterio.open(ruta_tiff) as src:
        width = src.width
        height = src.height
        print(f"Dimensiones totales: {width} x {height} píxeles.")
        
        # Tamaño del lote (2048x2048 = ~4 millones de píxeles, súper seguro para RAM)
        block_size = 2048 
        
        # Factores de conversión espacial
        dx = abs(src.transform[0])
        dy = abs(src.transform[4])
        if dx < 1.0: 
            dx, dy = dx * 59220, dy * 59220

        print("Iniciando procesamiento por lotes (Chunking)...")

        # Recorrer la imagen de a bloques para no colapsar la RAM
        for col_i in range(0, width, block_size):
            for row_j in range(0, height, block_size):
                
                # 1. Definir los límites de este "cuadradito"
                w = min(block_size, width - col_i)
                h = min(block_size, height - row_j)
                ventana = Window(col_i, row_j, w, h)
                
                # 2. Leer solo este lote a memoria
                banda = src.read(1, window=ventana).astype('float32')
                
                # 3. Matemática (Pendientes)
                gy, gx = np.gradient(banda, dy, dx)
                pendiente_grados = np.degrees(np.arctan(np.sqrt(gx**2 + gy**2)))
                mascara_peligro = pendiente_grados > 15
                
                # 4. Transformada (Coordenadas de este bloque específico)
                transform_ventana = src.window_transform(ventana)
                
                resultados = []
                for geom, valor in shapes(pendiente_grados, mask=mascara_peligro, transform=transform_ventana):
                    resultados.append({
                        'tipo_peligro': 'pendiente_extrema',
                        'geom': shape(geom)
                    })
                
                # 5. Inyección inmediata a PostGIS y limpieza
                if resultados:
                    gdf = gpd.GeoDataFrame(resultados, geometry='geom', crs="EPSG:4326")
                    gdf.to_postgis(
                        name='obstaculos_movilidad', 
                        con=engine, 
                        if_exists='append', 
                        index=False,
                        dtype={'geom': 'Geometry'}
                    )
                    print(f"✅ Lote [{col_i}, {row_j}] procesado y guardado: {len(resultados)} obstáculos.")
                else:
                    print(f"☑️ Lote [{col_i}, {row_j}] procesado: Todo plano, sin obstáculos.")
                    
    print("¡Procesamiento de 1.7GB completado con uso óptimo de RAM!")

if __name__ == "__main__":
    procesar_obstaculos_masivos("JEZ_hirise_soc_006_DTM_MOLAtopography_DeltaGeoid_1m_Eqc_latTs0_lon0_blend40.tif")