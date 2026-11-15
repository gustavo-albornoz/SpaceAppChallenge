import rasterio
from rasterio.transform import from_origin
import numpy as np

# Creamos un terreno de 100x100 píxeles. Todo plano (5 grados de inclinación)
data = np.full((100, 100), 5.0) 
# Le metemos un obstáculo en el medio (25 grados de inclinación)
data[40:60, 40:60] = 25.0         

# Le damos coordenadas simuladas para que PostGIS lo entienda
transform = from_origin(-74.0, 40.0, 0.001, 0.001)

with rasterio.open(
    'mapa_marte_prueba.tif', 'w', driver='GTiff', 
    height=100, width=100, count=1, dtype=str(data.dtype), 
    crs='+proj=latlong', transform=transform
) as dst:
    dst.write(data, 1)
    
print("Mapa satelital 'mapa_marte_prueba.tif' generado con éxito.")