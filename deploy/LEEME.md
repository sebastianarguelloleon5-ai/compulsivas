# Instalar Compulsivas en DigitalOcean (con respaldos en GitHub)

Todo lo necesario está en esta carpeta. Tiempo estimado: 30 a 40 minutos.

## Lo que vas a tener al terminar
- La app en `https://tu-dominio.com`, con candado (HTTPS) y reinicio automático.
- La base de datos guardada en el servidor (ya no se borra como en Streamlit Cloud).
- Un respaldo **cifrado** cada noche a las 2:30 a. m. (hora de Costa Rica), enviado a un
  repositorio **privado** de GitHub. Se conservan los últimos 60.
- Estado de los respaldos y botón «Respaldar ahora» en **Configuración** de la app.

## Lo que necesitas antes
1. Una cuenta de DigitalOcean.
2. Un dominio o subdominio (por ejemplo `app.compulsivas.com`).
3. Una cuenta de GitHub (ya la tienes).

## Paso 1. Crear el servidor (droplet)
- Imagen: **Ubuntu 24.04 LTS**.
- Plan: **Basic, 1 GB de RAM** (≈ $6 al mes) alcanza para empezar; si hay muchas fotos, 2 GB.
- Región: la más cercana (Nueva York o Miami).
- Autenticación: **llave SSH** (recomendado) o contraseña.
- Activa los **backups de DigitalOcean** (+20 %): es una segunda red de seguridad, además de GitHub.

## Paso 2. Apuntar el dominio
En el panel de tu dominio crea un registro **A** que apunte `app.tudominio.com` a la IP del droplet.
Espera unos minutos a que se propague.

## Paso 3. Instalar (un solo comando)
Conéctate al servidor (`ssh root@IP`) y ejecuta:

```bash
git clone https://github.com/sebastianarguelloleon5-ai/compulsivas.git /tmp/instalar
sudo bash /tmp/instalar/deploy/setup.sh app.tudominio.com tu-correo@ejemplo.com
```

Al final el script muestra dos cosas importantes:
- **La clave de cifrado de los respaldos.** Cópiala a un gestor de contraseñas **ahora**.
  Sin ella, los respaldos no se pueden abrir. No está en GitHub.
- **Una llave pública** para el siguiente paso.

## Paso 4. Activar los respaldos en GitHub
1. En GitHub crea un repositorio **privado** llamado `compulsivas-respaldos`
   (marca «Add a README file» para que no quede vacío).
   **Debe ser privado**: aunque los respaldos van cifrados, contienen datos de tus clientas.
2. En ese repositorio: **Settings → Deploy keys → Add deploy key**.
   Pega la llave pública que mostró el script y marca **Allow write access**.
3. Si el repositorio tiene otro nombre, edita `BACKUP_REPO` en
   `/etc/compulsivas/compulsivas.env` y reinicia: `sudo systemctl restart compulsivas`.
4. Haz el primer respaldo de prueba:
   ```bash
   sudo -u compulsivas /opt/compulsivas/deploy/respaldar.sh
   ```
   Debe decir «Respaldo listo». Revisa que el archivo aparezca en GitHub, en `respaldos/`.

## Paso 5. Pasar tus datos actuales
1. En la app de Streamlit Cloud: **Configuración → Descargar respaldo (.db)**.
2. Súbelo al servidor desde tu computadora:
   ```bash
   scp respaldo_XXXX.db root@IP:/tmp/negocio.db
   ```
3. En el servidor:
   ```bash
   sudo systemctl stop compulsivas
   sudo install -o compulsivas -g compulsivas -m 600 /tmp/negocio.db /var/lib/compulsivas/negocio.db
   sudo rm /tmp/negocio.db
   sudo systemctl start compulsivas
   ```
4. Entra a la app y revisa clientes, saldos y pedidos.
5. En **Configuración** escribe la **Dirección pública de la app**: `https://app.tudominio.com`
   (los enlaces del catálogo y los de los clientes usan esa dirección).
   Si habías mandado enlaces de la dirección vieja, avisa a tus clientas del cambio.

