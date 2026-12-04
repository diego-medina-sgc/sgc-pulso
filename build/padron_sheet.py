# -*- coding: utf-8 -*-
"""Lleva al sheet del padron las correcciones y las altas hechas desde la app.

    python padron_sheet.py --ensayo        # dice que escribiria
    python padron_sheet.py --aplicar
    python padron_sheet.py --crear-hoja    # solo crea la pestaña "No egresados"

POR QUE (23/9/2026)

Diego corrige un nombre o una sede desde la pantalla del Padron y eso arregla
la app, pero no la planilla de la que sale el padron: la proxima lectura vuelve
a traer el dato viejo y alguien lo corrige otra vez. Diego: "me gustaria que
las modificaciones como estas en el nombre de alguien del padron, tambien se
graben en el sheet".

DONDE ESCRIBE, Y POR QUE AHI

En la hoja "Correcciones" del Padron Completo, una fila por cambio. No pisa las
hojas que son export de iSAMS: si Diego vuelve a pegar el export -que es lo que
hace- una correccion escrita encima se perderia sin que nadie se entere. Aca
queda a la vista para arreglar la fuente de verdad.

El nombre va entero, como quedo en la app, y no partido en Forename/Surname:
partirlo es adivinar donde termina el nombre y empieza el apellido, que es
justo el error que trajo "Persona AF".

NO EGRESADOS (3/12/2026)

Los alumnos que se fueron antes de egresar no estaban en ninguna de las tres
hojas: Alumnos actuales es el colegio de hoy y Alumni son los que egresaron.
Diego: una hoja nueva, "No egresados", y las fichas las crea el equipo desde
Admin en la app. La funcion de la base que las crea anota en padron_cambios
una fila campo='alta', despues='no_egresado'. Esas filas NO van a
"Correcciones": van como fila nueva a "No egresados", con los datos de la
ficha. La columna Ficha lleva el id: si ya esta, no se repite (la misma alta
leida dos veces, o una vuelta que se corto despues de escribir y antes de
marcar escrito_at, no duplica la fila).

Esa hoja si es nuestra -no es export de nadie- y padron_unico.py la lee como
cuarta fuente del padron, por debajo de Alumnos actuales y Alumni.

QUE NECESITA

El sheet compartido como EDITOR con la cuenta de servicio del proyecto, y el
alcance de Sheets en el token (el resto del proyecto pide drive.readonly). Si
no lo tiene, este paso falla diciendo con quien hay que compartirlo: una cola
que se vacia sola sin escribir seria peor.
"""
import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from google.oauth2 import service_account
import google.auth.transport.requests as gart

import sb

HERE = os.path.dirname(os.path.abspath(__file__))
SA_PATH = os.path.join(HERE, "service-account.json")

# Padron Completo | Biblioteca de Fotos
SHEET = "1wlAT6t-0f7m7ZvxbC4k_zT4etCH_Pl8HRYIU-_U7hDU"
HOJA = "Correcciones"
CABECERA = ["Cuando", "Quien", "Ficha", "Que", "Antes", "Despues"]
ALCANCE = ["https://www.googleapis.com/auth/spreadsheets"]

# La hoja de los que se fueron antes de egresar. La columna Ficha (H) es la
# que hace idempotente la escritura y el cruce de padron_unico.py.
HOJA_NE = "No egresados"
CABECERA_NE = ["Nombre", "Apellido", "Sede", "Año en que se fue", "Último curso",
               "Cargado por", "Cuándo", "Ficha"]
COL_FICHA_NE = "H"
# Va despues de "Alumni" en la fila de pestañas
DESPUES_DE = "Alumni"
# El formato del encabezado de las otras hojas del padron (medido el 3/12 en
# Alumni, Alumnos actuales y Staff/Ex Staff): fondo azul de la casa, letra
# blanca en negrita, centrado salvo la primera columna, fila congelada.
AZUL = {"red": 0.12941177, "green": 0.20392157, "blue": 0.4117647}
BLANCO = {"red": 1, "green": 1, "blue": 1}

# Lo que deja la base en people para un no egresado. Los nombres de las
# columnas de año de salida y ultimo curso los define el rol base
# (crear_no_egresado, CONTRATO.md): si todavia no existen en la base, los dos
# scripts siguen andando sin ellas y lo avisan.
ORIGEN_NE = "no_egresado"
COL_ANIO_SALIDA = "anio_salida"
COL_ULTIMO_CURSO = "ultimo_curso"


# ------------------------------------------------------------ Google Sheets

