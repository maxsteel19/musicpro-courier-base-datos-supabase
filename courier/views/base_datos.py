"""Módulo "Base de datos": explorar y modificar las tablas desde la propia web.

Solo para administradores. Muestra el motor y las tablas reales de la base
(Supabase/PostgreSQL, MySQL o SQLite), sus columnas y registros, y permite
agregar, editar, eliminar y exportar registros sin usar herramientas externas.

Seguridad:
- ``@administrador_requerido`` en todas las vistas (el intento de un operador
  queda en la bitácora).
- Las altas y modificaciones usan los MISMOS formularios validados de los
  mantenedores (caracteres peligrosos, tipos, reglas de negocio).
- Las tablas de seguridad (usuarios, perfiles, bloqueos y bitácora) son de
  solo lectura: nadie puede borrar su propio rastro (Ley 21.459).
- Nunca se muestra el hash de las contraseñas ni la contraseña de la base.
- El CSV exportado neutraliza fórmulas (=, +, -, @) para evitar la inyección
  de fórmulas al abrirlo en Excel.
"""
import csv
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db import connection, models
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from ..auditoria import registrar
from ..cifrado import CampoCifrado
from ..decorators import administrador_requerido
from ..entradas import (
    DatosConductor, DatosEnvio, DatosIncidencia, DatosNotificacion, DatosPaquete,
    DatosSucursal, DatosTipoVehiculo, DatosVehiculo, DatosViaje,
)
from ..models import (
    BloqueoAcceso, Conductor, Envio, Incidencia, Notificacion, Paquete, PerfilUsuario,
    RegistroAuditoria, Sucursal, TipoVehiculo, Vehiculo, Viaje,
)
from .utils import eliminar_crud, formulario_crud, paginar, parametros_sin_pagina

__all__ = ['bd_indice', 'bd_tabla', 'bd_crear', 'bd_editar', 'bd_eliminar', 'bd_exportar']

POR_PAGINA = 25


@dataclass
class Tabla:
    modelo: type
    grupo: str
    formulario: type = None          # None = solo lectura
    excluir: tuple = ()               # columnas que nunca se muestran
    nota: str = ''
    asignar_usuario: str = ''         # campo que se llena con el usuario de la sesión al crear
    campos: list = field(default_factory=list)

    @property
    def nombre(self):
        return self.modelo._meta.db_table

    @property
    def editable(self):
        return self.formulario is not None

    @property
    def titulo(self):
        return self.modelo._meta.verbose_name_plural.capitalize()


def _registro_de_tablas():
    Usuario = get_user_model()
    tablas = [
        Tabla(Sucursal, 'Courier', DatosSucursal),
        Tabla(Paquete, 'Courier', DatosPaquete),
        Tabla(Envio, 'Courier', DatosEnvio, asignar_usuario='creado_por'),
        Tabla(Incidencia, 'Courier', DatosIncidencia, asignar_usuario='reportada_por'),
        Tabla(Notificacion, 'Courier', DatosNotificacion),
        Tabla(TipoVehiculo, 'Transporte', DatosTipoVehiculo),
        Tabla(Vehiculo, 'Transporte', DatosVehiculo),
        Tabla(Conductor, 'Transporte', DatosConductor, excluir=('rut_huella',),
              nota='El RUT y el teléfono se guardan cifrados en la base; aquí se muestran descifrados.'),
        Tabla(Viaje, 'Transporte', DatosViaje),
        Tabla(Usuario, 'Seguridad', excluir=('password',),
              nota='Solo lectura. Los usuarios se gestionan en el módulo Usuarios (política de contraseñas y roles).'),
        Tabla(PerfilUsuario, 'Seguridad', nota='Solo lectura: aceptación del acuerdo de datos y claves temporales.'),
        Tabla(BloqueoAcceso, 'Seguridad', nota='Solo lectura. Para desbloquear una cuenta use el módulo Usuarios.'),
        Tabla(RegistroAuditoria, 'Seguridad',
              nota='Solo lectura: la bitácora no se puede modificar ni eliminar (Ley 21.459).'),
    ]
    return {t.nombre: t for t in tablas}


