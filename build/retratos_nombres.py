# -*- coding: utf-8 -*-
"""
Lee el nombre que ya viene escrito en el archivo del retrato.

    python retratos_nombres.py --ensayo      # dice a quien identificaria
    python retratos_nombres.py --aplicar

DE QUE SE TRATA

Buena parte de los retratos de Quilmes traen el nombre en el propio archivo y
nadie lo habia leido: quedaron en la cola del juego para que alguien los mire
uno por uno, cuando la respuesta estaba en el nombre del archivo.

    MDF_4445.jpg Apellido Nombre.jpg       467 fotos de 2023
    APELLIDO DE APELLIDO,Nombre.jpg         73 fotos de 2024
    APELLIDO, Nombre Segundo.jpg            70 fotos de 2023
    Apellido, Nombre.jpg                    66 fotos de 2025
    Nombre Apellido.jpg                     54 fotos de 2026
    MDF_6792Apellido.jpg                   142 fotos de 2022, solo el apellido

Son cinco convenciones distintas y ninguna dice cual es el nombre y cual el
apellido. Da igual: no hace falta adivinarlo.

EL PADRON DESAMBIGUA

"Xxx Yyy" puede ser Yyy Xxx o Xxx Yyy. En vez de decidirlo con
una regla por año -que es lo fragil, porque el año que viene cambia- se
prueban todas las permutaciones contra las 4.652 personas del padron y se
acepta la que existe. Si existe una sola, es esa. Si existen dos, no se toca.

Por eso este script depende de haber cargado antes las planillas del colegio
(padron_cargar.py): sin las 2.455 personas de Quilmes no hay contra que
probar.

CUANDO NO ESCRIBE

  - si el nombre del archivo da mas de una persona posible (hermanos con el
    mismo apellido en el caso de "MDF_6792Apellido.jpg")
  - si la persona es de la otra sede
  - si el año de la foto cae fuera de su cursada, con un año de margen
  - si la foto ya tiene nombre, o si alguien ya rechazo ese nombre a mano
  - si lo que queda despues de limpiar no es un nombre sino el numero de la
    tanda: "Individuales-1", "PrepInd-100", "KinderInd-27"

EN CUALQUIER CARPETA, SOLO EL NOMBRE COMPLETO (3/12/2026)

Lo de arriba es para las carpetas de carnets. Pero el equipo tambien renombra
fotos de eventos con el nombre de quien sale ("Nombre Apellido.JPG" en un
Speech Day) para decir quien es, y eso no lo leia nadie: el script solo miraba
carpetas is_mugshot y solo fotos sin nadie. Medido el 3/12: 186 fotos
primarias cuyo archivo es exactamente el nombre de una sola persona del
padron y no la tenian; 172 fuera de carnets, 25 con otra persona ya puesta.

Decision de Diego (regla general): el nombre que una persona escribe en el
archivo se lee en cualquier carpeta, y el juez es quien carga. Asi que,
ademas de lo de carnets, cruce_exacto():

  - mira las fotos primarias de TODAS las carpetas (salvo noise) cuyo nombre
    no tiene digitos fuera de un " (n)" de copia: un archivo de camara o de
    tanda no es un nombre;
  - acepta solo el nombre COMPLETO, "Nombres Apellidos" o "Apellidos
    Nombres" (o igual sin espacios: el apostrofo esta escrito de dos
    maneras), de UNA
    SOLA persona del padron, con dos palabras o mas. Nada de apellidos solos,
    pedazos de nombre ni prefijos de camara: "Apellido.jpg" en un acto no es
    un retrato;
  - no mira sede ni el final de la cursada (un exalumno vuelve a los actos),
    pero si el principio: un alumno en una foto de antes de entrar al colegio
    es un homonimo, casi siempre el padre;
  - si la foto ya tiene a otra persona, la suma (photo_people admite varias)
    y anota el conflicto en caras_disputadas (quiso = 'archivo'): mientras
    la disputa este abierta esa cara no es referencia (faces.sin_disputas);
  - salvo que esa otra sea una ficha duplicada de la misma persona (nombre
    corto contra largo, apodo): ahi no suma, lista el par para Fusionar;
  - una carpeta con una decision 'cruce_archivo_carpeta:<id>' sin contestar
    o contestada 'afuera' no se cruza, con sus subcarpetas; con 'entra' si,
    y la primera corrida con --aplicar la marca ejecutada;
  - dentro de carnets, las fotos sin nadie siguen por el camino de arriba;
    el cruce exacto solo agrega las que ya tenian a otra persona.

Como cada vuelta mira el nombre actual de la foto, una foto renombrada en
Drive despues de indexada (el sync actualiza photos.name) entra igual que una
nueva, siempre que el paso corra (ver la firma 'retratos_nombres').
"""
import argparse
import os
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict

import sb

