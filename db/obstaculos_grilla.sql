-- Índice espacial y grilla de densidad de pendientes. Correr DESPUÉS de etl_mars.py
-- (y antes de levantar el backend):
--   docker exec -i ares-db psql -U astronauta -d ares_db < db/obstaculos_grilla.sql
--
-- Misma lógica que construir_rocas_grilla() en ares-worker/etl_recursos.py: para cada
-- celda (ix, iy) de L metros, densidad = área cubierta por pendientes / área de la celda.
-- Recorre todos los polígonos de pendiente, así que puede tardar bastante.
-- Es re-ejecutable.

CREATE INDEX IF NOT EXISTS obstaculos_movilidad_geom_idx
    ON obstaculos_movilidad USING gist (geom);

TRUNCATE obstaculos_grilla;

INSERT INTO obstaculos_grilla (celda_m, ix, iy, densidad)
SELECT L, ix, iy, sum(a) / (L * L)::float8
FROM unnest(ARRAY[4, 16, 64, 256]) AS L
CROSS JOIN LATERAL (
    SELECT ix, iy,
           ST_Area(ST_Intersection(o.geom,
               ST_MakeEnvelope(ix * L, iy * L, (ix + 1) * L, (iy + 1) * L, 4326))) AS a
    FROM obstaculos_movilidad o
    CROSS JOIN LATERAL generate_series(floor(ST_XMin(o.geom) / L)::int, floor(ST_XMax(o.geom) / L)::int) AS ix
    CROSS JOIN LATERAL generate_series(floor(ST_YMin(o.geom) / L)::int, floor(ST_YMax(o.geom) / L)::int) AS iy
    WHERE o.tipo_peligro = 'pendiente_extrema'
) t
GROUP BY L, ix, iy
HAVING sum(a) > 0;
