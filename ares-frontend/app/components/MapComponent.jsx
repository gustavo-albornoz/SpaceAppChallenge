'use client'; // Necesario en Next.js App Router para componentes con estado
import { useCallback, useEffect, useRef, useState } from 'react';
import { MapContainer, ImageOverlay, GeoJSON, CircleMarker, Tooltip, useMapEvents } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';

// Bounds del DTM HiRISE de Jezero en grados (generados por ares-worker/generar_fondo_mapa.py)
const imageBounds = [
  [18.3067994, 77.2229331], // [Sur, Oeste]
  [18.6693150, 77.5839640], // [Norte, Este]
];
const CENTRO_JEZERO = [18.4880572, 77.4034485];

// Colores por capa
const COLORES = {
  pendiente_extrema: '#ff0000', // rojo
  roca_grande: '#ffd700',       // amarillo
  refugio: '#00e05a',           // verde
};

// El backend decide segun el area visible: celdas de una grilla fija (zoom lejano)
// o los poligonos reales (zoom muy cercano). En ambos casos viene `tipo` y `densidad` 0..1.
function estiloObstaculo(feature) {
  const { tipo, densidad = 1 } = feature.properties;
  return {
    stroke: false,
    fillColor: COLORES[tipo] ?? COLORES.pendiente_extrema,
    fillOpacity: 0.15 + 0.7 * densidad,
  };
}

// Refugios de radiacion: "alto" mas opaco que "medio".
function estiloRefugio(feature) {
  const alto = feature.properties.nivel === 'alto';
  return {
    color: COLORES.refugio,
    weight: 1,
    fillColor: COLORES.refugio,
    fillOpacity: alto ? 0.6 : 0.3,
  };
}

function CapaRefugios() {
  const [data, setData] = useState(null);

  useEffect(() => {
    fetch('http://localhost:8080/api/mapa/refugios')
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((d) => {
        console.log(`Refugios recibidos: ${d.features.length}`);
        setData(d);
      })
      .catch((err) => console.error('Error cargando refugios:', err));
  }, []);

  if (!data) return null;
  return (
    <GeoJSON
      data={data}
      style={estiloRefugio}
      onEachFeature={(f, layer) => layer.bindTooltip(`Refugio de radiación — protección ${f.properties.nivel}`)}
    />
  );
}

function CargadorObstaculos({ onDatos }) {
  const abortRef = useRef(null);

  const cargar = useCallback((map) => {
    const b = map.getBounds();
    const params = new URLSearchParams({
      west: b.getWest(),
      south: b.getSouth(),
      east: b.getEast(),
      north: b.getNorth(),
    });

    abortRef.current?.abort(); // cancelar el pedido anterior si el usuario sigue moviendo el mapa
    const controller = new AbortController();
    abortRef.current = controller;

    fetch(`http://localhost:8080/api/mapa/obstaculos?${params}`, { signal: controller.signal })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        console.log(`Obstáculos recibidos: ${data.features.length}`);
        data.version = Date.now(); // cada respuesta nueva = capa nueva
        onDatos(data);
      })
      .catch((err) => {
        if (err.name !== 'AbortError') console.error('Error cargando obstáculos:', err);
      });
  }, [onDatos]);

  const map = useMapEvents({
    moveend: () => cargar(map), // se dispara tambien al hacer zoom
  });

  useEffect(() => {
    cargar(map);
  }, [map, cargar]);

  return null;
}

// Primer clic = inicio, segundo = destino (y se calcula). Un tercero empieza de nuevo.
function SelectorPuntos({ puntos, onPuntos }) {
  useMapEvents({
    click: (e) => {
      const p = [e.latlng.lat, e.latlng.lng];
      onPuntos(puntos.length === 1 ? [puntos[0], p] : [p]);
    },
  });
  return null;
}