# Un año de margen: un retrato sacado en marzo puede quedar fechado el año
# anterior, y la cursada del padron es por año lectivo.
MARGEN = 1

# Prefijo de camara: MDF_4445, DSC_7192, IMG-2231. A veces con la extension
# pegada, porque el archivo se renombro agregando el nombre al final.
CAMARA = re.compile(r"^[A-Za-z]{2,4}[_\-]?\d{3,6}(\.\w{3,4})?[\s_\-]*")
# Numero de tanda al final: "Individuales-1", "PrepInd-100"
TANDA = re.compile(r"[\s_\-]*\d{1,4}$")
COPIA = re.compile(r"\s*\(\d+\)\s*$")
EXT = re.compile(r"\.(jpe?g|png|heic|heif|tiff?)$", re.I)
# Lo que queda cuando el archivo no trae nombre sino el rotulo de la sesion.
ROTULO = re.compile(r"^(prep|kinder|college|individuales?|ind|fotos?|grupal|"
                    r"grupales|es\d|k\d[gsc]?|p\d[abc]?|c\d|valete|alumnos?)$", re.I)


def sin_tildes(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "")
                   if unicodedata.category(c) != "Mn")


def clave(s):
    t = sin_tildes(s).lower()
    return " ".join("".join(c if c.isalnum() or c == " " else " " for c in t).split())


def separar_camello(t):
    """'ApellidoOtroNombre' -> 'Apellido Otro Nombre'.

    Solo si no hay ningun espacio: con espacios, el archivo ya viene separado
    y meterse a cortar por mayusculas rompe los 'De la Fuente'.
    """
    if " " in t or not re.search(r"[a-z][A-Z]", t):
        return t
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t)


def texto_del_archivo(nombre):
    """El trozo del nombre de archivo que deberia ser una persona, o None."""
    t = EXT.sub("", nombre or "")
    t = COPIA.sub("", t)
    t = CAMARA.sub("", t)
    t = t.replace("_", " ")
    # "APELLIDO, Nombre" y "APELLIDO,Nombre"
    if "," in t:
        izq, der = t.split(",", 1)
        t = "%s %s" % (der.strip(), izq.strip())
    t = TANDA.sub("", t)
    t = separar_camello(t.strip())
    t = " ".join(t.split())
    if not t or ROTULO.match(t) or not re.search(r"[A-Za-z]{2}", t):
        return None
    # Los digitos sueltos que quedan adelante -"2244ApellidoNombre"- no son nombre.
    t = re.sub(r"^\d+\s*", "", t)
    return t or None


def indexar(padron):
    """Del padron: por juego de palabras, por palabra suelta, y por apellido."""
    por_palabras = defaultdict(list)
    por_apellido = defaultdict(list)
    por_token = defaultdict(set)
    juegos = {}
    for p in padron:
        pal = clave(p.get("display_name")).split()
        if not pal:
            continue
        s = frozenset(pal)
        por_palabras[s].append(p)
        juegos[int(p["id"])] = (s, p)
        for a in pal:
            por_token[a].add(int(p["id"]))
        # El primer token es el nombre de pila; el resto, apellidos.
        for a in pal[1:]:
            por_apellido[a].append(p)
    return por_palabras, por_apellido, por_token, juegos


def por_subconjunto(pal, por_token, juegos):
    """Personas cuyo nombre es el del archivo con un apellido de mas o de menos.

    El archivo dice "Nombre Apellido" y el padron "Nombre Apellido
    Segundo", o al reves. Se pide que uno contenga al otro y que compartan al
    menos dos palabras: con una sola, "Nombre X" entraria en cualquiera con
    ese nombre de pila.

    No se mira el orden, que es justo lo que no se sabe: "Xxx Yyy" y
    "Yyy Xxx" son el mismo juego de palabras.
    """
    s = frozenset(pal)
    if len(s) < 2:
        return []
    posibles = set()
    for t in s:
        posibles |= por_token.get(t, set())
    out = []
    for pid in posibles:
        k, p = juegos[pid]
        if len(s & k) >= 2 and (s <= k or k <= s):
            out.append(p)
    return out


def titulo(s):
    """'Nombre Segundo APELLIDO OTRO' -> 'Nombre Segundo Apellido Otro'."""
    return " ".join(p if (len(p) > 1 and p[1:].islower()) else p.capitalize()
                    for p in (s or "").split())


# EL CRUCE EXACTO, EN CUALQUIER CARPETA (3/12/2026, ver arriba)
#
# Lo que la base ya filtra: nombres sin digitos, salvo un " (n)" de copia y la
# extension. Medido el 3/12: 8.264 primarias, y ninguna de las 2.194 cuyo
# archivo es el nombre de alguien queda afuera. Bajar las 523.000 primarias
# para mirar 8.000 es pagar de mas en cada vuelta.
SOLO_LETRAS = r"^[^0-9]+(\s?\([0-9]+\))?(\.[A-Za-z0-9]{2,5})?$"
# Como archivo_clave() en la base: sin extension y sin " (n)".
EXT_ARCHIVO = re.compile(r"\.[A-Za-z0-9]{2,5}$")
COPIA_ARCHIVO = re.compile(r"\s*\(\d+\)\s*$")


