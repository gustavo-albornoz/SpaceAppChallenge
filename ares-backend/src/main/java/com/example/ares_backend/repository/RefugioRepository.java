package com.example.ares_backend.repository;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class RefugioRepository {

    private final JdbcTemplate jdbc;

    public RefugioRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    // refugios_radiacion (generada por ares-worker/etl_recursos.py) tiene ~1000 poligonos,
    // asi que se devuelven todos de una. Misma convencion que obstaculos_movilidad: geom en
    // metros de la proyeccion eqc de Marte con SRID 4326, se escala a grados al consultar.
    public String obtenerTodos() {
        return jdbc.queryForObject(
            "SELECT jsonb_build_object(" +
            "  'type', 'FeatureCollection', " +
            "  'features', COALESCE(jsonb_agg(jsonb_build_object(" +
            "      'type', 'Feature', " +
            "      'geometry', ST_AsGeoJSON(ST_Scale(geom, degrees(1.0 / 3396190), degrees(1.0 / 3396190)), 7)::jsonb, " +
            "      'properties', jsonb_build_object('id', id, 'nivel', nivel_proteccion) " +
            "  )), '[]'::jsonb))::text " +
            "FROM refugios_radiacion",
            String.class);
    }
}
