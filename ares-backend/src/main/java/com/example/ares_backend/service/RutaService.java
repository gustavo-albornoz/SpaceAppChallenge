package com.example.ares_backend.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.BitSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Calculo de rutas con A* sobre la grilla de 16 m (la misma alineacion global que
 * obstaculos_grilla / rocas_grilla / dtm_cobertura). Todo se carga en memoria una vez
 * (~1,8M celdas, unos 30 MB) y cada consulta tarda del orden de cientos de ms.
 *
 * Costo de atravesar una celda, por metro:
 *   1 + PESO_PENDIENTE * densidad_pendiente + PESO_ROCAS * densidad_rocas
 * multiplicado por (1 - descuento_refugio) si se pide preferir refugios. El descuento baja
 * linealmente desde el borde de un refugio hasta RADIO_REFUGIO_M, asi que la ruta se desvia
 * hacia ellos cuando el rodeo es corto.
 * Celdas sin datos del DTM o con demasiado obstaculo son intransitables.
 *
 * Todas las coordenadas internas estan en metros de la proyeccion eqc de Marte.
 */
@Service
public class RutaService {

    private static final Logger log = LoggerFactory.getLogger(RutaService.class);

    public static final double RADIO_MARTE_M = 3396190.0;
    public static final int CELDA_M = 16;

    // Costos (densidad = fraccion de la celda cubierta, 0..1)
    private static final float PESO_PENDIENTE = 4f;
    private static final float PESO_ROCAS = 8f;
    private static final float PENDIENTE_MAX = 0.6f;   // por encima la celda es intransitable
    private static final float ROCAS_MAX = 0.3f;

    // Preferencia por refugios de radiacion
    private static final float RADIO_REFUGIO_M = 200f;
    private static final float DESCUENTO_REFUGIO_ALTO = 0.35f;
    private static final float DESCUENTO_REFUGIO_MEDIO = 0.25f;

    // Si el usuario hace clic en una celda intransitable se busca la valida mas cercana
    private static final int RADIO_AJUSTE_CELDAS = 8;

    private static final int[] DX = {1, -1, 0, 0, 1, 1, -1, -1};
    private static final int[] DY = {0, 0, 1, -1, 1, -1, 1, -1};
    private static final double DIAG = Math.sqrt(2);

    private final JdbcTemplate jdbc;

    private volatile boolean cargado = false;
    private int ix0, iy0, ancho, alto;
    private float[] costoBase;   // costo por metro sin refugios; NaN = intransitable o sin datos
    private float[] pendiente;   // densidad de pendiente extrema
    private float[] rocas;       // densidad de rocas grandes
    private float[] descuento;   // descuento por cercania a refugios (0 = lejos)

