"""Vigila que cada fuente funcione y genera alertas (que la APK notifica) sólo cuando algo huele mal de verdad:

- Si en una barrida fallan casi todas las fuentes a la vez por red (timeout, handshake, DNS...), el problema es la
  conexión de la Pi, no las webs: un único aviso «sin conexión», y sólo si dura (2 barridas seguidas).
- Si falla una fuente concreta, aviso sólo cuando lleva 2 barridas seguidas fallando (un corte puntual se arregla
  solo con el reintento de 30 minutos).
- Si una fuente lleva 3 de los últimos 5 días laborables sin un solo anuncio de oposiciones, probablemente su web ha
  cambiado de formato.
- Si hay anuncios que llevan más de 3 días sin poder leerse.
Cuando una fuente vuelve a responder bien, sus avisos se marcan como resueltos y desaparecen.
"""
import datetime as dt
import logging
import re

log = logging.getLogger("oporadar")
NOMBRES = {"BOE": "el BOE", "BOC": "el BOC (Cantabria)", "BOCYL": "el BOCYL (Castilla y León)",
           "BOPA": "el BOPA (Asturias)", "BOPV": "el BOPV (País Vasco)"}
RED = re.compile(r"timed out|timeout|handshake|Temporary failure in name resolution|Name or service not known|"
                 r"Network is unreachable|Connection (refused|reset)|No route to host|getaddrinfo", re.I)
_seguidos = {}  # fuente -> nº de barridas seguidas con error (en memoria: el servicio corre de continuo)


def revisar(db, hoy=None, fallidas=(), ok=()):
    from .scan import FUENTES
    hoy = hoy or dt.date.today()
    nuevas = 0
    fallidas_fuentes = {}
    for f, err in fallidas:
        fallidas_fuentes.setdefault(f, err)
    bien = set(ok) - set(fallidas_fuentes)

    # 1) lo que ha ido bien: contador a cero y avisos resueltos
    for f in bien:
        _seguidos[f] = 0
        db.resolver_alertas(f, ("error",))
    if bien:
        db.resolver_alertas("RED", ("red",))

    # 2) ¿se ha caído la red de la Pi?
    por_red = [f for f, e in fallidas_fuentes.items() if RED.search(e or "")]
    sin_red = len(por_red) >= 3 and len(por_red) >= len(fallidas_fuentes) and not bien
    if sin_red:
        _seguidos["RED"] = _seguidos.get("RED", 0) + 1
        if _seguidos["RED"] >= 2 and db.add_alerta(
                f"RED:red:{hoy.isoformat()}", "RED",
                "La Raspberry no consigue conectarse a ningún boletín (sin internet o WiFi caído). Revisa su conexión; "
                "en cuanto vuelva, recuperará los días pendientes."):
            nuevas += 1
    else:
        _seguidos["RED"] = 0
        # 3) fallos de una fuente concreta
        for f, err in fallidas_fuentes.items():
            _seguidos[f] = _seguidos.get(f, 0) + 1
            if _seguidos[f] >= 2 and db.add_alerta(
                    f"{f}:error:{hoy.isoformat()}", f,
                    f"No consigo leer {NOMBRES.get(f, f)} desde hace varios intentos: {err[:140]}"):
                nuevas += 1

    # 4) fuentes que «funcionan» pero no traen nada (web cambiada) y anuncios que no se pueden leer
    for f in FUENTES:
        esc = db.escaneos_fuente(f, (hoy - dt.timedelta(days=10)).isoformat())
        if not esc:
            continue
        nombre = NOMBRES.get(f, f)
        laborables = [e for e in esc
                      if dt.date.fromisoformat(e["fecha"]).weekday() < 5
                      and (hoy - dt.date.fromisoformat(e["fecha"])).days >= 2 and e["ok"]][-5:]
        vacios = [e for e in laborables if not e["revisados"]]
        if len(laborables) >= 3 and len(vacios) >= 3:
            semana = hoy.isocalendar()
            if db.add_alerta(f"{f}:vacio:{semana[0]}-{semana[1]}", f,
                             f"{nombre[0].upper() + nombre[1:]} lleva {len(vacios)} días laborables sin anuncios de "
                             f"oposiciones. Probablemente ha cambiado su web: pásame data/debug/ para ajustarlo."):
                nuevas += 1
        elif laborables and laborables[-1]["revisados"]:
            db.resolver_alertas(f, ("vacio",))
        for e in esc:
            if (e.get("error") or "").startswith(tuple("0123456789")) and \
                    (hoy - dt.date.fromisoformat(e["fecha"])).days >= 3:
                if db.add_alerta(f"{f}:sinleer:{e['fecha']}", f,
                                 f"Hay anuncios de {nombre} del {e['fecha']} que no consigo leer desde hace días. "
                                 f"Revisa ese boletín a mano por si acaso."):
                    nuevas += 1
    if nuevas:
        log.warning("%d alerta(s) de funcionamiento nuevas", nuevas)
    return nuevas