def _tabla(nombre):
    tabla = _registro_de_tablas().get(nombre)
    if tabla is None:
        raise Http404('La tabla no existe o no está disponible en este módulo.')
    return tabla


def _columnas(tabla):
    """Columnas reales de la tabla (sin las excluidas)."""
    return [f for f in tabla.modelo._meta.concrete_fields if f.name not in tabla.excluir]


def _tipo_columna(campo):
    tipo = campo.db_type(connection) or campo.get_internal_type()
    return tipo.split('(')[0] if len(tipo) > 30 else tipo


def _info_motor():
    """Motor, versión, base y servidor (sin credenciales)."""
    ajustes = connection.settings_dict
    info = {
        'vendor': connection.vendor,
        'motor': {'postgresql': 'PostgreSQL', 'mysql': 'MySQL / MariaDB', 'sqlite': 'SQLite'}.get(
            connection.vendor, connection.vendor),
        'base': str(ajustes.get('NAME', '')),
        'servidor': ajustes.get('HOST') or 'local (archivo)',
        'version': '',
        'tamano': '',
        'proveedor': 'Supabase' if 'supabase' in (ajustes.get('HOST') or '') else '',
        'cifrada': ajustes.get('OPTIONS', {}).get('sslmode') in ('require', 'verify-ca', 'verify-full'),
    }
    with connection.cursor() as cursor:
        if connection.vendor == 'postgresql':
            cursor.execute('SHOW server_version')
            info['version'] = cursor.fetchone()[0]
            cursor.execute('SELECT pg_size_pretty(pg_database_size(current_database()))')
            info['tamano'] = cursor.fetchone()[0]
        elif connection.vendor == 'mysql':
            cursor.execute('SELECT VERSION()')
            info['version'] = cursor.fetchone()[0]
        else:
            cursor.execute('SELECT sqlite_version()')
            info['version'] = cursor.fetchone()[0]
            info['base'] = info['base'].rsplit('\\', 1)[-1].rsplit('/', 1)[-1]
    return info


@administrador_requerido
def bd_indice(request):
    tablas = []
    for tabla in _registro_de_tablas().values():
        tablas.append({
            'tabla': tabla,
            'filas': tabla.modelo.objects.count(),
            'columnas': len(_columnas(tabla)),
        })
    return render(request, 'courier/base_datos/indice.html', {
        'titulo': 'Base de datos',
        'motor': _info_motor(),
        'tablas': tablas,
        'total_filas': sum(t['filas'] for t in tablas),
    })


def _registros(request, tabla):
    """Queryset de la tabla con búsqueda y orden (solo por columnas conocidas)."""
    columnas = _columnas(tabla)
    queryset = tabla.modelo.objects.all()
    relaciones = [c.name for c in columnas if c.is_relation]
    if relaciones:
        queryset = queryset.select_related(*relaciones)

    q = request.GET.get('q', '').strip()[:100]
    if q:
        filtro = Q()
        for c in columnas:
            if isinstance(c, (models.CharField, models.TextField)) and not isinstance(c, CampoCifrado):
                filtro |= Q(**{f'{c.name}__icontains': q})
        if q.isdigit():
            filtro |= Q(pk=int(q))
        queryset = queryset.filter(filtro)

    nombres = {c.name for c in columnas}
    orden = request.GET.get('orden', '')
    if orden.lstrip('-') not in nombres:
        orden = '-pk'
    return queryset.order_by(orden), q, orden


def _valor(objeto, campo):
    valor = getattr(objeto, campo.name)
    if valor is None:
        return None
    if campo.is_relation:
        return f'{getattr(objeto, campo.attname)} · {valor}'
    if campo.choices:
        return getattr(objeto, f'get_{campo.name}_display')()
    if hasattr(valor, 'tzinfo') and valor.tzinfo is not None:
        return timezone.localtime(valor).strftime('%d-%m-%Y %H:%M')
    return valor


