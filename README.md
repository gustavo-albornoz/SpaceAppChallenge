# A.R.E.S — Manual de instalación

A.R.E.S planifica rutas para un rover en el cráter Jezero (Marte) a partir del DTM de HiRISE:
detecta pendientes peligrosas, rocas grandes y refugios de radiación, y calcula el camino con A*.

El proyecto tiene tres partes:

| Carpeta          | Qué es                                   | Tecnología                         | Puerto |
|------------------|------------------------------------------|------------------------------------|--------|
| `ares-worker/`   | ETL: procesa el DTM y carga la base      | Python 3.11 + rasterio / GeoPandas | —      |
| `ares-backend/`  | API REST (mapa, refugios, rutas)         | Java 17 + Spring Boot 4            | 8080   |
| `ares-frontend/` | Mapa interactivo                         | Next.js 16 + React 19 + Leaflet    | 3000   |
| (externo)        | Base de datos                            | PostgreSQL + PostGIS               | 5432   |

Flujo de datos: **DTM (.tif) → worker → PostGIS → backend → frontend**.

---

## 1. Requisitos

| Herramienta        | Versión mínima | Para qué                          |
|--------------------|----------------|-----------------------------------|
| Git                | cualquiera     | clonar el repo                    |
| Docker Desktop     | cualquiera     | correr PostGIS (recomendado)      |
| Python             | 3.11           | worker / ETL                      |
| Java JDK           | 17 (probado con 21) | backend (Maven viene incluido con `mvnw`) |
| Node.js            | 20.9           | frontend                          |

Además:

- **Espacio en disco**: ~2 GB para el DTM y varios GB más para la base (la tabla
  `obstaculos_movilidad` llega a ~34 millones de polígonos).
- **Tiempo**: la carga completa del DTM (`etl_mars.py`) tarda alrededor de **1 hora**.

---

## 2. Clonar el repositorio

```bash
git clone <url-del-repo> SpaceAppChallenge
cd SpaceAppChallenge
```

---

## 3. Base de datos (PostgreSQL + PostGIS)

El backend y el worker esperan esta conexión (hoy está fija en el código):

| Parámetro | Valor        |
|-----------|--------------|
| Host      | `localhost`  |
| Puerto    | `5432`       |
| Base      | `ares_db`    |
| Usuario   | `astronauta` |
| Contraseña| `misionmars` |

Si la cambiás, actualizala en `ares-backend/src/main/resources/application.yaml`,
`ares-worker/etl_mars.py` (`DB_URL`) y `ares-worker/etl_recursos.py` (`DB`).

### 3.1 Levantar PostGIS con Docker

```bash
docker run -d --name ares-db \
  -e POSTGRES_USER=astronauta \
  -e POSTGRES_PASSWORD=misionmars \
  -e POSTGRES_DB=ares_db \
  -p 5432:5432 \
  -v ares-pgdata:/var/lib/postgresql/data \
  postgis/postgis:16-3.4
```

> En PowerShell reemplazá las `\` de fin de línea por `` ` `` (backtick) o escribí todo en una línea.

Para las siguientes veces alcanza con `docker start ares-db`.

*(Alternativa sin Docker: instalar PostgreSQL y la extensión PostGIS con Stack Builder, y crear
el usuario y la base con los datos de arriba.)*

### 3.2 Crear el esquema

Desde la raíz del repo:

```bash
docker exec -i ares-db psql -U astronauta -d ares_db < db/schema.sql
```

> En PowerShell `<` no funciona; usá
> `Get-Content db/schema.sql | docker exec -i ares-db psql -U astronauta -d ares_db`.

[`db/schema.sql`](db/schema.sql) habilita PostGIS y crea `obstaculos_movilidad`,
`obstaculos_grilla`, `refugios_radiacion` y `minerales_poi`. Las tablas `rocas_detectadas`,
`rocas_grilla` y `dtm_cobertura` las crea el propio worker.

---

## 4. Worker / ETL (`ares-worker/`)

### 4.1 Entorno de Python

```bash
cd ares-worker
python -m venv venv

# Windows (PowerShell)
.\venv\Scripts\Activate.ps1
# Linux / macOS
source venv/bin/activate

pip install -r requirements.txt
```

> En Windows, `rasterio` y `geopandas` se instalan desde wheels de pip sin necesidad de
> instalar GDAL aparte. Si `pip` falla, probá con Conda: `conda install -c conda-forge rasterio geopandas`.

### 4.2 Descargar el DTM

El archivo no está en el repo (pesa ~1,8 GB y supera el límite de GitHub). Hay que descargar:

```
JEZ_hirise_soc_006_DTM_MOLAtopography_DeltaGeoid_1m_Eqc_latTs0_lon0_blend40.tif
```

Es el mosaico DTM de HiRISE de 1 m de Jezero preparado para la navegación del Mars 2020
(USGS Astrogeology — *"Mars 2020 Terrain Relative Navigation HiRISE DTM Mosaic"*).
Guardalo **dentro de `ares-worker/`**, con ese nombre exacto.

> Para probar sin el DTM real: `python crear_mapa_prueba.py` genera `mapa_marte_prueba.tif`
> (100×100 px), y se puede pasar a `etl_mars.py` cambiando la ruta al final del script.
> Sirve para verificar la instalación, no para usar la app.

### 4.3 Cargar los datos

Todos los comandos se corren desde `ares-worker/` con el venv activado, **en este orden**:

