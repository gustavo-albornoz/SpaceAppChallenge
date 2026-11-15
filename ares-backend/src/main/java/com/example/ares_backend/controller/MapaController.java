package com.example.ares_backend.controller;

import com.example.ares_backend.repository.ObstaculoRepository;
import com.example.ares_backend.repository.RefugioRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/mapa")
@CrossOrigin(origins = "*") // Habilita peticiones desde Next.js
public class MapaController {

    private static final Logger log = LoggerFactory.getLogger(MapaController.class);

    // Radio de Marte usado por el DTM (+proj=eqc +R=3396190)
    private static final double RADIO_MARTE_M = 3396190.0;

    // Niveles precalculados en obstaculos_grilla, de mas fino a mas grueso
    private static final int[] NIVELES_GRILLA_M = {4, 16, 64, 256};
    // Maximo de celdas a mandar por vista (Leaflet en canvas lo dibuja sin problema)
    private static final double MAX_CELDAS = 8000;
    // Por debajo de esta area visible se mandan los poligonos reales
    private static final double AREA_MAX_POLIGONOS_M2 = 50_000;
    private static final int LIMITE_POLIGONOS = 20_000;

    @Autowired
    private ObstaculoRepository obstaculoRepository;

    @Autowired
    private RefugioRepository refugioRepository;

    // Todos los refugios de radiacion (son pocos). properties.nivel = "medio" | "alto".
    @GetMapping(value = "/refugios", produces = "application/json")
    public String getRefugios() {
        return refugioRepository.obtenerTodos();
    }

    // bbox en grados lon/lat de Marte (lo que da map.getBounds() en Leaflet).
    // Ejemplo: /api/mapa/obstaculos?west=77.2&south=18.35&east=77.3&north=18.45
    // Segun el tamaño del area visible devuelve los poligonos reales (zoom muy cercano)
    // o celdas de una grilla fija con la densidad de obstaculos (zoom lejano).
    @GetMapping(value = "/obstaculos", produces = "application/json")
    public String getObstaculos(
            @RequestParam double west,
            @RequestParam double south,
            @RequestParam double east,
            @RequestParam double north) {
        long inicio = System.currentTimeMillis();

        double minX = gradosAMetros(west);
        double minY = gradosAMetros(south);
        double maxX = gradosAMetros(east);
        double maxY = gradosAMetros(north);
        double area = Math.abs(maxX - minX) * Math.abs(maxY - minY);

        String geoJson;
        String modo;
        if (area <= AREA_MAX_POLIGONOS_M2) {
            modo = "poligonos";
            geoJson = obstaculoRepository.obtenerPoligonos(minX, minY, maxX, maxY, LIMITE_POLIGONOS);
        } else {
            int celda = elegirNivel(area);
            modo = "grilla " + celda + " m";
            geoJson = obstaculoRepository.obtenerGrilla(celda,
                    (int) Math.floor(minX / celda), (int) Math.floor(minY / celda),
                    (int) Math.floor(maxX / celda), (int) Math.floor(maxY / celda));
        }

        log.info("GET obstaculos bbox=[{}, {}, {}, {}] {} -> {} KB en {} ms",
                west, south, east, north, modo,
                geoJson == null ? 0 : geoJson.length() / 1024,
                System.currentTimeMillis() - inicio);
        return geoJson;
    }

    private static double gradosAMetros(double grados) {
        return Math.toRadians(grados) * RADIO_MARTE_M;
    }

    private static int elegirNivel(double areaM2) {
        for (int celda : NIVELES_GRILLA_M) {
            if (areaM2 / ((double) celda * celda) <= MAX_CELDAS) {
                return celda;
            }
        }
        return NIVELES_GRILLA_M[NIVELES_GRILLA_M.length - 1];
    }
}