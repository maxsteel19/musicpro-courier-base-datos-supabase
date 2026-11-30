"""Pruebas del módulo "Base de datos" (explorar y modificar las tablas desde la web)."""
from django.urls import reverse

from courier.models import Conductor, RegistroAuditoria, Sucursal, TipoVehiculo

from .base import PruebaBase

TABLA_SUCURSAL = Sucursal._meta.db_table


class AccesoModuloBaseDatosTests(PruebaBase):

    def test_sin_sesion_redirige_al_login(self):
        respuesta = self.client.get(reverse('courier:bd_indice'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('login'), respuesta['Location'])

    def test_operador_recibe_403_en_todo_el_modulo(self):
        self.iniciar_sesion(self.operador)
        urls = [
            reverse('courier:bd_indice'),
            reverse('courier:bd_tabla', args=[TABLA_SUCURSAL]),
            reverse('courier:bd_crear', args=[TABLA_SUCURSAL]),
            reverse('courier:bd_editar', args=[TABLA_SUCURSAL, self.santiago.pk]),
            reverse('courier:bd_eliminar', args=[TABLA_SUCURSAL, self.valpo.pk]),
            reverse('courier:bd_exportar', args=[TABLA_SUCURSAL]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(urls[4]).status_code, 403)
        self.assertTrue(Sucursal.objects.filter(pk=self.valpo.pk).exists())
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso_denegado', usuario=self.operador).exists())

    def test_operador_no_ve_el_menu(self):
        self.iniciar_sesion(self.operador)
        self.assertNotContains(self.client.get(reverse('courier:dashboard')), reverse('courier:bd_indice'))


class ExplorarBaseDatosTests(PruebaBase):

    def setUp(self):
        self.iniciar_sesion(self.admin)

    def test_indice_muestra_motor_y_tablas_con_sus_filas(self):
        from django.db import connection
        respuesta = self.client.get(reverse('courier:bd_indice'))
        motor = {'postgresql': 'PostgreSQL', 'mysql': 'MySQL', 'sqlite': 'SQLite'}[connection.vendor]
        self.assertContains(respuesta, motor)  # motor con el que corren las pruebas
        self.assertContains(respuesta, TABLA_SUCURSAL)
        self.assertContains(respuesta, 'courier_registroauditoria')
        self.assertNotContains(respuesta, 'django_session')

    def test_tabla_muestra_columnas_reales_y_registros(self):
        respuesta = self.client.get(reverse('courier:bd_tabla', args=[TABLA_SUCURSAL]))
        self.assertContains(respuesta, 'Sede Santiago')
        self.assertContains(respuesta, '>direccion')  # nombre real de la columna

    def test_estructura_muestra_tipos_y_claves(self):
        respuesta = self.client.get(reverse('courier:bd_tabla', args=['courier_envio']), {'vista': 'estructura'})
        self.assertContains(respuesta, 'sucursal_origen_id')
        self.assertContains(respuesta, 'FK → courier_sucursal')
        self.assertContains(respuesta, 'PK')

    def test_busqueda_y_orden(self):
        url = reverse('courier:bd_tabla', args=[TABLA_SUCURSAL])
        respuesta = self.client.get(url, {'q': 'Valpara'})
        self.assertContains(respuesta, 'Sucursal Valparaíso')
        self.assertNotContains(respuesta, 'Sede Santiago')
        self.assertEqual(self.client.get(url, {'orden': 'nombre); DROP TABLE x;--'}).status_code, 200)

    def test_tabla_inexistente_o_no_publicada_da_404(self):
        for nombre in ('no_existe', 'django_session', 'auth_permission'):
            with self.subTest(tabla=nombre):
                self.assertEqual(self.client.get(reverse('courier:bd_tabla', args=[nombre])).status_code, 404)

    def test_nunca_muestra_hashes_de_contrasena(self):
        respuesta = self.client.get(reverse('courier:bd_tabla', args=['auth_user']))
        self.assertContains(respuesta, 'operador')
        self.assertNotContains(respuesta, 'md5$')
        self.assertNotContains(respuesta, 'pbkdf2')
        self.assertNotContains(respuesta, '>password')


class ModificarBaseDatosTests(PruebaBase):

    def setUp(self):
        self.iniciar_sesion(self.admin)

    def test_agregar_editar_y_eliminar_un_registro(self):
        tabla = TipoVehiculo._meta.db_table
        self.client.post(reverse('courier:bd_crear', args=[tabla]), {'nombre': 'Bicicleta de carga'})
        tipo = TipoVehiculo.objects.get(nombre='Bicicleta de carga')
        self.client.post(reverse('courier:bd_editar', args=[tabla, tipo.pk]), {'nombre': 'Bicicleta eléctrica'})
        tipo.refresh_from_db()
        self.assertEqual(tipo.nombre, 'Bicicleta eléctrica')
        respuesta = self.client.post(reverse('courier:bd_eliminar', args=[tabla, tipo.pk]))
        self.assertRedirects(respuesta, reverse('courier:bd_tabla', args=[tabla]))
        self.assertFalse(TipoVehiculo.objects.filter(pk=tipo.pk).exists())
        acciones = set(RegistroAuditoria.objects.filter(usuario=self.admin).values_list('accion', flat=True))
        self.assertTrue({'crear', 'editar', 'eliminar'} <= acciones)

    def test_usa_las_mismas_validaciones_que_los_mantenedores(self):
        respuesta = self.client.post(reverse('courier:bd_crear', args=[TABLA_SUCURSAL]), {
            'nombre': '<script>alert(1)</script>', 'direccion': 'Calle 1', 'ciudad': 'Talca',
            'telefono': '1', 'email': 'x@musicpro.cl', 'latitud': '0', 'longitud': '0'})
        self.assertContains(respuesta, 'No se permiten los caracteres')
        self.assertFalse(Sucursal.objects.filter(nombre__contains='script').exists())

    def test_respeta_la_integridad_referencial(self):
        respuesta = self.client.post(reverse('courier:bd_eliminar', args=[TABLA_SUCURSAL, self.santiago.pk]), follow=True)
        self.assertContains(respuesta, 'No se puede eliminar')
        self.assertTrue(Sucursal.objects.filter(pk=self.santiago.pk).exists())

    def test_tablas_de_seguridad_son_de_solo_lectura(self):
        registro = RegistroAuditoria.objects.create(accion='login', username='admin')
        for tabla in ('courier_registroauditoria', 'auth_user', 'courier_bloqueoacceso', 'courier_perfilusuario'):
            with self.subTest(tabla=tabla):
                self.assertEqual(self.client.get(reverse('courier:bd_crear', args=[tabla])).status_code, 404)
        respuesta = self.client.post(reverse('courier:bd_eliminar', args=['courier_registroauditoria', registro.pk]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertTrue(RegistroAuditoria.objects.filter(pk=registro.pk).exists())

    def test_crear_envio_registra_al_usuario_de_la_sesion(self):
        self.client.post(reverse('courier:bd_crear', args=['courier_envio']), {
            'numero_envio': 'ENV-BD-1', 'sucursal_origen': self.santiago.pk, 'sucursal_destino': self.valpo.pk,
            'paquete': self.paquete.pk, 'estado': 'pendiente', 'prioridad': 'media', 'progreso': '0'})
        from courier.models import Envio
        self.assertEqual(Envio.objects.get(numero_envio='ENV-BD-1').creado_por, self.admin)


class ExportarBaseDatosTests(PruebaBase):

    def setUp(self):
        self.iniciar_sesion(self.admin)

    def test_exporta_csv_y_lo_registra_en_la_bitacora(self):
        respuesta = self.client.get(reverse('courier:bd_exportar', args=[TABLA_SUCURSAL]))
        self.assertEqual(respuesta['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment;', respuesta['Content-Disposition'])
        contenido = respuesta.content.decode('utf-8-sig')
        self.assertIn('nombre;direccion;ciudad', contenido)
        self.assertIn('Sede Santiago', contenido)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='exportar', usuario=self.admin).exists())

    def test_csv_neutraliza_formulas(self):
        """Inyección de fórmulas: una celda que empieza con = no debe ejecutarse en Excel."""
        Conductor.objects.create(rut='9.876.543-3', nombre='=HYPERLINK("http://malo")', licencia='B')
        contenido = self.client.get(reverse('courier:bd_exportar', args=['courier_conductor'])).content.decode('utf-8-sig')
        self.assertIn("'=HYPERLINK", contenido)
        self.assertNotIn(';=HYPERLINK', contenido)

    def test_csv_no_incluye_hashes_ni_huellas(self):
        contenido = self.client.get(reverse('courier:bd_exportar', args=['auth_user'])).content.decode('utf-8-sig')
        self.assertNotIn('password', contenido.splitlines()[0])
        contenido = self.client.get(reverse('courier:bd_exportar', args=['courier_conductor'])).content.decode('utf-8-sig')
        self.assertNotIn('rut_huella', contenido.splitlines()[0])
