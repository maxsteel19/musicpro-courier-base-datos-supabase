"""Señales de autenticación conectadas a la bitácora de auditoría, y protección
de las tablas cuando la base de datos es PostgreSQL en Supabase.

Los intentos fallidos se registran en el formulario de login
(``courier/views/cuentas.py``), donde también se aplica el bloqueo.
"""
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db import connections
from django.db.models.signals import post_migrate
from django.dispatch import receiver

from .auditoria import registrar


@receiver(user_logged_in, dispatch_uid='courier_auditoria_login')
def auditar_inicio_de_sesion(sender, request, user, **kwargs):
    registrar(request, 'login', usuario=user, descripcion='Inicio de sesión correcto.')


@receiver(user_logged_out, dispatch_uid='courier_auditoria_logout')
def auditar_cierre_de_sesion(sender, request, user, **kwargs):
    if user is not None:
        registrar(request, 'logout', usuario=user, descripcion='Cierre de sesión.')


@receiver(post_migrate, dispatch_uid='courier_rls_supabase')
def proteger_tablas_en_supabase(sender, using='default', **kwargs):
    """Activa Row Level Security en todas las tablas del esquema public.

    Supabase publica el esquema ``public`` en una API REST. Django se conecta
    como dueño de las tablas (``postgres``), que no está sujeto a RLS, así que la
    aplicación funciona igual; en cambio, los roles públicos de la API
    (``anon`` y ``authenticated``) no pueden leer ni escribir nada porque no
    existen políticas que se lo permitan. Solo aplica en PostgreSQL.
    """
    conexion = connections[using]
    if conexion.vendor != 'postgresql':
        return
    with conexion.cursor() as cursor:
        cursor.execute(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' AND tableowner = current_user AND NOT rowsecurity"
        )
        for (tabla,) in cursor.fetchall():
            cursor.execute(f'ALTER TABLE public.{conexion.ops.quote_name(tabla)} ENABLE ROW LEVEL SECURITY')

        # Además se retiran los permisos de los roles de la API pública (si existen).
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = ', '.join(conexion.ops.quote_name(fila[0]) for fila in cursor.fetchall())
        if roles:
            cursor.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {roles}')
            cursor.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {roles}')
            cursor.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {roles}')
            cursor.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {roles}')