def _transitorio(e):
    """Un error de red o de carga que se cura pidiendo de nuevo."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (429, 500, 502, 503, 504)
    return isinstance(e, (urllib.error.URLError, ssl.SSLError, TimeoutError,
                          ConnectionError, OSError))


class Hojas:
    """Lo minimo de la API de Sheets: leer, crear una hoja y agregar filas."""

    def __init__(self, sa_path):
        self.creds = service_account.Credentials.from_service_account_file(
            sa_path, scopes=ALCANCE)
        self.expires = 0

    def _token(self):
        # LA RENOVACION DEL TOKEN TAMBIEN REINTENTA: un SSLEOFError de un
        # segundo al renovar mato una corrida entera, aunque las llamadas a la
        # API si reintentaban.
        if time.time() > self.expires:
            for intento in range(5):
                try:
                    self.creds.refresh(gart.Request())
                    break
                except Exception:                                 # noqa: BLE001
                    if intento == 4:
                        raise
                    time.sleep(2 ** intento)
            self.expires = time.time() + 3000
        return self.creds.token

    def _pedir(self, metodo, ruta, cuerpo=None, **params):
        url = ("https://sheets.googleapis.com/v4/spreadsheets/" + ruta)
        if params:
            url += "?" + urllib.parse.urlencode(params)
        datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
        for intento in range(5):
            req = urllib.request.Request(url, data=datos, method=metodo, headers={
                "Authorization": "Bearer " + self._token(),
                "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.load(r)
            except Exception as e:                                # noqa: BLE001
                if intento == 4 or not _transitorio(e):
                    raise
                time.sleep(2 ** intento)

    def propiedades(self):
        r = self._pedir("GET", SHEET, fields="sheets/properties(sheetId,title,index)")
        return [h["properties"] for h in r.get("sheets", [])]

    def hojas(self):
        return [p["title"] for p in self.propiedades()]

    def crear_hoja(self, titulo, cabecera=None, despues_de=None):
        """Crea la pestaña. Con cabecera, la escribe con el formato de las
        hojas del padron y deja la primera fila congelada."""
        props = {"title": titulo}
        if despues_de:
            for p in self.propiedades():
                if p["title"] == despues_de:
                    props["index"] = int(p.get("index", 0)) + 1
        r = self._pedir("POST", SHEET + ":batchUpdate",
                        {"requests": [{"addSheet": {"properties": props}}]})
        if not cabecera:
            return
        sid = r["replies"][0]["addSheet"]["properties"]["sheetId"]
        self.agregar([cabecera], hoja=titulo)
        fmt = {"backgroundColor": AZUL,
               "horizontalAlignment": "CENTER",
               "textFormat": {"foregroundColor": BLANCO, "bold": True}}
        campos = ("userEnteredFormat(backgroundColor,horizontalAlignment,"
                  "textFormat(foregroundColor,bold))")
        n = len(cabecera)
        # la fila se congela DESPUES de escribir el encabezado: el append sobre
        # una hoja vacia con la fila 1 ya congelada inserta una fila adentro de
        # lo congelado y quedan dos (medido el 3/12/2026)
        self._pedir("POST", SHEET + ":batchUpdate", {"requests": [
            {"updateSheetProperties": {
                "properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
                "fields": "gridProperties.frozenRowCount"}},
            {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 0,
                                      "endRowIndex": 1, "startColumnIndex": 0,
                                      "endColumnIndex": n},
                            "cell": {"userEnteredFormat": fmt}, "fields": campos}},
            {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 0,
                                      "endRowIndex": 1, "startColumnIndex": 0,
                                      "endColumnIndex": 1},
                            "cell": {"userEnteredFormat": {"horizontalAlignment": "LEFT"}},
                            "fields": "userEnteredFormat.horizontalAlignment"}},
            {"updateDimensionProperties": {
                "range": {"sheetId": sid, "dimension": "COLUMNS",
                          "startIndex": 0, "endIndex": n},
                "properties": {"pixelSize": 140}, "fields": "pixelSize"}},
        ]})

    def _rango(self, hoja, celdas):
        # el nombre entre comillas simples y todo codificado: una "/" o un
        # espacio sin eso dan 400 Bad Request
        return urllib.parse.quote("'%s'!%s" % (hoja.replace("'", "''"), celdas), safe="")

    def leer(self, hoja, celdas="A1:Z20000"):
        r = self._pedir("GET", SHEET + "/values/" + self._rango(hoja, celdas))
        return r.get("values", [])

    def agregar(self, filas, hoja=HOJA):
        # "Correcciones" sigue como siempre (USER_ENTERED). Las demas van RAW:
        # un nombre que empieza con "=" o "+" no se vuelve formula
        self._pedir("POST", SHEET + "/values/" + self._rango(hoja, "A1")
                    + ":append", {"values": filas},
                    valueInputOption="USER_ENTERED" if hoja == HOJA else "RAW",
                    insertDataOption="INSERT_ROWS")

    def poner(self, hoja, celda, valor):
        """Una celda sola (el id de la ficha en una fila cargada a mano)."""
        self._pedir("PUT", SHEET + "/values/" + self._rango(hoja, celda),
                    {"values": [[valor]]}, valueInputOption="RAW")


def asegurar_hoja_ne(h):
    """Crea "No egresados" si no esta. Devuelve True si la creo."""
    if HOJA_NE in h.hojas():
        return False
    h.crear_hoja(HOJA_NE, CABECERA_NE, despues_de=DESPUES_DE)
    return True


def fichas_en_hoja_ne(h):
    """Los ids que ya estan en la columna Ficha de "No egresados"."""
    if HOJA_NE not in h.hojas():
        return set()
    out = set()
    for f in h.leer(HOJA_NE, "%s2:%s20000" % (COL_FICHA_NE, COL_FICHA_NE)):
        v = (f[0] if f else "").strip()
        if v.isdigit():
            out.add(int(v))
    return out


# ------------------------------------------------------------ la base

def columnas_ne(cli):
    """Cuales de las columnas de no egresados existen hoy en people.

    Se pregunta con un select que no trae filas: si la columna no existe,
    PostgREST contesta 42703 y se prueba sin ella."""
    hay = []
    for c in (COL_ANIO_SALIDA, COL_ULTIMO_CURSO, "origen", "apellido"):
        try:
            cli.select("people", select="id," + c, id="eq.-1")
            hay.append(c)
        except sb.ErrorBase as e:
            if e.codigo not in ("42703", "PGRST204", "PGRST100"):
                raise
    return hay


def partir_nombre(display, apellido):
    """Nombre y apellido para la hoja, sin adivinar.

    Si la ficha guarda el apellido y el nombre termina con el, se parte ahi.
    Si no, el nombre va entero en Nombre y Apellido queda como esta guardado
    (o vacio): partirlo a ojo es el error de "Persona AF"."""
    display = (display or "").strip()
    ape = (apellido or "").strip()
    if ape and display.lower().endswith(" " + ape.lower()):
        return display[:len(display) - len(ape)].strip(), display[-len(ape):]
    return display, ape


def filas_no_egresados(altas, fichas, ya_en_hoja, extra):
    """Arma las filas de "No egresados" para las altas de la cola.

    altas:      filas de padron_cambios (campo='alta', despues='no_egresado')
    fichas:     id -> fila de people
    ya_en_hoja: ids que ya estan en la columna Ficha
    extra:      columnas de no egresados que existen en people

    Devuelve (filas, marcar, faltan): filas a agregar, ids de padron_cambios
    que quedan escritos (agregadas o que ya estaban), y altas cuya ficha no
    esta viva (quedan pendientes: no se tapa)."""
    filas, marcar, faltan = [], [], []
    vistos = set(ya_en_hoja)
    for c in altas:
        pid = int(c["person_id"])
        if pid in vistos:
            marcar.append(c["id"])
            continue
        p = fichas.get(pid)
        if not p or p.get("kind") == "noise":
            faltan.append(c)
            continue
        nom, ape = partir_nombre(p.get("display_name"), p.get("apellido"))
        anio = p.get(COL_ANIO_SALIDA) if COL_ANIO_SALIDA in extra else None
        curso = p.get(COL_ULTIMO_CURSO) if COL_ULTIMO_CURSO in extra else None
        filas.append([nom, ape, p.get("campus") or "",
                      "" if anio is None else str(anio),
                      curso or "",
                      c.get("quien") or "",
                      str(c.get("creado_at") or "")[:19].replace("T", " "),
                      str(pid)])
        marcar.append(c["id"])
        vistos.add(pid)
    return filas, marcar, faltan


def es_alta_ne(c):
    return c.get("campo") == "alta" and (c.get("despues") or "") == ORIGEN_NE


def en_actions():
    return os.environ.get("GITHUB_ACTIONS") == "true"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--ensayo", action="store_true")
    ap.add_argument("--crear-hoja", action="store_true",
                    help="solo crea la pestaña No egresados con su encabezado")
    a = ap.parse_args()

    if a.crear_hoja:
        h = Hojas(SA_PATH)
        print("Hoja \"%s\": %s" % (HOJA_NE, "creada" if asegurar_hoja_ne(h)
                                    else "ya estaba, no se toco"))
        return

    cli = sb.SB()
    pend = cli.select("padron_cambios",
                      select="id,person_id,campo,antes,despues,quien,creado_at",
                      escrito_at="is.null", order="id")
    if not pend:
        print("No hay correcciones ni altas para escribir.")
        return

    altas_ne = [c for c in pend if es_alta_ne(c)]
    pend = [c for c in pend if not es_alta_ne(c)]

    extra = columnas_ne(cli) if altas_ne else []
    sel = "id,display_name,kind,campus," + ",".join(extra)
    gente = {}
    ids = sorted({str(c["person_id"]) for c in pend + altas_ne})
    for i in range(0, len(ids), 100):
        for p in cli.select("people", select=sel.rstrip(","),
                            id="in.(%s)" % ",".join(ids[i:i + 100])):
            gente[int(p["id"])] = p

    filas = []
    for c in pend:
        p = gente.get(int(c["person_id"])) or {}
        filas.append([str(c.get("creado_at") or "")[:19].replace("T", " "),
                      c.get("quien") or "",
                      p.get("display_name") or "ficha %s" % c["person_id"],
                      c["campo"],
                      c.get("antes") or "",
                      c.get("despues") or ""])

    print("Correcciones para escribir: %d" % len(filas))
    for f, c in list(zip(filas, pend))[:10]:
        # en GitHub el log es publico: la ficha por su id, nunca el nombre
        if en_actions():
            print("   %s  ficha %s: %s" % (f[0], c["person_id"], f[3]))
        else:
            print("   %s  %s: %s -> %s" % (f[0], f[2], f[4] or "(vacio)",
                                         f[5] or "(vacio)"))

    h = None
    ya = set()
    if altas_ne:
        for c in (COL_ANIO_SALIDA, COL_ULTIMO_CURSO):
            if c not in extra:
                print("   (people no tiene la columna %s: esa columna de la hoja "
                      "queda vacia)" % c)
        if os.path.exists(SA_PATH):
            h = Hojas(SA_PATH)
            ya = fichas_en_hoja_ne(h)
    filas_ne, marcar_ne, faltan_ne = filas_no_egresados(altas_ne, gente, ya, extra)
    print("Altas de no egresados en la cola: %d  (a la hoja: %d, ya estaban: %d, "
          "ficha que no esta viva: %d)"
          % (len(altas_ne), len(filas_ne), len(marcar_ne) - len(filas_ne), len(faltan_ne)))
    for f in filas_ne[:10]:
        print("   ficha %s  sede %s  se fue %s  ultimo curso %s"
              % (f[7], f[2] or "-", f[3] or "-", f[4] or "-"))
    for c in faltan_ne:
        print("   OJO alta %s: la ficha %s no esta viva (fusionada o ruido); "
              "queda pendiente" % (c["id"], c["person_id"]))

    if not a.aplicar:
        print("\nEnsayo: no se escribio nada. Agregar --aplicar.")
        return

    if not os.path.exists(SA_PATH):
        sys.exit("Falta el service account en %s" % SA_PATH)
    with open(SA_PATH, encoding="utf-8") as fh:
        cuenta = json.load(fh).get("client_email", "la cuenta del proyecto")

    h = h or Hojas(SA_PATH)
    try:
        if filas:
            if HOJA not in h.hojas():
                h.crear_hoja(HOJA)
                h.agregar([CABECERA])
            h.agregar(filas)
        if filas_ne:
            asegurar_hoja_ne(h)
            h.agregar(filas_ne, hoja=HOJA_NE)
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:200]
        if "has not been used in project" in detalle or "is disabled" in detalle:
            sys.exit("Falta habilitar la API de Google Sheets en el proyecto de "
                     "Google Cloud (sgc-photo-library). El resto del sistema usa "
                     "solo Drive, por eso nunca hizo falta. (%s)" % detalle)
        if e.code in (403, 404):
            sys.exit("El sheet del padron no se puede escribir con la cuenta del "
                     "sistema. Compartilo como EDITOR con %s. (%s)" % (cuenta, detalle))
        sys.exit("Google no dejo escribir (%s): %s" % (e.code, detalle))

    ahora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for cid in [c["id"] for c in pend] + marcar_ne:
        cli.update("padron_cambios", {"escrito_at": ahora}, id="eq.%s" % cid)
    print("Escritas %d filas en \"%s\" y %d en \"%s\"."
          % (len(filas), HOJA, len(filas_ne), HOJA_NE))


if __name__ == "__main__":
    main()