def clave_archivo(nombre):
    """El nombre del archivo como norm_name: igual que archivo_clave()."""
    t = EXT_ARCHIVO.sub("", nombre or "")
    t = COPIA_ARCHIVO.sub("", t)
    return clave(t)


def indexar_exacto(padron):
    """Del padron: el nombre completo en sus dos ordenes, con y sin espacios.

    Los dos ordenes son "Nombres Apellidos" y "Apellidos Nombres" ("Apellido,
    Nombre" incluido). Como no se sabe donde termina el nombre y empieza el
    apellido, se prueban todos los cortes: es rotar la lista de palabras, sin
    mezclarlas por dentro ("Xxx Yyy Zzz" y "Yyy Xxx Zzz" son dos personas). Ni
    una palabra de mas ni una de menos. Sin espacios, lo mismo, para el
    apostrofo escrito de dos maneras ("odwyer" / "o dwyer").
    """
    por_orden, por_pegado = defaultdict(set), defaultdict(set)
    for p in padron:
        k = p.get("norm_name") or clave(p.get("display_name"))
        pal = k.split()
        if len(pal) < 2:
            continue
        pid = int(p["id"])
        for i in range(len(pal)):
            rot = pal[i:] + pal[:i]
            por_orden[" ".join(rot)].add(pid)
            por_pegado["".join(rot)].add(pid)
    return por_orden, por_pegado


def personas_exactas(k, por_orden, por_pegado):
    """Los ids del padron cuyo nombre completo es exactamente k."""
    pal = k.split()
    if len(pal) < 2:
        return set()
    return por_orden.get(" ".join(pal), set()) | por_pegado.get("".join(pal), set())


# CARPETAS QUE DECIDE UNA PERSONA (3/12/2026, CONTRATO "Para decidir")
#
# Hay carpetas donde el archivo nombra a alguien pero la imagen puede no ser
# esa persona (un formulario, un comprobante). Eso no lo deduce un script: va
# a la tabla decisiones con clave 'cruce_archivo_carpeta:<folder_id>' y
# opciones 'entra' / 'afuera'. Mientras nadie conteste, la carpeta y sus
# subcarpetas quedan APAGADAS para el cruce exacto (fuera de carnets); con
# 'entra' se cruzan normal, con 'afuera' quedan afuera para siempre.
PREFIJO_DECISION = "cruce_archivo_carpeta:"
# Las que estaban sembradas cuando la tabla todavia no existia en la base: si
# no se puede leer decisiones, se apagan igual (ids, no nombres).
APAGADAS_SIN_TABLA = ("1Tz046prbLWJAI3KIZFaP27nmZNsC8XDY",
                      "1P-nQUgqs2epFo1J2KeGW1yrPJHOpjIwz")


def decisiones_de_carpeta(cli):
    """Las decisiones 'cruce_archivo_carpeta:*', o None si la tabla no se puede
    leer (todavia no aplicada). Una lista vacia es que no hay ninguna."""
    try:
        return cli.select("decisiones",
                          select="id,clave,respuesta,ejecutada_at",
                          clave="like.%s*" % PREFIJO_DECISION)
    except Exception as e:
        print("  OJO: no se pudo leer la tabla decisiones (%s). Se apagan igual "
              "las %d carpetas sembradas." % (str(e)[:120], len(APAGADAS_SIN_TABLA)),
              flush=True)
        return None


def carpetas_por_decision(fol, decisiones):
    """{folder_id: decision} para cada carpeta con decision y sus subcarpetas.

    decisiones None (tabla sin aplicar): las sembradas, como sin respuesta.
    """
    if decisiones is None:
        decisiones = [{"id": None, "clave": PREFIJO_DECISION + f, "respuesta": None,
                       "ejecutada_at": None} for f in APAGADAS_SIN_TABLA]
    hijos = defaultdict(list)
    for f in fol.values():
        if f.get("parent_id"):
            hijos[f["parent_id"]].append(f["id"])
    out = {}
    # Las raices primero y despues las subcarpetas: una decision propia de
    # una subcarpeta le gana a la de su madre.
    for d in decisiones:
        raiz = d["clave"][len(PREFIJO_DECISION):]
        pila, vistos = [raiz], set()
        while pila:
            x = pila.pop()
            if x in vistos:
                continue
            vistos.add(x)
            if x not in out or x == raiz:
                out[x] = d
            pila.extend(hijos.get(x, ()))
    for d in decisiones:
        out[d["clave"][len(PREFIJO_DECISION):]] = d
    return out