function PanelRuta({ puntos, ruta, error, cargando, refugios, onRefugios, onLimpiar }) {
  const p = ruta?.properties;
  return (
    <div style={{
      position: 'absolute', top: 10, right: 10, zIndex: 1000, width: 240,
      background: 'rgba(20,20,20,0.85)', color: '#eee', padding: '10px 12px',
      borderRadius: 6, font: '13px system-ui, sans-serif',
    }}>
      <strong>Ruta del rover</strong>
      <div style={{ margin: '6px 0', opacity: 0.8 }}>
        {puntos.length === 0 && 'Hacé clic en el mapa para marcar el inicio.'}
        {puntos.length === 1 && 'Ahora marcá el destino.'}
        {puntos.length === 2 && cargando && 'Calculando…'}
      </div>
      <label style={{ display: 'block', margin: '6px 0' }}>
        <input type="checkbox" checked={refugios} onChange={(e) => onRefugios(e.target.checked)} />{' '}
        Preferir pasar cerca de refugios
      </label>
      {error && <div style={{ color: '#ff7070' }}>{error}</div>}
      {p && !cargando && (
        <div style={{ lineHeight: 1.5 }}>
          Distancia: {(p.distancia_m / 1000).toFixed(2)} km<br />
          Cerca de refugios: {(p.cerca_refugio_m / 1000).toFixed(2)} km<br />
          Pendiente máx. atravesada: {Math.round(p.pendiente_max * 100)}%<br />
          Rocas máx. atravesadas: {Math.round(p.rocas_max * 100)}%<br />
          <span style={{ opacity: 0.6 }}>Calculada en {p.tiempo_ms} ms</span>
        </div>
      )}
      {puntos.length > 0 && (
        <button onClick={onLimpiar} style={{ marginTop: 8, cursor: 'pointer' }}>Limpiar</button>
      )}
    </div>
  );
}

// Muestra de color para la leyenda: relleno (con su opacidad) o línea.
function Muestra({ color, opacidad = 1, borde, linea, circulo }) {
  const base = { flex: '0 0 auto', width: 22, display: 'inline-block' };
  if (linea) {
    return <span style={{ ...base, height: 4, borderRadius: 2, background: color, opacity: opacidad }} />;
  }
  return (
    <span style={{
      ...base, height: circulo ? 12 : 14, width: circulo ? 12 : 22, margin: circulo ? '0 5px' : 0,
      borderRadius: circulo ? '50%' : 3, background: color, opacity: opacidad,
      border: borde ? `${circulo ? 2 : 1}px solid ${borde}` : 'none', boxSizing: 'border-box',
    }} />
  );
}

function FilaLeyenda({ children, texto, detalle }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '5px 0' }}>
      <span style={{ display: 'flex', gap: 3, width: 48, justifyContent: 'center' }}>{children}</span>
      <span>
        {texto}
        {detalle && <span style={{ opacity: 0.6 }}> · {detalle}</span>}
      </span>
    </div>
  );
}

