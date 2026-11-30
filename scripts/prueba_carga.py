"""Prueba de carga del prototipo (prueba de sistema: rendimiento).

Simula varios usuarios simultáneos que inician sesión y recorren las páginas
principales. Informa, por página, la cantidad de peticiones, los errores y los
tiempos de respuesta (promedio, p50, p95 y máximo).

Uso (con el servidor corriendo):
    python scripts/prueba_carga.py --usuario operador --clave "..." --usuarios 10 --rondas 5

Solo usa la biblioteca estándar de Python.
"""
import argparse
import http.cookiejar
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

PAGINAS = [
    '/panel/', '/panel/?periodo=365', '/envios/', '/viajes/', '/vehiculos/', '/conductores/',
    '/seguimiento/', '/reportes/', '/reportes/20/', '/api/envios/', '/api/kpis/',
]


def crear_sesion(base, usuario, clave):
    """Inicia sesión como lo haría el navegador (con token CSRF) y devuelve el opener."""
    galletas = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(galletas))
    pagina = opener.open(f'{base}/cuentas/login/').read().decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', pagina).group(1)
    datos = urllib.parse.urlencode({'csrfmiddlewaretoken': token, 'username': usuario, 'password': clave}).encode()
    peticion = urllib.request.Request(f'{base}/cuentas/login/', data=datos, headers={'Referer': f'{base}/cuentas/login/'})
    respuesta = opener.open(peticion)
    if '/panel/' not in respuesta.geturl():
        raise SystemExit('No se pudo iniciar sesión: revise el usuario y la clave.')
    return opener


def usuario_virtual(base, opener, rondas):
    resultados = []
    for _ in range(rondas):
        for pagina in PAGINAS:
            inicio = time.perf_counter()
            try:
                codigo = opener.open(f'{base}{pagina}', timeout=30).status
            except Exception:  # noqa: BLE001 - se cuenta como error
                codigo = 0
            resultados.append((pagina, codigo, (time.perf_counter() - inicio) * 1000))
    return resultados


def percentil(valores, p):
    valores = sorted(valores)
    return valores[min(len(valores) - 1, round(p / 100 * (len(valores) - 1)))]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    parser.add_argument('--usuario', required=True)
    parser.add_argument('--clave', required=True)
    parser.add_argument('--usuarios', type=int, default=10, help='usuarios simultáneos')
    parser.add_argument('--rondas', type=int, default=5, help='veces que cada usuario recorre las páginas')
    args = parser.parse_args()

    sesiones = [crear_sesion(args.base, args.usuario, args.clave) for _ in range(args.usuarios)]
    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.usuarios) as grupo:
        lotes = list(grupo.map(lambda s: usuario_virtual(args.base, s, args.rondas), sesiones))
    duracion = time.perf_counter() - inicio

    por_pagina = defaultdict(list)
    errores = defaultdict(int)
    for pagina, codigo, ms in (r for lote in lotes for r in lote):
        por_pagina[pagina].append(ms)
        if codigo != 200:
            errores[pagina] += 1

    total = sum(len(v) for v in por_pagina.values())
    print(f'Prueba de carga: {args.usuarios} usuarios simultáneos x {args.rondas} rondas '
          f'x {len(PAGINAS)} páginas = {total} peticiones en {duracion:.1f} s '
          f'({total / duracion:.1f} peticiones/s)\n')
    print(f'{"Página":<22}{"Pet.":>6}{"Err.":>6}{"Prom ms":>10}{"p50 ms":>9}{"p95 ms":>9}{"Máx ms":>9}')
    print('-' * 71)
    todos = []
    for pagina in PAGINAS:
        tiempos = por_pagina[pagina]
        todos += tiempos
        print(f'{pagina:<22}{len(tiempos):>6}{errores[pagina]:>6}{statistics.mean(tiempos):>10.0f}'
              f'{percentil(tiempos, 50):>9.0f}{percentil(tiempos, 95):>9.0f}{max(tiempos):>9.0f}')
    print('-' * 71)
    print(f'{"TOTAL":<22}{len(todos):>6}{sum(errores.values()):>6}{statistics.mean(todos):>10.0f}'
          f'{percentil(todos, 50):>9.0f}{percentil(todos, 95):>9.0f}{max(todos):>9.0f}')
    return 1 if sum(errores.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
