"""Pruebas de sistema: casos de uso completos y rendimiento.

Cada caso de uso recorre el sistema como lo haría una persona, con un
navegador simulado (``django.test.Client``): inicia sesión, navega, llena
formularios y verifica el resultado final en las páginas y en la base.

Las pruebas de rendimiento cargan el mismo volumen que ``seed_courier``
(unos 650 viajes y 300 envíos) y verifican que las páginas principales
respondan rápido y con un número acotado de consultas (sin N+1).
"""
import io
import time
from datetime import timedelta

from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from courier.models import Envio, Incidencia, PerfilUsuario, RegistroAuditoria, Viaje

from .base import CLAVE, PruebaBase, Usuario


def fecha_html(valor):
    return timezone.localtime(valor).strftime('%Y-%m-%dT%H:%M')


class CasosDeUsoTests(PruebaBase):

    def test_cu01_alta_de_usuario_hasta_su_primer_ingreso(self):
        """CU-01: el administrador crea un operador y este entra por primera vez."""
        admin = self.client_class()
        admin.force_login(self.admin)
        admin.post(reverse('courier:usuario_crear'), {
            'username': 'mzavala', 'first_name': 'Mauricio', 'last_name': 'Zavala',
            'email': 'mzavala@musicpro.cl', 'is_active': 'on',
            'password1': 'Temporal-2026!', 'password2': 'Temporal-2026!'})
        self.assertTrue(Usuario.objects.filter(username='mzavala').exists())

        nuevo = self.client_class()
        respuesta = nuevo.post(reverse('login'), {'username': 'mzavala', 'password': 'Temporal-2026!'}, follow=True)
        # 1) debe aceptar el acuerdo de uso de datos
        self.assertContains(respuesta, 'acuerdo')
        nuevo.post(reverse('courier:acuerdo_datos'), {'acepto': 'on', 'decision': 'aceptar'})
        # 2) debe cambiar la contraseña temporal
        self.assertRedirects(nuevo.get(reverse('courier:dashboard')), reverse('password_cambiar'))
        nuevo.post(reverse('password_cambiar'), {
            'old_password': 'Temporal-2026!', 'new_password1': 'Zavala-Propia-26!',
            'new_password2': 'Zavala-Propia-26!'})
        # 3) ya puede trabajar
        self.assertEqual(nuevo.get(reverse('courier:dashboard')).status_code, 200)
        perfil = PerfilUsuario.objects.get(usuario__username='mzavala')
        self.assertTrue(perfil.acepto_acuerdo_vigente)
        self.assertFalse(perfil.debe_cambiar_password)

    def test_cu02_programar_viaje_despachar_envio_y_seguirlo(self):
        """CU-02: el operador programa un viaje, le asigna un envío y lo sigue."""
        cliente = self.client_class()
        cliente.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        salida = timezone.now() + timedelta(hours=4)

        cliente.post(reverse('courier:viaje_crear'), {
            'vehiculo': self.vehiculo.pk, 'conductor': self.conductor.pk, 'origen': 'Santiago',
            'destino': 'Valparaíso', 'fecha_salida': fecha_html(salida), 'estado': 'programado'})
        viaje = Viaje.objects.get(destino='Valparaíso', estado='programado')

        cliente.post(reverse('courier:envio_crear'), {
            'numero_envio': 'ENV-CU02', 'sucursal_origen': self.santiago.pk, 'sucursal_destino': self.valpo.pk,
            'paquete': self.paquete.pk, 'viaje': viaje.pk, 'estado': 'en_ruta', 'prioridad': 'urgente',
            'progreso': '40'})
        envio = Envio.objects.get(numero_envio='ENV-CU02')
        self.assertEqual(envio.creado_por, self.operador)

        respuesta = cliente.get(reverse('courier:seguimiento'), {'numero': 'env-cu02'}, follow=True)
        self.assertContains(respuesta, 'ENV-CU02')
        self.assertContains(respuesta, 'Ana Rojas')  # conductor del viaje
        self.assertContains(cliente.get(reverse('courier:viaje_detalle', args=[viaje.pk])), 'ENV-CU02')

    def test_cu03_reportar_incidencia_y_resolverla(self):
        """CU-03: se registra una incidencia, se resuelve y queda en la bitácora."""
        cliente = self.client_class()
        cliente.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        cliente.post(reverse('courier:incidencia_crear'), {
            'envio': self.envio.pk, 'tipo': 'danio', 'descripcion': 'Caja abollada'})
        incidencia = Incidencia.objects.get(descripcion='Caja abollada')
        self.assertFalse(incidencia.resuelta)
        cliente.post(reverse('courier:incidencia_editar', args=[incidencia.pk]), {
            'envio': self.envio.pk, 'tipo': 'danio', 'descripcion': 'Caja abollada', 'resuelta': 'on'})
        incidencia.refresh_from_db()
        self.assertTrue(incidencia.resuelta)
        self.assertEqual(RegistroAuditoria.objects.filter(
            usuario=self.operador, objeto_id=str(incidencia.pk), accion__in=['crear', 'editar']).count(), 2)

    def test_cu04_cerrar_sesion_y_no_volver_a_entrar(self):
        """CU-04: al cerrar sesión, ninguna página privada vuelve a mostrarse."""
        cliente = self.client_class()
        cliente.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        self.assertEqual(cliente.get(reverse('courier:envio_lista')).status_code, 200)
        cliente.post(reverse('logout'))
        respuesta = cliente.get(reverse('courier:envio_lista'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('login'), respuesta['Location'])


class RendimientoTests(PruebaBase):
    """Tiempos de respuesta y consultas con un volumen de datos realista."""

    # Límites generosos: deben cumplirse incluso en un computador lento o en CI.
    SEGUNDOS_MAXIMOS = 2.0
    CONSULTAS_MAXIMAS = 30

    PAGINAS = [
        ('courier:dashboard', {}), ('courier:dashboard', {'periodo': '365'}),
        ('courier:envio_lista', {}), ('courier:viaje_lista', {}), ('courier:vehiculo_lista', {}),
        ('courier:conductor_lista', {}), ('courier:incidencia_lista', {}), ('courier:seguimiento', {}),
        ('courier:reportes', {}), ('courier:reporte_detalle', {'numero': 20}),
        ('courier:api_envios', {}), ('courier:api_kpis', {}),
    ]

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # --limpiar: reemplaza los pocos datos de PruebaBase por el volumen completo.
        call_command('seed_courier', '--limpiar', stdout=io.StringIO())

    def setUp(self):
        self.iniciar_sesion()

    def _url(self, nombre, argumentos):
        if 'numero' in argumentos:
            return reverse(nombre, kwargs=argumentos), {}
        return reverse(nombre), argumentos

    def test_hay_volumen_de_datos_realista(self):
        self.assertGreater(Viaje.objects.count(), 500)
        self.assertGreater(Envio.objects.count(), 250)

    def test_paginas_principales_responden_rapido(self):
        """Tiempo de respuesta de la APLICACIÓN, medido con la base en el mismo equipo.

        Con una base remota (Supabase) el tiempo depende sobre todo de la latencia de
        Internet, que varía de una corrida a otra (hallazgo H-11). Ahí se verifican en
        cambio las cantidades de consultas (``test_consultas_acotadas_sin_n_mas_1`` y
        ``test_h10_panel_agrupa_sus_consultas``), que no dependen de la red.
        """
        host = connection.settings_dict.get('HOST') or ''
        if host not in ('', 'localhost', '127.0.0.1', '::1'):
            self.skipTest(f'Base remota ({host}): el tiempo depende de la latencia de Internet (H-11).')
        for nombre, argumentos in self.PAGINAS:
            url, parametros = self._url(nombre, argumentos)
            with self.subTest(pagina=nombre, **parametros):
                # Calentamiento: la primera petición de cada página incluye la carga y
                # compilación de plantillas (arranque en frío) y no refleja el uso normal.
                self.client.get(url, parametros)
                inicio = time.perf_counter()
                respuesta = self.client.get(url, parametros)
                duracion = time.perf_counter() - inicio
                self.assertEqual(respuesta.status_code, 200)
                self.assertLess(duracion, self.SEGUNDOS_MAXIMOS)

    def test_consultas_acotadas_sin_n_mas_1(self):
        for nombre, argumentos in self.PAGINAS:
            url, parametros = self._url(nombre, argumentos)
            with self.subTest(pagina=nombre, **parametros):
                with CaptureQueriesContext(connection) as consultas:
                    self.client.get(url, parametros)
                self.assertLessEqual(len(consultas), self.CONSULTAS_MAXIMAS)

    def test_panel_reutiliza_sus_calculos_entre_visitas(self):
        """Corrección tras la prueba de carga: la segunda visita casi no consulta la base."""
        from django.core.cache import cache
        cache.clear()
        with self.settings(PANEL_CACHE_SEGUNDOS=60):
            with CaptureQueriesContext(connection) as primera:
                self.client.get(reverse('courier:dashboard'))
            with CaptureQueriesContext(connection) as segunda:
                self.client.get(reverse('courier:dashboard'))
        self.assertLess(len(segunda), len(primera) - 8)
        cache.clear()

    def test_h10_panel_agrupa_sus_consultas(self):
        """Corrección H-10: con la base en la nube cada consulta cuesta ~90 ms de red.

        El panel agrupa los conteos en una consulta por tabla: antes hacía 20
        consultas propias (26 en total con sesión y usuario); ahora 11 (17 en total).
        """
        for periodo in ('7', '30', '90', '365'):
            with self.subTest(periodo=periodo), CaptureQueriesContext(connection) as consultas:
                self.client.get(reverse('courier:dashboard'), {'periodo': periodo})
            self.assertLessEqual(len(consultas), 17)

    def test_las_consultas_no_crecen_con_los_datos(self):
        """El listado de envíos hace las mismas consultas con 10 o con 300 envíos por página."""
        url = reverse('courier:api_envios')
        with CaptureQueriesContext(connection) as pocas:
            self.client.get(url, {'por_pagina': 10})
        with CaptureQueriesContext(connection) as muchas:
            self.client.get(url, {'por_pagina': 100})
        self.assertEqual(len(pocas), len(muchas))
