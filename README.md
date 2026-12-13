# BassCRM — CRM de clientes, agentes y citas

Aplicación web en español, con servidor Python y base SQLite. **No necesita instalar paquetes**: usa solo la biblioteca estándar de Python 3.10 o superior. Fue creada como un proyecto nuevo inspirado en la organización de los ZIP de Billy; **no modifica ni instala el bot de Telegram**.

## Inicio rápido en Windows

1. Extrae `BassCRM.zip` a una carpeta (por ejemplo, en el Escritorio).
2. Abre `iniciar_basscrm.bat`. Si Windows no encuentra Python, instálalo desde python.org o configura `py`.
3. En Chrome, Edge o Firefox, abre **http://127.0.0.1:8000**. También puedes ejecutar `py server.py` en PowerShell.
4. Inicia sesión con **usuario: `david`** y **contraseña temporal: `1234`**.
5. Ve a **Mi perfil → Cambiar contraseña** antes de empezar a registrar datos reales o publicar el sitio.
6. En **Mi equipo**, crea perfiles para tus trabajadores, con su propio usuario y contraseña.
7. En **Clientes**, agrega/importa contactos, abre sus fichas y asígnalos a los agentes.

> **Importante:** el usuario `david / 1234` se crea únicamente cuando la base de datos está vacía. Cambiar esta contraseña es obligatorio antes de dar acceso por internet. La contraseña nueva debe tener al menos 8 caracteres, letras y números.

## Funciones

- Autenticación individual y persistencia de sesión con cookie HTTP-only.
- Roles **administrador** y **trabajador**; solo el administrador crea usuarios, reasigna contactos, exporta/importa datos, gestiona otros perfiles y archiva clientes.
- **Cada trabajador ve solo los clientes que le han asignado**, tanto en la tabla como en el panel de estadísticas, agenda y API; los administradores ven la base global.
- Fichas de contacto con **nombre, teléfono, correo, país, campaña, estado, responsable** e historial de comentarios.
- **Estados**: Nuevo, Call Back, Potencial, No Answer 1 a No Answer 9, Contactado, No interesado, Cerrado.
- Comentarios compartidos y notas personales (las notas personales solo las ve su autor, incluso cuando el cliente se reasigna).
- Agenda de citas con fecha, hora, asunto y trabajador responsable; permite completar y cancelar citas.
- Importación y exportación CSV (importación de hasta 5.000 filas y archivos de 2 MB por envío).
- Los datos se guardan en `data/basscrm.sqlite3`. **Eliminarlos elimina los clientes**, por eso se recomienda usar el respaldo incorporado.
- Interfaz adaptable a celular, tableta y computador.

## Importación de clientes

Desde el perfil de administrador, abre **Clientes → Importar CSV**. Puedes abrir la `plantilla_clientes.csv` con Excel o Bloc de notas y reemplazar las filas. Columnas reconocidas, en español o inglés:

| Nombre | Ejemplos de encabezados aceptados |
|---|---|
| Nombre | `nombre`, `full_name`, `name`, `cliente` |
| Teléfono | `telefono`, `phone`, `numero`, `celular` |
| Email | `correo`, `email` |
| País | `pais`, `country` |
| Campaña | `campana`, `campaign` |
| Estado | `estado`, `status` |
| Usuario asignado | `asignado`, `asignado_usuario`, `agent`, `agente`, `trabajador` |

Para la asignación, escribe en el CSV el **nombre de usuario** del trabajador, por ejemplo `ana`. Si no existe o se deja vacío, se asigna al administrador que importa. Se omiten duplicados detectados por teléfono o correo y filas inválidas; se muestra el número de registros importados/omitidos. El CSV debe codificarse en UTF-8 (Excel: «CSV UTF-8»). Al importar, el CRM no borra registros anteriores.

## Respaldo de la base

Desde PowerShell en la carpeta BassCRM:

```powershell
py backup.py
```

Se guardará un archivo seguro en `backups/`, con fecha y hora en el nombre. **Haz copias periódicas en un lugar seguro**. Para restaurar: apaga el servidor, haz una copia de la carpeta `data` y reemplaza `data/basscrm.sqlite3` con una copia respaldada.

## Pruebas automáticas

```powershell
py -m unittest discover -s tests -v
```

Comprueban inicio de sesión, niveles de acceso, asignación y reasignación, notas privadas, estados, citas, importación y protección CSRF.

## ¿Cómo se publica con el dominio basscrm?

Actualmente el proyecto funciona **localmente**, en `http://127.0.0.1:8000`. No existe un sitio público ni se ha registrado dominio alguno. Para conseguir un enlace como `https://basscrm.tudominio.com` se requieren:

1. Un dominio real de tu propiedad. `basscrm` solo no es un dominio público; necesita un TLD, por ejemplo `.com`, `.co`, etc., o un subdominio.
2. Un servidor VPS Windows/Linux con Python y el proyecto desplegado. La app escucha en `127.0.0.1:8000` y debe quedar detrás de un **proxy inverso HTTPS**, por ejemplo Caddy o Nginx. **No expongas directamente el puerto 8000 a internet**.
3. Configurar el DNS (registro A/AAAA) de tu dominio para apuntar a la IP del servidor. Configurar HTTPS, `BASSCRM_COOKIE_SECURE=1`, cuentas con contraseñas fuertes y acceso restringido.
4. Ejecutar el proceso como servicio reiniciable, configurar backups automáticos, firewall y monitoreo. Para producción multiusuario de alto volumen conviene evolucionar el servidor y la base de datos a una solución con mantenimiento y auditorías profesionales.

**Privacidad:** el CRM almacena datos personales y notas de trabajadores; deben existir controles de autorización, documentación de consentimiento/privacidad y políticas de conservación aplicables a tu actividad y jurisdicciones. No importes información personal sin autorización legítima.

## Variables configurables

- `BASSCRM_HOST` (predeterminado `127.0.0.1`)
- `BASSCRM_PORT` (predeterminado `8000`)
- `BASSCRM_DATA_DIR` (predeterminado `data/` dentro del proyecto)
- `BASSCRM_COOKIE_SECURE=1` (obligatorio detrás de HTTPS para publicar)

Estas variables se pueden configurar desde PowerShell con `$env:BASSCRM_PORT = '8001'` y luego `py server.py`.

## Relación con Billy

Los archivos `AI-Trading-Media-Manager.zip` y `Forex-Valores-Billy-Fase-2.zip` son proyectos de **bot de Telegram** (publicaciones, borradores, membresías), no una base de clientes de CRM. BassCRM se mantiene **independiente** para que las credenciales, datos personales y sesiones de agentes no se mezclen con los usuarios o los pagos de Billy. Una integración autorizada futura podría conectar ambos por API, con controles de consentimiento y acceso.

## Límites actuales

No incluye dominio registrado, alojamiento 24/7, envío de SMS/email, marcador telefónico, sincronización con Google Calendar, auditoría completa de todos los cambios ni integración automática con Telegram. Son componentes que requerirían configuración, permisos o servicios adicionales. Recomendado para primera fase local / pilotos privados, **no publicar sin endurecimiento adicional**.
