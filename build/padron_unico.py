# -*- coding: utf-8 -*-
"""Lee el Padron Completo -el sheet unico- y dice que cambiaria en el padron.

    python padron_unico.py                # mide y no escribe (ensayo)
    python padron_unico.py --hoja staff   # solo una pestaña (staff | alumnos | alumni)

POR QUE (23/9/2026)

El padron de la app sale hoy de tres archivos distintos: el dashboard de
Marketing (alumnos, iSAMS), el Alumni Information Form (exalumnos) y el STAFF
report. Diego armo un cuarto archivo que los unifica -"Padron Completo |
Biblioteca de Fotos"- y pidio que pase a mandar ese.

Antes de mover 7.700 fichas hay que saber que cambia. Esto no escribe nada:
compara lo que dice el sheet contra lo que hay en la base y cuenta altas,
nombres distintos y sedes distintas. Sobre esos numeros se decide.

LAS TRES PESTAÑAS

  Staff/Ex Staff    staff y ex staff unificados por Diego: una fila por
                    persona (columna Clave = apellido|tres letras del nombre),
                    con Sede/Campus, Status, mails, Foto y Fuentes. Hasta el
                    15/10/2026 se leia "base", la pila cruda de los tres
                    origenes (report, replies, staff) de la que se arma esta.
  Alumnos actuales  el export de iSAMS, mismas columnas que la fuente de hoy.
  Alumni            exalumnos: nombre, apellido, sede y camada.
  No egresados      los que se fueron antes de egresar (3/12/2026). Por
                    debajo de las otras dos: ver no_egresados_comparar().

STAFF CON CAMADA (3/12/2026)

La camada de una ficha de staff la dan Alumni y Total Archive: si ninguna la
respalda, o la fila es de otra ficha, se saca (con rastro en padron_cambios).
Ver staff_camadas().

LO QUE LA APP CORRIGIO NO SE PISA

Diego: si el sheet dice una cosa y alguien ya la corrigio en la app, gana la
app. Las correcciones estan en padron_cambios (sql/padron_cambios.sql): si hay
una para esa persona y ese campo, y el valor de hoy es el que se corrigio, el
sheet no lo toca y se cuenta aparte.
"""
import argparse
import os
import sys
import unicodedata
from collections import Counter, defaultdict

import sb
from padron_sheet import (Hojas, SA_PATH, SHEET, HOJA_NE, COL_FICHA_NE, ORIGEN_NE,
                          COL_ANIO_SALIDA, COL_ULTIMO_CURSO, columnas_ne, en_actions)

HERE = os.path.dirname(os.path.abspath(__file__))

# Cada hoja escribe la sede a su manera: la de staff en dos idiomas, la de
# alumni con "Site" pegado. Lo que no esta aca no se toca.
SEDES = {"norte / north": "North", "north": "North", "norte": "North",
         "north site": "North", "quilmes": "Quilmes", "quilmes site": "Quilmes",
         "ambas / both": None, "ambas": None, "both": None, "": None}