def ejecutar_decisiones(cli, decisiones, por_decision):
    """Marca como ejecutadas las decisiones respondidas que esta corrida
    cumplio (solo con --aplicar, despues de escribir). Un error no corta el
    paso: se avisa y la proxima vuelta lo vuelve a intentar."""
    hechas = 0
    for d in decisiones or []:
        if d.get("id") is None or not d.get("respuesta") or d.get("ejecutada_at"):
            continue
        n = por_decision.get(d["clave"], Counter())
        if d["respuesta"] == "entra":
            texto = ("Cruce por nombre de archivo: %d fotos cargadas en la carpeta "
                     "y sus subcarpetas." % n["cargadas"])
        else:
            texto = ("Carpeta fuera del cruce por nombre de archivo, para siempre: "
                     "%d fotos salteadas, no se cargo nada." % n["salteadas"])
        try:
            cli.rpc("decision_marcar_ejecutada", {"p_id": d["id"], "p_texto": texto})
            hechas += 1
            print("   decision %d (%s) ejecutada: %s" % (d["id"], d["respuesta"], texto))
        except Exception as e:
            print("  OJO: no se pudo marcar la decision %d (%s)" % (d["id"], str(e)[:120]),
                  flush=True)
    return hechas


def cruce_exacto(cli, fol, padron, rechazo, en_lote, decision_de=None):
    """Fotos de cualquier carpeta cuyo archivo es el nombre completo de una
    sola persona del padron y que todavia no la tienen.

    fol: {folder_id: folder} con TODAS las carpetas (las noise se saltean).
    en_lote: {(photo_id, person_id)} que el camino de carnets ya va a cargar.

    Devuelve (casos, motivos, sin_cruce). Cada caso es un dict con photo_id,
    person_id, folder_id, name, carnet (bool), otros (ids ya en la foto),
    otros_humanos (de esos, los cargados por una persona) y fuera_de_cursada /
    otra_sede (informativos: no frenan).
    """
    por_orden, por_pegado = indexar_exacto(padron)
    persona = {int(p["id"]): p for p in padron}

    fotos = cli.select("photos", select="id,folder_id,name,year",
                       is_primary="is.true", name="match." + SOLO_LETRAS)
    motivos, sin_cruce = Counter(), Counter()
    hits = []
    for f in fotos:
        d = fol.get(f.get("folder_id"))
        if not d or d.get("noise") is not None:
            continue
        k = clave_archivo(f.get("name"))
        if len(k.split()) < 2:
            continue
        ids = personas_exactas(k, por_orden, por_pegado)
        if not ids:
            # La lista de los que no cruzaron: fuera de carnets casi todos son
            # titulos de eventos ("Speech Day.jpg"), no personas. Se cuentan
            # por tipo de carpeta, sin nombres (logs publicos).
            sin_cruce["carnets" if d.get("is_mugshot") else "otras carpetas"] += 1
            continue
        if len(ids) > 1:
            motivos["mas de una persona con ese nombre completo"] += 1
            continue
        hits.append((f, d, next(iter(ids))))

    # Quien esta ya en cada foto: solo de las que cruzaron, de a lotes.
    en_foto = defaultdict(dict)
    ids_f = sorted({f["id"] for f, _, _ in hits})
    for i in range(0, len(ids_f), 150):
        for r in cli.select("photo_people", select="photo_id,person_id,source",
                            photo_id="in.(%s)" % ",".join('"%s"' % x for x in ids_f[i:i + 150])):
            en_foto[r["photo_id"]][int(r["person_id"])] = r.get("source") or ""

    humanas = ("game", "manual", "grupo", "filename", "mugshot_filename",
               "epigrafe", "epigrafe_cara")
    casos, duplicadas = [], set()
    por_decision = defaultdict(Counter)
    for f, d, pid in hits:
        ya = en_foto.get(f["id"], {})
        carnet = bool(d.get("is_mugshot"))
        if pid in ya:
            motivos["ya la tenia"] += 1
            continue
        if pid in rechazo.get(f["id"], ()):
            motivos["ya lo habian rechazado a mano"] += 1
            continue
        if (f["id"], pid) in en_lote:
            continue
        if carnet and not ya:
            # Un carnet sin nadie es del camino de siempre, con sus filtros
            # de sede y de cursada; el exacto no le pasa por encima.
            motivos["carnet sin nadie: lo decide el camino de carnets"] += 1
            continue
        p = persona[pid]
        anio = f.get("year") or d.get("year")
        if (anio and p.get("kind") == "student" and p.get("first_seen")
                and anio < p["first_seen"] - MARGEN):
            # Antes de entrar al colegio: es otra persona con el mismo nombre
            # (el padre, casi siempre). retratos_homonimos.py es el que mira
            # esos con la cara.
            motivos["foto de antes de su cursada: homonimo"] += 1
            continue
        otros = sorted(x for x in ya if x != pid)
        # LA OTRA FICHA DE LA MISMA PERSONA (medido el 3/12: 9 de los 12
        # conflictos con alguien cargado a mano). El archivo dice el nombre
        # corto o el apodo y la foto ya tiene la ficha con el nombre largo:
        # sumarla pondria dos veces a la misma persona. No se carga; el par
        # es de Fusionar (fichas duplicadas), no de una disputa.
        dup = [x for x in otros if misma_persona(p, persona.get(x))]
        if dup:
            motivos["la foto ya tiene otra ficha de esa persona (Fusionar)"] += 1
            duplicadas.add((min(pid, dup[0]), max(pid, dup[0])))
            continue
        dec = None if carnet else (decision_de or {}).get(f["folder_id"])
        if dec is not None:
            if dec.get("respuesta") != "entra":
                motivos["carpeta apagada por una decision (%s)"
                        % ("afuera" if dec.get("respuesta") else "sin contestar")] += 1
                por_decision[dec["clave"]]["salteadas"] += 1
                continue
            por_decision[dec["clave"]]["cargadas"] += 1
        casos.append({
            "photo_id": f["id"], "person_id": pid, "folder_id": f["folder_id"],
            "name": f.get("name"), "carnet": carnet, "otros": otros,
            "otros_humanos": [x for x in otros if ya[x] in humanas],
            "fuera_de_cursada": bool(anio and p.get("kind") == "student"
                                     and p.get("last_seen")
                                     and anio > p["last_seen"] + MARGEN),
            "otra_sede": bool(d.get("campus") and p.get("campus")
                              and p["campus"] not in (d["campus"], "Both")),
        })
    return casos, motivos, sin_cruce, sorted(duplicadas), por_decision


