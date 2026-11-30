"""Pruebas de regresión de los hallazgos del Reporte de Testeo.

Cada prueba reproduce un hallazgo (H-xx) encontrado con OWASP ZAP, la prueba
de carga o la revisión de código, y verifica que la corrección se mantiene.
"""
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from .base import PruebaBase


class HallazgosZapTests(PruebaBase):

    def test_h04_comilla_en_el_login_no_es_inyeccion_sql(self):
        """ZAP marcó "Inyección SQL" con username=' porque recibió un 500.

        El 500 lo causó el bloqueo de SQLite bajo escrituras simultáneas, no la
        comilla: el ORM parametriza la consulta y el login responde normal.
        """
        for valor in ("'", "' OR '1'='1", "admin'--", '"; DROP TABLE auth_user; --'):
            with self.subTest(username=valor):
                respuesta = self.client.post(reverse('login'), {'username': valor, 'password': 'x'})
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Usuario o contraseña incorrectos')

    @override_settings(DEBUG=False)
    def test_h05_error_500_no_revela_detalles(self):
        self.iniciar_sesion()
        self.client.raise_request_exception = False
        with mock.patch('courier.views.panel.calcular_kpis', side_effect=RuntimeError('detalle secreto')):
            respuesta = self.client.get(reverse('courier:api_kpis'))
        self.assertEqual(respuesta.status_code, 500)
        self.assertContains(respuesta, 'Error interno (500)', status_code=500)
        self.assertNotContains(respuesta, 'detalle secreto', status_code=500)
        self.assertNotContains(respuesta, 'Traceback', status_code=500)

    @override_settings(DEBUG=False)
    def test_h06_paginas_404_tambien_llevan_csp(self):
        """La alerta "CSP no configurada" de ZAP solo ocurre con la página de depuración."""
        respuesta = self.client.get('/no-existe/')
        self.assertEqual(respuesta.status_code, 404)
        self.assertIn("default-src 'self'", respuesta['Content-Security-Policy'])
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')

    def test_parametros_reflejados_se_escapan(self):
        """ZAP (informativo): "next" y "estado" se reflejan en atributos HTML, pero escapados."""
        carga = '"><script>alert(1)</script>'
        respuesta = self.client.get(reverse('login'), {'next': carga})
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.iniciar_sesion()
        respuesta = self.client.get(reverse('courier:envio_lista'), {'estado': carga, 'q': carga})
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