@administrador_requerido
def bd_tabla(request, nombre):
    tabla = _tabla(nombre)
    columnas = _columnas(tabla)
    queryset, q, orden = _registros(request, tabla)
    pagina = paginar(request, queryset, POR_PAGINA)
    filas = [{'pk': obj.pk, 'valores': [_valor(obj, c) for c in columnas]} for obj in pagina]
    estructura = [{
        'columna': c.column,
        'tipo': _tipo_columna(c),
        'nulo': c.null,
        'clave': 'PK' if c.primary_key else ('FK → ' + c.related_model._meta.db_table if c.is_relation
                                              else ('Única' if c.unique else '')),
        'cifrada': isinstance(c, CampoCifrado),
    } for c in columnas]
    return render(request, 'courier/base_datos/tabla.html', {
        'titulo': f'Base de datos · {tabla.nombre}',
        'tabla': tabla,
        'columnas': columnas,
        'estructura': estructura,
        'filas': filas,
        'pagina': pagina,
        'q': q,
        'orden': orden,
        'params': parametros_sin_pagina(request),
        'vista': 'estructura' if request.GET.get('vista') == 'estructura' else 'datos',
    })


def _url_tabla(tabla):
    return reverse('courier:bd_tabla', args=[tabla.nombre])


def _formulario(request, tabla, instancia=None):
    if not tabla.editable:
        raise Http404('Esta tabla es de solo lectura.')

    def asignar(objeto):
        if tabla.asignar_usuario and getattr(objeto, f'{tabla.asignar_usuario}_id') is None:
            setattr(objeto, tabla.asignar_usuario, request.user)

    url = _url_tabla(tabla)
    return formulario_crud(
        request, form_class=tabla.formulario, url_lista=url, instancia=instancia, icono='fa-database',
        titulo=f'{"Editar" if instancia else "Nuevo"} registro en {tabla.nombre}',
        antes_de_guardar=None if instancia else asignar, extra={'url_volver_href': url},
    )


@administrador_requerido
@require_http_methods(['GET', 'POST'])
def bd_crear(request, nombre):
    return _formulario(request, _tabla(nombre))


@administrador_requerido
@require_http_methods(['GET', 'POST'])
def bd_editar(request, nombre, pk):
    tabla = _tabla(nombre)
    return _formulario(request, tabla, get_object_or_404(tabla.modelo, pk=pk))


@administrador_requerido
@require_http_methods(['GET', 'POST'])
def bd_eliminar(request, nombre, pk):
    tabla = _tabla(nombre)
    if not tabla.editable:
        raise Http404('Esta tabla es de solo lectura.')
    url = _url_tabla(tabla)
    return eliminar_crud(request, instancia=get_object_or_404(tabla.modelo, pk=pk), url_lista=url,
                         titulo=f'Eliminar registro de {tabla.nombre}', extra={'url_volver_href': url})


def _celda_csv(valor):
    """Evita la inyección de fórmulas al abrir el CSV en Excel (OWASP: CSV Injection)."""
    texto = '' if valor is None else str(valor)
    return "'" + texto if texto[:1] in ('=', '+', '-', '@', '\t', '\r') else texto


@administrador_requerido
def bd_exportar(request, nombre):
    tabla = _tabla(nombre)
    columnas = _columnas(tabla)
    queryset, q, _ = _registros(request, tabla)
    respuesta = HttpResponse(content_type='text/csv; charset=utf-8')
    fecha = timezone.localtime().strftime('%Y%m%d_%H%M')
    respuesta['Content-Disposition'] = f'attachment; filename="{tabla.nombre}_{fecha}.csv"'
    respuesta.write('﻿')  # BOM: Excel abre bien las tildes
    escritor = csv.writer(respuesta, delimiter=';')
    escritor.writerow([c.column for c in columnas])
    total = 0
    for objeto in queryset.iterator(chunk_size=500):
        escritor.writerow([_celda_csv(_valor(objeto, c)) for c in columnas])
        total += 1
    registrar(request, 'exportar', modelo=tabla.modelo._meta.verbose_name,
              descripcion=f'Exportó {total} registro(s) de {tabla.nombre} a CSV'
                          + (f' (filtro "{q}").' if q else '.'))
    return respuesta
