package com.example.ares_backend.controller;

import com.example.ares_backend.service.RutaService;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

@RestController
@RequestMapping("/api")
@CrossOrigin(origins = "*")
public class RutaController {

    private final RutaService rutaService;

    public RutaController(RutaService rutaService) {
        this.rutaService = rutaService;
    }

    // Puntos en grados lon/lat de Marte (los del clic en Leaflet).
    // Ejemplo: /api/ruta?lon1=77.25&lat1=18.40&lon2=77.30&lat2=18.44&refugios=true
    // Devuelve un Feature GeoJSON con un LineString y estadisticas en properties.
    @GetMapping("/ruta")
    public Map<String, Object> getRuta(
            @RequestParam double lon1,
            @RequestParam double lat1,
            @RequestParam double lon2,
            @RequestParam double lat2,
            @RequestParam(defaultValue = "true") boolean refugios) {
        return rutaService.calcular(aMetros(lon1), aMetros(lat1), aMetros(lon2), aMetros(lat2), refugios);
    }

    @ExceptionHandler(RutaService.RutaNoEncontradaException.class)
    public ResponseEntity<Map<String, String>> sinRuta(RutaService.RutaNoEncontradaException e) {
        return ResponseEntity.status(HttpStatus.UNPROCESSABLE_CONTENT).body(Map.of("error", e.getMessage()));
    }

    private static double aMetros(double grados) {
        return Math.toRadians(grados) * RutaService.RADIO_MARTE_M;
    }
}