// Referencias de colores del mapa (abajo a la izquierda).
function Leyenda() {
  const [abierta, setAbierta] = useState(true);
  return (
    <div style={{
      position: 'absolute', bottom: 20, left: 10, zIndex: 1000, width: 250, maxWidth: 'calc(100% - 20px)', boxSizing: 'border-box',
      background: 'rgba(20,20,20,0.85)', color: '#eee', padding: '8px 12px',
      borderRadius: 6, font: '12.5px system-ui, sans-serif',
    }}>
      <button
        onClick={() => setAbierta(!abierta)}
        style={{ all: 'unset', cursor: 'pointer', fontWeight: 600, display: 'block', width: '100%' }}
        aria-expanded={abierta}
      >
        Referencias {abierta ? '▾' : '▸'}
      </button>
      {abierta && (
        <div style={{ marginTop: 4 }}>
          <FilaLeyenda texto="Pendiente extrema" detalle="> 15°">
            <Muestra color={COLORES.pendiente_extrema} opacidad={0.85} />
          </FilaLeyenda>
          <FilaLeyenda texto="Roca grande" detalle="≥ 1 m de alto">
            <Muestra color={COLORES.roca_grande} opacidad={0.85} />
          </FilaLeyenda>
          <FilaLeyenda texto="Refugio de radiación" detalle="alto / medio">
            <Muestra color={COLORES.refugio} opacidad={0.6} borde={COLORES.refugio} />
            <Muestra color="rgba(0,224,90,0.3)" borde={COLORES.refugio} />
          </FilaLeyenda>
          <FilaLeyenda texto="Ruta calculada">
            <Muestra color="#00c8ff" linea />
          </FilaLeyenda>
          <FilaLeyenda texto="Inicio / destino">
            <Muestra color="#00c8ff" borde="#fff" circulo />
            <Muestra color="#ff00c8" borde="#fff" circulo />
          </FilaLeyenda>
          <div style={{ marginTop: 6, paddingTop: 6, borderTop: '1px solid rgba(255,255,255,0.15)' }}>
            <div style={{
              height: 8, borderRadius: 2, marginBottom: 3,
              background: 'linear-gradient(to right, rgba(255,0,0,0.15), rgba(255,0,0,0.85))',
            }} />
            <div style={{ display: 'flex', justifyContent: 'space-between', opacity: 0.6, fontSize: 11.5 }}>
              <span>pocos obstáculos</span><span>muchos</span>
            </div>
            <div style={{ opacity: 0.6, fontSize: 11.5, marginTop: 2 }}>
              Con zoom lejano, la intensidad indica la densidad en cada celda
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function MapComponent() {
  const [geoData, setGeoData] = useState(null);
  const [puntos, setPuntos] = useState([]); // [[lat, lon], ...]
  const [refugios, setRefugios] = useState(true);
  const [ruta, setRuta] = useState(null);
  const [error, setError] = useState(null);
  const [cargando, setCargando] = useState(false);
  const rutaAbortRef = useRef(null);

  // Se llama desde los eventos (clic / checkbox), no desde un efecto.
  const actualizar = (nuevosPuntos, conRefugios) => {
    setPuntos(nuevosPuntos);
    setRefugios(conRefugios);
    rutaAbortRef.current?.abort();
    setRuta(null);
    setError(null);
    if (nuevosPuntos.length !== 2) {
      setCargando(false);
      return;
    }
    const [[lat1, lon1], [lat2, lon2]] = nuevosPuntos;
    const params = new URLSearchParams({ lon1, lat1, lon2, lat2, refugios: conRefugios });
    const controller = new AbortController();
    rutaAbortRef.current = controller;
    setCargando(true);
    fetch(`http://localhost:8080/api/ruta?${params}`, { signal: controller.signal })
      .then(async (res) => {
        const d = await res.json();
        if (!res.ok) throw new Error(d.error ?? `HTTP ${res.status}`);
        d.version = Date.now();
        setRuta(d);
        setCargando(false);
      })
      .catch((err) => {
        if (err.name === 'AbortError') return;
        setError(err.message);
        setCargando(false);
      });
  };

  return (
    <div style={{ position: 'relative' }}>
    <PanelRuta
      puntos={puntos} ruta={ruta} error={error} cargando={cargando}
      refugios={refugios}
      onRefugios={(r) => actualizar(puntos, r)}
      onLimpiar={() => actualizar([], refugios)}
    />
    <Leyenda />
    <MapContainer
      center={CENTRO_JEZERO}
      zoom={13}
      maxZoom={21}
      preferCanvas // canvas en vez de SVG: miles de celdas sin trabar el navegador
      style={{ height: '100vh', width: '100%', backgroundColor: '#000' }}
    >
      {/* Hillshade del mismo DTM del que salen los obstáculos: coincide exacto.
          pane="tilePane" lo deja siempre debajo de los polígonos. */}
      <ImageOverlay url="/crater.png" bounds={imageBounds} pane="tilePane" />

      {/* Se monta antes que los obstáculos, así queda debajo de ellos */}
      <CapaRefugios />

      <CargadorObstaculos onDatos={setGeoData} />

      {/* key fuerza a react-leaflet a redibujar: <GeoJSON> ignora cambios en `data` */}
      {geoData && (
        <GeoJSON key={geoData.version} data={geoData} style={estiloObstaculo} />
      )}

      <SelectorPuntos puntos={puntos} onPuntos={(p) => actualizar(p, refugios)} />

      {/* La ruta se monta despues de los obstaculos para quedar encima */}
      {ruta && (
        <GeoJSON key={ruta.version} data={ruta} style={{ color: '#00c8ff', weight: 4, opacity: 0.95 }} />
      )}
      {puntos.map((p, i) => (
        <CircleMarker
          key={i} center={p} radius={7}
          pathOptions={{ color: '#fff', weight: 2, fillColor: i === 0 ? '#00c8ff' : '#ff00c8', fillOpacity: 1 }}
        >
          <Tooltip>{i === 0 ? 'Inicio' : 'Destino'}</Tooltip>
        </CircleMarker>
      ))}
    </MapContainer>
    </div>
  );
}
