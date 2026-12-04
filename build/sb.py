# -*- coding: utf-8 -*-
"""
Cliente mínimo de Supabase para los scripts de build.

Existía la misma lógica copiada en load_folders.py y scan_zenfolio.py; esto
la junta. Usa la service_role key, que saltea RLS: nunca va al front, sale de
build/.env, que está en .gitignore.

    SUPABASE_URL=https://gfctvsxgulpftiytaxrn.supabase.co
    SUPABASE_SERVICE_KEY=eyJ...
"""
import atexit
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_URL = "https://gfctvsxgulpftiytaxrn.supabase.co"
PAGINA = 1000          # tope por defecto de PostgREST

# LO QUE BAJA DE LA BASE SE PAGA (14/9/2026)
#
# El plan gratis incluye 5 GB de egress por mes y la organizacion llego a
# 7,87 GB en diez dias: Supabase avisa que desde el 14/10 restringe el proyecto
# (las llamadas dan 402). Casi todo eran estos scripts: cada paso del pulso
# vuelve a leer tablas enteras (photo_people, face_suggestions, face_groups,
# photos) y urllib no pide compresion, asi que el JSON viajaba crudo.
#
# Pidiendo gzip, una pagina de face_suggestions pasa de 115 KB a 35 KB (-69%).
# Y cada script cuenta lo que bajo: el pulso lo anota por paso (SB_EGRESS) para
# ver de donde sale el consumo sin abrir el panel de Supabase.
BYTES_RECIBIDOS = 0


def _informar_egress():
    if not BYTES_RECIBIDOS:
        return
    destino = os.environ.get("SB_EGRESS")
    if destino:
        try:
            with open(destino, "w") as fh:
                fh.write(str(BYTES_RECIBIDOS))
        except OSError:
            pass
    print("  (bajado de la base: %.1f MB)" % (BYTES_RECIBIDOS / 1e6), flush=True)


atexit.register(_informar_egress)


def salida_pulso(datos):
    """Deja un resultado del paso para el pulso (30/10/2026).

    El pulso corre cada paso como un proceso aparte y solo ve su codigo de
    salida. Lo que un paso ya midio y otra parte de la vuelta necesita (los
    grupos que el resolver dejo sin cerrar, para avance_foto) va a un JSON en
    la ruta de PULSO_SALIDA; el pulso lo lee si el paso termino bien. Corrido a
    mano, sin esa variable, no hace nada. Un fallo al escribirlo no tira el
    paso: es un dato de mas, no el trabajo."""
    destino = os.environ.get("PULSO_SALIDA")
    if not destino:
        return
    try:
        with open(destino, "w", encoding="utf-8") as fh:
            json.dump(datos, fh)
    except (OSError, TypeError, ValueError) as e:
        print("  (no se pudo dejar la salida para el pulso: %s)" % e, flush=True)


