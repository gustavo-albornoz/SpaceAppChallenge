-- Esquema de ares_db. Correr una vez, antes del ETL:
--   docker exec -i ares-db psql -U astronauta -d ares_db < db/schema.sql
--
-- Convención de geometrías: se guardan en METROS de la proyección eqc de Marte
-- (+proj=eqc +R=3396190, la del DTM HiRISE) aunque la columna diga SRID 4326.
-- El backend las pasa a grados al consultar (ST_Scale por degrees(1/R)).
--
-- rocas_detectadas, rocas_grilla y dtm_cobertura las crea ares-worker/etl_recursos.py.

CREATE EXTENSION IF NOT EXISTS postgis;

-- Obstáculos: 'pendiente_extrema' (etl_mars.py) y 'roca_grande' (etl_recursos.py rocas).
CREATE TABLE IF NOT EXISTS obstaculos_movilidad (
    id           bigserial PRIMARY KEY,
    tipo_peligro text NOT NULL,
    geom         geometry(Geometry, 4326)
);

-- Densidad de pendientes por celda de grilla (niveles de 4, 16, 64 y 256 m).
-- Se llena con db/obstaculos_grilla.sql después de correr etl_mars.py.
CREATE TABLE IF NOT EXISTS obstaculos_grilla (
    celda_m  int  NOT NULL,
    ix       int  NOT NULL,
    iy       int  NOT NULL,
    densidad real NOT NULL,
    PRIMARY KEY (celda_m, ix, iy)
);

-- Refugios de radiación: nivel_proteccion = 'medio' | 'alto' (etl_recursos.py refugios).
CREATE TABLE IF NOT EXISTS refugios_radiacion (
    id               serial PRIMARY KEY,
    nivel_proteccion text NOT NULL,
    geom             geometry(Geometry, 4326)
);

-- Puntos de interés mineral desde CRISM (etl_recursos.py minerales). Opcional.
CREATE TABLE IF NOT EXISTS minerales_poi (
    id               serial PRIMARY KEY,
    mineral          text NOT NULL,
    valor_cientifico int  NOT NULL,
    geom             geometry(Point, 4326)
);