## Día a día
| Quiero… | Comando (en el servidor) |
|---|---|
| Actualizar la app a la última versión | `sudo /opt/compulsivas/deploy/actualizar.sh` |
| Ver si la app está viva | `sudo systemctl status compulsivas` |
| Ver errores de la app | `sudo journalctl -u compulsivas -n 100 --no-pager` |
| Ver cuándo corre el respaldo | `systemctl list-timers respaldo.timer` |
| Hacer un respaldo ya | botón **Respaldar ahora** en Configuración, o `sudo -u compulsivas /opt/compulsivas/deploy/respaldar.sh` |

## Restaurar un respaldo (si algo sale mal)
```bash
sudo /opt/compulsivas/deploy/restaurar.sh                      # el más reciente
sudo /opt/compulsivas/deploy/restaurar.sh negocio_2026-12-08_023000.db.gz.enc   # uno en particular
```
Antes de restaurar, el script guarda una copia de la base actual junto a ella
(`negocio.db.antes_de_restaurar.FECHA`).

Para reconstruir en un servidor nuevo: repite los pasos 1 a 4 usando **la misma clave de cifrado**
(edita `BACKUP_PASSPHRASE` en `/etc/compulsivas/compulsivas.env`) y luego corre `restaurar.sh`.

## Seguridad: lo que ya queda hecho
- Firewall activo: solo entran SSH (22), HTTP y HTTPS. La app escucha solo dentro del servidor
  y nginx es la puerta de entrada.
- HTTPS con certificado gratuito (Let's Encrypt), que se renueva solo.
- La app corre con un usuario sin privilegios (`compulsivas`) y sin acceso al resto del sistema.
- Actualizaciones de seguridad del sistema automáticas.
- Los respaldos se cifran con AES-256 antes de salir del servidor.
- La llave de GitHub solo sirve para ese repositorio de respaldos.

## Lo que todavía recomiendo hacer
- **Poner el PIN** en Configuración (el panel y el catálogo comparten dirección).
- Guardar la clave de cifrado en dos lugares seguros fuera del servidor.
- Una vez al mes, probar la restauración en tu computadora: un respaldo que nunca se probó
  no es un respaldo confiable.
- Si el archivo de respaldo se acerca a 90 MB (por muchas fotos), el respaldo avisa y falla a propósito:
  GitHub no acepta archivos de más de 100 MB. En ese caso hay que mover las fotos a otro almacenamiento
  (DigitalOcean Spaces); avísame y lo preparamos.
- Con los años, el historial del repositorio de respaldos crece (Git conserva los archivos
  antiguos aunque se borren). Si algún día pesa demasiado, se puede reiniciar el historial.

## Asistente (chat con Claude) — opcional

El menú **Asistente** es un chat donde puedes preguntar sobre tu negocio («¿quién no ha pagado esta quincena?»,
«¿cuánto debe Ana?», «¿cómo registro un abono?»). Solo **consulta**: no registra ni cambia nada.

Para activarlo:
1. Crea una cuenta en <https://console.anthropic.com>, agrega saldo (con pocos dólares alcanza para muchísimas
   preguntas) y crea una **API key**. Es de pago por uso, aparte de tu plan de Claude.
2. En el servidor: `sudo nano /etc/compulsivas/compulsivas.env` y agrega la línea
   `COMPULSIVAS_ANTHROPIC_KEY=sk-ant-...` (quita el `#` de la línea de ejemplo). Guarda con Ctrl+O, Enter, Ctrl+X.
3. Reinicia: `sudo systemctl restart compulsivas`.
4. El asistente solo responde si el panel tiene **PIN**. Tiene un límite de 60 preguntas por día (cámbialo con
   `COMPULSIVAS_ASISTENTE_LIMITE_DIA`).

Privacidad: para responder, la app envía a Claude (Anthropic) solo los datos que cada pregunta necesita
(por ejemplo, la lista de clientes que deben). Nunca envía el PIN, la clave de respaldos ni los códigos de acceso de los clientes.
