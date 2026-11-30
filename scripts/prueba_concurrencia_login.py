"""Prueba de fuerza bruta en paralelo contra el login (regresión del hallazgo H-04).

Envía muchos intentos fallidos SIMULTÁNEOS para un mismo usuario y verifica:
  1. que ninguna respuesta sea un error 500 (antes: "database is locked"), y
  2. que el bloqueo se active igual aunque los intentos lleguen en paralelo.

Uso (con el servidor corriendo):
    python scripts/prueba_concurrencia_login.py --intentos 40
"""
import argparse
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar


def intento(base, usuario, numero):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    pagina = opener.open(f'{base}/cuentas/login/').read().decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', pagina).group(1)
    datos = urllib.parse.urlencode({
        'csrfmiddlewaretoken': token, 'username': usuario, 'password': f'adivinanza-{numero}'}).encode()
    peticion = urllib.request.Request(f'{base}/cuentas/login/', data=datos,
                                      headers={'Referer': f'{base}/cuentas/login/'})
    try:
        respuesta = opener.open(peticion, timeout=60)
        cuerpo = respuesta.read().decode()
        return respuesta.status, 'bloqueada' in cuerpo
    except urllib.error.HTTPError as error:
        return error.code, False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    parser.add_argument('--usuario', default=f'fuerza.bruta.{int(time.time())}')
    parser.add_argument('--intentos', type=int, default=40)
    args = parser.parse_args()

    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.intentos) as grupo:
        resultados = list(grupo.map(lambda n: intento(args.base, args.usuario, n), range(args.intentos)))
    duracion = time.perf_counter() - inicio

    codigos = Counter(codigo for codigo, _ in resultados)
    bloqueadas = sum(1 for _, bloqueada in resultados if bloqueada)
    print(f'Usuario atacado: {args.usuario}')
    print(f'{args.intentos} intentos fallidos simultáneos en {duracion:.1f} s')
    print('Códigos HTTP:', ', '.join(f'{c} x {n}' for c, n in sorted(codigos.items())))
    print(f'Respuestas con la cuenta ya bloqueada: {bloqueadas}')
    errores = codigos.get(500, 0)
    print(f'Errores 500: {errores}  ->  {"Correcto" if errores == 0 else "FALLA"}')
    print(f'Bloqueo activado: {"sí" if bloqueadas else "no"}  ->  {"Correcto" if bloqueadas else "FALLA"}')
    return 0 if errores == 0 and bloqueadas else 1


if __name__ == '__main__':
    sys.exit(main())