def misma_persona(a, b):
    """Dos fichas que son la misma persona escrita de otra manera.

    Las dos familias de duplicados que se conocen (ver padron_fusionar_pares):
    al que le faltan segundos nombres o apellidos -un nombre contiene al otro
    y comparten dos palabras o mas- y el del nombre de pila recortado -mismo
    apellido y mismas tres primeras letras del nombre, que es la identidad
    del padron de staff-.
    """
    if not a or not b:
        return False
    x = (a.get("norm_name") or clave(a.get("display_name"))).split()
    y = (b.get("norm_name") or clave(b.get("display_name"))).split()
    if len(x) < 2 or len(y) < 2:
        return False
    sx, sy = set(x), set(y)
    if len(sx & sy) >= 2 and (sx <= sy or sy <= sx):
        return True
    return x[-1] == y[-1] and x[0][:3] == y[0][:3]


def anotar_conflictos(cli, casos):
    """Las fotos donde el archivo nombra a alguien y ya habia otra persona.

    Se suma, no se saca a nadie (el juez es quien carga), y la pareja (foto,
    persona del archivo) queda en caras_disputadas con quiso = 'archivo':
    mientras este abierta esa cara no es referencia, y salud() la cuenta.
    ignore-duplicates: una disputa que ya estaba (rechazar/borrar) no se pisa.

    Si la base todavia no acepta 'archivo' (el check de quiso), se avisa y se
    sigue: las identificaciones ya quedaron escritas, y un aviso que no tapa
    nada es mejor que tirar el paso entero.
    """
    filas = [{"photo_id": c["photo_id"], "person_id": c["person_id"],
              "quiso": "archivo"} for c in casos if c["otros"]]
    if not filas:
        return 0
    try:
        cli.upsert("caras_disputadas", filas, on_conflict="photo_id,person_id",
                   ignorar=True)
        return len(filas)
    except Exception as e:
        print("  OJO: no se pudieron anotar %d conflictos en caras_disputadas "
              "(%s). Falta que la base acepte quiso = 'archivo'."
              % (len(filas), str(e)[:160]), flush=True)
        return 0


def en_actions():
    """En GitHub Actions el log es publico: ni un nombre, solo ids y conteos."""
    return os.environ.get("GITHUB_ACTIONS") == "true"