```bash
# 1) Pendientes extremas -> obstaculos_movilidad   (~1 hora)
python etl_mars.py
```

> `etl_mars.py` **agrega** filas: si lo volvés a correr, antes vaciá la tabla con
> `TRUNCATE obstaculos_movilidad;`.

```bash
# 2) Índice espacial + grilla de pendientes -> obstaculos_grilla  (desde la raíz del repo)
docker exec -i ares-db psql -U astronauta -d ares_db < db/obstaculos_grilla.sql
```

> [`db/obstaculos_grilla.sql`](db/obstaculos_grilla.sql) recorre todos los polígonos de
> pendiente y puede tardar bastante. Es re-ejecutable. (En PowerShell, igual que en el paso 3.2,
> usá `Get-Content ... | docker exec -i ...`.)

```bash
# 3) Rocas grandes -> rocas_detectadas, rocas_grilla y obstaculos_movilidad
python etl_recursos.py rocas

# 4) Refugios de radiación -> refugios_radiacion
python etl_recursos.py refugios

# 5) Cobertura del DTM -> dtm_cobertura  (OBLIGATORIO para calcular rutas)
python etl_recursos.py cobertura

# 6) (Opcional) Minerales -> minerales_poi
#    Requiere productos CRISM MTRDR "SU" (*_su*.img + .lbl) en ares-worker/crism/
python etl_recursos.py minerales
```

Cada etapa de `etl_recursos.py` es re-ejecutable (borra lo suyo y lo vuelve a cargar) y acepta
`--prueba` para procesar sin escribir en la base, solo mostrando estadísticas.

### 4.4 Imagen de fondo del mapa (opcional)

`ares-frontend/public/crater.png` ya está en el repo. Solo hace falta regenerarla si cambiás el DTM:

```bash
python generar_fondo_mapa.py          # 4096 px de lado mayor
python generar_fondo_mapa.py 8192     # más detalle
```

Copiá `crater.png` a `ares-frontend/public/` y pegá los bounds que imprime en `imageBounds`
dentro de `ares-frontend/app/components/MapComponent.jsx`.

---

## 5. Backend (`ares-backend/`)

Con la base levantada y cargada:

```bash
cd ares-backend

# Windows
.\mvnw.cmd spring-boot:run
# Linux / macOS
./mvnw spring-boot:run
```

La API queda en `http://localhost:8080`. Al arrancar carga la grilla de ruteo en memoria; en el
log tiene que aparecer `Grilla de ruteo cargada: ...`. Si en cambio dice
`No se pudo cargar la grilla de ruteo`, falta correr `etl_recursos.py cobertura`.

También se puede abrir la carpeta en IntelliJ IDEA y usar la configuración de ejecución
`AresBackend` que viene en `.run/`.

### Endpoints

| Método | Ruta                    | Parámetros                                         | Devuelve |
|--------|-------------------------|----------------------------------------------------|----------|
| GET    | `/api/mapa/refugios`    | —                                                  | GeoJSON con todos los refugios |
| GET    | `/api/mapa/obstaculos`  | `west`, `south`, `east`, `north` (grados)          | GeoJSON con polígonos o celdas de grilla según el zoom |
| GET    | `/api/ruta`             | `lon1`, `lat1`, `lon2`, `lat2`, `refugios` (bool, default `true`) | Feature GeoJSON `LineString` + estadísticas |

Prueba rápida:

```bash
curl "http://localhost:8080/api/ruta?lon1=77.25&lat1=18.40&lon2=77.30&lat2=18.44"
```

---

## 6. Frontend (`ares-frontend/`)

```bash
cd ares-frontend
npm install
npm run dev
```

Abrí `http://localhost:3000`. El frontend llama al backend en `http://localhost:8080`
(URL fija en `app/components/MapComponent.jsx`), así que el backend tiene que estar corriendo.

Para producción: `npm run build` y luego `npm start`.

---

## 7. Resumen: arrancar todo (una vez cargada la base)

```bash
docker start ares-db                                  # 1. Base de datos
cd ares-backend  && ./mvnw spring-boot:run            # 2. Backend  (otra terminal)
cd ares-frontend && npm run dev                       # 3. Frontend (otra terminal)
```

---

## 8. Problemas frecuentes

| Síntoma | Causa probable / solución |
|---------|---------------------------|
| El backend no arranca: `Connection refused` a `localhost:5432` | La base no está levantada: `docker start ares-db`. |
| `relation "..." does not exist` | Falta crear el esquema (paso 3.2) o correr alguna etapa del ETL (paso 4.3). |
| `type "geometry" does not exist` | Falta `CREATE EXTENSION postgis;` en `ares_db`. |
| `/api/ruta` responde 422 | El punto cae fuera de la franja del DTM o en terreno intransitable: probá otro punto. |
| `/api/ruta` falla con `dtm_cobertura esta vacia` | Correr `python etl_recursos.py cobertura`. |
| El mapa se ve pero sin obstáculos ni refugios | El backend no está corriendo en el puerto 8080 o la base está vacía. |
| `etl_mars.py`: `No such file or directory` con el `.tif` | El DTM tiene que estar en `ares-worker/` con el nombre exacto, y el script se corre desde esa carpeta. |
| `pip install rasterio` falla en Windows | Actualizar pip (`python -m pip install -U pip`) o usar Conda. |
| Conexiones caídas después de suspender la notebook | Ya contemplado (Hikari renueva conexiones); si persiste, reiniciar el backend. |
