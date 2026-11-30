# Guarda la contraseña de la base de Supabase en .env SIN mostrarla en pantalla
# y prueba la conexión. Uso (desde la carpeta del proyecto):
#     powershell -ExecutionPolicy Bypass -File scripts\guardar_clave_supabase.ps1
$ErrorActionPreference = 'Stop'
$proyecto = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $proyecto '.env'
if (-not (Test-Path $envFile)) { Write-Host 'No existe el archivo .env en el proyecto.' -ForegroundColor Red; exit 1 }

Write-Host ''
Write-Host 'Pegue la contraseña de la base de datos de Supabase (clic derecho para pegar)' -ForegroundColor Cyan
Write-Host 'y presione Enter. No se mostrará en pantalla.' -ForegroundColor Cyan
$segura = Read-Host -AsSecureString 'Contraseña'
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura)
try { $clave = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
if (-not $clave) { Write-Host 'No se ingresó ninguna contraseña.' -ForegroundColor Red; exit 1 }

# Reemplaza (o agrega) la línea DB_PASSWORD= en .env, conservando el resto.
$lineas = [IO.File]::ReadAllLines($envFile, [Text.Encoding]::UTF8)
$encontrada = $false
$nuevas = foreach ($l in $lineas) {
    if ($l -match '^\s*DB_PASSWORD=') { $encontrada = $true; "DB_PASSWORD=$clave" } else { $l }
}
if (-not $encontrada) { $nuevas += "DB_PASSWORD=$clave" }
[IO.File]::WriteAllLines($envFile, [string[]]$nuevas, (New-Object Text.UTF8Encoding $false))
Remove-Variable clave
Write-Host 'Contraseña guardada en .env.' -ForegroundColor Green

# Prueba la conexión con Supabase (no imprime la contraseña).
Write-Host 'Probando la conexión con Supabase...'
$python = Join-Path $proyecto 'env\Scripts\python.exe'
$prueba = @'
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'musicpro.settings')
django.setup()
from django.db import connection
with connection.cursor() as c:
    c.execute('SELECT version()')
    print('Conexion OK:', c.fetchone()[0].split(' on ')[0])
'@
Push-Location $proyecto
try {
    $env:DB_ENGINE = 'postgres'
    $prueba | & $python - 2>&1 | ForEach-Object {
        $t = "$_"
        if ($t -match 'Conexion OK') { Write-Host $t -ForegroundColor Green }
        elseif ($t -match 'password authentication failed') { Write-Host 'La contraseña no es correcta. Vuelva a copiarla desde Supabase y ejecute de nuevo este script.' -ForegroundColor Red }
        elseif ($t -match 'Error|error') { Write-Host $t -ForegroundColor Yellow }
    }
} finally { Pop-Location }
Write-Host ''
Write-Host 'Listo. Avísale a Claude en el chat.' -ForegroundColor Cyan