def anotar_nombres(cli, nuevos, fol):
    """Anota los nombres que el colegio escribio y que no estan en el padron.

    NO CREA PERSONAS, Y ANTES SI.

    La regla la fijo Diego: "no deberia crear personas, si traer foto + el
    nombre del archivo porque ahi esta la data importante, pero para buscar ese
    nombre y apellido en el padron. Si no esta, solo guardo foto y el nombre del
    archivo queda como referencia, no como persona".

    Tiene razon y es la direccion correcta del flujo. "nombre_apellido.jpg" sirve
    para encontrar a "Nombre Apellido - Quilmes - 2004" en el padron. Si ese
    nombre no esta en ninguna planilla, lo que hay es una foto sin identificar y
    un nombre anotado; convertirlo en alumno es dejar que una carpeta le agregue
    filas a la lista de quienes existen.

    El argumento viejo -"el nombre lo escribio el colegio en su propio archivo,
    asi que vale lo mismo que el de una planilla"- no es falso, pero no alcanza:
    una planilla es una lista CERRADA de personas y una carpeta es un monton de
    archivos, algunos de los cuales son personas. Por esa misma puerta entraron
    "Nini Supermercado" y "Junior Choir" desde el otro cargador.

    LO QUE SE GANA GUARDANDO EN VEZ DE CREAR

    Esta tabla es la pregunta al reves. "Padron sin foto" dice a quien le falta
    una foto; nombres_sin_ficha dice que fotos nombran a alguien que no esta en
    ninguna planilla, que casi siempre significa que a una planilla le falta una
    fila. Crear la ficha tapaba ese agujero y hacia desaparecer la senal.
    """
    filas = []
    for k, apariciones in sorted(nuevos.items()):
        txt, f = apariciones[0]
        d = fol[f["folder_id"]]
        anios = [x[1].get("year") or fol[x[1]["folder_id"]].get("year")
                 for x in apariciones]
        anios = [int(y) for y in anios if y]
        filas.append({
            "norm_name": k,
            "texto": titulo(txt),
            "apariciones": len(apariciones),
            "campus": d.get("campus"),
            "anio_min": min(anios) if anios else None,
            "anio_max": max(anios) if anios else None,
            "ejemplo": f["id"],
        })
    for j in range(0, len(filas), 200):
        cli.upsert("nombres_sin_ficha", filas[j:j + 200], on_conflict="norm_name")
    return len(filas)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--ensayo", action="store_true")
    ap.add_argument("--mirar", nargs="*", metavar="FOTO_ID",
                    help="dice si esas fotos entran en el cruce exacto")
    a = ap.parse_args()

    cli = sb.SB()
    todas = {f["id"]: f for f in cli.select(
        "folders", select="id,parent_id,title,campus,is_mugshot,year,noise")}
    fol = {k: f for k, f in todas.items()
           if f.get("is_mugshot") and f.get("noise") is None}
    publico = en_actions()
    ya = {r["photo_id"] for r in cli.select("photo_people", select="photo_id")}
    rechazo = defaultdict(set)
    for r in cli.select("photo_people_rejected", select="photo_id,person_id"):
        rechazo[r["photo_id"]].add(int(r["person_id"]))

    ids = list(fol)
    fotos = []
    for i in range(0, len(ids), 40):
        fotos += cli.select("photos", select="id,folder_id,name,year,is_group",
                            folder_id="in.(%s)" % ",".join(ids[i:i + 40]))
    pend = [f for f in fotos if f["id"] not in ya and not f.get("is_group")]
    print("Retratos sin nombre: %d" % len(pend))

    # Un rotulo de sesion se repite; una persona, no.
    #
    # "PrepInd-1", "PrepInd-2"... son 327 archivos que despues de sacarles el
    # numero quedan todos en "PrepInd". Ninguna lista de rotulos alcanza -cada
    # año el fotografo inventa uno nuevo- pero la repeticion los delata sola:
    # en una carpeta de retratos cada chico sale una vez.
    repetido = Counter()
    for f in pend:
        t = texto_del_archivo(f.get("name"))
        if t:
            repetido[(f["folder_id"], clave(t))] += 1

    # EL STAFF TAMBIEN, Y NO ESTABA.
    #
    # Esto miraba solo kind == "student". No hay ningun comentario que lo
    # justifique y la regla que si esta escrita -arriba, la de Diego- es otra
    # cosa: habla de no CREAR personas desde un nombre de archivo, no de
    # ignorar a la mitad del padron a la hora de buscarlo.
    #
    # Lo levanto Diego mirando una carpeta de ex staff donde cada archivo se
    # llama "Nombre Apellido.JPG": "por lo menos tendrian que venir ya
    # confirmados". Hoy no hay ninguna foto de staff esperando por esto -se
    # midio: 12 retratos sin dueno con nombre de persona en el archivo, los 12
    # de alumnos- pero la carpeta que esta cargando es justamente de staff, asi
    # que el agujero se abre en cuanto se indexe.
    padron = [p for p in cli.select(
        "people", select="id,display_name,norm_name,campus,first_seen,last_seen,kind")
        if p.get("kind") in ("student", "staff")]
    por_palabras, por_apellido, por_token, juegos = indexar(padron)
    print("Padron: %d (%d alumnos, %d staff)\n"
          % (len(padron),
             sum(1 for p in padron if p.get("kind") == "student"),
             sum(1 for p in padron if p.get("kind") == "staff")))

    filas, motivos, ejemplos = [], Counter(), []
    ambiguos = []
    nuevos = {}
    homonimos = []
    for f in pend:
        txt = texto_del_archivo(f.get("name"))
        if not txt:
            motivos["el archivo no trae nombre"] += 1
            continue
        pal = clave(txt).split()
        if not pal:
            motivos["el archivo no trae nombre"] += 1
            continue
        if repetido[(f["folder_id"], " ".join(pal))] > 2:
            motivos["el archivo no trae nombre"] += 1
            continue

        # Cualquier orden: el juego de palabras no distingue "Apellido Nombre"
        # de "Nombre Apellido", que es justo lo que no hace falta decidir.
        cand = list(por_palabras.get(frozenset(pal), []))
        como = "nombre completo"
        if not cand:
            cand = por_subconjunto(pal, por_token, juegos)
            como = "con un apellido de mas o de menos"
        if not cand and len(pal) == 1:
            cand = list(por_apellido.get(pal[0], []))
            como = "apellido solo"
        if not cand:
            motivos["el nombre no esta en el padron"] += 1
            if len(ejemplos) < 12:
                ejemplos.append((f.get("name"), txt))
            if len(pal) >= 2:
                nuevos.setdefault(" ".join(pal), []).append((txt, f))
            continue

        sede = fol[f["folder_id"]].get("campus")
        anio = f.get("year") or fol[f["folder_id"]].get("year")
        de_la_sede = [p for p in cand if not sede or not p.get("campus")
                      or p["campus"] == sede]
        cand = de_la_sede
        # La ventana de anios NO se le aplica al staff, y esto ya costo caro
        # una vez. En una ficha de staff first_seen/last_seen no son una
        # cursada: son el anio de la carpeta donde se leyo el nombre. Los de
        # "Staff Portraits 2018" figuran 2018..2018, asi que la ventana los
        # descarta de cualquier otro anio.
        #
        # Es exactamente el bug que encontro Diego preguntando por que no se
        # reconocio a un docente en la fiesta de 2025: 19 caras de
        # referencia y la ficha decia 2021..2021. Medido entonces, unos 120 de
        # los 546 del staff quedaban afuera de CADA anio del archivo.
        # faces_eventos.py ya esta arreglado; este script no lo estaba porque
        # no miraba staff en absoluto.
        #
        # Un alumno si tiene cursada de verdad y ahi la ventana es lo que evita
        # confundirlo con su propio padre.
        if anio:
            cand = [p for p in cand
                    if p.get("kind") == "staff"
                    or ((p.get("first_seen") is None or p["first_seen"] - MARGEN <= anio)
                        and (p.get("last_seen") is None or p["last_seen"] + MARGEN >= anio))]
        if not cand:
            # El nombre existe pero ninguno de esos pudo estar en la foto.
            #
            # En un colegio con historia el mismo nombre se repite entre padres
            # e hijos: hay un "Nombre Apellido" que se fue en 2003 y otro que
            # cursa en 2025. No es la misma ficha escrita de dos maneras, es
            # otra persona, asi que se da de alta en vez de descartar.
            #
            # No se dan de alta solos, y no por prudencia sino porque no se
            # puede: people tiene el nombre normalizado como clave unica, asi
            # que el alta pisaria la ficha del egresado en vez de crear otra.
            # Y algunos son dudosos de verdad: una alumna del padron
            # figura hasta 2020 y la foto es de 2025, que tanto puede ser la
            # hija como la planilla mal cargada. Se listan para mirar.
            if de_la_sede and anio and len(pal) >= 2:
                homonimos.append((txt, anio, [(p["display_name"], p.get("first_seen"),
                                               p.get("last_seen")) for p in de_la_sede[:2]]))
            else:
                motivos["esta en el padron pero de otra sede o de otros años"] += 1
            continue
        if len({p["id"] for p in cand}) > 1:
            motivos["mas de una persona posible"] += 1
            if len(ambiguos) < 8:
                ambiguos.append((txt, [p["display_name"] for p in cand[:4]]))
            continue

        p = cand[0]
        if int(p["id"]) in rechazo.get(f["id"], ()):
            motivos["ya lo habian rechazado a mano"] += 1
            continue
        filas.append({"photo_id": f["id"], "person_id": int(p["id"]),
                      "votes": 0, "source": "filename"})
        motivos[como] += 1

    print("Identificables por el nombre del archivo: %d\n" % len(filas))
    for k, v in motivos.most_common():
        print("   %-46s %d" % (k + ":", v))

    # Nombres de personas solo en la notebook: en GitHub el log es publico.
    if ambiguos and not publico:
        print("\nAmbiguos, no se tocan:")
        for t, ns in ambiguos:
            print("   %-26s -> %s" % (t[:26], ", ".join(ns)))
    if ejemplos and not publico:
        print("\nCon nombre pero fuera del padron (los primeros):")
        for n, t in ejemplos:
            print("   %-44s -> %s" % (n[:44], t))

    if homonimos:
        print()
        print("Mismo nombre que alguien que ya se fue: %d" % len(homonimos))
        print("  (hay que mirarlos: o es el hijo, o la planilla tiene mal el ultimo año)")
        if not publico:
            for t, y, quienes in homonimos:
                print("   %-30s foto de %s   padron: %s" % (t[:30], y, quienes))
    print()
    print("Nombres escritos por el colegio sin ficha en el padron: %d" % len(nuevos))

    # ── el nombre completo, en cualquier carpeta ────────────────────────
    en_lote = {(r["photo_id"], r["person_id"]) for r in filas}
    decisiones = decisiones_de_carpeta(cli)
    decision_de = carpetas_por_decision(todas, decisiones)
    casos, mot_ex, sin_cruce, duplicadas, por_decision = cruce_exacto(
        cli, todas, padron, rechazo, en_lote, decision_de)
    fuera = [c for c in casos if not c["carnet"]]
    dentro = [c for c in casos if c["carnet"]]
    conflicto = [c for c in casos if c["otros"]]
    print("\nNombre completo en el archivo, cualquier carpeta: %d fotos" % len(casos))
    print("   fuera de carnets                               %d" % len(fuera))
    print("   en carnets, que ya tenian a otra persona       %d" % len(dentro))
    print("   con otra persona en la foto (se suma, disputa) %d" % len(conflicto))
    print("      de esas, con otra persona cargada a mano    %d"
          % sum(1 for c in conflicto if c["otros_humanos"]))
    print("   (informativo) despues de su cursada            %d"
          % sum(1 for c in casos if c["fuera_de_cursada"]))
    print("   (informativo) de otra sede                     %d"
          % sum(1 for c in casos if c["otra_sede"]))
    for k, v in mot_ex.most_common():
        print("   no se carga: %-38s %d" % (k, v))
    print("   archivos sin digitos que no son nadie del padron: %s"
          % ", ".join("%s %d" % kv for kv in sorted(sin_cruce.items())))
    print("   carpetas con decision (cruce_archivo_carpeta): %d decisiones, %d carpetas "
          "con sus subcarpetas%s"
          % (len({d["clave"] for d in decision_de.values()}), len(decision_de),
             "" if decisiones is not None else " (tabla sin aplicar: las sembradas)"))
    for k, n in sorted(por_decision.items()):
        print("      %s  cargadas %d  salteadas %d" % (k, n["cargadas"], n["salteadas"]))
    if duplicadas:
        print("   pares de fichas de la misma persona (para Fusionar): %d" % len(duplicadas))
        print("      " + "  ".join("%d-%d" % par for par in duplicadas))
    # Muchas fotos de la misma persona en una carpeta es lo que haria un
    # titulo de evento que coincide con un nombre: se muestran para mirar.
    por_carpeta = Counter((c["folder_id"], c["person_id"]) for c in fuera)
    muchas = [(k, n) for k, n in por_carpeta.most_common() if n >= 3]
    if muchas:
        print("   carpetas con 3 o mas fotos de la misma persona (mirar):")
        for (fid, pid), n in muchas[:10]:
            print("      carpeta %s  ficha %d  fotos %d" % (fid, pid, n))
    for fid in a.mirar or []:
        hay = [c for c in casos if c["photo_id"] == fid]
        print("   foto %s: %s" % (fid, ("ficha %d, otros %s" % (hay[0]["person_id"], hay[0]["otros"]))
                                   if hay else "no entra"))
    filas += [{"photo_id": c["photo_id"], "person_id": c["person_id"],
               "votes": 0, "source": "filename"} for c in casos]

    if not a.aplicar:
        print("\nEnsayo: no se escribio nada. Agregar --aplicar para escribir.")
        return
    # Los nombres que no estan en el padron se ANOTAN, no se dan de alta.
    # Ya no hay un --crear: no es una opcion que convenga tener a mano.
    if nuevos:
        n = anotar_nombres(cli, nuevos, fol)
        print("Anotados %d nombres leidos que no estan en ninguna planilla." % n)
        print("Las fotos quedan sin identificar, que es lo que son.")
    # ignore-duplicates: un par que ya estaba (de una persona o de otro paso)
    # no cambia de source.
    for j in range(0, len(filas), 200):
        cli.upsert("photo_people", filas[j:j + 200], on_conflict="photo_id,person_id",
                   ignorar=True)
    print("\nEscritas %d identificaciones con source = filename" % len(filas))
    n = anotar_conflictos(cli, casos)
    print("Conflictos anotados en caras_disputadas (quiso = 'archivo'): %d" % n)
    n = ejecutar_decisiones(cli, decisiones, por_decision)
    print("Decisiones de carpeta marcadas como ejecutadas: %d" % n)
    print("Para revertir esta tanda:")
    print("  delete from photo_people where source = 'filename';")
    print("  delete from caras_disputadas where quiso = 'archivo';")


if __name__ == "__main__":
    main()
