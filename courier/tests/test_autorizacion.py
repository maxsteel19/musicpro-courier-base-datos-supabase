"""Pruebas de gestión de sesiones y de escalada de privilegios.

Complementan ``test_autenticacion.py`` (login y protección de vistas),
``test_seguridad.py`` (bloqueo, contraseñas, auditoría) y la segregación de
funciones de ``test_crud.py``.
"""
from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from .base import CLAVE, PruebaBase, Usuario


class GestionDeSesionesTests(PruebaBase):

    def test_cookie_de_sesion_protegida(self):
        respuesta = self.client.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        cookie = respuesta.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie['httponly'])  # JavaScript no puede leerla (XSS)
        self.assertEqual(cookie['samesite'], 'Lax')  # no viaja en peticiones de otros sitios (CSRF)

    def test_sesion_vence_por_inactividad_y_al_cerrar_el_navegador(self):
        self.assertLessEqual(settings.SESSION_COOKIE_AGE, 60 * 60)
        self.assertTrue(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)

    @override_settings(SESSION_COOKIE_AGE=1)
    def test_sesion_vencida_pide_login(self):
        import time
        self.client.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        time.sleep(1.1)
        self.assertEqual(self.client.get(reverse('courier:dashboard')).status_code, 302)

    def test_cambio_de_clave_por_el_admin_cierra_las_sesiones_abiertas(self):
        """Si se sospecha que robaron una clave, cambiarla expulsa al intruso."""
        intruso = self.client_class()
        intruso.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        self.assertEqual(intruso.get(reverse('courier:dashboard')).status_code, 200)

        self.iniciar_sesion(self.admin)
        self.client.post(reverse('courier:usuario_password', args=[self.operador.pk]), {
            'new_password1': 'Renovada-2026!', 'new_password2': 'Renovada-2026!'})
        self.assertEqual(intruso.get(reverse('courier:dashboard')).status_code, 302)

    def test_desactivar_cuenta_cierra_la_sesion_abierta(self):
        operador = self.client_class()
        operador.post(reverse('login'), {'username': 'operador', 'password': CLAVE})
        self.iniciar_sesion(self.admin)
        self.client.post(reverse('courier:usuario_cambiar_estado', args=[self.operador.pk]))
        self.assertEqual(operador.get(reverse('courier:dashboard')).status_code, 302)


class EscaladaDePrivilegiosTests(PruebaBase):

    def test_operador_no_puede_crear_usuarios_administradores(self):
        self.iniciar_sesion(self.operador)
        respuesta = self.client.post(reverse('courier:usuario_crear'), {
            'username': 'colado', 'email': 'c@x.cl', 'is_staff': 'on', 'is_active': 'on',
            'password1': 'Colado-2026!', 'password2': 'Colado-2026!'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Usuario.objects.filter(username='colado').exists())

    def test_operador_no_puede_darse_rol_de_administrador(self):
        self.iniciar_sesion(self.operador)
        respuesta = self.client.post(reverse('courier:usuario_editar', args=[self.operador.pk]), {
            'username': 'operador', 'email': 'op@musicpro.cl', 'is_staff': 'on', 'is_active': 'on'})
        self.assertEqual(respuesta.status_code, 403)
        self.operador.refresh_from_db()
        self.assertFalse(self.operador.is_staff)

    def test_no_se_puede_crear_un_superusuario_agregando_campos_al_formulario(self):
        """Asignación masiva: el formulario ignora campos que no muestra."""
        self.iniciar_sesion(self.admin)
        self.client.post(reverse('courier:usuario_crear'), {
            'username': 'mbarrios', 'first_name': 'Matías', 'last_name': 'Barrios', 'email': 'mb@musicpro.cl',
            'is_active': 'on', 'is_superuser': 'on',
            'password1': 'Rockero-Sur-26!', 'password2': 'Rockero-Sur-26!'})
        nuevo = Usuario.objects.get(username='mbarrios')
        self.assertFalse(nuevo.is_superuser)
        self.assertFalse(nuevo.is_staff)

    def test_administrador_no_puede_cambiar_la_clave_de_un_superusuario(self):
        self.iniciar_sesion(self.admin)
        respuesta = self.client.post(reverse('courier:usuario_password', args=[self.superusuario.pk]), {
            'new_password1': 'Tomado-2026!', 'new_password2': 'Tomado-2026!'})
        self.assertEqual(respuesta.status_code, 403)
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.check_password(CLAVE))

    def test_operador_no_ve_la_bitacora_ni_la_mantencion_de_usuarios(self):
        self.iniciar_sesion(self.operador)
        for nombre in ('usuario_lista', 'usuario_crear', 'auditoria'):
            with self.subTest(vista=nombre):
                self.assertEqual(self.client.get(reverse(f'courier:{nombre}')).status_code, 403)
