package com.example.ares_backend.repository;

import com.example.ares_backend.model.Obstaculo;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

@Repository
public interface ObstaculoRepository extends JpaRepository<Obstaculo, Long> {

    // geom esta guardado en METROS de la proyeccion equirectangular de Marte
    // (+proj=eqc +R=3396190, la del DTM HiRISE de Jezero) aunque la columna diga 4326.
    // Esa proyeccion es lineal: grados = metros / R * 180/pi, asi que la salida se
    // escala a grados con ST_Scale para que Leaflet la dibuje en el lugar correcto.
    //
    // La tabla tiene ~34 millones de poligonos: nunca devolver todo (Postgres se queda
    // sin RAM). Este metodo solo se usa con bbox chicos (zoom muy cercano).
    // El bbox llega en metros.
    @Query(value = "SELECT jsonb_build_object(" +
           "'type', 'FeatureCollection', " +
           "'features', COALESCE(jsonb_agg(feature), '[]'::jsonb)) " +
           "FROM (" +
           "  SELECT jsonb_build_object(" +
           "    'type', 'Feature', " +
           "    'geometry', ST_AsGeoJSON(ST_Scale(geom, degrees(1.0 / 3396190), degrees(1.0 / 3396190)), 7)::jsonb, " +
           "    'properties', jsonb_build_object('tipo', tipo_peligro, 'densidad', 1) " +
           "  ) AS feature " +
           "  FROM obstaculos_movilidad " +
           "  WHERE geom && ST_MakeEnvelope(:minX, :minY, :maxX, :maxY, 4326) " +
           "  LIMIT :limite" +
           ") f", nativeQuery = true)
    String obtenerPoligonos(@Param("minX") double minX,
                            @Param("minY") double minY,
                            @Param("maxX") double maxX,
                            @Param("maxY") double maxY,
                            @Param("limite") int limite);

    // Grillas precalculadas (niveles de 4/16/64/256 m): obstaculos_grilla (pendientes) y
    // rocas_grilla (rocas grandes, generada por ares-worker/etl_recursos.py).
    // Cada celda (ix, iy) cubre [ix*celda, (ix+1)*celda) en metros, alineada a una grilla
    // global: por eso las celdas quedan siempre en el mismo lugar al hacer zoom o moverse.
    // densidad = fraccion de la celda cubierta por obstaculos de ese tipo (0..1).
    // Las rocas van al final para que se dibujen encima de las pendientes.
    @Query(value = "SELECT jsonb_build_object(" +
           "'type', 'FeatureCollection', " +
           "'features', COALESCE(jsonb_agg(jsonb_build_object(" +
           "    'type', 'Feature', " +
           "    'geometry', ST_AsGeoJSON(ST_Scale(" +
           "        ST_MakeEnvelope(ix * :celda, iy * :celda, (ix + 1) * :celda, (iy + 1) * :celda, 4326), " +
           "        degrees(1.0 / 3396190), degrees(1.0 / 3396190)), 7)::jsonb, " +
           "    'properties', jsonb_build_object('tipo', tipo, " +
           "                                     'densidad', round(least(densidad, 1)::numeric, 3)) " +
           "  ) ORDER BY orden), '[]'::jsonb)) " +
           "FROM (" +
           "  SELECT 1 AS orden, 'pendiente_extrema' AS tipo, ix, iy, densidad FROM obstaculos_grilla " +
           "  WHERE celda_m = :celda AND ix BETWEEN :ix0 AND :ix1 AND iy BETWEEN :iy0 AND :iy1 " +
           "  UNION ALL " +
           "  SELECT 2, 'roca_grande', ix, iy, densidad FROM rocas_grilla " +
           "  WHERE celda_m = :celda AND ix BETWEEN :ix0 AND :ix1 AND iy BETWEEN :iy0 AND :iy1 " +
           ") g", nativeQuery = true)
    String obtenerGrilla(@Param("celda") int celda,
                         @Param("ix0") int ix0,
                         @Param("iy0") int iy0,
                         @Param("ix1") int ix1,
                         @Param("iy1") int iy1);
}