    public RutaService(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    // Se carga apenas arranca la app para que la primera ruta no pague la espera.
    @EventListener(ApplicationReadyEvent.class)
    public void alArrancar() {
        try {
            asegurarCargado();
        } catch (Exception e) {
            log.error("No se pudo cargar la grilla de ruteo (¿corriste etl_recursos.py cobertura?)", e);
        }
    }

    private synchronized void asegurarCargado() {
        if (cargado) {
            return;
        }
        long t0 = System.currentTimeMillis();
        Map<String, Object> lim = jdbc.queryForMap(
                "SELECT min(ix) AS ix0, max(ix) AS ix1, min(iy) AS iy0, max(iy) AS iy1 " +
                "FROM dtm_cobertura WHERE celda_m = ?", CELDA_M);
        if (lim.get("ix0") == null) {
            throw new IllegalStateException("dtm_cobertura esta vacia");
        }
        ix0 = ((Number) lim.get("ix0")).intValue();
        iy0 = ((Number) lim.get("iy0")).intValue();
        ancho = ((Number) lim.get("ix1")).intValue() - ix0 + 1;
        alto = ((Number) lim.get("iy1")).intValue() - iy0 + 1;
        int n = ancho * alto;

        BitSet valida = new BitSet(n);
        jdbc.query("SELECT ix, iy FROM dtm_cobertura WHERE celda_m = ?",
                rs -> { int i = indice(rs.getInt(1), rs.getInt(2)); if (i >= 0) valida.set(i); }, CELDA_M);

        pendiente = new float[n];
        rocas = new float[n];
        cargarDensidad("obstaculos_grilla", pendiente);
        cargarDensidad("rocas_grilla", rocas);

        costoBase = new float[n];
        for (int i = 0; i < n; i++) {
            if (!valida.get(i) || pendiente[i] >= PENDIENTE_MAX || rocas[i] >= ROCAS_MAX) {
                costoBase[i] = Float.NaN;
            } else {
                costoBase[i] = 1f + PESO_PENDIENTE * pendiente[i] + PESO_ROCAS * rocas[i];
            }
        }

        // Celdas tocadas por cada nivel de refugio -> distancia en metros -> descuento.
        BitSet refAlto = new BitSet(n), refMedio = new BitSet(n);
        jdbc.query(
                "SELECT DISTINCT r.nivel_proteccion, ix, iy " +
                "FROM refugios_radiacion r " +
                "CROSS JOIN LATERAL generate_series(floor(ST_XMin(r.geom) / ?)::int, floor(ST_XMax(r.geom) / ?)::int) AS ix " +
                "CROSS JOIN LATERAL generate_series(floor(ST_YMin(r.geom) / ?)::int, floor(ST_YMax(r.geom) / ?)::int) AS iy " +
                "WHERE ST_Intersects(r.geom, ST_MakeEnvelope(ix * ?, iy * ?, (ix + 1) * ?, (iy + 1) * ?, 4326))",
                rs -> {
                    int i = indice(rs.getInt(2), rs.getInt(3));
                    if (i >= 0) ("alto".equals(rs.getString(1)) ? refAlto : refMedio).set(i);
                },
                CELDA_M, CELDA_M, CELDA_M, CELDA_M, CELDA_M, CELDA_M, CELDA_M, CELDA_M);
        float[] dAlto = distanciaA(refAlto);
        float[] dMedio = distanciaA(refMedio);
        descuento = new float[n];
        for (int i = 0; i < n; i++) {
            float a = DESCUENTO_REFUGIO_ALTO * (1f - dAlto[i] / RADIO_REFUGIO_M);
            float m = DESCUENTO_REFUGIO_MEDIO * (1f - dMedio[i] / RADIO_REFUGIO_M);
            descuento[i] = Math.max(0f, Math.max(a, m));
        }

        cargado = true;
        log.info("Grilla de ruteo cargada: {} x {} celdas de {} m ({} validas, {} celdas de refugio) en {} ms",
                ancho, alto, CELDA_M, valida.cardinality(), refAlto.cardinality() + refMedio.cardinality(),
                System.currentTimeMillis() - t0);
    }

    private void cargarDensidad(String tabla, float[] destino) {
        jdbc.query("SELECT ix, iy, densidad FROM " + tabla + " WHERE celda_m = ?",
                rs -> {
                    int i = indice(rs.getInt(1), rs.getInt(2));
                    if (i >= 0) destino[i] = Math.min(1f, rs.getFloat(3));
                }, CELDA_M);
    }

    /** Distancia (m) de cada celda a la fuente mas cercana: transformada chamfer en dos pasadas. */
    private float[] distanciaA(BitSet fuentes) {
        int n = ancho * alto;
        float[] d = new float[n];
        Arrays.fill(d, Float.POSITIVE_INFINITY);
        for (int i = fuentes.nextSetBit(0); i >= 0; i = fuentes.nextSetBit(i + 1)) {
            d[i] = 0f;
        }
        float o = CELDA_M, g = (float) (CELDA_M * DIAG);
        for (int y = 0; y < alto; y++) {
            for (int x = 0; x < ancho; x++) {
                int i = y * ancho + x;
                float v = d[i];
                if (x > 0) v = Math.min(v, d[i - 1] + o);
                if (y > 0) {
                    v = Math.min(v, d[i - ancho] + o);
                    if (x > 0) v = Math.min(v, d[i - ancho - 1] + g);
                    if (x < ancho - 1) v = Math.min(v, d[i - ancho + 1] + g);
                }
                d[i] = v;
            }
        }
        for (int y = alto - 1; y >= 0; y--) {
            for (int x = ancho - 1; x >= 0; x--) {
                int i = y * ancho + x;
                float v = d[i];
                if (x < ancho - 1) v = Math.min(v, d[i + 1] + o);
                if (y < alto - 1) {
                    v = Math.min(v, d[i + ancho] + o);
                    if (x < ancho - 1) v = Math.min(v, d[i + ancho + 1] + g);
                    if (x > 0) v = Math.min(v, d[i + ancho - 1] + g);
                }
                d[i] = v;
            }
        }
        return d;
    }

    private int indice(int ix, int iy) {
        int x = ix - ix0, y = iy - iy0;
        if (x < 0 || y < 0 || x >= ancho || y >= alto) {
            return -1;
        }
        return y * ancho + x;
    }

    private float costo(int i, boolean refugios) {
        return refugios ? costoBase[i] * (1f - descuento[i]) : costoBase[i];
    }

    private boolean transitable(int i) {
        return i >= 0 && !Float.isNaN(costoBase[i]);
    }

    /** Celda transitable mas cercana a (ix, iy), o -1 si no hay ninguna cerca. */
    private int ajustar(int ix, int iy) {
        int mejor = -1;
        long mejorD = Long.MAX_VALUE;
        for (int r = 0; r <= RADIO_AJUSTE_CELDAS && mejor < 0; r++) {
            for (int dy = -r; dy <= r; dy++) {
                for (int dx = -r; dx <= r; dx++) {
                    if (Math.max(Math.abs(dx), Math.abs(dy)) != r) continue;   // solo el anillo
                    int i = indice(ix + dx, iy + dy);
                    long d = (long) dx * dx + (long) dy * dy;
                    if (transitable(i) && d < mejorD) {
                        mejor = i;
                        mejorD = d;
                    }
                }
            }
        }
        return mejor;
    }

    public static class RutaNoEncontradaException extends RuntimeException {
        public RutaNoEncontradaException(String msg) {
            super(msg);
        }
    }

    /**
     * Calcula la ruta entre dos puntos (en metros eqc) y la devuelve como Feature GeoJSON
     * (LineString en grados de Marte).
     */
    public Map<String, Object> calcular(double xIni, double yIni, double xFin, double yFin, boolean refugios) {
        asegurarCargado();
        long t0 = System.currentTimeMillis();

        int ini = ajustar((int) Math.floor(xIni / CELDA_M), (int) Math.floor(yIni / CELDA_M));
        int fin = ajustar((int) Math.floor(xFin / CELDA_M), (int) Math.floor(yFin / CELDA_M));
        if (ini < 0) throw new RutaNoEncontradaException("El punto de inicio esta fuera del DTM o en terreno intransitable");
        if (fin < 0) throw new RutaNoEncontradaException("El punto de destino esta fuera del DTM o en terreno intransitable");

        int n = ancho * alto;
        double[] g = new double[n];
        Arrays.fill(g, Double.POSITIVE_INFINITY);
        int[] previo = new int[n];
        BitSet cerrada = new BitSet(n);
        // Con refugios el costo por metro puede bajar hasta (1 - DESCUENTO_REFUGIO_ALTO):
        // la heuristica se escala por ese minimo para seguir siendo admisible.
        double hMin = refugios ? 1.0 - DESCUENTO_REFUGIO_ALTO : 1.0;
        int fx = fin % ancho, fy = fin / ancho;

        Heap abiertos = new Heap();
        g[ini] = 0;
        previo[ini] = -1;
        abiertos.push(heuristica(ini, fx, fy, hMin), ini);
        int expandidas = 0;

        while (abiertos.size > 0) {
            int actual = abiertos.pop();
            if (cerrada.get(actual)) continue;
            cerrada.set(actual);
            expandidas++;
            if (actual == fin) break;

            int x = actual % ancho, y = actual / ancho;
            float cActual = costo(actual, refugios);
            for (int k = 0; k < 8; k++) {
                int nx = x + DX[k], ny = y + DY[k];
                if (nx < 0 || ny < 0 || nx >= ancho || ny >= alto) continue;
                int v = ny * ancho + nx;
                if (!transitable(v) || cerrada.get(v)) continue;
                boolean diagonal = k >= 4;
                // No cortar esquinas entre dos celdas intransitables
                if (diagonal && (!transitable(y * ancho + nx) || !transitable(ny * ancho + x))) continue;
                double paso = (diagonal ? DIAG : 1.0) * CELDA_M * (cActual + costo(v, refugios)) / 2.0;
                double nuevo = g[actual] + paso;
                if (nuevo < g[v]) {
                    g[v] = nuevo;
                    previo[v] = actual;
                    abiertos.push(nuevo + heuristica(v, fx, fy, hMin), v);
                }
            }
        }

        if (!cerrada.get(fin)) {
            throw new RutaNoEncontradaException("No hay camino transitable entre los dos puntos");
        }

        // Reconstruir (de fin a inicio) y dar vuelta
        List<Integer> celdas = new ArrayList<>();
        for (int c = fin; c != -1; c = previo[c]) {
            celdas.add(c);
        }
        java.util.Collections.reverse(celdas);

        double distancia = 0, cercaRefugio = 0;
        float pendMax = 0, rocMax = 0;
        List<double[]> coords = new ArrayList<>();
        int dirAnterior = Integer.MIN_VALUE;
        for (int k = 0; k < celdas.size(); k++) {
            int c = celdas.get(k);
            pendMax = Math.max(pendMax, pendiente[c]);
            rocMax = Math.max(rocMax, rocas[c]);
            if (k > 0) {
                int p = celdas.get(k - 1);
                double l = (Math.abs(c - p) == 1 || Math.abs(c - p) == ancho) ? CELDA_M : CELDA_M * DIAG;
                distancia += l;
                if (descuento[c] > 0) cercaRefugio += l;
            }
            // Solo se guardan los vertices donde la ruta cambia de direccion
            int dir = k + 1 < celdas.size() ? celdas.get(k + 1) - c : Integer.MAX_VALUE;
            if (dir != dirAnterior) {
                coords.add(aGrados(c));
            }
            dirAnterior = dir;
        }

        Map<String, Object> props = new LinkedHashMap<>();
        props.put("distancia_m", Math.round(distancia));
        props.put("costo", Math.round(g[fin]));
        props.put("pendiente_max", redondear(pendMax));
        props.put("rocas_max", redondear(rocMax));
        props.put("cerca_refugio_m", Math.round(cercaRefugio));
        props.put("preferir_refugios", refugios);
        props.put("celda_m", CELDA_M);
        props.put("celdas_expandidas", expandidas);
        props.put("tiempo_ms", System.currentTimeMillis() - t0);

        Map<String, Object> geom = new LinkedHashMap<>();
        geom.put("type", "LineString");
        geom.put("coordinates", coords);

        Map<String, Object> feature = new LinkedHashMap<>();
        feature.put("type", "Feature");
        feature.put("geometry", geom);
        feature.put("properties", props);
        log.info("Ruta: {} m, {} vertices, {} celdas expandidas en {} ms",
                props.get("distancia_m"), coords.size(), expandidas, props.get("tiempo_ms"));
        return feature;
    }

    private double heuristica(int i, int fx, int fy, double hMin) {
        int x = i % ancho, y = i / ancho;
        return Math.hypot(x - fx, y - fy) * CELDA_M * hMin;
    }

    /** Centro de la celda en grados lon/lat de Marte. */
    private double[] aGrados(int i) {
        double xm = (ix0 + i % ancho + 0.5) * CELDA_M;
        double ym = (iy0 + i / ancho + 0.5) * CELDA_M;
        return new double[]{redondear7(Math.toDegrees(xm / RADIO_MARTE_M)), redondear7(Math.toDegrees(ym / RADIO_MARTE_M))};
    }

    private static double redondear(float v) {
        return Math.round(v * 1000) / 1000.0;
    }

    private static double redondear7(double v) {
        return Math.round(v * 1e7) / 1e7;
    }

    /** Min-heap de (prioridad, celda) con arrays primitivos: mucho mas rapido que PriorityQueue<Objeto>. */
    private static final class Heap {
        double[] k = new double[1 << 16];
        int[] v = new int[1 << 16];
        int size = 0;

        void push(double prioridad, int celda) {
            if (size == k.length) {
                k = Arrays.copyOf(k, size * 2);
                v = Arrays.copyOf(v, size * 2);
            }
            int i = size++;
            while (i > 0) {
                int p = (i - 1) >>> 1;
                if (k[p] <= prioridad) break;
                k[i] = k[p];
                v[i] = v[p];
                i = p;
            }
            k[i] = prioridad;
            v[i] = celda;
        }

        int pop() {
            int top = v[0];
            size--;
            if (size > 0) {
                double pk = k[size];
                int pv = v[size];
                int i = 0;
                while (true) {
                    int c = 2 * i + 1;
                    if (c >= size) break;
                    if (c + 1 < size && k[c + 1] < k[c]) c++;
                    if (pk <= k[c]) break;
                    k[i] = k[c];
                    v[i] = v[c];
                    i = c;
                }
                k[i] = pk;
                v[i] = pv;
            }
            return top;
        }
    }
}