"""Pruebas de integración: interacción entre componentes, APIs, correo y base de datos.

A diferencia de las pruebas unitarias, aquí se ejercitan varias capas juntas
(URL → vista → formulario → ORM → base de datos → bitácora) y los servicios
externos del sistema (API JSON, correo y la base de datos en Supabase).
"""
import io
import unittest
from decimal import Decimal

from django.core import mail
from django.core.mail import EmailMessage, get_connection
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.urls import reverse

from courier.models import Conductor, Envio, Paquete, RegistroAuditoria, Sucursal
from courier.views.panel import API_MAXIMO_POR_PAGINA, API_POR_PAGINA

from .base import CLAVE, PruebaBase


class ApiJsonTests(PruebaBase):
    """Los endpoints JSON que consumen otros sistemas (o el propio panel)."""

    def setUp(self):
        self.iniciar_sesion()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        paquetes = Paquete.objects.bulk_create([
            Paquete(codigo=f'PKG-API-{i}', descripcion='Pedal', peso=Decimal('1'), volumen=Decimal('0.01'),
                    valor_declarado=Decimal('1000'))
            for i in range(130)
        ])
        Envio.objects.bulk_create([
            Envio(numero_envio=f'ENV-API-{i:03d}', sucursal_origen=cls.santiago, sucursal_destino=cls.valpo,
                  paquete=paquete)
            for i, paquete in enumerate(paquetes)
        ])

    def test_envios_responde_json_con_los_campos_esperados(self):
        respuesta = self.client.get(reverse('courier:api_envios'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/json')
        datos = respuesta.json()
        self.assertEqual(set(datos), {'envios', 'pagina', 'paginas', 'por_pagina', 'total'})
        self.assertEqual(set(datos['envios'][0]), {
            'id', 'numero_envio', 'estado', 'prioridad', 'conductor', 'patente_vehiculo', 'progreso',
            'sucursal_origen', 'sucursal_destino', 'paquete', 'fecha_entrega_estimada'})

    def test_envios_esta_paginado(self):
        datos = self.client.get(reverse('courier:api_envios')).json()
        self.assertEqual(datos['total'], Envio.objects.count())
        self.assertEqual(len(datos['envios']), API_POR_PAGINA)
        self.assertEqual(datos['paginas'], -(-datos['total'] // API_POR_PAGINA))

    def test_no_se_pueden_pedir_mas_registros_que_el_maximo(self):
        datos = self.client.get(reverse('courier:api_envios'), {'por_pagina': 100000}).json()
        self.assertEqual(datos['por_pagina'], API_MAXIMO_POR_PAGINA)
        self.assertEqual(len(datos['envios']), API_MAXIMO_POR_PAGINA)

    def test_parametros_invalidos_no_producen_error(self):
        for parametros in ({'pagina': 'abc'}, {'pagina': '-5'}, {'pagina': '99999'},
                           {'por_pagina': 'x'}, {'por_pagina': '0'}):
            with self.subTest(parametros=parametros):
                self.assertEqual(self.client.get(reverse('courier:api_envios'), parametros).status_code, 200)

    def test_las_paginas_no_repiten_envios(self):
        vistos = set()
        datos = self.client.get(reverse('courier:api_envios')).json()
        for numero in range(1, datos['paginas'] + 1):
            pagina = self.client.get(reverse('courier:api_envios'), {'pagina': numero}).json()
            ids = {e['id'] for e in pagina['envios']}
            self.assertFalse(vistos & ids)
            vistos |= ids
        self.assertEqual(len(vistos), Envio.objects.count())

    def test_kpis_coinciden_con_la_base_de_datos(self):
        kpis = self.client.get(reverse('courier:api_kpis')).json()['kpis']
        self.assertEqual(kpis['envios']['total'], Envio.objects.count())
        self.assertEqual(kpis['sucursales_activas'], Sucursal.objects.filter(activa=True).count())
        self.assertEqual(kpis['conductores_activos'], Conductor.objects.filter(activo=True).count())
        self.assertIsInstance(kpis['valor_declarado_total'], float)

    def test_sucursales_no_exponen_datos_de_contacto(self):
        sucursales = self.client.get(reverse('courier:api_sucursales')).json()['sucursales']
        self.assertEqual(len(sucursales), Sucursal.objects.count())
        self.assertNotIn('email', sucursales[0])
        self.assertNotIn('telefono', sucursales[0])

    def test_sin_sesion_la_api_no_entrega_datos(self):
        self.client.logout()
        for nombre in ('api_envios', 'api_sucursales', 'api_kpis'):
            with self.subTest(api=nombre):
                respuesta = self.client.get(reverse(f'courier:{nombre}'))
                self.assertEqual(respuesta.status_code, 302)
                self.assertNotIn(b'ENV-', respuesta.content)


class CorreoTests(PruebaBase):
    """El correo es el servicio externo que usa la recuperación de contraseña."""

    def test_backend_de_desarrollo_imprime_el_texto_legible(self):
        salida = io.StringIO()
        conexion = get_connection('courier.correo.ConsolaLegibleEmailBackend', stream=salida)
        conexion.send_messages([EmailMessage(
            'Recuperación de contraseña', 'Enlace: https://musicpro.cl/cuentas/recuperar/abc/def/',
            'no-responder@musicpro.cl', ['ana@musicpro.cl'])])
        texto = salida.getvalue()
        self.assertIn('Asunto: Recuperación de contraseña', texto)  # sin =C3=B3
        self.assertIn('https://musicpro.cl/cuentas/recuperar/abc/def/', texto)  # enlace completo
        self.assertIn('Para: ana@musicpro.cl', texto)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_recuperacion_envia_un_solo_correo_al_destinatario(self):
        self.client.post(reverse('password_reset'), {'email': 'op@musicpro.cl'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['op@musicpro.cl'])
        self.assertNotIn(CLAVE, mail.outbox[0].body)  # nunca se envía la contraseña


class BaseDeDatosTests(PruebaBase):
    """Reglas que hace cumplir el motor de base de datos, no solo Django."""

    def test_numero_de_envio_unico_a_nivel_de_base(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Envio.objects.create(numero_envio='ENV-T-1', sucursal_origen=self.santiago,
                                 sucursal_destino=self.valpo, paquete=self.paquete)

    def test_operacion_fallida_no_deja_datos_a_medias(self):
        antes = Paquete.objects.count()
        try:
            with transaction.atomic():
                Paquete.objects.create(codigo='PKG-ATOM', descripcion='Bajo', peso=1, volumen=1,
                                       valor_declarado=1)
                Envio.objects.create(numero_envio='ENV-T-1', sucursal_origen=self.santiago,
                                     sucursal_destino=self.valpo, paquete=self.paquete)
        except IntegrityError:
            pass
        self.assertEqual(Paquete.objects.count(), antes)

    def test_rut_no_queda_en_claro_en_la_tabla(self):
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT rut FROM {Conductor._meta.db_table} WHERE id = %s', [self.conductor.pk])
            valor_guardado = cursor.fetchone()[0]
        self.assertNotIn('12.345.678', valor_guardado)
        self.assertNotIn('12345678', valor_guardado)

    def test_crear_desde_la_interfaz_llega_a_la_base_y_a_la_bitacora(self):
        self.iniciar_sesion()
        self.client.post(reverse('courier:sucursal_crear'), {
            'nombre': 'Sucursal Integración', 'direccion': 'Calle 9', 'ciudad': 'Chillán', 'telefono': '1',
            'email': 'chillan@musicpro.cl', 'latitud': '0', 'longitud': '0', 'activa': 'on'},
            REMOTE_ADDR='10.0.0.7')
        sucursal = Sucursal.objects.get(nombre='Sucursal Integración')
        registro = RegistroAuditoria.objects.get(accion='crear', objeto_id=str(sucursal.pk))
        self.assertEqual(registro.usuario, self.operador)
        self.assertEqual(registro.ip, '10.0.0.7')

    @unittest.skipUnless(connection.vendor == 'postgresql', 'Solo aplica a PostgreSQL (Supabase).')
    def test_supabase_todas_las_tablas_tienen_rls(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND NOT rowsecurity")
            sin_rls = [fila[0] for fila in cursor.fetchall()]
        self.assertEqual(sin_rls, [])

    @unittest.skipUnless(connection.vendor == 'postgresql', 'Solo aplica a PostgreSQL (Supabase).')
    def test_supabase_la_api_publica_no_tiene_permisos(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM information_schema.role_table_grants "
                "WHERE table_schema = 'public' AND grantee IN ('anon', 'authenticated')")
            self.assertEqual(cursor.fetchone()[0], 0)