def load_env():
    """Lee build/.env.

    utf-8-sig porque PowerShell 5.1 escribe con BOM y con utf-8 a secas la
    primera clave quedaría con un caracter invisible adelante y no matchearía.
    Saca comillas, que es habitual pegarlas al copiar.
    """
    p = os.path.join(HERE, ".env")
    if not os.path.exists(p):
        return
    with open(p, encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


# La clave primaria de cada tabla. Es lo que permite paginar por clave.
#
# Va escrito y no consultado a la base: preguntarlo costaria un viaje por cada
# select, y ademas asi el mapa vive en el repo, donde se ve en un diff si
# alguien cambia una clave. Sale de pg_constraint, no de la memoria de nadie.
CLAVES = {
    "caras_disputadas":      ("photo_id", "person_id"),
    "carnets_medidos":       ("photo_id", "person_id"),
    "caras_dudosas_vistas":  ("person_id",),
    "caras_fuente_mala":     ("person_id", "fuente"),
    # caras_repasar.py --todo la lee entera (8.000+ filas, 16/10/2026): por
    # desplazamiento una carpeta salteada no se repasaba nunca
    "carpetas_caras_revisadas": ("folder_id",),
    # las fotos que fallaron en el detector (faces_eventos.py, 21/10/2026)
    "caras_fotos_fallidas":  ("photo_id",),
    # los .txt con epigrafes que John deja en las carpetas (26/10/2026)
    "carpeta_notas":         ("id",),
    "corridas":              ("id",),
    # las dudas que contesta una persona en Estado del sistema (3/12/2026,
    # sql/decisiones.sql): retratos_nombres.py lee las de su rol
    "decisiones":            ("id",),
    # fotos_duplicadas.py elige la copia que tiene caras (23/10/2026)
    "caras_mapa":            ("photo_id",),
    "enrollments":           ("id",),
    "face_group_meta":       ("grupo",),
    "face_group_names":      ("grupo",),
    "face_groups":           ("id",),
    "face_suggestions":      ("photo_id", "person_id"),
    "folders":               ("id",),
    "fuentes":               ("id",),
    "grupos_no_son":         ("id",),
    "grupos_parecidos":      ("grupo",),
    # las fuentes del panel (sql/fuentes.sql, 14/9/2026)
    "padron_fuentes":        ("clave",),
    "fuentes_fotos":         ("id",),
    # la cola de correcciones del padron que se escriben en el sheet (23/9/2026)
    "padron_cambios":        ("id",),
    "persona_grupos":        ("person_id", "grupo"),
    "padron_dudosas":        ("nombre",),
    "fusiones":              ("id",),
    "people":                ("id",),
    # Nacio el 12/9/2026 y nacio sin clave aca, asi que cada lectura avisaba
    # "se pagina por desplazamiento y puede saltear filas". Con 4.761 filas
    # entra en una pagina sola y nunca llego a doler, pero es la tabla que
    # decide a quien se le deja de preguntar en confirmar: una fila salteada
    # es alguien que vuelve a la cola sin motivo, o que sale de ella sin
    # haberlo ganado.
    "persona_referencias":   ("person_id",),
    "photo_clusters":        ("photo_id",),
    "photo_labels":          ("id",),
    "photo_people":          ("photo_id", "person_id"),
    "photo_people_rejected": ("photo_id", "person_id"),
    "photos":                ("id",),
    "settings":              ("key",),
    "sync_state":            ("id",),
}


def columnas_pedidas(sel):
    """Los nombres que devuelve un select de PostgREST.

    Hay que saltear las comas que estan adentro de un recurso embebido:
    "photo_id,photos(folder_id,source)" pide dos cosas, no cuatro. Y una
    columna puede venir renombrada como "alias:columna", en cuyo caso el que
    vuelve en el diccionario es el alias.
    """
    partes, nivel, actual = [], 0, ""
    for ch in sel:
        if ch == "(":
            nivel += 1
        elif ch == ")":
            nivel -= 1
        if ch == "," and nivel == 0:
            partes.append(actual)
            actual = ""
        else:
            actual += ch
    partes.append(actual)
    fuera = []
    for c in partes:
        c = c.split("(")[0].strip()
        if ":" in c:
            c = c.split(":", 1)[0].strip()
        if c:
            fuera.append(c)
    return fuera


def valor_filtro(v):
    """Un valor para un filtro de PostgREST.

    Los textos van entre comillas: adentro de un or=(...) una coma o un
    parentesis sin comillas partirian la expresion en dos condiciones.
    """
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return '"%s"' % str(v).replace("\\", "\\\\").replace('"', '\\"')


# FOTOS QUE YA NO ESTAN (13/10/2026)
#
# sync_drive.py saca de photos lo que se borro o se mando a la papelera en
# Drive (purge_photos), y la base se lleva en cascada sus filas de
# photo_people, face_suggestions, face_groups... Pero las huellas (.npz) no se
# enteran: siguen guardando esas caras, y lo que se deduce de ellas apunta a
# una foto que no existe. La clave foranea lo rechaza y Postgres tira el lote
# entero: agrupamiento y no_es fallaron 37 vueltas seguidas desde el 3/10 por
# una sola foto asi, y grupos (22/9) y libres (1/10) ya habian caido igual.
#
# El criterio es el que ya andaba en caras_libres_sugerir.py y en
# caras_agrupar_archivo.py: preguntar a photos por lotes de ids con in.(...).
# 150 ids son ~5 KB de URL, probado en las dos.
LOTE_IDS = 150


def es_fk_fotos(err):
    """El error es de una fila que apunta a una foto que no esta en photos.

    Postgres lo dice con el codigo 23503 y "Key (photo_id)=(...) is not
    present in table photos". Todas las claves foraneas de photo_id apuntan a
    photos, y las de person_id dicen "(person_id)": esas no se confunden."""
    s = str(err)
    return "23503" in s and "(photo_id)" in s


# QUE ERROR SE REINTENTA Y CUAL NO (30/10/2026)
#
# La base corta a 8 s todo lo que llega por PostgREST (statement_timeout del rol
# authenticator). Con la base cargada, una lectura que tarda medio segundo pasa
# los 8 s y vuelve como HTTP 500 con codigo 57014. El 30/10 dos vueltas del
# pulso murieron asi en pulso_firmas() (17.837 llamadas, 0,5 s de media, 8 s
# de maximo) y se perdio una vuelta de 3 h 39 min sin guardar el estado.
#
# PostgREST tambien devuelve 500 por errores que no se curan solos (una funcion
# rota, un limite de programa): reintentarlos solo atrasa el aviso. Se
# reintentan los que dependen de la carga o del momento:
#   40xxx  serializacion y deadlock
#   55P03  no consiguio el candado a tiempo (lock_timeout, tambien 8 s)
#   57xxx  statement timeout (57014) y la base reiniciandose (57P01..57P03)
#   53xxx  sin recursos (PostgREST los devuelve como 503)
#   08xxx  conexion (503)
# Un 500 sin codigo (un HTML del gateway) tambien se reintenta: no es un
# error de datos.
CODIGOS_TRANSITORIOS = ("40", "55P03", "57", "53", "08", "PGRST000", "PGRST001",
                        "PGRST002", "PGRST003")
HTTP_TRANSITORIOS = (401, 429, 502, 503, 504)


def codigo_pg(detalle):
    """El "code" del JSON de error de PostgREST, o None si no vino."""
    try:
        return (json.loads(detalle) or {}).get("code")
    except (ValueError, AttributeError, TypeError):
        return None


def http_transitorio(estado, detalle):
    """Un error HTTP que puede andar si se pide de nuevo un rato despues."""
    if estado in HTTP_TRANSITORIOS:
        return True
    if estado == 500:
        cod = codigo_pg(detalle)
        return cod is None or str(cod).startswith(CODIGOS_TRANSITORIOS)
    return False


class ErrorBase(RuntimeError):
    """Un error HTTP de la base. str() es el de siempre ("HTTP 500: {...}"),
    asi los "if '23503' in str(e)" de los scripts siguen andando."""

    def __init__(self, estado, detalle):
        super().__init__("HTTP %s: %s" % (estado, detalle))
        self.estado = estado
        self.detalle = detalle
        self.codigo = codigo_pg(detalle)
        self.transitorio = http_transitorio(estado, detalle)


def es_transitorio(err):
    """Si vale la pena pedirlo de nuevo: timeouts, carga, red. Nunca un error
    de datos (23xxx, 22xxx, 42xxx: el mismo pedido falla igual)."""
    if isinstance(err, ErrorBase):
        return err.transitorio
    return isinstance(err, (urllib.error.URLError, TimeoutError, OSError))


# Para las lecturas que una vuelta del pulso no puede perder (pulso_firmas): si
# despues de los reintentos de _pedir la base sigue sin contestar, se espera
# esto y se prueba de nuevo. La carga que tapa a pulso_firmas es otro paso
# pesado (el resolver tardo hasta 536 s, pg_stat_statements al 30/10): unos
# segundos no alcanzan, unos minutos casi siempre si. Tres intentos mas, en
# total ~6 min de espera, contra vueltas que duran horas.
ESPERAS_PACIENTE = (30, 90, 240)


def filtro_siguiente(clave, ultimo):
    """"Dame lo que viene despues de esta fila", en sintaxis de PostgREST.

    Con una columna es simple. Con dos hay que comparar el PAR ordenado, y
    PostgREST no compara tuplas, asi que se escribe a mano lo mismo que haria
    (a, b) > (X, Y):

        a > X   o   (a = X  y  b > Y)

    Se devuelve como un parametro "and" u "or" y no como "columna=gt.valor"
    para no pisarle a un llamador su propio filtro sobre esa misma columna:
    los parametros son un diccionario y se indexan por nombre.
    """
    if len(clave) == 1:
        k = clave[0]
        return "and", "(%s.gt.%s)" % (k, valor_filtro(ultimo[k]))
    a, b = clave[0], clave[1]
    return "or", "(%s.gt.%s,and(%s.eq.%s,%s.gt.%s))" % (
        a, valor_filtro(ultimo[a]), a, valor_filtro(ultimo[a]),
        b, valor_filtro(ultimo[b]))


class SB:
    def __init__(self):
        load_env()
        self.url = os.environ.get("SUPABASE_URL", DEFAULT_URL).rstrip("/")
        self.key = os.environ.get("SUPABASE_SERVICE_KEY")
        if not self.key:
            sys.exit("Falta SUPABASE_SERVICE_KEY en build/.env.\n"
                     "Supabase > Project Settings > API Keys > service_role.")
        # filas que upsert() dejo afuera porque su foto ya no estaba en photos
        self.sin_foto = 0

    def fotos_que_existen(self, ids, avisar=None):
        """De estos photo_id, los que estan en photos. Una lectura por lote de
        LOTE_IDS, no fila por fila.

        Si un lote falla se corta (el error sube): sin saber que existe no se
        puede decidir que se escribe, y el pulso lo ve como falla, no se tapa.
        avisar: un texto para informar el avance en corridas largas."""
        ids = sorted({str(x) for x in ids if x})
        hay = set()
        for a in range(0, len(ids), LOTE_IDS):
            trozo = ids[a:a + LOTE_IDS]
            for r in self.select("photos", select="id", id="in.(%s)" % ",".join(trozo)):
                hay.add(r["id"])
            if avisar:
                try:
                    if (a // LOTE_IDS) % 200 == 0 and a:
                        print("  %s: fotos consultadas %d de %d"
                              % (avisar, min(a + LOTE_IDS, len(ids)), len(ids)), flush=True)
                except Exception:
                    pass
        return hay

    def solo_fotos_vivas(self, filas, que="filas", campo="photo_id"):
        """Las filas cuya foto sigue en photos. Cuenta y avisa las otras.

        Para antes de escribir lo que salio de un .npz: no corta, no borra
        nada, solo no manda lo que la clave foranea iba a rechazar."""
        if not filas:
            return filas
        hay = self.fotos_que_existen([f[campo] for f in filas], avisar=que)
        quedan = [f for f in filas if f[campo] in hay]
        fuera = len(filas) - len(quedan)
        if fuera:
            print("  %s: %d de %d apuntan a fotos que ya no estan en photos "
                  "(%d fotos): no se mandan"
                  % (que, fuera, len(filas),
                     len({f[campo] for f in filas} - hay)), flush=True)
        return quedan

    def _headers(self, extra=None):
        h = {"apikey": self.key, "Authorization": "Bearer " + self.key,
             "Content-Type": "application/json", "Accept-Encoding": "gzip"}
        if extra:
            h.update(extra)
        return h

    def _pedir(self, req):
        global BYTES_RECIBIDOS
        for intento in range(5):
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    cuerpo = r.read()
                    BYTES_RECIBIDOS += len(cuerpo)
                    if r.headers.get("Content-Encoding") == "gzip":
                        cuerpo = gzip.decompress(cuerpo)
                    return json.loads(cuerpo) if cuerpo else None
            except urllib.error.HTTPError as e:
                # EL CUERPO DEL ERROR TAMBIEN VIENE GZIPEADO.
                #
                # Arriba se descomprime la respuesta buena y aca no, asi que
                # cada error de PostgREST salia como un chorro de simbolos:
                #
                #   RuntimeError: HTTP 400: \ufffd  \P\ufffdNA\ufffd\ufffdf...
                #
                # Y el codigo -23514, 23502, 22008- es lo unico que dice que
                # paso. Sin eso hay que adivinar, o peor: un "if '23514' in
                # str(e)" nunca acierta y el programa toma el camino
                # equivocado creyendo que fue otra cosa.
                crudo = e.read()
                if e.headers.get("Content-Encoding") == "gzip":
                    try:
                        crudo = gzip.decompress(crudo)
                    except Exception:
                        pass
                # 2000 y no 300: PostgREST manda {code, details, hint,
                # message} en ese orden, y "message" -que es donde dice QUE
                # check se violo- viene al final. Con 300 se cortaba justo ahi
                # y quedaba el volcado de la fila sin el nombre de la regla.
                detalle = crudo.decode("utf-8", "replace")[:2000]
                # El 401 entra aca a proposito. Una key equivocada falla
                # siempre, asi que reintentar no la arregla ni la tapa: se
                # agotan los intentos y el error sale igual. Pero el gateway
                # de Supabase devuelve "Invalid API key" por unos segundos
                # cuando se reinicia, y ese 401 se cura solo. La noche del
                # 11/9 ese blip corto el nocturno a los 48 min, despues de
                # que la misma key hubiera funcionado 15 min antes.
                #
                # Un 500 se reintenta solo si es de carga o de momento (ver
                # CODIGOS_TRANSITORIOS): un error de la funcion sale enseguida.
                err = ErrorBase(e.code, detalle)
                if err.transitorio and intento < 4:
                    time.sleep(2 ** intento)
                    continue
                raise err
            except (urllib.error.URLError, TimeoutError, OSError):
                if intento < 4:
                    time.sleep(2 ** intento)
                    continue
                raise

    def select(self, tabla, **params):
        """Trae todas las filas, paginando POR CLAVE.

        POR QUE NO POR DESPLAZAMIENTO

        Esto pedia "las filas 400.000 a 401.000" con el header Range y sin
        ORDER BY. PostgREST no garantiza ningun orden, asi que mientras otra
        corrida escribe en esa tabla el orden puede cambiar entre una pagina y
        la siguiente: una fila se corre hacia atras y sale DOS VECES, o se
        corre hacia adelante y no sale NUNCA.

        Las dos cosas ya pasaron y costaron caro:

        - Los duplicados mataron la corrida nocturna tres noches seguidas. Dos
          filas con la misma clave en un mismo lote de upsert dan 21000 y
          Postgres rechaza el lote entero.
        - Los duplicados tambien quemaron 19 anios del rehacer de eventos en
          doce minutos, sin procesar una foto.

        Y lo peor no hizo ruido nunca: las filas SALTEADAS. No rompen nada, no
        aparecen en ningun log, y hacen que una foto no se procese jamas.

        COMO ES AHORA

        "Dame las 1.000 siguientes a esta clave". Ordenado por la clave
        primaria, que es unica: no hay empates, asi que ninguna fila puede
        colarse entre dos paginas ni quedarse afuera. Lo que se inserte
        mientras tanto aparecera o no segun donde caiga, pero cada fila que
        exista todo el tiempo sale exactamente una vez.

        De paso es mas rapido: cada pagina es una busqueda por indice, en vez
        de un barrido que lee y descarta 400.000 filas antes de empezar.
        """
        clave = CLAVES.get(tabla)

        # Un llamador que pide su propio orden sabe lo que quiere -y hoy no hay
        # ninguno-. Una tabla sin clave conocida es un olvido: se avisa fuerte y
        # se sigue por el camino viejo, porque cortar una corrida de quince
        # horas por una tabla que falta en un diccionario es peor.
        if not clave or "order" in params or "limit" in params:
            if not clave:
                print("  (OJO: %s no esta en sb.CLAVES; se pagina por "
                      "desplazamiento y puede saltear filas)" % tabla)
            return self._select_por_desplazamiento(tabla, params)

        # La clave tiene que volver en cada fila para saber por donde seguir. Si
        # el llamador no la pidio se agrega, y despues se saca de las filas: el
        # que pidio tres columnas espera tres columnas, y hay codigo que
        # reinserta lo que leyo.
        params = dict(params)
        sel = params.get("select")
        agregadas = []
        if sel and sel != "*":
            tiene = columnas_pedidas(sel)
            agregadas = [k for k in clave if k not in tiene]
            if agregadas:
                params["select"] = sel + "," + ",".join(agregadas)

        params["order"] = ",".join("%s.asc" % k for k in clave)
        params["limit"] = str(PAGINA)

        out, ultimo = [], None
        while True:
            p = dict(params)
            if ultimo is not None:
                nombre, expr = filtro_siguiente(clave, ultimo)
                p[nombre] = expr
            q = urllib.parse.urlencode(p, safe='*.,()"')
            req = urllib.request.Request(
                "%s/rest/v1/%s?%s" % (self.url, tabla, q),
                headers=self._headers())
            lote = self._pedir(req) or []
            if not lote:
                break
            # El cursor se copia ANTES de limpiar las filas. Si no, cuando la
            # clave es una columna que el llamador no pidio -y por eso se
            # agrego sola- la vuelta siguiente se queda sin por donde seguir:
            # la ultima fila ya no la tiene. Daba KeyError en la pagina dos.
            ultimo = dict((k, lote[-1].get(k)) for k in clave)
            if agregadas:
                for f in lote:
                    for k in agregadas:
                        f.pop(k, None)
            out.extend(lote)
            if len(lote) < PAGINA:
                break
        return out

    def _select_por_desplazamiento(self, tabla, params):
        """El paginado viejo, por Range. Queda para los dos casos que la clave
        no cubre: un llamador con su propio order o limit, y una tabla que no
        esta en CLAVES. Puede repetir y saltear filas; no usarlo por gusto."""
        out = []
        desde = 0
        while True:
            q = urllib.parse.urlencode(params, safe='*.,()"')
            req = urllib.request.Request(
                "%s/rest/v1/%s?%s" % (self.url, tabla, q),
                headers=self._headers({"Range-Unit": "items",
                                       "Range": "%d-%d" % (desde, desde + PAGINA - 1)}))
            lote = self._pedir(req) or []
            out.extend(lote)
            if len(lote) < PAGINA:
                return out
            desde += PAGINA

    def rpc(self, nombre, payload=None):
        req = urllib.request.Request(
            "%s/rest/v1/rpc/%s" % (self.url, nombre),
            data=json.dumps(payload or {}).encode("utf-8"),
            method="POST", headers=self._headers())
        return self._pedir(req)

    def rpc_paciente(self, nombre, payload=None, esperas=ESPERAS_PACIENTE, avisar=None):
        """rpc() que aguanta a una base cargada: si el error es transitorio
        (es_transitorio) despues de los reintentos de _pedir, espera y prueba
        de nuevo, una vez por cada valor de esperas. Un error de datos sube
        enseguida. Solo para LECTURAS: reintentar una escritura que corto por
        tiempo es seguro (Postgres la deshizo), pero cargarle minutos de mas a
        una base que ya no da abasto no lo es."""
        for i in range(len(esperas) + 1):
            try:
                return self.rpc(nombre, payload)
            except Exception as e:                                # noqa: BLE001
                if i == len(esperas) or not es_transitorio(e):
                    raise
                try:
                    (avisar or print)("  %s: la base no contesto (%s); pruebo de nuevo en %d s"
                                      % (nombre, str(e)[:120], esperas[i]))
                except Exception:                                 # noqa: BLE001
                    pass
                time.sleep(esperas[i])

    def delete(self, tabla, **filtros):
        """DELETE de las filas que cumplen el filtro.

        Exige filtro por la misma razon que update: sin el, PostgREST borra la
        tabla entera y no hay como deshacerlo.
        """
        if not filtros:
            raise ValueError("delete sin filtro: eso vaciaria la tabla")
        q = urllib.parse.urlencode(filtros, safe="*.,()")
        req = urllib.request.Request(
            "%s/rest/v1/%s?%s" % (self.url, tabla, q),
            method="DELETE", headers=self._headers({"Prefer": "return=minimal"}))
        self._pedir(req)

    def update(self, tabla, campos, **filtros):
        """PATCH sobre las filas que cumplen el filtro. Devuelve None.

        No es lo mismo que un upsert de esos campos. PostgREST traduce el
        upsert a INSERT ... ON CONFLICT, y Postgres valida los NOT NULL al
        armar la tupla del INSERT, antes de enterarse de que habia conflicto:
        mandar {"id": ..., "is_group": true} sobre una fila que existe falla
        igual, pidiendo las columnas que no vienen en el payload. Para tocar
        un campo de filas que ya estan, va PATCH.

            cli.update("photos", {"is_group": True}, id="in.(a,b,c)")
        """
        if not filtros:
            raise ValueError("update sin filtro: eso tocaria la tabla entera")
        q = urllib.parse.urlencode(filtros, safe="*.,()")
        req = urllib.request.Request(
            "%s/rest/v1/%s?%s" % (self.url, tabla, q),
            data=json.dumps(campos, ensure_ascii=False).encode("utf-8"),
            method="PATCH", headers=self._headers({"Prefer": "return=minimal"}))
        self._pedir(req)

    def upsert(self, tabla, filas, on_conflict=None, lote=500, ignorar=False):
        """Inserta o actualiza de a lotes; devuelve cuántas filas mandó.

        ignorar=True: la fila que ya existe (por on_conflict) se deja como
        esta, no se actualiza (resolution=ignore-duplicates). Es lo que
        necesita quien agrega identificaciones sin derecho a pisar las que
        ya hay: con merge, un par cargado por una persona o por otro paso
        cambiaba de source al del que llegaba ultimo (3/11/2026).

        SIN FILAS REPETIDAS DENTRO DE UN MISMO LOTE

        Postgres no deja que un ON CONFLICT toque la misma fila dos veces en un
        comando: falla entero con 21000, "no rows proposed for insertion within
        the same command have duplicate constrained values". No actualiza la
        primera y descarta la segunda: rechaza el lote completo.

        Tumbó la corrida nocturna tres noches seguidas, en el paso de
        sugerencias. La causa esta más abajo de lo que parecía: select() pagina
        con desplazamientos y sin orden garantizado, así que mientras otra
        corrida escribe, una fila se corre entre página y página y vuelve a
        salir. La lista de pendientes traía la misma foto dos veces.

        Se limpia acá y no en cada script porque el que sabe cuál es la clave es
        este método: se la están pasando en on_conflict. Gana la última, que es
        la más nueva.
        """
        if not filas:
            return 0
        if on_conflict:
            claves = [c.strip() for c in on_conflict.split(",")]
            vistas = {}
            for f in filas:
                vistas[tuple(f.get(c) for c in claves)] = f
            if len(vistas) != len(filas):
                print("  (se descartaron %d filas repetidas dentro del lote de %s)"
                      % (len(filas) - len(vistas), tabla))
                filas = list(vistas.values())
        params = {}
        if on_conflict:
            params["on_conflict"] = on_conflict
        q = ("?" + urllib.parse.urlencode(params)) if params else ""
        pref = "return=minimal"
        if on_conflict:
            pref = ("resolution=ignore-duplicates," if ignorar
                    else "resolution=merge-duplicates,") + pref
        def mandar(trozo):
            req = urllib.request.Request(
                "%s/rest/v1/%s%s" % (self.url, tabla, q),
                data=json.dumps(trozo, ensure_ascii=False).encode("utf-8"),
                method="POST", headers=self._headers({"Prefer": pref}))
            self._pedir(req)

        # UNA FOTO QUE YA NO ESTA NO TIRA EL PASO (13/10/2026, ver LOTE_IDS).
        # Si el lote choca contra la clave foranea de photo_id, se pregunta
        # cuales de sus fotos siguen, se sacan las otras, se avisa cuantas y se
        # manda de nuevo. Una sola vez: si vuelve a fallar, el error sube. No
        # cuesta nada mientras no pase; los pasos que cargan un .npz grande
        # ademas filtran antes (faces.fotos_vivas), esto cubre lo que se borro
        # en el medio y a todos los que escriben photo_id.
        n = 0
        for i in range(0, len(filas), lote):
            trozo = filas[i:i + lote]
            try:
                mandar(trozo)
            except RuntimeError as e:
                if not es_fk_fotos(e) or "photo_id" not in trozo[0]:
                    raise
                hay = self.fotos_que_existen([f.get("photo_id") for f in trozo])
                vivas = [f for f in trozo if f.get("photo_id") in hay]
                fuera = len(trozo) - len(vivas)
                if not fuera:
                    raise
                self.sin_foto += fuera
                print("  (%s: %d filas apuntaban a fotos que ya no estan en photos; "
                      "no se mandan)" % (tabla, fuera), flush=True)
                trozo = vivas
                if trozo:
                    mandar(trozo)
            n += len(trozo)
        return n


# ---------------------------------------------------------------- el pulso

# EL PASO QUE FRENA UNA ESCRITURA A MANO ES 'caras' (26/10/2026). La regla de
# la casa es no escribir con una vuelta del pulso en curso, pero el pulso corre
# cada hora y una vuelta puede durar dos: esperar a que no haya NINGUN paso
# corriendo es no escribir nunca. El que no puede compartir la base con una
# carga de identificaciones es 'caras' (escribe photo_people y
# face_suggestions). '_vuelta' no es un paso: es la vuelta entera.
PASOS_QUE_FRENAN = ("caras",)


def pasos_del_pulso(cli):
    """(los que frenan una escritura, los que solo se avisan), ahora mismo."""
    try:
        filas = cli.select("corridas", select="tarea,etiqueta,estado",
                           tarea="eq.pulso", estado="eq.corriendo") or []
    except Exception as e:                                        # noqa: BLE001
        print("  aviso: no se pudo leer corridas (%s)" % str(e)[:140])
        return [], []
    etq = [f.get("etiqueta") for f in filas]
    return ([e for e in etq if e in PASOS_QUE_FRENAN],
            [e for e in etq if e not in PASOS_QUE_FRENAN])