def clave(s):
    """minusculas, sin acentos, solo letras y numeros (igual que el padron)."""
    t = unicodedata.normalize("NFD", s or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def titulo(t):
    """Sube la primera letra de las palabras que vienen todas en minuscula o
    todas en mayuscula. "GONZÁLEZ FREA" -> "González Frea", y no toca
    "McGregor" ni "de la Torre", que alguien escribio a proposito."""
    out = []
    for p in (t or "").split():
        if p.isupper() or p.islower():
            out.append(p[:1].upper() + p[1:].lower())
        else:
            out.append(p)
    return " ".join(out)


def tiene_acentos(t):
    return any(unicodedata.combining(c) for c in unicodedata.normalize("NFD", t or ""))


def nombre_que_gana(app, sheet, por_alias=False):
    """Entre dos escrituras del mismo nombre, la que tiene acentos.

    Todas las diferencias de nombre son de acentos o mayusculas: la comparacion
    solo empareja cuando el nombre normalizado coincide. El sheet a veces los
    agrega ("Persona AG" -> "Persona AG" con tilde) y a veces los
    saca ("Persona AH" pierde las dos). Gana el que los tiene, venga
    de donde venga; si empatan, queda el de la app, que es lo que alguien vio.
    Decision de Diego, 23/9/2026."""
    # SI EL MATCH VINO POR UN ALIAS, EL NOMBRE NO SE TOCA (23/9/2026)
    #
    # Un alias existe porque alguien -o el propio sistema al contestar una
    # dudosa- ya dijo "esta ficha tambien se llama asi". Eso no lo convierte en
    # el nombre bueno: el sheet escribe "Persona AI" y la ficha se
    # llama "Persona AJ". Al resolver esa dudosa, la regla vieja renombro la
    # ficha con el error de tipeo del sheet.
    #
    # Asi que por alias se completa (house, camada, sede) pero no se renombra.
    # El nombre solo cambia entre dos escrituras del MISMO nombre, y ahi manda
    # la que tiene acentos.
    if por_alias or clave(app) != clave(sheet):
        return app
    if tiene_acentos(sheet) and not tiene_acentos(app):
        return sheet
    if tiene_acentos(app) and not tiene_acentos(sheet):
        return app
    return app


def col(fila, i, nombre):
    # el encabezado se indexa normalizado, asi que la busqueda tambien: si no,
    # "First Name (s)" no se encuentra nunca y la hoja sale vacia
    k = i.get(clave(nombre))
    return (fila[k].strip() if k is not None and len(fila) > k and fila[k] else "")


def leer(h, hoja, hasta="Z"):
    """Toda la pestaña. El nombre va entre comillas simples y la "/" se
    codifica: "Staff/Ex Staff" sin eso da 400 Bad Request."""
    import urllib.parse
    rango = "'%s'!A1:%s20000" % (hoja.replace("'", "''"), hasta)
    r = h._pedir("GET", SHEET + "/values/" + urllib.parse.quote(rango, safe=""))
    v = r.get("values", [])
    if not v:
        return [], {}
    return v[1:], {clave(c): n for n, c in enumerate(v[0])}


# ---------------------------------------------------------------- pestañas

HOJA_STAFF = "Staff/Ex Staff"
STAFF_CHOQUES = []   # filas con la clave de otra persona (se listan)


def staff(h):
    """Staff/Ex Staff: la pestaña unificada, una fila por persona.

    La clave la trae la hoja (columna Clave, apellido|tres letras del nombre);
    si una fila viene sin ella se calcula igual. Si dos filas dieran la misma
    clave, se completa la primera con lo que falte, como hacia la lectura de
    "base"."""
    filas, i = leer(h, HOJA_STAFF)
    gente = {}
    for f in filas:
        nom, ape = col(f, i, "nombre"), col(f, i, "apellido")
        if not nom or not ape:
            continue
        k = col(f, i, "clave") or (clave(ape) + "|" + clave(nom)[:3])
        # dos filas con la misma clave y otro nombre (un apellido escrito con una
        # letra de mas o de menos) son dos filas que la hoja no unifico: no se pisan,
        # quedan separadas y se cuentan
        if k in gente and clave(gente[k]["nombre"]) != clave(titulo(nom + " " + ape)):
            k = k + "|" + clave(nom + " " + ape)
            STAFF_CHOQUES.append(titulo(nom + " " + ape))
        p = gente.setdefault(k, {"nombre": titulo(nom + " " + ape), "mail": "",
                                 "foto": "", "sede": None, "estado": "",
                                 "origenes": set()})
        p["origenes"].update(col(f, i, "fuentes").split())
        p["mail"] = p["mail"] or col(f, i, "email institucional").lower() \
            or col(f, i, "email personal").lower()
        p["foto"] = p["foto"] or col(f, i, "foto")
        p["sede"] = p["sede"] or SEDES.get(col(f, i, "sede/campus").lower())
        p["estado"] = p["estado"] or col(f, i, "status")
    return gente


def casa_actual(valor):
    """La house de hoy, sin la sede adelante: "N Stevenson" -> "Stevenson".

    iSAMS la escribe con la letra de la sede pegada (N / Q). En el padron la
    house es solo el nombre, igual que en las 1.400 de exalumnos. Un valor sin
    ese prefijo se deja como viene."""
    v = " ".join((valor or "").split())
    partes = v.split(" ", 1)
    if len(partes) == 2 and partes[0] in ("N", "Q"):
        return partes[1]
    return v


def alumnos(h):
    """Alumnos actuales: el export de iSAMS.

    HOUSE (29/9/2026). La columna AcademicHouse llega desde el 16/9 y no se
    leia, asi que ningun alumno actual tenia house: la ficha de un chico de
    Prep no mostraba la suya aunque el sheet la trajera. Decision de Diego: se
    carga una sola house, la de hoy, y solo donde la ficha la tiene vacia. El
    Kinder de Quilmes viene sin house en iSAMS y queda sin house.
    """
    filas, i = leer(h, "Alumnos actuales")
    gente = {}
    for f in filas:
        nom, ape = col(f, i, "forename"), col(f, i, "surname")
        if not nom or not ape:
            continue
        yc = col(f, i, "year code")
        gente[clave(nom + " " + ape)] = {
            "nombre": titulo(nom + " " + ape),
            "sede": {"Q": "Quilmes", "N": "North"}.get(yc[:1]),
            "year_code": yc or None,
            "house": casa_actual(col(f, i, "academichouse")) or None}
    return gente


def alumni(h):
    """Exalumnos: nombre, sede, CAMADA y house.

    De un exalumno no importan los años de cursada sino la camada de egreso
    (Diego, 23/9/2026), que es la columna E. La F trae la house, y quien paso
    por las dos etapas trae las dos: "Stevenson, Farran". En el padron se
    guardan con " / ", que es como ya estan las 1.400 que hay.
    """
    filas, i = leer(h, "Alumni")
    gente = {}
    for f in filas:
        nom, ape = col(f, i, "first name (s)"), col(f, i, "surname")
        if not nom or not ape:
            continue
        cam = col(f, i, "camada")
        casa = " / ".join(x.strip() for x in col(f, i, "house").split(",") if x.strip())
        gente[clave(nom + " " + ape)] = {
            "nombre": titulo(nom + " " + ape),
            "sede": SEDES.get(col(f, i, "campus").lower())
                    or (col(f, i, "campus") or None),
            "camada": int(cam) if cam.isdigit() else None,
            "house": casa or None}
    return gente


def pegado(s):
    """El nombre sin espacios: el apostrofo esta escrito de dos maneras en el
    padron ("odwyer" / "o dwyer"), y crear_no_egresado compara asi."""
    return clave(s).replace(" ", "")


# La sede de la hoja No egresados. "Ambas" es un valor que alguien escribio, no
# un default: crear_no_egresado acepta Both, igual que las 19 fichas que ya lo
# tienen. Vacio o algo que no se reconoce: None, y la fila no se crea.
SEDES_NE = {"north": "North", "norte": "North", "norte / north": "North",
            "north site": "North", "quilmes": "Quilmes", "quilmes site": "Quilmes",
            "both": "Both", "ambas": "Both", "ambas / both": "Both"}
# El rango de crear_no_egresado (sql/no_egresado.sql)
ANIO_MIN = 1898
# La regla con la que los pares van al juego Fusionar (fichas_parecidas).
# fichas_parecidas.py reescribe la tabla entera en cada vuelta y conserva los
# pares con esta regla: si no, se borrarian una hora despues.
REGLA_NE = "no egresado en otra hoja"


def no_egresados(h):
    """No egresados: los que se fueron antes de egresar (3/12/2026).

    Una fila por persona: Nombre, Apellido, Sede, Año en que se fue, Ultimo
    curso, Cargado por, Cuando, Ficha. Las que entran desde la app (Admin)
    llegan con Ficha: padron_sheet.py las escribe con el id. Las cargadas a
    mano en el sheet llegan sin Ficha. Si la pestaña no existe, la hoja esta
    vacia: no es un error."""
    import time as _t
    if HOJA_NE not in h.hojas():
        print("\n(la pestaña \"%s\" no existe todavia: se lee vacia)" % HOJA_NE)
        return []
    filas, i = leer(h, HOJA_NE)
    hoy = int(_t.strftime("%Y"))
    out = []
    for n, f in enumerate(filas, start=2):
        nom, ape = col(f, i, "nombre"), col(f, i, "apellido")
        if not nom or not ape:
            continue
        ficha = col(f, i, "ficha")
        sede = col(f, i, "sede")
        anio = col(f, i, "año en que se fue")
        ok_anio = anio.isdigit() and ANIO_MIN <= int(anio) <= hoy
        out.append({"fila": n,
                    "nombre": titulo(nom + " " + ape),
                    "apellido": titulo(ape),
                    "sede": SEDES_NE.get(" ".join(sede.lower().split())),
                    "sede_txt": sede,
                    "anio": int(anio) if ok_anio else None,
                    "anio_txt": anio,
                    "curso": col(f, i, "último curso") or None,
                    "ficha": int(ficha) if ficha.isdigit() else None})
    return out


def indice_alumnos(gente_db):
    """pegado -> fichas de alumno, por nombre y por alias (como crear_no_egresado)."""
    out = defaultdict(list)
    for p in gente_db.values():
        if p.get("kind") != "student":
            continue
        ks = {pegado(p.get("display_name"))} | {pegado(a) for a in (p.get("aliases") or [])}
        for k in ks:
            if k and p not in out[k]:
                out[k].append(p)
    return out


def es_no_egresado(p):
    """La regla de la base (sql/no_egresado.sql): alumno, sin camada, y la
    marca o el año de salida."""
    return (p.get("kind") == "student" and not p.get("cohort")
            and (p.get("origen") == ORIGEN_NE or p.get(COL_ANIO_SALIDA) is not None))


def tiene_marca(p):
    """La marca de no egresado, haya o no camada: la que se saca cuando la
    persona aparece en Alumni (que en su pasada ya le pudo poner camada)."""
    return p.get("origen") == ORIGEN_NE or p.get(COL_ANIO_SALIDA) is not None \
        or bool(p.get(COL_ULTIMO_CURSO))


def no_egresados_comparar(filas, gente_db, por_clave, superiores, corr, extra):
    """Que hacer con cada fila de "No egresados".

    POR DEBAJO DE ALUMNOS ACTUALES Y ALUMNI. Un chico que se fue y volvio
    -o que termino egresando- aparece despues en una de esas dos hojas, y ahi
    manda esa (Diego, 3/12/2026):

      - Si la hoja de arriba cae en la MISMA ficha, se le saca la marca:
        origen, año de salida y ultimo curso a nulo. La hoja de arriba la
        completa en su propia pasada (camada, house, sede). Queda rastro en
        padron_cambios (campo 'no_egresado'), que padron_sheet.py lleva a
        Correcciones.
      - Si cae en OTRA ficha (por nombre o alias, sin espacios), son la misma
        persona en dos fichas: el par va al juego Fusionar (fichas_parecidas,
        regla REGLA_NE), donde una persona decide mirando las fotos. Con mas
        de una candidata tambien van todas: el juego muestra de a un par.

    LAS QUE VIENEN DE LA APP traen la Ficha: se cruzan por id y nunca se
    vuelven a crear. LAS CARGADAS A MANO, sin Ficha (el cruce es sin espacios
    y mira los alias, como crear_no_egresado):

      - ya hay una ficha no egresada con ese nombre: es esa (se le anota el
        id en la hoja y no se crea otra; asi una vuelta cortada no duplica),
      - hay una ficha de alumno con ese nombre sin camada ni nivel: es esa,
        se le pone la marca de no egresado,
      - la que hay tiene camada o nivel: figura como egresado o alumno de hoy
        y la hoja dice que se fue; no se toca, se lista,
      - se parece a alguien que ya esta: va a padron_dudosas, como toda alta
        parecida (regla del 23/9),
      - sin sede o sin año en que se fue: no se crea, se lista (Diego, 3/12:
        el año es obligatorio, el ultimo curso no),
      - si no: ficha nueva, igual que la que crea la app.
    """
    res = {"de_la_app": [], "manda_arriba": [], "desmarcar": [], "fusionar": [],
           "ficha_muerta": [], "ya_creada": [], "marcar": [], "conflicto": [],
           "ambiguas": [], "sin_sede": [], "sin_anio": [], "altas": [], "completar": []}
    alumnos_idx = indice_alumnos(gente_db)
    marcadas = {pid for pid, p in gente_db.items()
                if p.get("kind") == "student" and tiene_marca(p)}

    def arriba(*nombres):
        for n in nombres:
            if pegado(n) in superiores:
                return superiores[pegado(n)]
        return None

    def completar_datos(p, x):
        """Año y curso de la hoja donde la ficha los tiene vacios."""
        faltan = {}
        for campo, valor in ((COL_ANIO_SALIDA, x.get("anio")),
                             (COL_ULTIMO_CURSO, x.get("curso"))):
            if campo in extra and valor and not p.get(campo) \
                    and (p["id"], campo) not in corr:
                faltan[campo] = valor
        if faltan:
            res["completar"].append((p, faltan))

    vistas = set()
    for x in filas:
        if x["ficha"]:
            p = gente_db.get(x["ficha"])
            if not p:
                res["ficha_muerta"].append(x)
                continue
            vistas.add(p["id"])
            sup = arriba(x["nombre"], p["display_name"], *(p.get("aliases") or []))
            if sup:
                _arriba(res, p, sup, alumnos_idx, "fila %d" % x["fila"])
                continue
            res["de_la_app"].append((x, p))
            completar_datos(p, x)
            continue

        cand = alumnos_idx.get(pegado(x["nombre"]), [])
        sup = arriba(x["nombre"])
        if sup:
            if len(cand) == 1:
                vistas.add(cand[0]["id"])
                _arriba(res, cand[0], sup, alumnos_idx, "fila %d" % x["fila"])
            else:
                res["manda_arriba"].append((x["nombre"], "fila %d" % x["fila"], sup[0], None))
            continue
        if len(cand) > 1:
            res["ambiguas"].append((x, cand))
            continue
        if cand:
            p = cand[0]
            vistas.add(p["id"])
            if es_no_egresado(p):
                res["ya_creada"].append((x, p))
                completar_datos(p, x)
            elif p.get("cohort") or p.get("year_code"):
                res["conflicto"].append((x, p))
            elif not x["anio"]:
                res["sin_anio"].append(x)
            else:
                res["marcar"].append((x, p))
                completar_datos(p, x)
            continue
        if not x["sede"]:
            res["sin_sede"].append(x)
            continue
        if not x["anio"]:
            res["sin_anio"].append(x)
            continue
        res["altas"].append(x)

    # las marcadas en la base que la hoja todavia no tiene (la app las creo y
    # padron_sheet.py aun no las escribio): igual se miran contra las de arriba
    for pid in sorted(marcadas - vistas):
        p = gente_db[pid]
        sup = arriba(p["display_name"], *(p.get("aliases") or []))
        if sup:
            _arriba(res, p, sup, alumnos_idx, "ficha %d" % p["id"])
    return res


def _arriba(res, p, sup, alumnos_idx, publico):
    """Una ficha cuya persona esta en Alumnos actuales o Alumni."""
    hoja, s = sup
    otras = [c for c in alumnos_idx.get(pegado(s["nombre"]), []) if c["id"] != p["id"]]
    if not otras:
        res["manda_arriba"].append((p["display_name"], publico, hoja, p))
        if tiene_marca(p):
            res["desmarcar"].append((p, hoja))
        return
    for o in otras:
        res["fusionar"].append((o, p, s["nombre"], hoja))


def no_egresados_informe(res, filas):
    """Lo que se haria. En GitHub el log es publico: ids y filas, no nombres."""
    pub = en_actions()

    def n(x):
        return ("fila %s" % x["fila"]) if pub else x["nombre"]

    def f(p):
        return ("ficha %s" % p["id"]) if pub else "%s (ficha %s)" % (p["display_name"], p["id"])

    print("\n== %s: %d filas" % (HOJA_NE, len(filas)))
    print("   de la app (con Ficha), al dia:        %d" % len(res["de_la_app"]))
    print("   cargadas a mano, ficha ya creada:     %d" % len(res["ya_creada"]))
    print("   cargadas a mano, ficha a marcar:      %d" % len(res["marcar"]))
    print("   altas nuevas:                         %d" % len(res["altas"]))
    print("   en Alumnos actuales/Alumni (manda esa): %d" % len(res["manda_arriba"]))
    print("      de esas, a sacarles la marca:      %d" % len(res["desmarcar"]))
    print("   pares al juego Fusionar:              %d" % len(res["fusionar"]))
    print("   con camada o nivel en la ficha:       %d  (no se tocan)" % len(res["conflicto"]))
    print("   nombre en dos fichas de alumno:       %d  (no se elige)" % len(res["ambiguas"]))
    print("   sin sede reconocible:                 %d  (no se crean)" % len(res["sin_sede"]))
    print("   sin año en que se fue:                %d  (no se crean)" % len(res["sin_anio"]))
    print("   Ficha que ya no esta viva:            %d" % len(res["ficha_muerta"]))
    if res["completar"]:
        print("   fichas a completar (año/curso):       %d" % len(res["completar"]))
    for x in res["altas"]:
        print("      alta: %s  %s  se fue %s" % (n(x), x["sede"], x["anio"]))
    for x, p in res["marcar"]:
        print("      marcar: %s -> %s" % (n(x), f(p)))
    for local, publico, hoja, p in res["manda_arriba"]:
        print("      manda %s: %s%s" % (hoja, publico if pub else local,
                                        "  -> %s" % f(p) if p else ""))
    for p, hoja in res["desmarcar"]:
        print("      sacar marca (%s): %s" % (hoja, f(p)))
    for queda, se_va, nombre, hoja in res["fusionar"]:
        print("      al juego Fusionar (%s): %s con %s" % (hoja, f(queda), f(se_va)))
    for x, p in res["conflicto"]:
        print("      conflicto: %s es %s, que tiene camada %s / nivel %s"
              % (n(x), f(p), p.get("cohort") or "-", p.get("year_code") or "-"))
    for x, cand in res["ambiguas"]:
        print("      ambigua: %s -> fichas %s" % (n(x), ", ".join(str(c["id"]) for c in cand)))
    for x in res["sin_sede"]:
        print("      sin sede: %s (dice \"%s\")" % (n(x), "" if pub else x["sede_txt"]))
    for x in res["sin_anio"]:
        print("      sin año: %s (dice \"%s\")" % (n(x), "" if pub else x["anio_txt"]))
    for x in res["ficha_muerta"]:
        print("      Ficha %s de la fila %s no esta viva (fusionada o ruido)"
              % (x["ficha"], x["fila"]))


def no_egresados_aplicar(cli, h, res, por_clave, extra):
    """Escribe lo medido. Las altas parecidas a alguien van a padron_dudosas y
    no se crean. Lo que se crea o se reconoce lleva su id en la columna Ficha
    de la hoja (Diego, 3/12/2026): es lo que hace que la vuelta siguiente no
    la vuelva a crear."""
    fuente = "planilla_no_egresados"
    n_comp = n_marca = n_alta = n_desm = n_par = 0
    for p, faltan in res["completar"]:
        cli.update("people", faltan, id="eq.%d" % p["id"],
                   **{c: "is.null" for c in faltan})
        n_comp += 1

    # SACAR LA MARCA: manda la hoja de arriba. El rastro va a padron_cambios
    # con lo que tenia, y de ahi a Correcciones: si alguien se equivoco al
    # cargarla en Alumni, se ve que dato se perdio.
    limpiar = {c: None for c in ("origen", COL_ANIO_SALIDA, COL_ULTIMO_CURSO) if c in extra}
    for p, hoja in res["desmarcar"]:
        if not limpiar:
            break
        antes = "origen %s, se fue %s, ultimo curso %s" % (
            p.get("origen") or "-", p.get(COL_ANIO_SALIDA) or "-",
            p.get(COL_ULTIMO_CURSO) or "-")
        cli.update("people", limpiar, id="eq.%d" % p["id"])
        cli.upsert("padron_cambios", [{
            "person_id": p["id"], "campo": "no_egresado", "antes": antes,
            "despues": "esta en %s" % hoja, "quien": "padron_unico.py"}])
        n_desm += 1

    # AL JUEGO FUSIONAR. Los pares van como a_id < b_id, igual que los de
    # fichas_candidatas. Los que alguien ya contesto "no son" los saca el
    # propio juego (ficha_par_siguiente mira fichas_no_son).
    if res["fusionar"]:
        filas = {}
        for queda, se_va, _, _ in res["fusionar"]:
            a_id, b_id = sorted((int(queda["id"]), int(se_va["id"])))
            filas[(a_id, b_id)] = {"a_id": a_id, "b_id": b_id, "regla": REGLA_NE,
                                   "parecido_nombre": None, "parecido_cara": None}
        if filas:
            cli.upsert("fichas_parecidas", list(filas.values()), on_conflict="a_id,b_id",
                       ignorar=True)
        n_par = len(filas)

    ids_hoja = []
    for x, p in res["ya_creada"]:
        ids_hoja.append((x["fila"], p["id"]))
    if "origen" in extra:
        for x, p in res["marcar"]:
            marca = {"origen": ORIGEN_NE}
            if COL_ANIO_SALIDA in extra:
                marca[COL_ANIO_SALIDA] = x["anio"]
            cli.update("people", marca, id="eq.%d" % p["id"],
                       origen="is.null", cohort="is.null", year_code="is.null")
            ids_hoja.append((x["fila"], p["id"]))
            n_marca += 1

    pares = parecidas(res["altas"], por_clave)
    dudosas = {a for a, _, _ in pares}
    if pares:
        ids = {}
        for k, ps in por_clave.items():
            for q in ps:
                ids.setdefault(q["display_name"], q["id"])
        cli.upsert("padron_dudosas",
                   [{"nombre": a, "hoja": fuente, "parecida_id": ids.get(b),
                     "parecida_nombre": b, "puntaje": r} for a, b, r in pares],
                   on_conflict="nombre")
    for x in res["altas"]:
        if x["nombre"] in dudosas:
            continue
        # lo mismo que inserta crear_no_egresado, con el source de la hoja
        fila = {"display_name": x["nombre"], "norm_name": clave(x["nombre"]),
                "kind": "student", "source": fuente, "campus": x["sede"],
                "cohort": None, "first_seen": None, "last_seen": x["anio"]}
        if "apellido" in extra:
            fila["apellido"] = x["apellido"]
        if "origen" in extra:
            fila["origen"] = ORIGEN_NE
        if COL_ANIO_SALIDA in extra:
            fila[COL_ANIO_SALIDA] = x["anio"]
        if COL_ULTIMO_CURSO in extra:
            fila[COL_ULTIMO_CURSO] = x["curso"]
        # ignorar: si entre la lectura y esta escritura alguien creo la misma
        # ficha (la app), no se la pisa
        cli.upsert("people", [fila], on_conflict="norm_name,kind", ignorar=True)
        nueva = cli.select("people", select="id", norm_name="eq." + fila["norm_name"],
                           kind="eq.student")
        if nueva:
            ids_hoja.append((x["fila"], int(nueva[0]["id"])))
            n_alta += 1
    for fila, pid in ids_hoja:
        h.poner(HOJA_NE, "%s%d" % (COL_FICHA_NE, fila), str(pid))
    print("   escrito: %d altas, %d marcadas, %d desmarcadas, %d completadas, "
          "%d pares al juego Fusionar, %d ids en la hoja (%d dudosas sin crear)"
          % (n_alta, n_marca, n_desm, n_comp, n_par, len(ids_hoja), len(dudosas)))
    return dudosas


# ---------------------------------------------------------- staff con camada

# Quien deja en padron_cambios lo que este script saca. corregidas() no lo
# cuenta como corregido a mano: si no, la persona que vuelve a la hoja no
# recuperaria la camada.
QUIEN = "padron_unico.py"


def total_archive(cli):
    """Total Archive (la lista Exalumnos del panel de Fuentes), que vale como
    padron por debajo de las hojas (Diego, 13/11/2026).

    Devuelve (camada por nombre pegado, nombres pegados que la hoja trae con
    dos camadas). interpretar() descarta esos ultimos, y no estar en la hoja
    no es lo mismo que estar dos veces: se listan aparte.
    Si no se puede leer devuelve (None, None) y el que llama no toca nada."""
    import re
    try:
        from alumni_camadas import HOJA as HOJA_TA, interpretar
        from listas import Listas
        L = Listas(cli)
        ex = L.de_tipo("exalumnos")
        if not ex:
            print("   (no hay lista de exalumnos con link en Fuentes: Total Archive no se lee)")
            return None, None
        filas = L.filas(ex[0], HOJA_TA)
    except Exception as e:   # una hoja que no se lee no tira la vuelta
        print("   (Total Archive no se pudo leer: %s)" % str(e)[:160])
        return None, None
    reg, _ = interpretar(filas)
    camadas = defaultdict(set)
    for f in filas[1:]:
        f = list(f) + [None] * 4
        m = re.search(r"(19\d\d|20\d\d)", str(f[2] or ""))
        if f[0] and f[1] and m:
            camadas[pegado("%s %s" % (f[1], f[0]))].add(int(m.group(1)))
    dobles = {k for k, v in camadas.items() if len(v) > 1}
    # (camada, apellido): la clave de interpretar() es "nombre apellido", asi
    # que la ultima palabra es la del apellido
    return {k.replace(" ", ""): (v[0], k.split()[-1]) for k, v in reg.items()}, dobles


def staff_camadas(gente_db, hoja_alumni, ta, ta_dobles, corr):
    """La camada de una ficha de staff la dan las hojas (3/12/2026).

    POR QUE. people.cohort de un staff lo pone en la camada
    (camada_personas: cohort = la camada y kind <> noise). Eso esta bien para
    el exalumno que hoy trabaja en el colegio y mal en los demas: 30 fichas de
    staff tenian camada, y de donde salio no siempre era una hoja. Una era una
    camada vieja de la hoja Alumni, de una fila que el equipo ya saco (la
    persona no era exalumna). Otra la tenia porque se le puso como alias el
    nombre de una alumna de esa camada, que tiene su propia ficha. Ademas la
    camada no es un adorno para el reconocimiento: faces_eventos.py no le
    propone a un staff con camada ninguna foto de ese año o anterior, asi que
    una camada equivocada lo saca de todas sus fotos viejas.

    LA REGLA. Se miran Alumni y Total Archive, por el nombre o un alias de la
    ficha, sin espacios (el apostrofo esta escrito de dos maneras):

      queda     una fila con esa camada y ese nombre, que no es el nombre
                propio de otra ficha.
      sale      la fila con esa camada es el nombre propio de OTRA ficha (la
                camada es de esa: la persona, si es la misma, sigue en la
                camada por esa ficha), o no hay ninguna fila con ese apellido
                y esa camada.
      dudosa    no hay fila exacta pero si una con el mismo apellido y la
                misma camada (un apodo, un nombre recortado: "es la misma" es
                una decision), o la hoja dice otra camada, o Total Archive
                trae ese nombre con dos camadas. No se toca y se lista.
      a mano    alguien la corrigio en la app (padron_cambios, campo camada):
                no se toca nunca.

    Al salir la camada sale tambien la house: el staff no tiene house, solo
    el exalumno (Diego, 29/9/2026).
    """
    ani = {}
    # (apellido, camada) -> filas: la ultima palabra del nombre de cada fila
    por_apellido = defaultdict(list)
    for s in hoja_alumni.values():
        k = pegado(s["nombre"])
        ani[k] = s.get("camada")
        if s.get("camada"):
            por_apellido[((clave(s["nombre"]).split() or [""])[-1], s["camada"])].append(("Alumni", k))
    for k, (c, ape) in ta.items():
        por_apellido[(ape, c)].append(("Total Archive", k))
    ta = {k: c for k, (c, _) in ta.items()}
    duenos = defaultdict(list)
    for p in gente_db.values():
        duenos[pegado(p.get("display_name"))].append(p)

    res = {"queda": [], "sale": [], "dudosa": [], "a_mano": []}
    for p in sorted(gente_db.values(), key=lambda x: x["id"]):
        if p.get("kind") != "staff" or not p.get("cohort"):
            continue
        cam = int(p["cohort"])
        if (p["id"], "camada") in corr:
            res["a_mano"].append((p, "corregida en la app"))
            continue
        ks = [pegado(p.get("display_name"))] + [pegado(a) for a in (p.get("aliases") or []) if a]
        propias, ajenas, otra_camada = [], [], []
        for k in [k for k in ks if k]:
            otros = [o for o in duenos.get(k, []) if o["id"] != p["id"]]
            for fuente, c in (("Alumni", ani.get(k)), ("Total Archive", ta.get(k))):
                if c is None:
                    continue
                if c != cam:
                    otra_camada.append("%s dice %s" % (fuente, c))
                elif otros:
                    ajenas.append((fuente, otros))
                else:
                    propias.append(fuente)
        if propias:
            res["queda"].append((p, "+".join(sorted(set(propias)))))
            continue
        if ajenas:
            fuente, otros = ajenas[0]
            res["sale"].append((p, "la fila de %s es de la ficha %s" % (
                fuente, ", ".join(str(o["id"]) for o in otros))))
            continue
        if otra_camada:
            res["dudosa"].append((p, "; ".join(sorted(set(otra_camada)))))
            continue
        if any(k in ta_dobles for k in ks):
            res["dudosa"].append((p, "Total Archive trae el nombre con dos camadas"))
            continue
        ape = (clave(p.get("display_name")).split() or [""])[-1]
        parecidas = por_apellido.get((ape, cam), [])
        if parecidas:
            fichas = sorted({o["id"] for _, k in parecidas for o in duenos.get(k, [])
                             if o["id"] != p["id"]})
            res["dudosa"].append((p, "mismo apellido y camada en %s%s" % (
                "+".join(sorted({f for f, _ in parecidas})),
                (" (ficha %s)" % ", ".join(map(str, fichas))) if fichas else " (sin ficha)")))
            continue
        res["sale"].append((p, "ni Alumni ni Total Archive la tienen"))
    return res


def alias_cruzados(gente_db):
    """Fichas con un alias que es el nombre propio de OTRA ficha viva.

    Un alias dice "esta ficha tambien se llama asi". Si ese nombre es el de
    otra ficha, toda lectura por nombre ve dos candidatas y no elige: la fila
    de la hoja no completa a ninguna de las dos (ni sede, ni house, ni el
    Status de staff), y los cruces exactos por alias (Total Archive) le dan a
    una los datos de la otra. Se listan; sacar el alias es una decision sobre
    si son la misma persona."""
    duenos = defaultdict(list)
    for p in gente_db.values():
        duenos[pegado(p.get("display_name"))].append(p["id"])
    out = []
    for p in sorted(gente_db.values(), key=lambda x: x["id"]):
        for a in (p.get("aliases") or []):
            otros = [i for i in duenos.get(pegado(a), []) if i != p["id"]]
            if a and otros:
                out.append((p["id"], otros))
    print("\n== Alias que son el nombre de otra ficha: %d" % len(out))
    for pid, otros in out:
        print("      ficha %s tiene de alias el nombre de la ficha %s"
              % (pid, ", ".join(map(str, otros))))
    return out


def staff_camadas_informe(res):
    """En GitHub el log es publico: ids, no nombres."""
    pub = en_actions()

    def f(p):
        return ("ficha %s" % p["id"]) if pub else "%s (ficha %s)" % (p["display_name"], p["id"])

    total = sum(len(v) for v in res.values())
    print("\n== Staff con camada: %d fichas" % total)
    print("   respaldadas por una hoja (quedan):    %d" % len(res["queda"]))
    print("   sin respaldo (se les saca la camada): %d" % len(res["sale"]))
    print("   dudosas (no se tocan):                %d" % len(res["dudosa"]))
    print("   corregidas en la app (no se tocan):   %d" % len(res["a_mano"]))
    for clase in ("sale", "dudosa", "a_mano"):
        for p, motivo in res[clase]:
            print("      %-6s %s  camada %s%s  %s" % (
                clase, f(p), p.get("cohort"),
                ("  house %s" % p["house"]) if p.get("house") and not pub else "", motivo))


def staff_camadas_aplicar(cli, res, corr):
    """Saca camada y house a las fichas de "sale", con rastro en padron_cambios
    (de ahi padron_sheet.py lo lleva a Correcciones).

    El filtro lleva la camada que se leyo: si alguien la cambio entre la
    lectura y la escritura, no se pisa, y sin escritura no hay rastro. Una
    ficha que falla no frena las demas, pero se cuenta y se dice."""
    n = err = 0
    for p, motivo in res["sale"]:
        campos = {"cohort": None}
        if p.get("house") and (p["id"], "house") not in corr:
            campos["house"] = None
        try:
            cli.update("people", campos, id="eq.%d" % p["id"], cohort="eq.%d" % int(p["cohort"]))
            ahora = cli.select("people", select="cohort,house", id="eq.%d" % p["id"])
            if not ahora or ahora[0].get("cohort") is not None:
                print("      ficha %s: la camada cambio entre la lectura y la escritura; "
                      "no se toco" % p["id"])
                continue
            filas = [{"person_id": p["id"], "campo": "camada", "antes": str(p["cohort"]),
                      "despues": None, "quien": QUIEN}]
            if "house" in campos:
                filas.append({"person_id": p["id"], "campo": "house", "antes": p["house"],
                              "despues": None, "quien": QUIEN})
            for fila in filas:
                cli.upsert("padron_cambios", [fila])
            n += 1
        except Exception as e:
            err += 1
            print("      ficha %s: error al escribir (%s)" % (p["id"], str(e)[:120]))
    print("   escrito: camada sacada a %d fichas de staff%s"
          % (n, ("; %d con error" % err) if err else ""))
    if err:
        raise RuntimeError("staff con camada: %d fichas no se pudieron escribir" % err)


# ---------------------------------------------------------------- comparar

def padron(cli, extra=()):
    """El padron de hoy, indexado por nombre y por alias.

    extra: columnas que pueden no existir todavia en la base (origen, año de
    salida, ultimo curso): se piden solo las que columnas_ne() encontro."""
    por_clave = defaultdict(list)
    por_alias = defaultdict(list)
    gente = {}
    # house va en el select: sin el, "lo que ya esta" se leia como vacio y la
    # regla de completar terminaba pisando (23/9/2026)
    sel = ("id,display_name,norm_name,kind,campus,cohort,house,aliases,ex_staff,"
           "year_code,source")
    sel += "".join("," + c for c in extra if c not in sel.split(","))
    for p in cli.select("people", select=sel):
        if p.get("kind") == "noise":
            continue
        gente[p["id"]] = p
        for k in {clave(p.get("display_name"))} | {clave(a) for a in (p.get("aliases") or [])}:
            if k:
                por_clave[k].append(p)
        for a in (p.get("aliases") or []):
            if clave(a):
                por_alias[clave(a)].append(p)
    return gente, por_clave, por_alias


def corregidas(cli):
    """(person_id, campo) -> el valor que alguien dejo a mano en la app."""
    out = {}
    for c in cli.select("padron_cambios", select="person_id,campo,despues,quien,creado_at",
                        order="creado_at"):
        # lo que dejo este mismo script (una camada sin respaldo que saco) es
        # rastro, no una correccion a mano: si contara, la persona que vuelve
        # a la hoja no recuperaria la camada
        if c.get("quien") == QUIEN:
            continue
        out[(int(c["person_id"]), c["campo"])] = c.get("despues")
    return out


def parecidas(altas, por_clave):
    """De las altas, cuales se parecen a alguien que ya esta.

    Es la pregunta que decide si el sheet se puede aplicar: "Agustina Cabllero"
    y "Persona AK" no son gente nueva, son Caballero y Canelotto mal
    tipeados. Darlos de alta seria crear el duplicado que acabamos de sacar.

    Se compara solo contra los que comparten alguna palabra -si no, son 1.600
    por 7.700 comparaciones- y se usa difflib, que alcanza para ver un error de
    tipeo."""
    import difflib
    por_pal = defaultdict(set)
    nombres_db = {}
    for k, ps in por_clave.items():
        for p in ps:
            nombres_db[p["id"]] = p["display_name"]
            for w in k.split():
                if len(w) > 2:
                    por_pal[w].add(p["id"])
    out = []
    for s in altas:
        k = clave(s["nombre"])
        cand = set()
        for w in k.split():
            cand |= por_pal.get(w, set())
        pal = set(k.split())
        mejor, puntaje = None, 0.0
        for pid in cand:
            k2 = clave(nombres_db[pid])
            r = difflib.SequenceMatcher(None, k, k2).ratio()
            # UNO CONTENIDO EN EL OTRO (23/9/2026)
            #
            # difflib mira las letras, asi que "Persona AL Echegaray Santomil"
            # y "Persona AM" dan 0,68 y pasaban como gente nueva: el
            # sheet trae el nombre legal completo y la app el corto. Entraron
            # 140 duplicados asi antes de que esto estuviera. Dos palabras de
            # minimo para que "Persona Y" no se coma a cualquier Juan.
            pal2 = set(k2.split())
            if len(pal) >= 2 and len(pal2) >= 2 and (pal <= pal2 or pal2 <= pal):
                r = max(r, 0.9)
            if r > puntaje:
                mejor, puntaje = nombres_db[pid], r
        if mejor and puntaje >= 0.82:
            out.append((s["nombre"], mejor, round(puntaje, 2)))
    return out


def por_un_alias(nombre, por_alias):
    """La ficha cuyo ALIAS es casi este nombre.

    POR QUE (23/9/2026). Diego corrigio su nombre en el sheet -"Diego Alejadro
    Medina" -> "Persona AN"- y la lectura siguiente no lo reconocio:
    el alias guardaba la version con el error, asi que el nombre corregido
    parecia una persona nueva y volvia a la cola de dudosas. Preguntar dos veces
    lo mismo, y encima por una correccion, es al reves de lo que tiene que
    pasar.

    Un alias no es un nombre cualquiera: esta ahi porque alguien contesto "es la
    misma". Asi que una variante de tipeo de un alias es esa misma ficha. El
    corte es alto -0,92- y tiene que haber una sola candidata.
    """
    import difflib
    k = clave(nombre)
    mejor, puntaje = None, 0.0
    empate = False
    for ka, ps in por_alias.items():
        r = difflib.SequenceMatcher(None, k, ka).ratio()
        if r < 0.92:
            continue
        for p in ps:
            if mejor and p["id"] != mejor["id"] and abs(r - puntaje) < 0.01:
                empate = True
            if r > puntaje:
                mejor, puntaje, empate = p, r, False
    return None if (empate or not mejor) else mejor


def comparar(nombre_hoja, gente, por_clave, corr, campo_sede=True, por_alias=None):
    altas, nombres, sedes, respetadas, ambiguas, completar = [], [], [], [], [], []
    nuevos_alias, distintas = [], []
    for k, s in gente.items():
        # el staff viene con su propia clave (apellido|nombre): para buscar en
        # el padron se usa el nombre completo
        cand = por_clave.get(clave(s["nombre"]), [])
        if not cand and por_alias:
            # el nombre corregido de alguien que ya tiene alias
            p_alias = por_un_alias(s["nombre"], por_alias)
            if p_alias:
                cand = [p_alias]
                nuevos_alias.append((p_alias, s["nombre"]))
        if not cand:
            altas.append(s)
            continue
        if len(cand) > 1:
            ambiguas.append((s, cand))
            continue
        p = cand[0]
        # por alias: el nombre del sheet no es el de la ficha ni una variante
        # de acentos, es otra escritura que alguien acepto como suya
        # OJO: variable aparte. Antes se llamaba igual que el indice de alias
        # que recibe la funcion y lo pisaba en la primera vuelta del for, asi
        # que el reconocimiento por alias solo funcionaba para la primera
        # persona de la hoja (23/9/2026).
        via_alias = clave(p.get("display_name")) != clave(s["nombre"])
        if s["nombre"] != p["display_name"]:
            # "hay correccion Y es la que esta puesta": sin el primer chequeo,
            # dos vacios se leen como "corregido a mano"
            if (p["id"], "nombre") in corr and corr[(p["id"], "nombre")] == p["display_name"]:
                respetadas.append((p, "nombre", p["display_name"], s["nombre"]))
            elif nombre_que_gana(p["display_name"], s["nombre"], via_alias) != p["display_name"]:
                nombres.append((p, p["display_name"], s["nombre"]))
        # LO QUE FALTA SE COMPLETA, LO QUE ESTA NO SE PISA
        #
        # La camada de egreso y la house de un exalumno son el dato que el
        # sheet trae y el padron no tiene (5.421 fichas sin house). Se llenan
        # solo si estan vacias: una house puesta a mano en la app no se toca,
        # igual que la sede.
        #
        # Lo que alguien toco a mano en la app tampoco se completa, aunque lo
        # haya dejado vacio a proposito (padron_cambios, campo "house" o
        # "camada").
        faltan = {}
        for campo, valor, corr_campo in (("house", s.get("house"), "house"),
                                         ("cohort", s.get("camada"), "camada")):
            if (p["id"], corr_campo) in corr:
                continue
            if campo == "cohort" and p.get("year_code"):
                # un alumno que hoy cursa no toma la camada de un exalumno con
                # su mismo nombre: la suya sale de su nivel (camada_ultimo_ano)
                continue
            if valor and not p.get(campo):
                faltan[campo] = valor
            elif valor and p.get(campo) and campo == "house" \
                    and not set(valor.split(" / ")) <= set(p["house"].split(" / ")):
                # house por house: antes el valor entero del sheet ("Stevenson /
                # Lockwood") se buscaba entre las partes de la ficha y toda
                # house doble salia distinta (1.478 falsas el 15/10)
                # la ficha ya tiene otra: no se pisa, se lista
                distintas.append((p, p["house"], valor))
        if faltan:
            completar.append((p, faltan))
        if campo_sede and s.get("sede") and s["sede"] != p.get("campus"):
            if (p["id"], "sede") in corr and corr[(p["id"], "sede")] == p.get("campus"):
                respetadas.append((p, "sede", p.get("campus"), s["sede"]))
            else:
                sedes.append((p, p.get("campus"), s["sede"]))
    print("\n== %s: %d personas en el sheet" % (nombre_hoja, len(gente)))
    print("   altas nuevas:          %d" % len(altas))
    print("   nombres distintos:     %d" % len(nombres))
    print("   sedes distintas:       %d" % len(sedes))
    print("   corregidas en la app:  %d  (el sheet no las pisa)" % len(respetadas))
    print("   ambiguas (2 fichas):   %d" % len(ambiguas))
    if completar:
        print("   fichas a completar:    %d  (%s)"
              % (len(completar), dict(Counter(c for _, f in completar for c in f))))
    if distintas:
        # la house de la ficha no es la del sheet: no se pisa, se muestra
        print("   house distinta a la del sheet (no se toca): %d" % len(distintas))
        for p, ahora, sheet in distintas:
            print("      house:  %-6s %-32s %s | sheet: %s"
                  % (p["id"], p["display_name"][:32], ahora, sheet))
    par = parecidas(altas, por_clave)
    print("   de esas altas, %d se parecen a alguien que YA esta (serian duplicados)"
          % len(par))
    for a, b, r in par[:10]:
        print("      parecida: %-32s ~ %-32s %.2f" % (a[:32], b[:32], r))
    # todas, no ocho: un cruce por nombre falla en silencio y esta es la lista
    # de los que no cruzaron
    for s in altas:
        print("      no cruza: %s%s" % (s["nombre"],
                                        "  (%s)" % s["year_code"] if s.get("year_code") else ""))
    for p, viejo, nuevo in nombres[:8]:
        print("      nombre: %-32s -> %s" % (viejo[:32], nuevo))
    for p, viejo, nuevo in sedes[:8]:
        print("      sede:   %-32s %s -> %s" % (p["display_name"][:32], viejo or "(vacia)", nuevo))
    for p, campo, valor, _ in respetadas[:5]:
        print("      queda:  %-32s %s = %s (corregido en la app)"
              % (p["display_name"][:32], campo, valor))
    if nuevos_alias:
        print("   nombres corregidos en el sheet que ya tenian alias: %d"
              % len(nuevos_alias))
    return {"altas": altas, "nombres": nombres, "sedes": sedes, "completar": completar,
            "respetadas": respetadas, "ambiguas": ambiguas, "por_clave": por_clave,
            "alias": nuevos_alias}


def aplicar(cli, res, kind, fuente, solo_completar=False):
    """Escribe lo medido: nombres, sedes y las altas CLARAS.

    Las altas que se parecen a alguien que ya esta no se crean (decision de
    Diego, 23/9/2026): "Agustina Cabllero" es Caballero mal tipeada y darla de
    alta seria el duplicado que se acaba de sacar del padron. Quedan listadas.

    Nada de esto se anota en padron_cambios: esa tabla es lo que la app le
    manda al sheet, y anotar aca lo que vino del sheet lo devolveria en
    circulos.
    """
    n_comp = 0
    for p, faltan in res.get("completar", []):
        # el filtro "is.null" es el "sin pisar" del lado de la base: si entre
        # la lectura y la escritura alguien la cargo, esta escritura no la toca
        cli.update("people", faltan, id="eq.%d" % p["id"],
                   **{c: "is.null" for c in faltan})
        n_comp += 1
    if solo_completar:
        # --solo-completar: llena lo vacio y nada mas. Para cargar un campo
        # nuevo del sheet sin arrastrar en la misma escritura nombres, sedes
        # ni altas que nadie reviso.
        print("   escrito: %d completadas (solo completar)" % n_comp)
        return set()
    n_nom = n_sede = n_alta = 0
    for p, viejo, nuevo in res["nombres"]:
        cli.update("people", {"display_name": nuevo}, id="eq.%d" % p["id"])
        n_nom += 1
    for p, viejo, nuevo in res["sedes"]:
        cli.update("people", {"campus": nuevo}, id="eq.%d" % p["id"])
        n_sede += 1
    # la escritura nueva del sheet queda como alias: la proxima lectura la
    # encuentra derecho, sin volver a pasar por el parecido
    for p, nom in res.get("alias", []):
        actuales = [a for a in (p.get("aliases") or []) if a]
        if nom in actuales or nom == p.get("display_name"):
            continue
        cli.update("people", {"aliases": actuales + [nom]}, id="eq.%d" % p["id"])

    pares = parecidas(res["altas"], res["por_clave"])
    dudosas = {a for a, _, _ in pares}
    # Quedan en padron_dudosas y no en un archivo suelto: es una pregunta
    # pendiente -"¿es la misma persona o son dos?"- y las preguntas del sistema
    # viven en la base, para poder contestarlas desde la app.
    if pares:
        ids = {b: None for _, b, _ in pares}
        for k, ps in res["por_clave"].items():
            for x in ps:
                if x["display_name"] in ids and ids[x["display_name"]] is None:
                    ids[x["display_name"]] = x["id"]
        filas = [{"nombre": a, "hoja": fuente, "parecida_id": ids.get(b),
                  "parecida_nombre": b, "puntaje": r} for a, b, r in pares]
        for i in range(0, len(filas), 200):
            cli.upsert("padron_dudosas", filas[i:i + 200], on_conflict="nombre")
    nuevas = []
    for x in res["altas"]:
        if x["nombre"] in dudosas:
            continue
        # todas las filas con las MISMAS claves: PostgREST rechaza un lote
        # donde una fila trae mail y otra no ("All object keys must match")
        nuevas.append({"display_name": x["nombre"], "norm_name": clave(x["nombre"]),
                       "kind": kind, "source": fuente, "campus": x.get("sede"),
                       "cohort": x.get("camada"), "year_code": x.get("year_code"),
                       "house": x.get("house"),
                       "email": (x.get("mail") or None),
                       "photo_url": (x.get("foto") or None)})

    # el mail tiene indice unico en people: si dos filas traen el mismo, entra
    # con mail una sola
    ya = {p.get("email", "").lower() for p in cli.select("people", select="email")
          if p.get("email")}
    vistos = set()
    for f in nuevas:
        m = (f.get("email") or "").lower()
        if not m:
            continue
        if m in vistos or m in ya:
            f["email"] = None
        else:
            vistos.add(m)

    for i in range(0, len(nuevas), 200):
        cli.upsert("people", nuevas[i:i + 200], on_conflict="norm_name,kind")
        n_alta += len(nuevas[i:i + 200])
    print("   escrito: %d nombres, %d sedes, %d completadas, %d altas "
          "(%d dudosas sin crear)" % (n_nom, n_sede, n_comp, n_alta, len(dudosas)))
    return dudosas


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--hoja", default="", help="staff | alumnos | alumni | no_egresados")
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--solo-completar", action="store_true",
                    help="con --aplicar: solo llena campos vacios (house, camada)")
    a = ap.parse_args()

    if not os.path.exists(SA_PATH):
        sys.exit("Falta el service account en %s" % SA_PATH)
    h = Hojas(SA_PATH)
    cli = sb.SB()
    extra = columnas_ne(cli)
    gente_db, por_clave, por_alias = padron(cli, extra)
    corr = corregidas(cli)
    print("Padron de hoy: %d fichas vivas.  Correcciones a mano: %d"
          % (len(gente_db), len(corr)))

    quiere = (a.hoja or "").lower()
    dudosas = []
    if quiere in ("", "base", "staff"):
        st = staff(h)
        print("\n(%s: %d personas; por estado: %s)"
              % (HOJA_STAFF, len(st), dict(Counter(x["estado"] or "sin estado" for x in st.values()))))
        for n in STAFF_CHOQUES:
            print("   misma clave que otra fila, nombre distinto (quedan separadas): %s" % n)
        res = comparar("Staff (%s)" % HOJA_STAFF, st, por_clave, corr, por_alias=por_alias)
        if a.aplicar:
            dudosas += sorted(aplicar(cli, res, "staff", "staff_sheet", a.solo_completar))
            # El Status de la hoja dice quien sigue y quien se fue, que hasta
            # hoy se adivinaba por ausencia en la planilla. ex_staff_forzado
            # -lo que Diego marco a mano- le gana igual.
            n_ex = 0
            for k, x in (st.items() if not a.solo_completar else []):
                if x["estado"] not in ("Staff actual", "Ex staff"):
                    continue
                cand = por_clave.get(clave(x["nombre"]), [])
                if len(cand) != 1:
                    continue
                p = cand[0]
                quiere_ex = x["estado"] == "Ex staff"
                if p.get("ex_staff") == quiere_ex:
                    continue
                cli.update("people", {"ex_staff": quiere_ex},
                           id="eq.%d" % p["id"], ex_staff_forzado="not.is.true")
                n_ex += 1
            print("   ex staff segun el Status de la hoja: %d fichas" % n_ex)
    hoja_alumnos = hoja_alumni = None
    if quiere in ("", "alumnos"):
        hoja_alumnos = alumnos(h)
        res = comparar("Alumnos actuales", hoja_alumnos, por_clave, corr, por_alias=por_alias)
        if a.aplicar:
            dudosas += sorted(aplicar(cli, res, "student", "planilla_alumnos", a.solo_completar))
    if quiere in ("", "alumni"):
        hoja_alumni = alumni(h)
        res = comparar("Alumni", hoja_alumni, por_clave, corr, por_alias=por_alias)
        if a.aplicar:
            dudosas += sorted(aplicar(cli, res, "student", "planilla_alumni", a.solo_completar))
    if quiere in ("", "no_egresados", "noegresados"):
        # las de arriba mandan: Alumnos actuales primero, despues Alumni
        superiores = {}
        for nombre_hoja, g in (("Alumni", hoja_alumni if hoja_alumni is not None else alumni(h)),
                               ("Alumnos actuales", hoja_alumnos if hoja_alumnos is not None
                                else alumnos(h))):
            for s in g.values():
                superiores[pegado(s["nombre"])] = (nombre_hoja, s)
        filas_ne = no_egresados(h)
        for c in (COL_ANIO_SALIDA, COL_ULTIMO_CURSO, "origen"):
            if c not in extra:
                print("   (people no tiene la columna %s: no se lee ni se escribe)" % c)
        res_ne = no_egresados_comparar(filas_ne, gente_db, por_clave, superiores, corr, extra)
        no_egresados_informe(res_ne, filas_ne)
        if a.aplicar and not a.solo_completar:
            dudosas += sorted(no_egresados_aplicar(cli, h, res_ne, por_clave, extra))
        elif a.aplicar:
            for p, faltan in res_ne["completar"]:
                cli.update("people", faltan, id="eq.%d" % p["id"],
                           **{c: "is.null" for c in faltan})

    # Staff con camada: al final, porque necesita Alumni y Total Archive
    # enteras. Si alguna de las dos no se pudo leer o vino vacia no se saca
    # nada: sin la hoja, todos parecerian sin respaldo.
    falla_staff = None
    if quiere in ("", "alumni", "staff"):
        alias_cruzados(gente_db)
        hoja_ani = hoja_alumni if hoja_alumni is not None else alumni(h)
        ta, ta_dobles = total_archive(cli)
        if not hoja_ani or not ta:
            print("\n== Staff con camada: no se mira (Alumni %s, Total Archive %s)"
                  % (len(hoja_ani or {}), "sin leer" if ta is None else len(ta)))
        else:
            res_st = staff_camadas(gente_db, hoja_ani, ta, ta_dobles, corr)
            staff_camadas_informe(res_st)
            if a.aplicar and not a.solo_completar:
                try:
                    staff_camadas_aplicar(cli, res_st, corr)
                except RuntimeError as e:
                    falla_staff = e

    if not a.aplicar:
        print("\nEnsayo: no se escribio nada. Agregar --aplicar.")
        return
    if a.solo_completar:
        # no se miraron las dudosas: el archivo de la corrida completa queda
        return
    ruta = os.path.join(HERE, "_padron_unico_dudosas.txt")
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write("\n".join(dudosas) + "\n")
    print("\nListo. Las %d dudosas quedaron en %s" % (len(dudosas), ruta))
    if falla_staff:
        # el resto de la vuelta ya escribio; el paso igual sale con error
        sys.exit(str(falla_staff))


if __name__ == "__main__":
    main()
