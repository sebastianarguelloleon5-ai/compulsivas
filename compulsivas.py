"""
Compulsivas Showroom — Panel de Administración
Clientes · Pedidos · Compras · Abonos · Cobros · Gastos · Inventario · Reportes
Streamlit + SQLite.   Ejecutar:  streamlit run compulsivas.py
"""
import base64
import unicodedata
import os
import math
import subprocess
import hashlib
import hmac
import calendar
import json
import html
import io
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageDraw, ImageFont, ImageOps

Image.MAX_IMAGE_PIXELS = 40_000_000  # protección contra imágenes gigantes

LOGO_PATH = Path(__file__).parent / "assets" / "logo.jpg"
LOGO_CIRCULO = Path(__file__).parent / "assets" / "logo_circulo.png"

st.set_page_config(page_title="Compulsivas Showroom", page_icon=str(LOGO_CIRCULO) if LOGO_CIRCULO.exists() else "🛍️", layout="wide",
                   initial_sidebar_state="expanded")

DB_PATH = os.environ.get("COMPULSIVAS_DB", "negocio.db")
# Respaldos automáticos (solo existen cuando la app corre en el servidor; ver deploy/LEEME.md)
RESPALDO_SCRIPT = os.environ.get("COMPULSIVAS_BACKUP_SCRIPT", "")
RESPALDO_ESTADO = os.environ.get("COMPULSIVAS_BACKUP_STATUS", "")
FMT = "%Y-%m-%d %H:%M:%S"
METODOS = ["Efectivo", "SINPE Móvil", "Transferencia", "Tarjeta", "Otro"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
CATEGORIAS_GASTO = ["Alquiler", "Servicios", "Envíos y transporte", "Publicidad",
                    "Empaques", "Salarios", "Otros"]
ESTADOS = ["Pendiente", "Pedido a proveedor", "Recibido", "Entregado", "Cancelado"]
ACTIVOS = ESTADOS[:3]
TONO_ESTADO = {"Pendiente": "amber", "Pedido a proveedor": "blue", "Recibido": "blue",
               "Entregado": "green", "Cancelado": "red"}
DEFAULTS = {
    "nombre_negocio": "Compulsivas Showroom",
    "moneda": "₡",
    "zona_horaria": "America/Costa_Rica",
    "pais_telefono": "506",
    "pin": "",
    "lema": "¡Nunca dejes de elegirte!",
    "url_publica": "",
    "whatsapp_negocio": "",
    "ubicacion": "",
    "nombre_admin": "Kimberly",
    "dia_corte": "16",   # día en que empieza la 2.ª quincena
    "dia_corte1": "1",   # día en que empieza la 1.ª quincena
}
# (nombre, icono material) — mismo orden que el menú de la imagen
PAGES = [("Inicio", "home"), ("Clientes", "group"), ("Pedidos", "assignment"),
         ("Compras", "toll"), ("Abonos", "attach_money"), ("Cobros", "sell"),
         ("Gastos", "fact_check"), ("Inventario", "inventory_2"),
         ("Reportes", "bar_chart"), ("Asistente", "smart_toy"), ("Configuración", "settings")]


def h(s):
    """Escapa texto para HTML (y el $ para que no se interprete como fórmula)."""
    return html.escape(str(s)).replace("$", "&#36;")


# ═══════════════════════════════════════════════════════════════
# Base de datos
# ═══════════════════════════════════════════════════════════════
ALFA_CODIGO = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # sin 0/O/1/I/L para no confundir

SCHEMA = """
CREATE TABLE IF NOT EXISTS config (clave TEXT PRIMARY KEY, valor TEXT);

CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    telefono TEXT DEFAULT '',
    cuota_quincenal REAL NOT NULL DEFAULT 0,
    creado TEXT NOT NULL,
    token TEXT,
    codigo TEXT
);

CREATE TABLE IF NOT EXISTS producto_variantes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    producto_id INTEGER NOT NULL,
    talla TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    stock INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_var_prod ON producto_variantes(producto_id);

CREATE TABLE IF NOT EXISTS pedido_fotos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id INTEGER NOT NULL,
    imagen BLOB NOT NULL,
    fecha TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pfoto_ped ON pedido_fotos(pedido_id);

CREATE TABLE IF NOT EXISTS producto_imagenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    producto_id INTEGER NOT NULL,
    imagen BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pimg_prod ON producto_imagenes(producto_id);

CREATE TABLE IF NOT EXISTS accesos_fallidos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'codigo'
);

CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    categoria TEXT DEFAULT '',
    precio REAL NOT NULL DEFAULT 0,
    stock INTEGER NOT NULL DEFAULT 0,
    imagen BLOB,
    visible INTEGER NOT NULL DEFAULT 1,
    costo REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pagos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente_id INTEGER NOT NULL REFERENCES clientes(id),
    fecha TEXT NOT NULL,
    monto REAL NOT NULL,
    metodo TEXT NOT NULL,
    saldo_anterior REAL NOT NULL,
    saldo_nuevo REAL NOT NULL,
    nota TEXT DEFAULT ''
);

-- Cuenta única por cliente: cada fila es un CARGO (compra) o un ABONO (pago)
CREATE TABLE IF NOT EXISTS movimientos_credito (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente_id INTEGER NOT NULL REFERENCES clientes(id),
    fecha TEXT NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('CARGO','ABONO')),
    monto REAL NOT NULL,
    descripcion TEXT DEFAULT '',
    producto_id INTEGER REFERENCES productos(id) ON DELETE SET NULL,
    cantidad INTEGER,
    pago_id INTEGER REFERENCES pagos(id),
    pedido_id INTEGER
);

CREATE TABLE IF NOT EXISTS ventas_contado (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    total REAL NOT NULL,
    metodo TEXT NOT NULL,
    detalle TEXT DEFAULT '',
    cliente_id INTEGER,
    pedido_id INTEGER
);

CREATE TABLE IF NOT EXISTS pedidos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente_id INTEGER REFERENCES clientes(id),
    fecha TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'Pendiente',
    forma_pago TEXT NOT NULL DEFAULT 'Contado',
    metodo TEXT DEFAULT 'Efectivo',
    total REAL NOT NULL DEFAULT 0,
    nota TEXT DEFAULT '',
    fecha_entrega TEXT,
    cargado INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pedido_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
    producto_id INTEGER REFERENCES productos(id) ON DELETE SET NULL,
    nombre TEXT NOT NULL,
    precio REAL NOT NULL,
    cantidad INTEGER NOT NULL,
    variante_id INTEGER,
    stock_descontado INTEGER  -- cuántas unidades se restaron de verdad del stock (NULL = aún no)
);

CREATE TABLE IF NOT EXISTS compras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    proveedor TEXT DEFAULT '',
    descripcion TEXT DEFAULT '',
    monto REAL NOT NULL,
    metodo TEXT DEFAULT '',
    producto_id INTEGER REFERENCES productos(id) ON DELETE SET NULL,
    cantidad INTEGER
);

CREATE TABLE IF NOT EXISTS gastos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    categoria TEXT DEFAULT '',
    descripcion TEXT DEFAULT '',
    monto REAL NOT NULL,
    metodo TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_mov_cliente ON movimientos_credito(cliente_id, fecha);
CREATE INDEX IF NOT EXISTS idx_pagos_cliente ON pagos(cliente_id, fecha);
CREATE INDEX IF NOT EXISTS idx_pedidos_estado ON pedidos(estado);
"""


def conn():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


@contextmanager
def tx():
    """Transacción que toma el bloqueo de escritura desde el inicio.
    Evita que dos operaciones simultáneas lean el mismo saldo/estado y ambas escriban."""
    with closing(conn()) as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.rollback()
            raise
        else:
            c.commit()


def q(sql, params=()):
    with closing(conn()) as c:
        return c.execute(sql, params).fetchall()


def q1(sql, params=()):
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql, params=()):
    with closing(conn()) as c, c:
        return c.execute(sql, params).lastrowid


@st.cache_resource
def init_db():
    with closing(conn()) as c, c:
        c.executescript(SCHEMA)
        # Compatibilidad con bases de datos de versiones anteriores
        cols = {r[1] for r in c.execute("PRAGMA table_info(ventas_contado)")}
        for col in ("cliente_id", "pedido_id"):
            if col not in cols:
                c.execute(f"ALTER TABLE ventas_contado ADD COLUMN {col} INTEGER")
        if "pedido_id" not in {r[1] for r in c.execute("PRAGMA table_info(movimientos_credito)")}:
            c.execute("ALTER TABLE movimientos_credito ADD COLUMN pedido_id INTEGER")
        if "stock_descontado" not in {r[1] for r in c.execute("PRAGMA table_info(pedido_items)")}:
            c.execute("ALTER TABLE pedido_items ADD COLUMN stock_descontado INTEGER")
        if "variante_id" not in {r[1] for r in c.execute("PRAGMA table_info(pedido_items)")}:
            c.execute("ALTER TABLE pedido_items ADD COLUMN variante_id INTEGER")
        if "cargado" not in {r[1] for r in c.execute("PRAGMA table_info(pedidos)")}:
            c.execute("ALTER TABLE pedidos ADD COLUMN cargado INTEGER NOT NULL DEFAULT 0")
            # los pedidos a crédito ya entregados antes de este cambio ya estaban cargados a la cuenta
            c.execute("UPDATE pedidos SET cargado=1 WHERE forma_pago='Crédito' AND estado='Entregado'")
        ccols = {r[1] for r in c.execute("PRAGMA table_info(clientes)")}
        if "token" not in ccols:
            c.execute("ALTER TABLE clientes ADD COLUMN token TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cli_token ON clientes(token)")
        if "tipo" not in {r[1] for r in c.execute("PRAGMA table_info(accesos_fallidos)")}:
            c.execute("ALTER TABLE accesos_fallidos ADD COLUMN tipo TEXT NOT NULL DEFAULT 'codigo'")
        if "codigo" not in ccols:
            c.execute("ALTER TABLE clientes ADD COLUMN codigo TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cli_codigo ON clientes(codigo)")
        usados = {r[0] for r in c.execute("SELECT codigo FROM clientes WHERE codigo GLOB 'COMP[0-9][0-9][0-9][0-9]'")}
        for (cid_,) in c.execute("SELECT id FROM clientes WHERE codigo IS NULL "
                                 "OR codigo NOT GLOB 'COMP[0-9][0-9][0-9][0-9]'").fetchall():
            while True:
                nuevo = "COMP" + "".join(secrets.choice("0123456789") for _ in range(4))
                if nuevo not in usados:
                    break
            usados.add(nuevo)
            c.execute("UPDATE clientes SET codigo=? WHERE id=?", (nuevo, cid_))
        pcols = {r[1] for r in c.execute("PRAGMA table_info(productos)")}
        if "costo" not in pcols:
            c.execute("ALTER TABLE productos ADD COLUMN costo REAL NOT NULL DEFAULT 0")
        if "visible" not in pcols:
            c.execute("ALTER TABLE productos ADD COLUMN visible INTEGER NOT NULL DEFAULT 1")
    return True


def load_cfg():
    cfg = dict(DEFAULTS)
    for r in q("SELECT clave, valor FROM config"):
        cfg[r["clave"]] = r["valor"]
    return cfg


def save_cfg(d):
    with closing(conn()) as c, c:
        c.executemany(
            "INSERT INTO config(clave, valor) VALUES (?, ?) "
            "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor", list(d.items()))


init_db()
CFG = load_cfg()

# ═══════════════════════════════════════════════════════════════
# Utilidades
# ═══════════════════════════════════════════════════════════════


def ahora():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(CFG["zona_horaria"])).replace(tzinfo=None, microsecond=0)
    except Exception:
        return datetime.now().replace(microsecond=0)


def money(v):
    v = float(v or 0)
    s = f"{abs(v):,.0f}" if abs(v - round(v)) < 0.005 else f"{abs(v):,.2f}"
    return f"{'-' if v < 0 else ''}{CFG['moneda']}{s}"


def _leer_fecha(s):
    """Lee «2026-12-14 10:30:00» o solo «2026-12-14»; si no se entiende devuelve None (nunca rompe la pantalla)."""
    s = str(s).strip()
    for f in (FMT, "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:len(datetime(2000, 1, 1).strftime(f))], f)
        except ValueError:
            continue
    return None


def fecha_corta(s):
    if not s:
        return "Sin abonos"
    d = _leer_fecha(s)
    return d.strftime("%d/%m/%Y") if d else str(s)


def fecha_larga(s):
    d = _leer_fecha(s)
    return d.strftime("%d/%m/%Y  %I:%M %p") if d else str(s)


def con_hora(d):
    """Fecha elegida por el usuario + hora actual → texto para guardar."""
    return datetime.combine(d, ahora().time()).strftime(FMT)


def cortes():
    """(día en que empieza la 1.ª quincena, día en que empieza la 2.ª). Por defecto 1 y 16; la dueña los acomoda a su gusto."""
    def _n(k, por_defecto):
        try:
            return int(float(CFG.get(k) or por_defecto))
        except (TypeError, ValueError):
            return por_defecto
    a = min(max(_n("dia_corte1", 1), 1), 27)
    b = min(max(_n("dia_corte", 16), a + 1), 28)
    return a, b


def dia_corte():
    return cortes()[1]


def _mes_mas(d, k, dia):
    m = d.month - 1 + k
    return date(d.year + m // 12, m % 12 + 1, dia)


def quincena(d):
    """Devuelve (inicio, fin, número). Las quincenas empiezan los días a y b de cada mes (por defecto 1 y 16)."""
    a, b = cortes()
    if d.day >= b:
        return d.replace(day=b), _mes_mas(d, 1, a) - timedelta(days=1), 2
    if d.day >= a:
        return d.replace(day=a), d.replace(day=b - 1), 1
    return _mes_mas(d, -1, b), d.replace(day=a) - timedelta(days=1), 2


def quincena_anterior(d):
    ini, _, _ = quincena(d)
    return quincena(ini - timedelta(days=1))


def _ajustar_quincena(texto):
    """Si cambiaron los cortes, los textos del Asistente (escritos con 1 y 16) se actualizan."""
    a, b = cortes()
    if (a, b) == (1, 16) or not texto:
        return texto
    fin2 = "fin de mes" if a == 1 else f"{a - 1} del mes siguiente"
    for viejo, nuevo in (("días **1 y 16**", f"días **{a} y {b}**"), ("días 1 y 16", f"días {a} y {b}"),
                         ("**1 al 15** y **16 a fin de mes**", f"**{a} al {b - 1}** y **{b} al {fin2}**"),
                         ("del 1 al 15 y del 16 a fin de mes", f"del {a} al {b - 1} y del {b} al {fin2}"),
                         ("del 1 al 15, o del 16 a fin de mes", f"del {a} al {b - 1}, o del {b} al {fin2}"),
                         ("1 al 15", f"{a} al {b - 1}"), ("1 y 16", f"{a} y {b}"), ("día 16", f"día {b}"),
                         ("16 a fin de mes", f"{b} al {fin2}")):
        texto = texto.replace(viejo, nuevo)
    return texto


def quincena_label(d):
    ini, fin, n = quincena(d)
    if ini.month == fin.month:
        return f"Quincena {n} · {ini.day} al {fin.day} de {MESES[fin.month - 1]} {fin.year}"
    return f"Quincena {n} · {ini.day} de {MESES[ini.month - 1]} al {fin.day} de {MESES[fin.month - 1]} {fin.year}"


def mes_rango(d):
    return d.replace(day=1), d.replace(day=calendar.monthrange(d.year, d.month)[1])


def mes_atras(d, k):
    y, m = d.year, d.month - k
    while m < 1:
        m += 12
        y -= 1
    return date(y, m, 1)


def flash(msg, kind="success"):
    st.session_state["flash"] = (kind, _concordar(msg))


def tel_normal(tel):
    """Solo dígitos; quita el código de país si viene (506 + 8 dígitos) para comparar."""
    d = re.sub(r"\D", "", tel or "")
    pais = CFG["pais_telefono"]
    if pais and len(d) == len(pais) + 8 and d.startswith(pais):
        d = d[len(pais):]
    return d


def cliente_con_telefono(tel, excluir_id=None):
    """Devuelve el cliente que ya usa ese teléfono (o None)."""
    d = tel_normal(tel)
    if not d:
        return None
    for r in q("SELECT id, nombre, telefono FROM clientes"):
        if r["id"] != excluir_id and tel_normal(r["telefono"]) == d:
            return r
    return None


def error_telefono(tel, excluir_id=None):
    """Texto de error si el teléfono es inválido o ya está registrado; si no, None."""
    d = tel_normal(tel)
    if not d:
        return None
    if len(d) < 8:
        return "El teléfono parece incompleto (faltan dígitos)."
    otro = cliente_con_telefono(tel, excluir_id)
    if otro:
        return f"Ese número ya está registrado a nombre de «{otro['nombre']}». No se puede repetir."
    return None


def wa_link(tel, texto):
    digits = re.sub(r"\D", "", tel or "")
    if len(digits) == 8:
        digits = CFG["pais_telefono"] + digits
    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    return f"{base}?text={quote(texto)}"


def flat(s):
    return " ".join(s.split())


def kpi_grid(items):
    cards = "".join(
        f'<div class="kpi {tono}"><div class="l">{h(label)}</div><div class="v">{h(value)}</div></div>'
        for label, value, tono in items)
    st.markdown(f'<div class="kpi-grid">{cards}</div>', unsafe_allow_html=True)


def titulo(texto, sub=""):
    st.markdown(flat(f'<div class="ptitle">{h(texto)}</div>'
                     f'<div class="psub">{h(sub)}</div>'), unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════
# Lógica de negocio
# ═══════════════════════════════════════════════════════════════


def resumen_clientes(ini, fin, cliente_id=None):
    """Saldo único por cliente + abonos dentro de la quincena [ini, fin]."""
    sql = """
    SELECT c.id, c.nombre, c.telefono, c.cuota_quincenal,
      COALESCE((SELECT SUM(CASE WHEN m.tipo='CARGO' THEN m.monto ELSE -m.monto END)
                FROM movimientos_credito m WHERE m.cliente_id = c.id), 0) AS saldo,
      (SELECT MAX(m.fecha) FROM movimientos_credito m
        WHERE m.cliente_id = c.id AND m.tipo='ABONO' AND m.monto > 0) AS ultimo_abono,
      COALESCE((SELECT SUM(m.monto) FROM movimientos_credito m
        WHERE m.cliente_id = c.id AND m.tipo='ABONO' AND m.monto > 0
          AND date(m.fecha) BETWEEN ? AND ?), 0) AS abonado_q
    FROM clientes c
    """
    params = [ini.isoformat(), fin.isoformat()]
    if cliente_id:
        sql += " WHERE c.id = ?"
        params.append(cliente_id)
    sql += " ORDER BY c.nombre COLLATE NOCASE"
    return q(sql, params)


def _suma(sql, ini, fin):
    return float(q1(sql, (ini.isoformat(), fin.isoformat()))[0] or 0)


def ventas_rango(ini, fin):
    cred = _suma("SELECT SUM(monto) FROM movimientos_credito WHERE tipo='CARGO' "
                 "AND descripcion NOT LIKE 'Saldo inicial%' AND date(fecha) BETWEEN ? AND ?", ini, fin)
    cont = _suma("SELECT SUM(total) FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ?", ini, fin)
    return cred + cont


def abonos_rango(ini, fin):
    return _suma("SELECT SUM(monto) FROM movimientos_credito WHERE tipo='ABONO' "
                 "AND date(fecha) BETWEEN ? AND ?", ini, fin)


def compras_rango(ini, fin):
    return _suma("SELECT SUM(monto) FROM compras WHERE date(fecha) BETWEEN ? AND ?", ini, fin)


def gastos_rango(ini, fin):
    return _suma("SELECT SUM(monto) FROM gastos WHERE date(fecha) BETWEEN ? AND ?", ini, fin)


def registrar_pago(cid, monto, metodo, nota=""):
    monto = float(monto)
    if not math.isfinite(monto) or monto <= 0:
        raise ValueError("El monto debe ser un número mayor a cero.")
    if monto > 100_000_000:
        raise ValueError("El monto es demasiado grande; revísalo.")
    monto = round(monto, 2)
    with tx() as c:
        saldo = c.execute(
            "SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
            "FROM movimientos_credito WHERE cliente_id=?", (cid,)).fetchone()[0]
        nuevo = round(saldo - monto, 2)
        f = ahora().strftime(FMT)
        pid = c.execute(
            "INSERT INTO pagos(cliente_id, fecha, monto, metodo, saldo_anterior, saldo_nuevo, nota) "
            "VALUES (?,?,?,?,?,?,?)", (cid, f, monto, metodo, saldo, nuevo, nota)).lastrowid
        c.execute(
            "INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion, pago_id) "
            "VALUES (?,?,?,?,?,?)", (cid, f, "ABONO", monto, f"Abono · {metodo}", pid))
    return pid


def variantes(pid):
    return q("SELECT id, talla, color, stock FROM producto_variantes WHERE producto_id=? ORDER BY id", (pid,))


def etiqueta_variante(v):
    return " · ".join(x for x in (v["talla"], v["color"]) if x) or "Única"


def sync_stock(c, pid):
    """El stock de un producto con variantes es la suma de sus variantes."""
    if c.execute("SELECT 1 FROM producto_variantes WHERE producto_id=?", (pid,)).fetchone():
        c.execute("UPDATE productos SET stock=(SELECT COALESCE(SUM(MAX(stock,0)),0) FROM producto_variantes "
                  "WHERE producto_id=?) WHERE id=?", (pid, pid))


def combinaciones(tallas, colores):
    """«S, M» + «Negro, Rojo» → [(S,Negro),(S,Rojo),(M,Negro),(M,Rojo)] (cualquiera puede ir vacío)."""
    ts = [t.strip() for t in (tallas or "").split(",") if t.strip()] or [""]
    cs = [x.strip() for x in (colores or "").split(",") if x.strip()] or [""]
    return [(t, x) for t in ts for x in cs if t or x]


def agregar_variantes(pid, tallas, colores, stock):
    """Crea las combinaciones que todavía no existen. Devuelve cuántas agregó."""
    with tx() as c:
        ya = {(r["talla"].lower(), r["color"].lower()) for r in
              c.execute("SELECT talla, color FROM producto_variantes WHERE producto_id=?", (pid,))}
        n = 0
        for t, x in combinaciones(tallas, colores):
            if (t.lower(), x.lower()) in ya:
                continue
            c.execute("INSERT INTO producto_variantes(producto_id, talla, color, stock) VALUES (?,?,?,?)",
                      (pid, t, x, int(stock)))
            n += 1
        sync_stock(c, pid)
    return n


def descontar_stock(c, it):
    """Resta del stock lo que haya del artículo (sin bajar de 0) y anota cuánto se restó de
    verdad, para que al cancelar se devuelva exactamente eso y el stock no crezca solo."""
    if not it["producto_id"]:
        return
    if it["variante_id"]:
        v = c.execute("SELECT stock FROM producto_variantes WHERE id=?", (it["variante_id"],)).fetchone()
        quitar = min(max(int(v["stock"]), 0), int(it["cantidad"])) if v else 0
        if quitar:
            c.execute("UPDATE producto_variantes SET stock = stock - ? WHERE id=?", (quitar, it["variante_id"]))
            sync_stock(c, it["producto_id"])
        c.execute("UPDATE pedido_items SET stock_descontado=? WHERE id=?", (quitar, it["id"]))
        return
    r = c.execute("SELECT stock FROM productos WHERE id=?", (it["producto_id"],)).fetchone()
    quitar = min(max(int(r["stock"]), 0), int(it["cantidad"])) if r else 0
    if quitar:
        c.execute("UPDATE productos SET stock = stock - ? WHERE id=?", (quitar, it["producto_id"]))
    c.execute("UPDATE pedido_items SET stock_descontado=? WHERE id=?", (quitar, it["id"]))


def reservar_stock(c, pid):
    """Aparta del inventario lo de este pedido (una sola vez por artículo), sea a crédito, contado o por definir.
    Así, apenas alguien pide algo, el stock baja y nadie más puede pedir lo mismo."""
    for it in c.execute("SELECT * FROM pedido_items WHERE pedido_id=? AND stock_descontado IS NULL", (pid,)).fetchall():
        descontar_stock(c, it)


def cargar_credito(c, pid):
    """Suma el pedido a la cuenta única del cliente (una sola vez) y descuenta el stock."""
    p = c.execute("SELECT * FROM pedidos WHERE id=?", (pid,)).fetchone()
    if p is None or p["forma_pago"] != "Crédito" or p["cargado"]:
        return
    if not p["cliente_id"]:
        raise ValueError("Un pedido a crédito necesita un cliente.")
    f = ahora().strftime(FMT)
    reservar_stock(c, pid)
    for it in c.execute("SELECT * FROM pedido_items WHERE pedido_id=?", (pid,)).fetchall():
        c.execute(
            "INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion, producto_id, cantidad, pedido_id) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (p["cliente_id"], f, "CARGO", round(it["precio"] * it["cantidad"], 2),
             f"Pedido #{pid} · {it['cantidad']} × {it['nombre']}", it["producto_id"], it["cantidad"], pid))
    c.execute("UPDATE pedidos SET cargado=1 WHERE id=?", (pid,))


def crear_pedido(cliente_id, forma_pago, metodo, items, nota, entregar_ya):
    """Un pedido a crédito suma al saldo del cliente apenas se registra."""
    total = round(sum(i["precio"] * i["cant"] for i in items), 2)
    if forma_pago == "Crédito" and not cliente_id:
        raise ValueError("Un pedido a crédito necesita un cliente.")
    with tx() as c:
        pid = c.execute(
            "INSERT INTO pedidos(cliente_id, fecha, estado, forma_pago, metodo, total, nota) "
            "VALUES (?,?,?,?,?,?,?)",
            (cliente_id, ahora().strftime(FMT), "Pendiente", forma_pago, metodo, total, nota)).lastrowid
        c.executemany(
            "INSERT INTO pedido_items(pedido_id, producto_id, nombre, precio, cantidad, variante_id) "
            "VALUES (?,?,?,?,?,?)",
            [(pid, i["pid"], i["nombre"], i["precio"], i["cant"], i.get("vid")) for i in items])
        reservar_stock(c, pid)
        cargar_credito(c, pid)
    if entregar_ya:
        entregar_pedido(pid)
    return pid


def datos_web(nota):
    """Nombre y teléfono que dejó una persona sin código al pedir desde el catálogo público (van dentro de la nota)."""
    m = re.search(r"Nombre: (.*?)(?: · Tel: (.*?))?(?: · |$)", nota or "")
    return ((m.group(1) or "").strip(), (m.group(2) or "").strip()) if m else ("", "")


def asignar_cliente(pid, cid):
    """Liga un pedido hecho desde el catálogo público a una clienta (necesario para cobrarlo a crédito)."""
    with tx() as c:
        c.execute("UPDATE pedidos SET cliente_id=? WHERE id=? AND cliente_id IS NULL", (cid, pid))


def definir_forma_pago(pid, forma, metodo):
    with tx() as c:
        c.execute("UPDATE pedidos SET forma_pago=?, metodo=? WHERE id=?",
                  (forma, metodo if forma == "Contado" else None, pid))
        cargar_credito(c, pid)


def entregar_pedido(pid):
    """Entrega: el pedido a crédito ya está en la cuenta; el de contado descuenta stock y registra la venta."""
    with tx() as c:
        p = c.execute("SELECT * FROM pedidos WHERE id=?", (pid,)).fetchone()
        if p is None or p["estado"] in ("Entregado", "Cancelado"):
            raise ValueError("Este pedido ya está cerrado.")
        items = c.execute("SELECT * FROM pedido_items WHERE pedido_id=?", (pid,)).fetchall()
        if not items:
            raise ValueError("El pedido no tiene artículos.")
        if p["forma_pago"] == "Por definir":
            raise ValueError("Primero elige la forma de pago del pedido (Contado o Crédito).")
        f = ahora().strftime(FMT)
        if p["forma_pago"] == "Crédito":
            cargar_credito(c, pid)  # por si es un pedido antiguo que aún no estaba en la cuenta
        else:
            reservar_stock(c, pid)  # por si es un pedido antiguo que aún no había apartado el stock
            detalle = ", ".join(f"{i['cantidad']} × {i['nombre']}" for i in items)
            c.execute("INSERT INTO ventas_contado(fecha, total, metodo, detalle, cliente_id, pedido_id) "
                      "VALUES (?,?,?,?,?,?)", (f, p["total"], p["metodo"] or "Efectivo", detalle,
                                               p["cliente_id"], pid))
        c.execute("UPDATE pedidos SET estado='Entregado', fecha_entrega=? WHERE id=?", (f, pid))


def cancelar_pedido(pid):
    """Cancela; si ya estaba en la cuenta del cliente, lo quita y devuelve el stock.
    Devuelve el saldo con que queda el cliente (negativo = saldo a favor) o None."""
    with tx() as c:
        p = c.execute("SELECT * FROM pedidos WHERE id=?", (pid,)).fetchone()
        if p is None or p["estado"] in ("Entregado", "Cancelado"):
            raise ValueError("Este pedido ya está cerrado.")
        if p["cargado"]:
            c.execute("DELETE FROM movimientos_credito WHERE pedido_id=? AND tipo='CARGO'", (pid,))
        # Se devuelve al inventario solo lo que de verdad se restó (si faltaba stock, se restó menos).
        # Pedidos anteriores a este cambio ya cargados a crédito no lo tienen anotado: se devuelve la cantidad.
        for it in c.execute("SELECT * FROM pedido_items WHERE pedido_id=?", (pid,)).fetchall():
            if not it["producto_id"]:
                continue
            if it["stock_descontado"] is not None:
                devolver = it["stock_descontado"]
            else:
                devolver = it["cantidad"] if p["cargado"] else 0
            if devolver and it["variante_id"]:
                c.execute("UPDATE producto_variantes SET stock = stock + ? WHERE id=?", (devolver, it["variante_id"]))
                sync_stock(c, it["producto_id"])
            elif devolver:
                c.execute("UPDATE productos SET stock = stock + ? WHERE id=?", (devolver, it["producto_id"]))
        c.execute("UPDATE pedido_items SET stock_descontado=NULL WHERE pedido_id=?", (pid,))
        c.execute("UPDATE pedidos SET cargado=0 WHERE id=?", (pid,))
        c.execute("UPDATE pedidos SET estado='Cancelado' WHERE id=?", (pid,))
        if p["cliente_id"]:
            return saldo_de(c, p["cliente_id"])
    return None


# ── Saldo a favor, devoluciones y correcciones ──────────────────
def saldo_de(c, cid):
    """Saldo de la cuenta del cliente (positivo = debe; negativo = saldo a favor)."""
    return float(c.execute(
        "SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
        "FROM movimientos_credito WHERE cliente_id=?", (cid,)).fetchone()[0])


def saldo_txt(s):
    """Texto del saldo: «₡5,000» si debe, «₡5,000 a favor» si el negocio le debe a él."""
    s = float(s or 0)
    return f"{money(-s)} a favor" if s < -0.005 else money(max(s, 0))


def kpi_saldo(s, etiqueta="Saldo pendiente"):
    s = float(s or 0)
    if s < -0.005:
        return ("Saldo a favor", money(-s), "green")
    return (etiqueta, money(max(s, 0)), "red" if s > 0.005 else "green")


def es_cargo(m):
    """Los cargos y las devoluciones (abono negativo) suben el saldo."""
    return m["tipo"] == "CARGO" or m["monto"] < 0


def etiqueta_mov(m):
    if m["tipo"] == "CARGO":
        return "🔴 Compra"
    return "↩️ Devolución" if m["monto"] < 0 else "🟢 Abono"


def devolver_saldo_favor(cid, metodo):
    """Registra que se le devolvió al cliente su saldo a favor (deja la cuenta en cero)."""
    with tx() as c:
        saldo = saldo_de(c, cid)
        if saldo >= -0.005:
            raise ValueError("Este cliente no tiene saldo a favor.")
        monto = round(-saldo, 2)
        c.execute("INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion) "
                  "VALUES (?,?,?,?,?)",
                  (cid, ahora().strftime(FMT), "ABONO", -monto, f"Devolución de saldo a favor · {metodo}"))
    return monto


def eliminar_movimiento(mid):
    """Borra un abono, una devolución o un cargo manual registrado por error.
    Los cargos de pedidos no se borran aquí: se quitan cancelando el pedido."""
    with tx() as c:
        m = c.execute("SELECT * FROM movimientos_credito WHERE id=?", (mid,)).fetchone()
        if m is None:
            raise ValueError("Ese movimiento ya no existe.")
        if m["pedido_id"]:
            raise ValueError("Los cargos de un pedido se quitan cancelando el pedido.")
        c.execute("DELETE FROM movimientos_credito WHERE id=?", (mid,))
        if m["pago_id"]:
            c.execute("DELETE FROM pagos WHERE id=?", (m["pago_id"],))
        return m["pago_id"]


def faltantes_stock(items):
    """Artículos cuya cantidad pedida supera el stock (de la variante, si la tiene).
    items: dicts con «pid», «cant» y opcionalmente «vid». Devuelve [((pid, vid), nombre, pedido, disponible)]."""
    pedido = {}
    for i in items:
        if i.get("pid"):
            k = (i["pid"], i.get("vid") or 0)
            pedido[k] = pedido.get(k, 0) + int(i["cant"])
    out = []
    for (pid, vid), cant in pedido.items():
        if vid:
            r = q1("SELECT p.nombre, v.talla, v.color, v.stock FROM producto_variantes v "
                   "JOIN productos p ON p.id=v.producto_id WHERE v.id=?", (vid,))
            nombre = f"{r['nombre']} ({etiqueta_variante(r)})" if r else ""
        else:
            r = q1("SELECT nombre, stock FROM productos WHERE id=?", (pid,))
            nombre = r["nombre"] if r else ""
        if r and cant > r["stock"]:
            out.append(((pid, vid), nombre, cant, max(int(r["stock"]), 0)))
    return out


def texto_faltantes(falt):
    return ", ".join(f"{n} (piden {p}, hay {d})" for _, n, p, d in falt)


def procesar_imagen(archivo, lado=500):
    if archivo is None:
        return None
    if getattr(archivo, "size", 0) > 8 * 1024 * 1024:
        raise ValueError("La imagen pesa más de 8 MB.")
    img = Image.open(archivo)
    if img.width * img.height > Image.MAX_IMAGE_PIXELS:
        raise ValueError("La imagen es demasiado grande.")
    # Respeta la orientación con que el celular guardó la foto (si no, sale girada)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        # PNG con transparencia: se pone sobre fondo blanco (si no, el fondo sale negro)
        img = img.convert("RGBA")
        fondo = Image.new("RGB", img.size, (255, 255, 255))
        fondo.paste(img, mask=img.getchannel("A"))
        img = fondo
    else:
        img = img.convert("RGB")
    img.thumbnail((lado, lado))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


MAX_IMAGENES = 6


@st.cache_data(max_entries=600, show_spinner=False)
def imagen_producto(pid, iid):
    """Bytes de una imagen (iid=None → la principal del producto). Se guarda en caché:
    las imágenes nunca se modifican, solo se agregan o se borran."""
    if iid is None:
        r = q1("SELECT imagen FROM productos WHERE id=?", (pid,))
    else:
        r = q1("SELECT imagen FROM producto_imagenes WHERE id=?", (iid,))
    return r[0] if r else None


def mapa_imagenes():
    """{producto_id: [id_extra | None, ...]} sin leer las imágenes (solo los ids)."""
    out = {}
    for r in q("SELECT id FROM productos WHERE imagen IS NOT NULL"):
        out.setdefault(r["id"], []).append(None)
    for r in q("SELECT producto_id, id FROM producto_imagenes ORDER BY id"):
        out.setdefault(r["producto_id"], []).append(r["id"])
    return out


def imagenes_producto(pid, mapa):
    """Lista de (id_extra | None, bytes): la imagen principal y las adicionales."""
    out = []
    for iid in mapa.get(pid, []):
        data = imagen_producto(pid, iid)
        if data:
            out.append((iid, data))
    return out


def guardar_imagenes(pid, archivos):
    """Agrega archivos subidos como imágenes del producto (máximo MAX_IMAGENES en total)."""
    actual = q1("SELECT (SELECT COUNT(*) FROM producto_imagenes WHERE producto_id=?) + "
                "(SELECT imagen IS NOT NULL FROM productos WHERE id=?) AS n", (pid, pid))["n"]
    for f in (archivos or []):
        if actual >= MAX_IMAGENES:
            flash(f"Solo se guardaron {MAX_IMAGENES} imágenes por producto.", "error")
            break
        try:
            data = procesar_imagen(f)
        except Exception:
            flash(f"No se pudo leer la imagen «{getattr(f, 'name', '')}». Prueba con otra (JPG o PNG, máx. 8 MB).", "error")
            continue
        ex("INSERT INTO producto_imagenes(producto_id, imagen) VALUES (?,?)", (pid, data))
        actual += 1


@st.cache_data(max_entries=300, show_spinner=False)
def foto_pedido(fid):
    """Bytes de una foto de pedido (las fotos nunca se modifican, solo se borran)."""
    r = q1("SELECT imagen FROM pedido_fotos WHERE id=?", (fid,))
    return r[0] if r else None


def ids_fotos_pedido(pid):
    return [r["id"] for r in q("SELECT id FROM pedido_fotos WHERE pedido_id=? ORDER BY id", (pid,))]


def fotos_pedido(pid):
    """Lista de {"id", "imagen"} de las fotos del pedido."""
    out = []
    for fid in ids_fotos_pedido(pid):
        data = foto_pedido(fid)
        if data:
            out.append({"id": fid, "imagen": data})
    return out


def guardar_fotos_pedido(pid, archivos):
    n = 0
    for f in (archivos or []):
        try:
            data = procesar_imagen(f, lado=1100)
        except Exception:
            flash("No se pudo leer una de las fotos. Prueba de nuevo.", "error")
            continue
        ex("INSERT INTO pedido_fotos(pedido_id, imagen, fecha) VALUES (?,?,?)",
           (pid, data, ahora().strftime(FMT)))
        n += 1
    return n


def panel_fotos_pedido(p):
    """Zona del administrador: tomar/subir fotos del pedido, enviarlas y quitarlas."""
    pid = p["id"]
    n_fotos = len(ids_fotos_pedido(pid))
    # Se usa un interruptor (no un expander) para que las fotos y la cámara solo se
    # carguen cuando se abre: el contenido de un expander se ejecuta aunque esté cerrado.
    if st.toggle(f"📸 Fotos del pedido ({n_fotos})", key=f"tfotos_{pid}"):
        fotos = fotos_pedido(pid)
        st.caption("Toma fotos de lo que encargó el cliente. Él las ve en su panel, en este pedido.")
        cam = st.camera_input("Tomar foto", key=f"cam_{pid}_{len(fotos)}")
        subir = st.file_uploader("…o elegir de la galería", type=["png", "jpg", "jpeg", "webp"],
                                 accept_multiple_files=True, key=f"up_{pid}_{len(fotos)}")
        if st.button("Guardar fotos", key=f"gf_{pid}", type="primary", disabled=not (cam or subir)):
            n = guardar_fotos_pedido(pid, ([cam] if cam else []) + list(subir or []))
            if n:
                flash(f"{n} foto(s) guardada(s) en el pedido #{pid}.")
            st.rerun()
        for f in fotos:
            st.image(f["imagen"], use_container_width=True)
            c1, c2 = st.columns(2)
            with c1:
                boton_enviar_imagen(f["imagen"], f"pedido_{pid}_foto_{f['id']}.jpg",
                                    f"📸 Así va tu pedido #{pid} de {CFG['nombre_negocio']}"
                                    f"\n✨ _{CFG['lema'].strip('¡!')}_ ✨",
                                    p["telefono"], "📲 Enviar esta foto", mime="image/jpeg")
            if c2.button("🗑️ Quitar foto", key=f"qf_{f['id']}"):
                ex("DELETE FROM pedido_fotos WHERE id=?", (f["id"],))
                st.rerun()


def alertas():
    hoy = ahora().date()
    ini, fin, _ = quincena(hoy)
    out = []
    pend = [r for r in resumen_clientes(ini, fin) if r["saldo"] > 0.005 and r["abonado_q"] <= 0]
    if pend:
        out.append((f"{len(pend)} cliente(s) sin abonar en esta quincena.", "Cobros"))
    bajo = q1("SELECT COUNT(*) FROM productos WHERE stock <= 2")[0]
    if bajo:
        out.append((f"{bajo} producto(s) con stock bajo o agotado.", "Inventario"))
    nuevos = q1("SELECT COUNT(*) FROM pedidos WHERE estado='Pendiente' AND nota LIKE 'Desde el catálogo%'")[0]
    if nuevos:
        out.insert(0, (f"{nuevos} pedido(s) nuevo(s) hechos por clientes desde su panel.", "Pedidos"))
    rec = q1("SELECT COUNT(*) FROM pedidos WHERE estado='Recibido'")[0]
    if rec:
        out.append((f"{rec} pedido(s) recibidos listos para entregar.", "Pedidos"))
    return [(_concordar(texto_), destino_) for texto_, destino_ in out]


# ═══════════════════════════════════════════════════════════════
# Comprobante de pago (PNG / PDF / texto)
# ═══════════════════════════════════════════════════════════════


FUENTES = Path(__file__).parent / "assets" / "fonts"


@lru_cache(maxsize=16)
def font_lema(size):
    try:
        return ImageFont.truetype(str(FUENTES / "Lora-Italic-Variable.ttf"), size)
    except OSError:
        return font(size, True)


@lru_cache(maxsize=16)
def font(size, bold=False):
    try:
        return ImageFont.truetype(str(FUENTES / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)
    except OSError:
        pass
    nombres = (["DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf", "Helvetica-Bold.ttf"] if bold
               else ["DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "Helvetica.ttf"])
    for n in nombres:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def dibujar_lema(d, W, y, color=(234, 74, 154), oro=(212, 162, 76)):
    """Frase de la marca centrada: corazón dorado y el lema en cursiva."""
    d.line((120, y, W / 2 - 30, y), fill=oro, width=2)
    d.line((W / 2 + 30, y, W - 120, y), fill=oro, width=2)
    d.text((W / 2, y), "♥", font=font(26), fill=oro, anchor="mm")
    d.text((W / 2, y + 48), CFG["lema"][:40], font=font_lema(38), fill=color, anchor="mm")


def dibujar_encabezado(img, d, W, DY, subtitulo, numero):
    MAGENTA, ORO, CLARO = (234, 74, 154), (232, 194, 122), (253, 231, 241)
    d.rounded_rectangle((30, 30, W - 30, 240 + DY), radius=28, fill=MAGENTA)
    d.rectangle((30, 140, W - 30, 240 + DY), fill=MAGENTA)
    d.line((210, 232 + DY, W - 210, 232 + DY), fill=ORO, width=4)
    try:
        lg = Image.open(LOGO_CIRCULO).convert("RGBA").resize((130, 130), Image.LANCZOS)
        d.ellipse((W / 2 - 69, 45, W / 2 + 69, 183), fill="white")
        img.paste(lg, (int(W / 2 - 65), 49), lg)
    except OSError:
        pass
    d.text((W / 2, 95 + DY), CFG["nombre_negocio"][:30], font=font(42, True), fill="white", anchor="mm")
    d.text((W / 2, 155 + DY), subtitulo, font=font(24), fill=CLARO, anchor="mm")
    d.text((W / 2, 200 + DY), numero, font=font(28, True), fill=ORO, anchor="mm")


def recibo_num(pid):
    return f"R-{pid:06d}"


def datos_recibo(pid):
    return q1("SELECT p.*, c.nombre AS cliente, c.telefono FROM pagos p "
              "JOIN clientes c ON c.id = p.cliente_id WHERE p.id=?", (pid,))


def comprobante_png(p):
    W, H, PAD = 800, 1310, 60
    DY = 110  # desplazamiento por el logo del encabezado
    MAGENTA, VERDE, ROJO = (234, 74, 154), (22, 163, 74), (220, 38, 38)
    OSCURO, GRIS, CLARO = (59, 29, 36), (107, 114, 128), (253, 231, 241)
    ORO = (232, 194, 122)

    img = Image.new("RGB", (W, H), (251, 226, 239))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((30, 30, W - 30, H - 30), radius=28, fill="white")
    d.rounded_rectangle((30, 30, W - 30, 240 + DY), radius=28, fill=MAGENTA)
    d.rectangle((30, 140, W - 30, 240 + DY), fill=MAGENTA)
    d.line((PAD + 150, 232 + DY, W - PAD - 150, 232 + DY), fill=ORO, width=4)
    try:
        lg = Image.open(LOGO_CIRCULO).convert("RGBA").resize((130, 130), Image.LANCZOS)
        d.ellipse((W / 2 - 69, 45, W / 2 + 69, 183), fill="white")
        img.paste(lg, (int(W / 2 - 65), 49), lg)
    except OSError:
        pass

    d.text((W / 2, 95 + DY), CFG["nombre_negocio"][:30], font=font(42, True), fill="white", anchor="mm")
    d.text((W / 2, 155 + DY), "COMPROBANTE DE PAGO", font=font(24), fill=CLARO, anchor="mm")
    d.text((W / 2, 200 + DY), f"Recibo N° {recibo_num(p['id'])}", font=font(28, True), fill=ORO, anchor="mm")

    d.text((W / 2, 300 + DY), "MONTO ABONADO", font=font(22), fill=GRIS, anchor="mm")
    d.text((W / 2, 370 + DY), money(p["monto"]), font=font(76, True), fill=VERDE, anchor="mm")

    def fila(y, etiqueta, valor, color=OSCURO):
        d.text((PAD + 20, y), etiqueta, font=font(26), fill=GRIS, anchor="lm")
        d.text((W - PAD - 20, y), valor, font=font(28, True), fill=color, anchor="rm")
        d.line((PAD, y + 36, W - PAD, y + 36), fill=(243, 214, 228), width=2)

    fila(480 + DY, "Fecha y hora", fecha_larga(p["fecha"]))
    fila(555 + DY, "Cliente", p["cliente"][:26])
    fila(630 + DY, "Método de pago", p["metodo"])
    fila(705 + DY, "Saldo anterior", money(p["saldo_anterior"]))
    fila(780 + DY, "Monto abonado", money(p["monto"]), VERDE)

    d.rounded_rectangle((PAD, 850 + DY, W - PAD, 960 + DY), radius=20, fill=CLARO)
    d.text((W / 2, 885 + DY), "NUEVO SALDO", font=font(22), fill=GRIS, anchor="mm")
    if p["saldo_nuevo"] < -0.005:
        d.text((W / 2, 931 + DY), f"Saldo a favor {money(-p['saldo_nuevo'])}", font=font(40, True), fill=VERDE,
               anchor="mm")
    elif p["saldo_nuevo"] <= 0.005:
        d.text((W / 2, 931 + DY), "¡Cuenta al día!", font=font(44, True), fill=VERDE, anchor="mm")
    else:
        d.text((W / 2, 931 + DY), money(p["saldo_nuevo"]), font=font(44, True), fill=ROJO, anchor="mm")
    d.text((W / 2, 1005 + DY), "¡Gracias por su pago!", font=font(24), fill=GRIS, anchor="mm")
    dibujar_lema(d, W, 1070 + DY)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def png_a_pdf(png_bytes):
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=110)
    return buf.getvalue()


def texto_recibo(p):
    if p["saldo_nuevo"] < -0.005:
        estado = f"✅ *Saldo a favor: {money(-p['saldo_nuevo'])}*"
    elif p["saldo_nuevo"] <= 0.005:
        estado = "✅ Cuenta al día"
    else:
        estado = f"*Nuevo saldo: {money(p['saldo_nuevo'])}*"
    return (
        f"🧾 *Comprobante de pago {recibo_num(p['id'])}*\n"
        f"*{CFG['nombre_negocio']}*\n"
        f"📅 {fecha_larga(p['fecha'])}\n"
        f"👤 {p['cliente']}\n\n"
        f"Saldo anterior: {money(p['saldo_anterior'])}\n"
        f"*Abono recibido: {money(p['monto'])}* ({p['metodo']})\n"
        f"{estado}\n\n"
        f"¡Gracias por su pago! 🙏\n✨ _{CFG['lema'].strip('¡!')}_ ✨"
    )


def texto_recordatorio(r, n):
    cuota = min(float(r["cuota_quincenal"]), float(r["saldo"]))
    cuota_txt = f"tu cuota quincenal de {money(cuota)} " if cuota > 0 else "tu abono quincenal "
    return (
        f"Hola {r['nombre']} 👋, te saluda {CFG['nombre_negocio']}. "
        f"Te recordamos que {cuota_txt}de la quincena {n} está pendiente. "
        f"Tu saldo actual es {money(r['saldo'])}. "
        f"Puedes pagar por SINPE Móvil o en efectivo. ¡Gracias por tu confianza! 🙏"
        + linea_link(r["id"])
    )


def boton_whatsapp(texto, telefono, etiqueta="📲 Enviar por WhatsApp", primary=True):
    """Un toque abre WhatsApp en el chat del cliente con el mensaje ya escrito."""
    st.link_button(etiqueta, wa_link(telefono, texto), type="primary" if primary else "secondary")
    if not (telefono or "").strip():
        st.caption("Este cliente no tiene teléfono guardado: WhatsApp te dejará elegir el contacto.")


def datos_pedido(pid):
    ped = q1("SELECT p.*, c.nombre AS cliente, c.telefono FROM pedidos p "
             "LEFT JOIN clientes c ON c.id = p.cliente_id WHERE p.id=?", (pid,))
    items = q("SELECT nombre, precio, cantidad FROM pedido_items WHERE pedido_id=? ORDER BY id", (pid,))
    saldo = None
    if ped and ped["cliente_id"]:
        saldo = float(q1("SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
                         "FROM movimientos_credito WHERE cliente_id=?", (ped["cliente_id"],))[0])
    return ped, items, saldo


def texto_pedido(pid):
    ped, items, saldo = datos_pedido(pid)
    lineas = "\n".join(f"• {i['cantidad']} × {i['nombre']} — {money(i['precio'] * i['cantidad'])}" for i in items)
    if ped["forma_pago"] == "Crédito":
        pago = ("Pago: a crédito (ya sumado a tu cuenta)" if ped["cargado"]
                else "Pago: a crédito (se suma a tu cuenta al entregar)")
        extra = f"\nSaldo actual de tu cuenta: {saldo_txt(saldo)}" if ped["cargado"] and saldo is not None else ""
    elif ped["forma_pago"] == "Por definir":
        pago, extra = "Pago: lo confirmamos contigo", ""
    else:
        pago, extra = f"Pago: contado ({ped['metodo'] or 'Efectivo'})", ""
    return (f"🧾 *Comprobante de pedido #{pid}*\n*{CFG['nombre_negocio']}*\n"
            f"📅 {fecha_larga(ped['fecha'])}\n"
            + (f"👤 {ped['cliente']}\n" if ped["cliente"] else "")
            + f"Estado: {ped['estado']}\n\n{lineas}\n\n*Total: {money(ped['total'])}*\n{pago}{extra}\n\n"
            + (f"📸 Mira las fotos de tu pedido aquí: {link_cliente(ped['cliente_id'])}\n\n"
               if ped["cliente_id"] and ids_fotos_pedido(pid) and link_cliente(ped["cliente_id"]) else "")
            + f"¡Gracias por tu compra! 🛍️\n✨ _{CFG['lema'].strip('¡!')}_ ✨")


def texto_estado_cuenta(cid):
    ini, fin, n = quincena(ahora().date())
    r = resumen_clientes(ini, fin, cid)[0]
    movs = q("SELECT fecha, tipo, monto, descripcion FROM movimientos_credito WHERE cliente_id=? "
             "ORDER BY fecha DESC, id DESC LIMIT 6", (cid,))
    lineas = "\n".join(
        f"{etiqueta_mov(m)} {fecha_corta(m['fecha'])} · "
        f"{m['descripcion']} · {money(abs(m['monto']))}" for m in movs)
    if r["saldo"] < -0.005:
        cab, pie = f"*Saldo a favor: {money(-r['saldo'])}*", "Se descuenta de tu próxima compra."
    elif r["saldo"] <= 0.005:
        cab, pie = f"*Saldo pendiente: {money(0)}*", "✅ ¡Estás al día!"
    else:
        cab, pie = (f"*Saldo pendiente: {money(r['saldo'])}*",
                    f"Tu cuota quincenal es de {money(r['cuota_quincenal'])}.")
    return (f"📋 *Estado de cuenta*\n*{CFG['nombre_negocio']}*\n"
            f"👤 {r['nombre']}\n📅 {ahora().strftime('%d/%m/%Y')}\n\n"
            f"{cab}\n{pie}\n"
            + (f"\nÚltimos movimientos:\n{lineas}\n" if lineas else "")
            + f"\n¡Gracias por tu confianza! 🙏\n✨ _{CFG['lema'].strip('¡!')}_ ✨" + linea_link(cid))


def comprobante_pedido_png(pid):
    ped, items, saldo = datos_pedido(pid)
    W, PAD, DY = 800, 60, 110
    filas_base = 3 + (1 if ped["cliente"] else 0)
    H = (290 + DY) + 66 * filas_base + 56 + 62 * len(items) + 126 \
        + (110 if ped["forma_pago"] == "Crédito" else 0) + 230
    MAGENTA, VERDE, ROJO = (234, 74, 154), (22, 163, 74), (220, 38, 38)
    OSCURO, GRIS, CLARO, ORO = (59, 29, 36), (107, 114, 128), (253, 231, 241), (232, 194, 122)
    img = Image.new("RGB", (W, H), (251, 226, 239))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((30, 30, W - 30, H - 30), radius=28, fill="white")
    d.rounded_rectangle((30, 30, W - 30, 240 + DY), radius=28, fill=MAGENTA)
    d.rectangle((30, 140, W - 30, 240 + DY), fill=MAGENTA)
    d.line((PAD + 150, 232 + DY, W - PAD - 150, 232 + DY), fill=ORO, width=4)
    try:
        lg = Image.open(LOGO_CIRCULO).convert("RGBA").resize((130, 130), Image.LANCZOS)
        d.ellipse((W / 2 - 69, 45, W / 2 + 69, 183), fill="white")
        img.paste(lg, (int(W / 2 - 65), 49), lg)
    except OSError:
        pass
    d.text((W / 2, 95 + DY), CFG["nombre_negocio"][:30], font=font(42, True), fill="white", anchor="mm")
    d.text((W / 2, 155 + DY), "COMPROBANTE DE PEDIDO", font=font(24), fill=CLARO, anchor="mm")
    d.text((W / 2, 200 + DY), f"Pedido N° {pid}", font=font(28, True), fill=ORO, anchor="mm")

    y = 290 + DY

    def fila(etiqueta, valor, color=OSCURO, grande=False):
        nonlocal y
        d.text((PAD + 20, y), etiqueta, font=font(26), fill=GRIS, anchor="lm")
        d.text((W - PAD - 20, y), valor, font=font(30 if grande else 28, True), fill=color, anchor="rm")
        d.line((PAD, y + 34, W - PAD, y + 34), fill=(243, 214, 228), width=2)
        y += 66

    fila("Fecha y hora", fecha_larga(ped["fecha"]))
    if ped["cliente"]:
        fila("Cliente", ped["cliente"][:26])
    fila("Estado", ped["estado"])
    fila("Pago", ped["forma_pago"] if ped["forma_pago"] in ("Crédito", "Por definir")
         else f"Contado · {ped['metodo'] or 'Efectivo'}")
    y += 10
    d.text((PAD + 20, y), "ARTÍCULOS", font=font(22, True), fill=MAGENTA, anchor="lm")
    y += 46
    for it in items:
        d.text((PAD + 20, y), f"{it['cantidad']} × {it['nombre']}"[:30], font=font(26), fill=OSCURO, anchor="lm")
        d.text((W - PAD - 20, y), money(it["precio"] * it["cantidad"]), font=font(26, True), fill=OSCURO, anchor="rm")
        y += 62
    y += 6
    d.rounded_rectangle((PAD, y, W - PAD, y + 100), radius=20, fill=CLARO)
    d.text((W / 2, y + 30), "TOTAL DEL PEDIDO", font=font(22), fill=GRIS, anchor="mm")
    d.text((W / 2, y + 71), money(ped["total"]), font=font(44, True), fill=VERDE, anchor="mm")
    y += 120
    if ped["forma_pago"] == "Crédito":
        d.text((W / 2, y + 12), "SALDO ACTUAL DE TU CUENTA" if ped["cargado"]
               else "SE SUMA A TU CUENTA AL ENTREGAR", font=font(22), fill=GRIS, anchor="mm")
        if ped["cargado"] and saldo is not None:
            d.text((W / 2, y + 62), saldo_txt(saldo), font=font(40, True), fill=ROJO if saldo > 0.005 else VERDE, anchor="mm")
        y += 110
    d.text((W / 2, H - 185), "¡Gracias por tu compra!", font=font(24), fill=GRIS, anchor="mm")
    dibujar_lema(d, W, H - 125)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def mostrar_comprobante_pedido(pid, prefijo):
    ped, _, _ = datos_pedido(pid)
    if ped is None:
        st.warning("No se encontró el pedido.")
        return
    png = comprobante_pedido_png(pid)
    boton_enviar_imagen(png, f"pedido_{pid}.png", texto_pedido(pid), ped["telefono"])
    boton_whatsapp(texto_pedido(pid), ped["telefono"], "💬 Solo texto, directo al chat del cliente", primary=False)
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        st.image(png)
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ Descargar PNG", png, f"pedido_{pid}.png", "image/png", key=f"ppng_{prefijo}")
    c2.download_button("📄 Descargar PDF", png_a_pdf(png), f"pedido_{pid}.pdf", "application/pdf",
                       key=f"ppdf_{prefijo}")


def estado_cuenta_png(cid):
    ini, fin, n = quincena(ahora().date())
    r = resumen_clientes(ini, fin, cid)[0]
    movs = q("SELECT fecha, tipo, monto, descripcion FROM movimientos_credito WHERE cliente_id=? "
             "ORDER BY fecha DESC, id DESC LIMIT 6", (cid,))
    W, PAD, DY = 800, 60, 110
    H = (290 + DY) + 66 * 3 + 150 + 60 + 58 * max(len(movs), 1) + 230
    MAGENTA, VERDE, ROJO = (234, 74, 154), (22, 163, 74), (220, 38, 38)
    OSCURO, GRIS, CLARO = (59, 29, 36), (107, 114, 128), (253, 231, 241)
    img = Image.new("RGB", (W, H), (251, 226, 239))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((30, 30, W - 30, H - 30), radius=28, fill="white")
    dibujar_encabezado(img, d, W, DY, "ESTADO DE CUENTA", ahora().strftime("%d/%m/%Y"))
    y = 290 + DY

    def fila(etiqueta, valor):
        nonlocal y
        d.text((PAD + 20, y), etiqueta, font=font(26), fill=GRIS, anchor="lm")
        d.text((W - PAD - 20, y), valor, font=font(28, True), fill=OSCURO, anchor="rm")
        d.line((PAD, y + 34, W - PAD, y + 34), fill=(243, 214, 228), width=2)
        y += 66

    fila("Cliente", r["nombre"][:26])
    fila("Cuota quincenal", money(r["cuota_quincenal"]))
    fila("Último abono", fecha_corta(r["ultimo_abono"]))
    y += 8
    d.rounded_rectangle((PAD, y, W - PAD, y + 120), radius=20, fill=CLARO)
    d.text((W / 2, y + 32), "SALDO A FAVOR" if r["saldo"] < -0.005 else "SALDO PENDIENTE",
           font=font(22), fill=GRIS, anchor="mm")
    if r["saldo"] < -0.005:
        d.text((W / 2, y + 82), money(-r["saldo"]), font=font(50, True), fill=VERDE, anchor="mm")
    elif r["saldo"] <= 0.005:
        d.text((W / 2, y + 82), "¡Estás al día!", font=font(46, True), fill=VERDE, anchor="mm")
    else:
        d.text((W / 2, y + 82), money(r["saldo"]), font=font(50, True), fill=ROJO, anchor="mm")
    y += 160
    d.text((PAD + 20, y), "ÚLTIMOS MOVIMIENTOS", font=font(22, True), fill=MAGENTA, anchor="lm")
    y += 48
    if not movs:
        d.text((PAD + 20, y), "Sin movimientos todavía", font=font(24), fill=GRIS, anchor="lm")
        y += 58
    for m in movs:
        cargo = es_cargo(m)
        d.text((PAD + 20, y), f"{fecha_corta(m['fecha'])[:5]}  {m['descripcion']}"[:30], font=font(21),
               fill=OSCURO, anchor="lm")
        d.text((W - PAD - 20, y), ("+ " if cargo else "− ") + money(abs(m["monto"])), font=font(24, True),
               fill=ROJO if cargo else VERDE, anchor="rm")
        y += 58
    d.text((W / 2, H - 185), "¡Gracias por tu confianza!", font=font(24), fill=GRIS, anchor="mm")
    dibujar_lema(d, W, H - 125)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def boton_enviar_imagen(png, nombre_archivo, texto, telefono, etiqueta="📲 Enviar con imagen por WhatsApp",
                        mime="image/png"):
    """Abre el menú de compartir del celular con la imagen y el mensaje (elige WhatsApp y el chat).
    Si el aparato no lo permite, descarga la imagen y abre el chat del cliente con el texto."""
    datos = {"b64": base64.b64encode(png).decode(), "name": nombre_archivo, "text": texto, "mime": mime,
             "wa": wa_link(telefono, texto), "label": etiqueta}
    cuerpo = json.dumps(datos).replace("</", "<\\/")
    components.html(f"""
    <button id="b" style="width:100%;height:52px;border:0;border-radius:12px;font:600 16px Poppins,Arial,sans-serif;
      color:#fff;background:linear-gradient(135deg,#f0529f,#e0368f);cursor:pointer"></button>
    <script>
    const D = {cuerpo};
    const b = document.getElementById('b'); b.textContent = D.label;
    b.onclick = async () => {{
      const bin = atob(D.b64), arr = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
      const file = new File([arr], D.name, {{type: D.mime}});
      try {{
        if (navigator.canShare && navigator.canShare({{files: [file]}})) {{
          await navigator.share({{files: [file], text: D.text}}); return;
        }}
      }} catch (e) {{ if (e && e.name === 'AbortError') return; }}
      const a = document.createElement('a'); a.href = 'data:' + D.mime + ';base64,' + D.b64; a.download = D.name;
      document.body.appendChild(a); a.click(); a.remove();
      window.open(D.wa, '_blank');
    }};
    </script>""", height=64)


def abonos_del_saldo(cid):
    """Ids de los abonos (pagos) del saldo actual: los hechos desde la última vez que la cuenta
    estuvo en cero y empezó una deuda nueva. Si la cuenta ya está saldada, los de la deuda que se saldó."""
    movs = q("SELECT tipo, monto, pago_id FROM movimientos_credito WHERE cliente_id=? ORDER BY fecha, id", (cid,))
    acum, ids = 0.0, []
    for m in movs:
        if m["tipo"] == "CARGO" and acum <= 0.005:
            ids = []  # empieza una deuda nueva
        acum += m["monto"] if m["tipo"] == "CARGO" else -m["monto"]
        if m["tipo"] == "ABONO" and m["pago_id"] and m["monto"] > 0:
            ids.append(m["pago_id"])
    return ids


def pagos_por_ids(ids):
    if not ids:
        return []
    marcas = ",".join("?" * len(ids))
    return q(f"SELECT p.*, c.nombre AS cliente, c.telefono FROM pagos p JOIN clientes c ON c.id=p.cliente_id "
             f"WHERE p.id IN ({marcas}) ORDER BY p.fecha, p.id", tuple(ids))


def texto_varios_abonos(cid, ids):
    pagos = pagos_por_ids(ids)
    if not pagos:
        return ""
    total = sum(p["monto"] for p in pagos)
    saldo = float(q1("SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
                     "FROM movimientos_credito WHERE cliente_id=?", (cid,))[0])
    lineas = "\n".join(f"• {fecha_corta(p['fecha'])} · {recibo_num(p['id'])} · {p['metodo']} · {money(p['monto'])}"
                       for p in pagos)
    estado = "✅ Cuenta al día" if saldo <= 0.005 else f"*Saldo actual: {saldo_txt(saldo)}*"
    return (f"🧾 *Resumen de abonos*\n*{CFG['nombre_negocio']}*\n👤 {pagos[0]['cliente']}\n\n{lineas}\n\n"
            f"*Total abonado: {money(total)}*\n{estado}\n\n"
            f"¡Gracias por su pago! 🙏\n✨ _{CFG['lema'].strip('¡!')}_ ✨")


def resumen_abonos_png(cid, ids):
    pagos = pagos_por_ids(ids)
    total = sum(p["monto"] for p in pagos)
    saldo = float(q1("SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
                     "FROM movimientos_credito WHERE cliente_id=?", (cid,))[0])
    W, PAD, DY = 800, 60, 110
    H = (290 + DY) + 66 + 70 + 58 * len(pagos) + 270 + 190
    MAGENTA, VERDE, ROJO = (234, 74, 154), (22, 163, 74), (220, 38, 38)
    OSCURO, GRIS, CLARO = (59, 29, 36), (107, 114, 128), (253, 231, 241)
    img = Image.new("RGB", (W, H), (251, 226, 239))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((30, 30, W - 30, H - 30), radius=28, fill="white")
    dibujar_encabezado(img, d, W, DY, "RESUMEN DE ABONOS", ahora().strftime("%d/%m/%Y"))
    y = 290 + DY
    d.text((PAD + 20, y), "Cliente", font=font(26), fill=GRIS, anchor="lm")
    d.text((W - PAD - 20, y), pagos[0]["cliente"][:26], font=font(28, True), fill=OSCURO, anchor="rm")
    d.line((PAD, y + 34, W - PAD, y + 34), fill=(243, 214, 228), width=2)
    y += 76
    d.text((PAD + 20, y), "ABONOS", font=font(22, True), fill=MAGENTA, anchor="lm")
    y += 48
    for p in pagos:
        d.text((PAD + 20, y), f"{fecha_corta(p['fecha'])[:5]}  {recibo_num(p['id'])}  {p['metodo']}"[:34],
               font=font(22), fill=OSCURO, anchor="lm")
        d.text((W - PAD - 20, y), money(p["monto"]), font=font(26, True), fill=VERDE, anchor="rm")
        y += 58
    y += 8
    d.rounded_rectangle((PAD, y, W - PAD, y + 100), radius=20, fill=CLARO)
    d.text((W / 2, y + 28), f"TOTAL ABONADO ({len(pagos)})", font=font(22), fill=GRIS, anchor="mm")
    d.text((W / 2, y + 68), money(total), font=font(44, True), fill=VERDE, anchor="mm")
    y += 125
    d.rounded_rectangle((PAD, y, W - PAD, y + 100), radius=20, fill=CLARO)
    d.text((W / 2, y + 28), "SALDO A FAVOR" if saldo < -0.005 else "SALDO ACTUAL", font=font(22), fill=GRIS, anchor="mm")
    if saldo <= 0.005:
        d.text((W / 2, y + 68), "¡Cuenta al día!" if saldo > -0.005 else money(-saldo), font=font(40, True),
               fill=VERDE, anchor="mm")
    else:
        d.text((W / 2, y + 68), money(saldo), font=font(44, True), fill=ROJO, anchor="mm")
    d.text((W / 2, H - 185), "¡Gracias por su pago!", font=font(24), fill=GRIS, anchor="mm")
    dibujar_lema(d, W, H - 125)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def enviar_varios_abonos(cid, abono_actual, prefijo):
    """Opción de mandar al cliente varios abonos juntos: todos los de su saldo o los que se elijan."""
    todos = abonos_del_saldo(cid)
    if len(todos) < 2:
        return
    if not st.toggle(f"📚 Enviar varios abonos juntos ({len(todos)} de este saldo)", key=f"tvarios_{prefijo}"):
        return
    pagos = {p["id"]: p for p in pagos_por_ids(todos)}
    modo = st.radio("¿Cuáles enviar?", ["Todos los abonos de este saldo", "Los que yo escoja"],
                    key=f"vmodo_{prefijo}")
    if modo.startswith("Todos"):
        ids = todos
    else:
        etq = {i: f"{recibo_num(i)} · {fecha_corta(pagos[i]['fecha'])} · {pagos[i]['metodo']} · "
                  f"{money(pagos[i]['monto'])}" for i in todos}
        ids = st.multiselect("Marca los abonos", todos, default=[abono_actual] if abono_actual in todos else [],
                             format_func=etq.get, key=f"vsel_{prefijo}")
    if not ids:
        st.info("Elige al menos un abono.")
        return
    ids = sorted(ids, key=lambda i: (pagos[i]["fecha"], i))
    png = resumen_abonos_png(cid, ids)
    texto = texto_varios_abonos(cid, ids)
    tel = pagos[ids[0]]["telefono"]
    st.caption(_concordar(f"Se enviarán {len(ids)} abono(s) por un total de {money(sum(pagos[i]['monto'] for i in ids))}."))
    boton_enviar_imagen(png, f"abonos_{cid}.png", texto, tel, "📲 Enviar resumen con imagen por WhatsApp")
    boton_whatsapp(texto, tel, "💬 Solo texto, directo al chat del cliente", primary=False)
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        st.image(png)
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ Descargar PNG", png, f"abonos_{cid}.png", "image/png", key=f"vpng_{prefijo}")
    c2.download_button("📄 Descargar PDF", png_a_pdf(png), f"abonos_{cid}.pdf", "application/pdf",
                       key=f"vpdf_{prefijo}")


def mostrar_comprobante(pid, prefijo):
    p = datos_recibo(pid)
    if p is None:
        st.warning("No se encontró el comprobante.")
        return
    png = comprobante_png(p)
    boton_enviar_imagen(png, f"{recibo_num(pid)}.png", texto_recibo(p), p["telefono"])
    boton_whatsapp(texto_recibo(p), p["telefono"], "💬 Solo texto, directo al chat del cliente", primary=False)
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        st.image(png)
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ Descargar PNG", png, f"{recibo_num(pid)}.png", "image/png", key=f"png_{prefijo}")
    c2.download_button("📄 Descargar PDF", png_a_pdf(png), f"{recibo_num(pid)}.pdf",
                       "application/pdf", key=f"pdf_{prefijo}")
    with st.expander("📋 Ver o copiar el texto del mensaje"):
        st.code(texto_recibo(p), language=None, wrap_lines=True)
    enviar_varios_abonos(p["cliente_id"], pid, prefijo)


# ═══════════════════════════════════════════════════════════════
# Elementos gráficos (logo, iconos, banner)
# ═══════════════════════════════════════════════════════════════
ICONS = {
    "bag": '<path d="M5 8h14l1 12H4z"/><path d="M9 8V6.5a3 3 0 0 1 6 0V8"/>',
    "users": '<circle cx="9" cy="8" r="3"/><path d="M3 19c0-3 2.7-5 6-5s6 2 6 5"/>'
             '<circle cx="17" cy="9" r="2.3"/><path d="M17 14c2.5 0 4 1.5 4 4"/>',
    "dollar": '<path d="M12 3v18"/><path d="M16.5 7c-.8-1.3-2.4-2-4.5-2-2.6 0-4 1.2-4 2.8s1.4 2.5 4 3 4 1.3 4 3.2-1.5 3-4 3c-2.1 0-3.8-.7-4.7-2"/>',
    "bars": '<rect x="4" y="12" width="4" height="8" rx="1"/><rect x="10" y="4" width="4" height="16" rx="1"/>'
            '<rect x="16" y="9" width="4" height="11" rx="1"/>',
    "cart": '<path d="M3 4h2l2.5 11h10L20 7H6.5"/><circle cx="9" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/>',
    "tag": '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.3"/>',
    "coins": '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v5c0 1.7 3.1 3 7 3s7-1.3 7-3V6"/>'
             '<path d="M5 11v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/>',
    "bolt": '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
    "bell": '<path d="M6 17v-6a6 6 0 0 1 12 0v6l1.5 2h-15z"/><path d="M10 21a2 2 0 0 0 4 0"/>',
}


def svg(name, size=34):
    return (f'<svg viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" stroke="currentColor" '
            f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')


def swoosh(uid, w=260, heart=True):
    corazon = ('<path d="M228 8c-4-6-14-2-10 7 3 6 10 10 10 10s7-4 10-10c4-9-6-13-10-7z" '
               f'stroke="url(#{uid})" fill="none" stroke-width="2.5" stroke-linejoin="round"/>') if heart else ""
    return flat(f'''<svg viewBox="0 0 260 46" width="{w}" class="swoosh">
      <defs><linearGradient id="{uid}" x1="0" x2="1">
        <stop offset="0" stop-color="#f3d38a"/><stop offset=".5" stop-color="#c8903a"/>
        <stop offset="1" stop-color="#f3d38a"/></linearGradient></defs>
      <path d="M4 38C60 46 120 18 190 30c20 4 28-2 36-12" stroke="url(#{uid})" fill="none"
        stroke-width="2.6" stroke-linecap="round"/>{corazon}</svg>''')


def logo_html(dark=False):
    cls = "logo dark" if dark else "logo"
    return flat(f'''<div class="{cls}">
      <svg viewBox="0 0 80 92" width="62" class="logo-bag">
        <path d="M16 32h48l5 54H11z" fill="none" stroke="#e8c27a" stroke-width="3" stroke-linejoin="round"/>
        <path d="M28 32V24a12 12 0 0 1 24 0v8" fill="none" stroke="#e8c27a" stroke-width="3"/>
        <path d="M40 74C24 64 22 52 30 48c5-2 9 1 10 4 1-3 5-6 10-4 8 4 6 16-10 26z" fill="#f472b6"/>
        <rect x="52" y="76" width="10" height="9" rx="2" fill="#e8c27a"/></svg>
      <div class="script">Compulsivas</div>
      <div class="sub">SHOWROOM</div>
      {swoosh("gl" + ("d" if dark else "l"), 170, heart=False)}</div>''')


def banner_html():
    logo = logo_circ_uri()
    izq = '<img class="bnr-logo" src="' + logo + '" alt="Compulsivas Showroom">' if logo else ""
    return flat('<div class="banner">' + izq + '''
      <div class="bnr-text"><div class="script">Compulsivas</div>
        <div class="sub">SHOWROOM</div>''' + swoosh("gb", 280, heart=False)
                + '<div class="bnr-lema">' + h(CFG["lema"]) + '</div></div></div>')


# ═══════════════════════════════════════════════════════════════
# Navegación (callbacks)
# ═══════════════════════════════════════════════════════════════


def go(pagina):
    st.session_state["nav"] = pagina
    if pagina == "Clientes":
        st.session_state["cli_sel"] = None


def salir():
    st.session_state["auth"] = False


def ir_a_pago(cid):
    st.session_state["pago_cliente"] = cid
    st.session_state["nav"] = "Abonos"


def ir_a_pedido(cid):
    st.session_state["ped_forma"] = "Crédito"
    st.session_state["ped_cli"] = cid
    st.session_state["ped_open"] = True
    st.session_state["nav"] = "Pedidos"


def abrir_cuenta(cid):
    st.session_state["cli_sel"] = cid
    st.session_state["nav"] = "Clientes"


def cerrar_cuenta():
    st.session_state["cli_sel"] = None


# ═══════════════════════════════════════════════════════════════
# Páginas
# ═══════════════════════════════════════════════════════════════


def page_inicio():
    hoy = ahora().date()
    mi, mf = mes_rango(hoy)
    activos = q1("SELECT COUNT(*) FROM pedidos WHERE estado NOT IN ('Entregado','Cancelado')")[0]
    nclientes = q1("SELECT COUNT(*) FROM clientes")[0]
    abonos, ventas = abonos_rango(mi, mf), ventas_rango(mi, mf)
    compras, gastos = compras_rango(mi, mf), gastos_rango(mi, mf)
    avisos = alertas()
    with st.container(key="topbar"):
        izq, der = st.columns([1, 1])
        izq.markdown(flat(f'''<div class="hello">¡Bienvenida!</div>
            <div class="panel">Panel de Administración</div>{swoosh("gh", 270)}'''), unsafe_allow_html=True)
        with der:
            with st.container(key="topicons"):
                with st.popover(" ", icon=":material/notifications:", help="Notificaciones"):
                    if not avisos:
                        st.success("Todo al día. No hay notificaciones.")
                    for i, (texto, destino) in enumerate(avisos):
                        st.markdown(f"🔔 {texto}")
                        st.button(f"Ver {destino}", key=f"av_{i}", on_click=go, args=(destino,),
                                  use_container_width=True)
                st.markdown('<div class="circ pink"><svg viewBox="0 0 24 24" width="28" height="28" fill="#e0368f">'
                            '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7z"/></svg></div>'
                            + ('<span class="dot"></span>' if avisos else ""), unsafe_allow_html=True)
    st.markdown(flat(f'''
    <div class="kgrid">
      <div class="kcard">{svg("bag")}<div class="kl">Pedidos</div><div class="kv">{activos}</div></div>
      <div class="kcard">{svg("users")}<div class="kl">Clientes</div><div class="kv">{nclientes}</div></div>
      <div class="kcard">{svg("dollar")}<div class="kl">Abonos</div><div class="kv">{h(money(abonos))}</div></div>
      <div class="kcard">{svg("bars")}<div class="kl">Ventas</div><div class="kv">{h(money(ventas))}</div></div>
    </div>
    <div class="sec">{svg("bolt", 30)}<span>Accesos rápidos</span></div>'''), unsafe_allow_html=True)

    with st.container(key="qa"):
        a, b, c = st.columns(3)
        a.button("Registrar Compra", key="qa_compra", type="primary", icon=":material/add_shopping_cart:",
                 on_click=go, args=("Compras",))
        b.button("Clientes y Expedientes", key="qa_clientes", icon=":material/groups:",
                 on_click=go, args=("Clientes",))
        c.button("Gestor de Pedidos", key="qa_pedidos", icon=":material/checklist:",
                 on_click=go, args=("Pedidos",))
        d, e, f = st.columns(3)
        d.button("Registrar Abonos", key="qa_abonos", icon=":material/payments:",
                 on_click=go, args=("Abonos",))
        e.button("Cobros", key="qa_cobros", icon=":material/toll:", on_click=go, args=("Cobros",))
        f.button("Finanzas y Reportes", key="qa_reportes", icon=":material/bar_chart:",
                 on_click=go, args=("Reportes",))

    st.markdown(flat(f'''
    <div class="sec"><svg viewBox="0 0 24 24" width="30" height="30" fill="#ea4a9a">
      <rect x="3" y="12" width="5" height="9" rx="1"/><rect x="10" y="4" width="5" height="17" rx="1"/>
      <rect x="17" y="9" width="4" height="12" rx="1"/></svg><span>Resumen del mes</span></div>
    <div class="rcard">
      <div>{svg("cart", 38)}<div class="kl">Compras</div><div class="kv">{h(money(compras))}</div></div>
      <div>{svg("tag", 38)}<div class="kl">Ventas</div><div class="kv">{h(money(ventas))}</div></div>
      <div>{svg("coins", 38)}<div class="kl">Gastos</div><div class="kv">{h(money(gastos))}</div></div>
    </div>'''), unsafe_allow_html=True)
    st.markdown(banner_html(), unsafe_allow_html=True)



# ── Exportar a Excel (.xlsx real: números, formato ₡, filtros, anchos, totales) ──
def _celda_segura(v):
    return v


def excel_bytes(hojas):
    """hojas: lista de dicts {nombre, filas (lista de dict), dinero (cols en ₡), totales (cols a sumar), enteros}.
    Devuelve los bytes de un .xlsx con encabezado rosa, fila congelada, filtro, anchos y fila de totales."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    fino = Side(style="thin", color="F3C4DC")
    for h_ in hojas:
        ws = wb.create_sheet(re.sub(r"[\/*?:\[\]]", "", h_["nombre"])[:31] or "Hoja")
        filas = h_["filas"]
        cols = list(filas[0].keys()) if filas else list(h_.get("columnas", ["Sin datos"]))
        dinero, totales = set(h_.get("dinero", ())), set(h_.get("totales", ()))
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="EA4A9A")
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for f in filas:
            ws.append([f.get(k) for k in cols])
            for c in ws[ws.max_row]:  # un texto como «=2+2» se guarda como texto, nunca como fórmula
                if isinstance(c.value, str) and c.value[:1] in ("=", "+", "-", "@"):
                    c.data_type = "s"
        n = len(filas)
        for j, k in enumerate(cols, 1):
            letra = get_column_letter(j)
            largo = max([len(str(k))] + [len(str(f.get(k) if f.get(k) is not None else "")) for f in filas[:300]])
            ws.column_dimensions[letra].width = min(max(11, largo + 3), 50)
            for i in range(2, n + 2):
                celda = ws.cell(row=i, column=j)
                celda.border = Border(bottom=fino)
                if k in dinero:
                    celda.number_format = '"₡"#,##0'
                elif isinstance(celda.value, float) and celda.value.is_integer():
                    celda.value = int(celda.value)
                if i % 2 == 1:
                    celda.fill = PatternFill("solid", fgColor="FFF5FA")
        if n and totales:
            fila_t = n + 2
            ws.cell(row=fila_t, column=1, value="TOTAL").font = Font(bold=True)
            for j, k in enumerate(cols, 1):
                if k in totales:
                    letra = get_column_letter(j)
                    c = ws.cell(row=fila_t, column=j, value=f"=SUM({letra}2:{letra}{n + 1})")
                    c.font = Font(bold=True)
                    c.fill = PatternFill("solid", fgColor="FCE0EE")
                    c.number_format = '"₡"#,##0' if k in dinero else "#,##0"
        if n and h_.get("sumas_por_tipo"):  # p. ej. cargos y abonos por separado (sumarlos juntos no tiene sentido)
            col_tipo, col_monto = h_["sumas_por_tipo"]
            lt, lm = get_column_letter(cols.index(col_tipo) + 1), get_column_letter(cols.index(col_monto) + 1)
            for k, tipo in enumerate(("CARGO", "ABONO")):
                fila_t = n + 2 + k
                ws.cell(row=fila_t, column=1, value=f"TOTAL {tipo}S").font = Font(bold=True)
                c = ws.cell(row=fila_t, column=cols.index(col_monto) + 1,
                            value=f'=SUMIF({lt}2:{lt}{n + 1},"{tipo}",{lm}2:{lm}{n + 1})')
                c.font = Font(bold=True)
                c.fill = PatternFill("solid", fgColor="FCE0EE")
                c.number_format = '"₡"#,##0'
        ws.freeze_panes = "A2"
        if n:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{n + 1}"
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def boton_excel(etiqueta, hojas, nombre_archivo, key):
    """Botón de descarga que arma el Excel solo si la persona lo pide (no en cada recarga)."""
    if st.toggle(f"Preparar {etiqueta}", key=f"{key}_prep"):
        try:
            st.download_button(f"⬇️ {etiqueta} (Excel)", excel_bytes(hojas), nombre_archivo, XLSX_MIME, key=key)
        except ImportError:
            st.error("Falta instalar «openpyxl» para exportar a Excel.")


def hojas_del_mes(ini, fin):
    p = (ini.isoformat(), fin.isoformat())
    def filas(sql):
        return [dict(r) for r in q(sql, p)]
    return [
        {"nombre": "Movimientos de crédito", "dinero": ["Monto"], "sumas_por_tipo": ("Tipo", "Monto"), "filas": [
            {"Fecha": fecha_corta(r["fecha"]), "Cliente": r["cliente"], "Tipo": r["tipo"],
             "Monto": r["monto"], "Detalle": r["descripcion"]} for r in filas(
                "SELECT m.fecha, c.nombre AS cliente, m.tipo, m.monto, m.descripcion FROM movimientos_credito m "
                "JOIN clientes c ON c.id=m.cliente_id WHERE date(m.fecha) BETWEEN ? AND ? ORDER BY m.fecha")]},
        {"nombre": "Ventas de contado", "dinero": ["Total"], "totales": ["Total"], "filas": [
            {"Fecha": fecha_corta(r["fecha"]), "Total": r["total"], "Método": r["metodo"], "Detalle": r["detalle"]}
            for r in filas("SELECT fecha, total, metodo, detalle FROM ventas_contado "
                           "WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha")]},
        {"nombre": "Compras", "dinero": ["Monto"], "totales": ["Monto"], "filas": [
            {"Fecha": fecha_corta(r["fecha"]), "Proveedor": r["proveedor"], "Descripción": r["descripcion"],
             "Monto": r["monto"], "Método": r["metodo"]}
            for r in filas("SELECT fecha, proveedor, descripcion, monto, metodo FROM compras "
                           "WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha")]},
        {"nombre": "Gastos", "dinero": ["Monto"], "totales": ["Monto"], "filas": [
            {"Fecha": fecha_corta(r["fecha"]), "Categoría": r["categoria"], "Descripción": r["descripcion"],
             "Monto": r["monto"], "Método": r["metodo"]}
            for r in filas("SELECT fecha, categoria, descripcion, monto, metodo FROM gastos "
                           "WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha")]},
    ]


def hoja_inventario():
    filas = []
    for r in q("SELECT id, nombre, categoria, precio, costo, stock, visible FROM productos ORDER BY nombre"):
        vs = variantes(r["id"])
        filas.append({"Producto": r["nombre"], "Categoría": r["categoria"], "Precio": r["precio"],
                      "Costo": r["costo"], "Ganancia": r["precio"] - r["costo"], "Stock": r["stock"],
                      "Valor a costo": r["costo"] * r["stock"],
                      "Variantes": "; ".join(f"{etiqueta_variante(v)}: {v['stock']}" for v in vs),
                      "En catálogo": "Sí" if r["visible"] else "No"})
    return {"nombre": "Inventario", "filas": filas, "dinero": ["Precio", "Costo", "Ganancia", "Valor a costo"],
            "totales": ["Stock", "Valor a costo"]}


def hoja_clientes():
    ini_q, fin_q = quincena(ahora().date())[:2]
    filas = [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or "", "Cuota quincenal": r["cuota_quincenal"],
              "Saldo": r["saldo"], "Abonado esta quincena": r["abonado_q"],
              "Último abono": fecha_corta(r["ultimo_abono"]) if r["ultimo_abono"] else ""}
             for r in sorted(resumen_clientes(ini_q, fin_q), key=lambda x: x["nombre"].lower())]
    return {"nombre": "Clientes", "filas": filas, "dinero": ["Cuota quincenal", "Saldo", "Abonado esta quincena"],
            "totales": ["Saldo", "Abonado esta quincena"]}


# ── Cobros ──────────────────────────────────────────────────────
def page_cobros():
    hoy = ahora().date()
    ini, fin, n = quincena(hoy)
    filas = resumen_clientes(ini, fin)
    con_saldo = [r for r in filas if r["saldo"] > 0.005]
    pendientes = [r for r in con_saldo if r["abonado_q"] <= 0]
    al_dia = [r for r in con_saldo if r["abonado_q"] > 0]
    cuotas_pend = sum(min(r["cuota_quincenal"], r["saldo"]) for r in pendientes)

    titulo("Pendientes de Cobro (Quincena Actual)", f"{quincena_label(hoy)} · Hoy {hoy.strftime('%d/%m/%Y')}")
    kpi_grid([
        ("Total por cobrar", money(sum(r["saldo"] for r in con_saldo)), "blue"),
        ("Pendientes esta quincena", len(pendientes), "red" if pendientes else "green"),
        ("Ya abonaron", len(al_dia), "green"),
        ("Cobrado en la quincena", money(sum(r["abonado_q"] for r in filas)), "green"),
    ])

    sin_deuda = [r for r in filas if r["saldo"] <= 0.005]
    t_pend, t_pago, t_deben, t_cero = st.tabs([
        f"🔴 No han pagado ({len(pendientes)})", f"✅ Ya pagaron ({len(al_dia)})",
        f"💳 Todos los que deben ({len(con_saldo)})", f"🎉 Sin deuda ({len(sin_deuda)})"])

    with t_pend:
        st.caption("Clientes con saldo que todavía no han abonado en la quincena actual.")
        if not pendientes:
            st.success("🎉 ¡Todo al día! Ningún cliente con saldo está pendiente esta quincena.")
        else:
            st.caption(f"Cuotas por cobrar en esta quincena: **{money(cuotas_pend)}**")
            dias = (hoy - ini).days
            for r in pendientes:
                if dias == 0:
                    estado, tono = "Toca cobrar hoy", "amber"
                elif dias < 5:
                    estado, tono = f"Pendiente · {dias} d", "amber"
                else:
                    estado, tono = f"Atrasado {dias} días", "red"
                with st.container(border=True):
                    st.markdown(flat(
                        f'<div class="chead"><span class="cname">{h(r["nombre"])}</span>'
                        f'<span class="badge {tono}">{h(estado)}</span></div>'
                        f'<div class="cgrid">'
                        f'<div><small>Cuota quincenal</small><b>{h(money(r["cuota_quincenal"]))}</b></div>'
                        f'<div><small>Saldo total</small><b>{h(money(r["saldo"]))}</b></div>'
                        f'<div><small>Último abono</small><b>{fecha_corta(r["ultimo_abono"])}</b></div></div>'),
                        unsafe_allow_html=True)
                    b1, b2 = st.columns(2)
                    b1.button("💵 Registrar abono", key=f"ab_{r['id']}", type="primary",
                              on_click=ir_a_pago, args=(r["id"],))
                    b2.link_button("📲 Enviar recordatorio por WhatsApp",
                                   wa_link(r["telefono"], texto_recordatorio(r, n)))


    with t_pago:
        if not al_dia:
            st.info("Nadie con saldo ha abonado todavía en esta quincena.")
        for r in al_dia:
            st.markdown(flat(
                f'<div class="chead"><span class="cname">{h(r["nombre"])}</span>'
                f'<span class="badge green">Abonó {h(money(r["abonado_q"]))}</span></div>'),
                unsafe_allow_html=True)

    with t_deben:
        if not con_saldo:
            st.success("Ningún cliente tiene saldo pendiente.")
        else:
            df = pd.DataFrame([{
                "Cliente": r["nombre"], "Debe": money(r["saldo"]), "Cuota": money(r["cuota_quincenal"]),
                "Quincena actual": "✅ Pagó" if r["abonado_q"] > 0 else "🔴 No ha pagado",
                "Último abono": fecha_corta(r["ultimo_abono"])}
                for r in sorted(con_saldo, key=lambda x: -x["saldo"])])
            st.dataframe(df, hide_index=True, use_container_width=True)
            boton_excel("lista de quienes deben", [{
                "nombre": "Clientes que deben", "dinero": ["Debe", "Cuota"], "totales": ["Debe"],
                "filas": [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or "", "Debe": r["saldo"],
                           "Cuota": r["cuota_quincenal"],
                           "Quincena actual": "Pagó" if r["abonado_q"] > 0 else "No ha pagado",
                           "Último abono": fecha_corta(r["ultimo_abono"]) if r["ultimo_abono"] else ""}
                          for r in sorted(con_saldo, key=lambda x: -x["saldo"])]}],
                f"clientes_que_deben_{hoy:%Y_%m_%d}.xlsx", "dl_deben")

    with t_cero:
        if not sin_deuda:
            st.info("Todos los clientes tienen saldo pendiente.")
        for r in sin_deuda:
            etq = f"A favor {money(-r['saldo'])}" if r["saldo"] < -0.005 else "Sin deuda"
            st.markdown(flat(
                f'<div class="chead"><span class="cname">{h(r["nombre"])}</span>'
                f'<span class="badge green">{h(etq)}</span></div>'), unsafe_allow_html=True)


# ── Importar clientes con su saldo (Excel / CSV) ────────────────
COLUMNAS_CLIENTES = [("Nombre", "nombre"), ("Teléfono", "telefono"), ("Saldo", "saldo"),
                     ("Cuota quincenal", "cuota")]
SINONIMOS_CLIENTES = {
    "nombre": {"nombre", "cliente", "nombre completo", "nombre del cliente"},
    "telefono": {"telefono", "tel", "celular", "whatsapp", "numero", "movil"},
    "saldo": {"saldo", "deuda", "credito", "debe", "por cobrar", "saldo pendiente", "ultimo saldo", "monto"},
    "cuota": {"cuota", "cuota quincenal", "cuota pactada"},
}


def leer_clientes(archivo):
    """Lee .xlsx/.csv con clientes y saldos. Devuelve (filas, avisos); cada fila trae «estado»:
    «Nuevo», «Ya existe» (mismo teléfono en la app o repetido en el archivo) o un error."""
    nombre_arch = (getattr(archivo, "name", "") or "").lower()
    if getattr(archivo, "size", 0) > 5 * 1024 * 1024:
        raise ValueError("El archivo pesa más de 5 MB.")
    try:
        if nombre_arch.endswith(".csv"):
            crudo = archivo.getvalue() if hasattr(archivo, "getvalue") else archivo.read()
            df = pd.read_csv(io.StringIO(crudo.decode("utf-8-sig", errors="replace")), sep=None,
                             engine="python", dtype=object)
        else:
            df = pd.read_excel(archivo, dtype=object)
    except Exception as e:  # noqa: BLE001
        raise ValueError("No se pudo leer el archivo. Usa la plantilla (Excel .xlsx o CSV).") from e
    if len(df) > MAX_FILAS_IMPORT:
        raise ValueError(f"El archivo tiene más de {MAX_FILAS_IMPORT} filas. Divídelo en partes.")
    mapa = {}
    for col in df.columns:
        n = _norm(col)
        for clave, sins in SINONIMOS_CLIENTES.items():
            if n in sins and clave not in mapa:
                mapa[clave] = col
    if "nombre" not in mapa:
        raise ValueError("No encontré la columna «Nombre». Usa la plantilla para no equivocarte.")
    avisos = [f"No encontré la columna «{etq}»: se dejará en blanco o en cero."
              for etq, clave in COLUMNAS_CLIENTES if clave not in mapa]
    existentes = {tel_normal(r["telefono"]) for r in q("SELECT telefono FROM clientes") if tel_normal(r["telefono"])}
    vistos, filas = set(), []
    for _, r in df.iterrows():
        def val(k):
            return r[mapa[k]] if k in mapa else None
        nom = re.sub(r"[^\w\s.\-'ÁÉÍÓÚÜÑáéíóúüñ]", "", str(val("nombre") or "")).strip()
        if not nom or nom.lower() in ("nan", "total"):
            continue
        tel_crudo = re.sub(r"\.0$", "", str(val("telefono") or "").replace("nan", "")).strip()
        tel = tel_normal(tel_crudo)
        saldo, cuota = numero(val("saldo")), numero(val("cuota"))
        estado = "Nuevo"
        if saldo is None or cuota is None or saldo < 0 or cuota < 0:
            estado = "Error: saldo o cuota no válidos"
        elif tel and len(tel) < 8:
            estado = "Error: teléfono incompleto"
        elif tel and (tel in existentes or tel in vistos):
            estado = "Ya existe (mismo teléfono)"
        elif not tel and q1("SELECT 1 FROM clientes WHERE lower(trim(nombre))=?", (nom.lower(),)):
            estado = "Ya existe (mismo nombre)"
        if tel:
            vistos.add(tel)
        filas.append({"nombre": nom[:120], "telefono": tel, "saldo": saldo or 0.0, "cuota": cuota or 0.0,
                      "estado": estado})
    return filas, avisos


def importar_clientes(filas, nota="Saldo inicial (importado)"):
    """Crea cada cliente «Nuevo» y le anota su saldo como cargo inicial (no cuenta como venta del mes).
    Devuelve (clientes creados, suma de saldos)."""
    n, total = 0, 0.0
    f = ahora().strftime(FMT)
    with tx() as c:
        for r in filas:
            if r["estado"] != "Nuevo":
                continue
            if r["telefono"] and cliente_con_telefono(r["telefono"]):
                continue
            cid = c.execute("INSERT INTO clientes(nombre, telefono, cuota_quincenal, creado) VALUES (?,?,?,?)",
                            (r["nombre"], r["telefono"], r["cuota"], f)).lastrowid
            if r["saldo"] > 0:
                c.execute("INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion) "
                          "VALUES (?,?,?,?,?)", (cid, f, "CARGO", r["saldo"], nota))
                total += r["saldo"]
            n += 1
    return n, total


def plantilla_clientes_xlsx(filas=None):
    return excel_bytes([{"nombre": "Clientes", "dinero": ["Saldo", "Cuota quincenal"],
                         "filas": filas or [{"Nombre": "Ana Pérez", "Teléfono": "88887777", "Saldo": 25000,
                                             "Cuota quincenal": 5000}]}])


def seccion_importar_clientes():
    st.caption("Sube un Excel (.xlsx) o CSV con Nombre, Teléfono y Saldo (lo que te debe hoy). Cada cliente se crea "
               "con su saldo inicial; si el teléfono ya existe, se omite (así no se duplica nada). "
               "La cuota quincenal es opcional.")
    try:
        st.download_button("⬇️ Descargar plantilla", plantilla_clientes_xlsx(), "plantilla_clientes.xlsx",
                           XLSX_MIME, key="impc_plantilla")
    except ImportError:
        st.error("Falta instalar «openpyxl».")
    arch = st.file_uploader("Archivo con tus clientes", type=["xlsx", "csv"], key="impc_archivo")
    if not arch:
        return
    try:
        filas, avisos = leer_clientes(arch)
    except ValueError as e:
        st.error(str(e))
        return
    for a in avisos:
        st.warning(a)
    if not filas:
        st.info("No encontré clientes en el archivo.")
        return
    nuevos = [f for f in filas if f["estado"] == "Nuevo"]
    malas = [f for f in filas if f["estado"].startswith("Error")]
    kpi_grid([("Clientes nuevos", len(nuevos), "green"),
              ("Saldo total a cargar", money(sum(f["saldo"] for f in nuevos)), "blue"),
              ("Omitidos / con error", len(filas) - len(nuevos), "red" if malas else "amber")])
    st.dataframe(pd.DataFrame([{"Estado": f["estado"], "Nombre": f["nombre"], "Teléfono": f["telefono"],
                                "Saldo": money(f["saldo"]), "Cuota": money(f["cuota"])} for f in filas]),
                 hide_index=True)
    if st.button(_concordar(f"✅ Importar {len(nuevos)} cliente(s)"), type="primary", key="impc_ok", disabled=not nuevos):
        n, total = importar_clientes(filas)
        flash(f"Listo: {n} clientes creados con saldos por {money(total)}.")
        st.rerun()


# ── Clientes y expedientes ──────────────────────────────────────
def page_clientes():
    if st.session_state.get("cli_sel"):
        return page_cuenta(st.session_state["cli_sel"])

    titulo("Clientes y Expedientes", "Una sola cuenta de crédito por cliente")
    with st.expander("📥 Importar clientes con su saldo (Excel o CSV)"):
        seccion_importar_clientes()
    with st.expander("➕ Nuevo cliente"):
        with st.form("nuevo_cliente", clear_on_submit=True):
            nombre = st.text_input("Nombre completo")
            tel = st.text_input("Teléfono / WhatsApp", placeholder="8888-8888")
            cuota = st.number_input("Cuota quincenal pactada", min_value=0.0, step=1000.0)
            if st.form_submit_button("Guardar cliente", type="primary"):
                if not nombre.strip():
                    st.error("Escribe el nombre del cliente.")
                elif error_telefono(tel):
                    st.error(error_telefono(tel))
                else:
                    nuevo = ex("INSERT INTO clientes(nombre, telefono, cuota_quincenal, creado) VALUES (?,?,?,?)",
                               (nombre.strip(), tel.strip(), cuota, ahora().strftime(FMT)))
                    cod_nuevo = fmt_codigo(codigo_cliente(nuevo))
                    flash(f"Cliente «{nombre.strip()}» creado. Su código es {cod_nuevo}: "
                          "ábrelo en «Abrir expediente» para enviárselo por WhatsApp.")
                    st.rerun()

    buscar = st.text_input("🔎 Buscar cliente", placeholder="Nombre o teléfono")
    ini, fin, _ = quincena(ahora().date())
    filas = resumen_clientes(ini, fin)
    if buscar:
        b = buscar.lower()
        filas = [r for r in filas if b in r["nombre"].lower() or b in (r["telefono"] or "")]
    if not filas:
        st.info("Aún no hay clientes. Agrega el primero con «Nuevo cliente».")
        return
    for r in filas:
        with st.container(border=True):
            debe = r["saldo"] > 0.005
            if debe:
                badge = f'<span class="badge red">Debe {h(money(r["saldo"]))}</span>'
            elif r["saldo"] < -0.005:
                badge = f'<span class="badge green">A favor {h(money(-r["saldo"]))}</span>'
            else:
                badge = '<span class="badge green">Al día</span>'
            st.markdown(flat(
                f'<div class="chead"><span class="cname">{h(r["nombre"])}</span>{badge}</div>'
                f'<div class="cgrid"><div><small>Cuota quincenal</small><b>{h(money(r["cuota_quincenal"]))}</b></div>'
                f'<div><small>Teléfono</small><b>{h(r["telefono"] or "—")}</b></div>'
                f'<div><small>Último abono</small><b>{fecha_corta(r["ultimo_abono"])}</b></div>'
                f'<div><small>Código</small><b>{h(fmt_codigo(codigo_cliente(r["id"])))}</b></div></div>'),
                unsafe_allow_html=True)
            b1, b2 = st.columns(2)
            b1.button("Abrir expediente", key=f"cta_{r['id']}", on_click=abrir_cuenta, args=(r["id"],),
                      use_container_width=True)
            with b2:
                st.link_button("📲 Enviar código", wa_link(r["telefono"], texto_codigo_cliente(r["id"], r["nombre"])),
                               type="primary", use_container_width=True)


def page_cuenta(cid):
    ini, fin, _ = quincena(ahora().date())
    res = resumen_clientes(ini, fin, cid)
    if not res:
        st.session_state["cli_sel"] = None
        st.rerun()
    r = res[0]
    st.button("← Volver a clientes", on_click=cerrar_cuenta)
    titulo(r["nombre"], f"📞 {r['telefono'] or 'Sin teléfono'}")

    tot = q1("SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto END),0) AS cargos, "
             "COALESCE(SUM(CASE WHEN tipo='ABONO' AND monto > 0 THEN monto END),0) AS abonos "
             "FROM movimientos_credito WHERE cliente_id=?", (cid,))
    kpi_grid([
        kpi_saldo(r["saldo"]),
        ("Cuota quincenal", money(r["cuota_quincenal"]), "blue"),
        ("Total comprado", money(tot["cargos"]), "amber"),
        ("Total abonado", money(tot["abonos"]), "green"),
    ])

    with st.container(border=True):
        st.markdown("**🔑 Código de acceso del cliente**")
        st.markdown(f"## `{fmt_codigo(codigo_cliente(cid))}`")
        st.caption("El cliente lo escribe en «Cliente de crédito» para entrar a su cuenta.")
        boton_whatsapp(texto_codigo_cliente(cid, r["nombre"]), r["telefono"], "📲 Enviar código por WhatsApp")
        if not url_catalogo():
            st.caption("⚠️ Sin la «Dirección pública de la app» (Configuración) el mensaje lleva solo el código, sin enlace.")

    png_ec = estado_cuenta_png(cid)
    txt_ec = texto_estado_cuenta(cid)
    boton_enviar_imagen(png_ec, f"estado_cuenta_{cid}.png", txt_ec, r["telefono"],
                        "📲 Enviar estado de cuenta con imagen")
    boton_whatsapp(txt_ec, r["telefono"], "💬 Solo texto, directo al chat del cliente",
                   primary=False)
    if r["saldo"] < -0.005:
        with st.container(border=True):
            st.markdown(f"**💚 Este cliente tiene {money(-r['saldo'])} a favor.**")
            st.caption("Se descuenta solo de su próxima compra a crédito. Si prefieres devolverle el dinero, "
                       "regístralo aquí y la cuenta queda en cero.")
            d1, d2 = st.columns([2, 1])
            met_dev = d1.selectbox("Cómo se le devolvió", METODOS, key=f"dev_met_{cid}")
            if d2.button("↩️ Registrar devolución", key=f"dev_{cid}"):
                try:
                    monto_dev = devolver_saldo_favor(cid, met_dev)
                except ValueError as e:
                    st.error(str(e))
                else:
                    flash(f"Devolución de {money(monto_dev)} registrada. La cuenta quedó en cero.")
                    st.rerun()
    with st.expander("🔗 Código y enlaces para el cliente", expanded=True):
        bloque_enlace_cliente(cid, r)
    with st.expander("🧾 Ver imagen del estado de cuenta"):
        st.image(png_ec)
        st.download_button("⬇️ Descargar PNG", png_ec, f"estado_cuenta_{cid}.png", "image/png", key="ec_png")
    a, b = st.columns(2)
    a.button("💵 Registrar abono", on_click=ir_a_pago, args=(cid,), key="cu_ab")
    b.button("🛍️ Nuevo pedido a crédito", on_click=ir_a_pedido, args=(cid,), key="cu_vt")

    st.markdown("##### Historial de la cuenta")
    mov = q("SELECT id, fecha, tipo, monto, descripcion, pedido_id FROM movimientos_credito "
            "WHERE cliente_id=? ORDER BY fecha, id", (cid,))
    if not mov:
        st.info("Esta cuenta todavía no tiene movimientos.")
    else:
        saldo, filas = 0.0, []
        for m in mov:
            saldo += m["monto"] if m["tipo"] == "CARGO" else -m["monto"]
            filas.append({
                "Fecha": fecha_larga(m["fecha"]),
                "Movimiento": etiqueta_mov(m),
                "Detalle": m["descripcion"],
                "Cargo": money(abs(m["monto"])) if es_cargo(m) else "",
                "Abono": "" if es_cargo(m) else money(m["monto"]),
                "Saldo": saldo_txt(saldo),
            })
        st.dataframe(pd.DataFrame(filas[::-1]), hide_index=True)

        corregibles = [m for m in mov if not m["pedido_id"]][::-1]
        if corregibles:
            with st.expander("🗑️ Corregir un movimiento (abono o cargo registrado por error)"):
                st.caption("Puedes borrar abonos, devoluciones y cargos manuales. El recibo del abono también se "
                           "borra. Los cargos de un pedido se quitan cancelando el pedido.")
                etq = {m["id"]: f"{fecha_corta(m['fecha'])} · {etiqueta_mov(m)} · {m['descripcion']} · "
                                f"{money(abs(m['monto']))}" for m in corregibles}
                sel_m = st.selectbox("Movimiento", list(etq), format_func=etq.get, index=None,
                                     placeholder="Selecciona…", key=f"corr_sel_{cid}")
                if sel_m and st.checkbox("Confirmo que quiero borrarlo", key=f"corr_conf_{cid}"):
                    if st.button("Borrar movimiento", key=f"corr_btn_{cid}"):
                        try:
                            pago_borrado = eliminar_movimiento(sel_m)
                        except ValueError as e:
                            st.error(str(e))
                        else:
                            if pago_borrado and st.session_state.get("ultimo_pago") == pago_borrado:
                                st.session_state["ultimo_pago"] = None
                            flash("Movimiento borrado. El saldo se recalculó.")
                            st.rerun()

    peds = q("SELECT id, fecha, estado, forma_pago, total FROM pedidos WHERE cliente_id=? ORDER BY id DESC", (cid,))
    if peds:
        with st.expander(f"📋 Pedidos de este cliente ({len(peds)})"):
            st.dataframe(pd.DataFrame([{
                "Pedido": f"#{p['id']}", "Fecha": fecha_corta(p["fecha"]), "Estado": p["estado"],
                "Pago": p["forma_pago"], "Total": money(p["total"])} for p in peds]), hide_index=True)

    with st.expander("➕ Cargo manual (artículo fuera del catálogo)"):
        with st.form(f"cargo_manual_{cid}", clear_on_submit=True):
            desc = st.text_input("Descripción")
            monto = st.number_input("Monto", min_value=0.0, step=1000.0)
            if st.form_submit_button("Agregar a la cuenta"):
                if monto <= 0 or not desc.strip():
                    st.error("Indica descripción y monto.")
                else:
                    ex("INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion) "
                       "VALUES (?,?,?,?,?)", (cid, ahora().strftime(FMT), "CARGO", monto, desc.strip()))
                    flash("Cargo agregado a la cuenta.")
                    st.rerun()

    with st.expander("✏️ Editar cliente"):
        with st.form(f"edit_cli_{cid}"):
            nombre = st.text_input("Nombre", r["nombre"])
            tel = st.text_input("Teléfono / WhatsApp", r["telefono"] or "")
            cuota = st.number_input("Cuota quincenal", min_value=0.0, step=1000.0,
                                    value=float(r["cuota_quincenal"]))
            if st.form_submit_button("Guardar cambios", type="primary"):
                if not nombre.strip():
                    st.error("El nombre no puede quedar vacío.")
                elif error_telefono(tel, cid):
                    st.error(error_telefono(tel, cid))
                else:
                    ex("UPDATE clientes SET nombre=?, telefono=?, cuota_quincenal=? WHERE id=?",
                       (nombre.strip(), tel.strip(), cuota, cid))
                    flash("Cliente actualizado.")
                    st.rerun()
        if mov or peds:
            st.caption("Solo se pueden eliminar clientes sin movimientos ni pedidos.")
        elif st.checkbox("Confirmo que quiero eliminar este cliente", key=f"conf_del_cli_{cid}"):
            if st.button("🗑️ Eliminar cliente", key=f"del_cli_{cid}"):
                ex("DELETE FROM clientes WHERE id=?", (cid,))
                st.session_state["cli_sel"] = None
                flash("Cliente eliminado.")
                st.rerun()


# ── Pedidos ─────────────────────────────────────────────────────
def quitar_ped(i):
    st.session_state["ped_items"].pop(i)


def form_nuevo_pedido():
    items = st.session_state.setdefault("ped_items", [])
    abierto = bool(items) or st.session_state.get("ped_open", False)
    with st.expander("➕ Nuevo pedido / venta", expanded=abierto):
        forma = st.radio("Forma de pago", ["Contado", "Crédito"], horizontal=True, key="ped_forma")
        credito = forma == "Crédito"
        clientes = q("SELECT id, nombre FROM clientes ORDER BY nombre COLLATE NOCASE")
        nombres = {c["id"]: c["nombre"] for c in clientes}
        if st.session_state.get("ped_cli") not in nombres:
            st.session_state.pop("ped_cli", None)
        cid = st.selectbox("Cliente" + ("" if credito else " (opcional)"), list(nombres),
                           format_func=nombres.get, index=None, key="ped_cli",
                           placeholder="Selecciona un cliente")
        if credito and not clientes:
            st.warning("Primero crea un cliente en la sección Clientes.")
        if not credito:
            st.caption("Selecciona al cliente para que el pedido aparezca en su panel.")

        prods = q("SELECT id, nombre, precio, stock FROM productos ORDER BY nombre COLLATE NOCASE")
        pmap = {p["id"]: p for p in prods}
        if st.session_state.get("ped_prod", 0) not in [0] + list(pmap):
            st.session_state.pop("ped_prod", None)
        sel = st.selectbox(
            "Artículo", [0] + list(pmap), key="ped_prod",
            format_func=lambda i: "✍️ Artículo libre (escribir)" if i == 0 else
            f"{pmap[i]['nombre']} — {money(pmap[i]['precio'])} (stock {pmap[i]['stock']})")
        vid_sel, etq_var = None, ""
        if sel == 0:
            nombre = st.text_input("Descripción del artículo", key="ped_libre_n")
            precio = st.number_input("Precio unitario", min_value=0.0, step=1000.0, key="ped_libre_p")
        else:
            nombre, precio = pmap[sel]["nombre"], float(pmap[sel]["precio"])
            vars_ = variantes(sel)
            if vars_:
                vmap_ = {v["id"]: v for v in vars_}
                vid_sel = st.selectbox("Talla / color", list(vmap_), key=f"ped_var_{sel}",
                                       format_func=lambda i: f"{etiqueta_variante(vmap_[i])} (stock {vmap_[i]['stock']})")
                etq_var = f" ({etiqueta_variante(vmap_[vid_sel])})"
        cant = st.number_input("Cantidad", min_value=1, step=1, value=1, key="ped_cant")
        if st.button("➕ Agregar artículo", key="ped_add"):
            if not nombre.strip() or precio <= 0:
                st.error("Indica la descripción y un precio mayor a cero.")
            else:
                nombre_final = nombre.strip() + etq_var
                for it in items:
                    if (it["pid"] == (sel or None) and it.get("vid") == vid_sel
                            and it["nombre"] == nombre_final and it["precio"] == precio):
                        it["cant"] += int(cant)
                        break
                else:
                    items.append({"pid": sel or None, "vid": vid_sel, "nombre": nombre_final,
                                  "precio": float(precio), "cant": int(cant)})
                st.rerun()

        kf = st.session_state.get("ped_foto_n", 0)
        st.markdown("**📸 Fotos de lo que encargó (opcional)**")
        st.caption("Tómale foto al producto o súbela de tu galería. El cliente la verá en su panel.")
        cam = st.camera_input("Tomar foto", key=f"ped_cam_{kf}")
        subir = st.file_uploader("…o subir foto(s) de la galería", type=["png", "jpg", "jpeg", "webp"],
                                 accept_multiple_files=True, key=f"ped_up_{kf}")

        if items:
            st.markdown("**Artículos del pedido**")
            for i, it in enumerate(items):
                c1, c2 = st.columns([5, 1])
                c1.markdown(f"{it['cant']} × {h(it['nombre'])} — **{h(money(it['precio'] * it['cant']))}**",
                            unsafe_allow_html=True)
                c2.button("🗑️", key=f"pedrm_{i}", on_click=quitar_ped, args=(i,))
            total = sum(it["precio"] * it["cant"] for it in items)
            kpi_grid([("Total del pedido", money(total), "blue")])
            falt = faltantes_stock(items)
            if falt:
                st.warning(f"⚠️ Stock insuficiente: {texto_faltantes(falt)}. Puedes guardar igual si lo vas "
                           "a pedir al proveedor; el stock no bajará de 0.")
            metodo = st.selectbox("Método de pago", METODOS, key="ped_metodo") if not credito else None
            nota = st.text_input("Nota (opcional)", key="ped_nota")
            ya = st.checkbox("Entregar de inmediato (venta directa)", key="ped_ya")
            if st.button("✅ Guardar pedido", type="primary", key="ped_save"):
                if credito and not cid:
                    st.error("Selecciona el cliente al que se le cargará el crédito.")
                else:
                    try:
                        pid = crear_pedido(cid, forma, metodo, items, nota.strip(), ya)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        guardar_fotos_pedido(pid, ([cam] if cam else []) + list(subir or []))
                        st.session_state["ped_foto_n"] = kf + 1
                        st.session_state["ultimo_pedido"] = pid
                        st.session_state["ped_items"] = []
                        st.session_state["ped_open"] = False
                        for k in ("ped_nota", "ped_libre_n"):
                            st.session_state.pop(k, None)
                        aviso = (f" ⚠️ Faltaba stock de: {texto_faltantes(falt)}. Revisa el inventario."
                                 if falt else "")
                        flash(f"Pedido #{pid} guardado" + (" y entregado." if ya else ".")
                              + " El stock ya bajó del inventario."
                              + (" El monto ya se sumó al saldo del cliente." if forma == "Crédito" else "")
                              + aviso, "warning" if aviso else "success")
                        st.rerun()


def page_pedidos():
    titulo("Gestor de Pedidos", "Del pedido a la entrega, con cobro de contado o a crédito")
    form_nuevo_pedido()

    ult = st.session_state.get("ultimo_pedido")
    if ult:
        with st.container(border=True):
            st.markdown(f"##### 🧾 Comprobante del pedido #{ult}")
            mostrar_comprobante_pedido(ult, "nuevo")
            if st.button("Ocultar comprobante", key="ocultar_ped"):
                st.session_state["ultimo_pedido"] = None
                st.rerun()

    filtro = st.selectbox("Mostrar", ["Activos", "Todos"] + ESTADOS, key="ped_filtro")
    sql = ("SELECT p.*, c.nombre AS cliente, c.telefono, "
           "(SELECT GROUP_CONCAT(cantidad || ' × ' || nombre, ', ') FROM pedido_items i WHERE i.pedido_id=p.id) AS detalle "
           "FROM pedidos p LEFT JOIN clientes c ON c.id = p.cliente_id")
    params = ()
    if filtro == "Activos":
        sql += " WHERE p.estado IN ('Pendiente','Pedido a proveedor','Recibido')"
    elif filtro != "Todos":
        sql += " WHERE p.estado = ?"
        params = (filtro,)
    pedidos = q(sql + " ORDER BY p.id DESC LIMIT 100", params)
    if not pedidos:
        st.info("No hay pedidos para mostrar.")
        return
    for p in pedidos:
        with st.container(border=True):
            nom_web, tel_web = datos_web(p["nota"]) if not p["cliente"] else ("", "")
            quien = p["cliente"] or (f"{nom_web} (catálogo)" if nom_web else "Cliente de contado")
            st.markdown(flat(
                f'<div class="chead"><span class="cname">Pedido #{p["id"]} · {h(quien)}</span>'
                f'<span class="badge {TONO_ESTADO[p["estado"]]}">{h(p["estado"])}</span></div>'
                f'<div style="margin-bottom:8px">{h(p["detalle"] or "")}</div>'
                f'<div class="cgrid"><div><small>Total</small><b>{h(money(p["total"]))}</b></div>'
                f'<div><small>Pago</small><b>{h(p["forma_pago"])}</b></div>'
                f'<div><small>Fecha</small><b>{fecha_corta(p["fecha"])}</b></div></div>'
                + (f'<div style="margin-top:6px;opacity:.7">📝 {h(p["nota"])}</div>' if p["nota"] else "")),
                unsafe_allow_html=True)
            if p["estado"] != "Cancelado":
                e1, e2 = st.columns(2)
                e1.link_button("📲 Enviar comprobante", wa_link(p["telefono"], texto_pedido(p["id"])))
                # Interruptor en vez de popover: el comprobante (imagen + PDF) solo se genera al abrirlo
                if e2.toggle("🧾 Ver comprobante", key=f"tcomp_{p['id']}"):
                    mostrar_comprobante_pedido(p["id"], f"l{p['id']}")
                panel_fotos_pedido(p)
            if p["estado"] in ACTIVOS and p["cliente"] is None and nom_web:
                st.warning(f"🛍️ Pedido hecho desde el catálogo público por **{nom_web}**"
                           + (f" · {tel_web}" if tel_web else "") + ". Para cobrarlo a crédito, ligalo a una clienta.")
                if tel_web:
                    st.link_button("💬 Escribirle por WhatsApp", wa_link(tel_web, f"Hola {nom_web} 👋, recibimos tu pedido #{p['id']} de {CFG['nombre_negocio']}."))
                cl = q("SELECT id, nombre FROM clientes ORDER BY nombre COLLATE NOCASE")
                a1, a2, a3 = st.columns([3, 1, 1])
                sel = a1.selectbox("Clienta", [r["id"] for r in cl], key=f"as_{p['id']}", label_visibility="collapsed",
                                   format_func=lambda i: next(r["nombre"] for r in cl if r["id"] == i)) if cl else None
                if sel and a2.button("Ligar", key=f"asb_{p['id']}"):
                    asignar_cliente(p["id"], sel)
                    flash(f"Pedido #{p['id']} ligado a la clienta.")
                    st.rerun()
                if a3.button("➕ Crear clienta", key=f"asn_{p['id']}", help="Crea una clienta nueva con este nombre y teléfono"):
                    nuevo_id = ex("INSERT INTO clientes(nombre, telefono, cuota_quincenal, creado) VALUES (?,?,?,?)",
                                  (nom_web, tel_web, 0, ahora().strftime(FMT)))
                    asignar_cliente(p["id"], nuevo_id)
                    flash(f"Clienta «{nom_web}» creada y ligada al pedido #{p['id']}.")
                    st.rerun()
            if p["estado"] in ACTIVOS and p["forma_pago"] == "Por definir":
                st.info("Pedido hecho por el cliente desde el catálogo o su panel. Elige cómo se cobra para poder entregarlo.")
                f1, f2, f3 = st.columns(3)
                forma_n = f1.selectbox("Forma de pago", ["Contado", "Crédito"], key=f"fp_{p['id']}")
                met_n = f2.selectbox("Método (contado)", METODOS, key=f"fm_{p['id']}")
                if f3.button("Guardar forma", key=f"fg_{p['id']}", type="primary"):
                    try:
                        definir_forma_pago(p["id"], forma_n, met_n)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        flash(f"Pedido #{p['id']}: {forma_n}." + (
                            " El monto ya se sumó a la cuenta del cliente." if forma_n == "Crédito" else ""))
                        st.rerun()
            if p["estado"] in ACTIVOS:
                c1, c2 = st.columns([2, 1])
                nuevo = c1.selectbox("Estado", ACTIVOS, index=ACTIVOS.index(p["estado"]),
                                     key=f"est_{p['id']}", label_visibility="collapsed")
                if c2.button("Guardar estado", key=f"gest_{p['id']}"):
                    ex("UPDATE pedidos SET estado=? WHERE id=?", (nuevo, p["id"]))
                    flash(f"Pedido #{p['id']} → {nuevo}.")
                    st.rerun()
                c3, c4 = st.columns(2)
                if c3.button("✅ Entregar", key=f"ent_{p['id']}", type="primary"):
                    # Si el pedido aún no había apartado stock (pedidos antiguos), se avisa si no alcanzaba
                    falt = [] if p["forma_pago"] == "Crédito" else faltantes_stock(
                        [{"pid": i["producto_id"], "vid": i["variante_id"], "cant": i["cantidad"]}
                         for i in q("SELECT producto_id, variante_id, cantidad FROM pedido_items "
                                    "WHERE pedido_id=? AND stock_descontado IS NULL", (p["id"],))])
                    try:
                        entregar_pedido(p["id"])
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        st.session_state["ultimo_pedido"] = p["id"]
                        aviso = (f" ⚠️ El stock no alcanzaba para: {texto_faltantes(falt)}; quedó en 0. "
                                 "Revisa el inventario." if falt else "")
                        flash(f"Pedido #{p['id']} entregado. " + (
                            "El monto ya estaba en la cuenta del cliente." if p["forma_pago"] == "Crédito"
                            else "Venta de contado registrada.") + aviso, "warning" if aviso else "success")
                        st.rerun()
                if c4.button("Cancelar pedido", key=f"can_{p['id']}"):
                    try:
                        saldo_final = cancelar_pedido(p["id"])
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        favor = (f" El cliente quedó con {money(-saldo_final)} a favor (lo ves en su expediente)."
                                 if p["cargado"] and saldo_final is not None and saldo_final < -0.005 else "")
                        flash(f"Pedido #{p['id']} cancelado." + (
                            " Se quitó de la cuenta del cliente y se devolvió el stock." if p["cargado"] else "")
                              + favor)
                        st.rerun()


# ── Compras (a proveedores) ─────────────────────────────────────
def selector_mes(key):
    hoy = ahora().date()
    c1, c2 = st.columns(2)
    mes = c1.selectbox("Mes", list(range(1, 13)), index=hoy.month - 1,
                       format_func=lambda m: MESES[m - 1].capitalize(), key=f"{key}_m")
    anio = c2.number_input("Año", min_value=2020, max_value=2100, value=hoy.year, step=1, key=f"{key}_a")
    return mes_rango(date(int(anio), mes, 1))


def eliminar_ui(tabla, filas, etiqueta, key):
    if not filas:
        return
    with st.expander("🗑️ Eliminar un registro"):
        ids = [f["id"] for f in filas]
        sel = st.selectbox("Registro", ids, format_func=lambda i: etiqueta(next(f for f in filas if f["id"] == i)),
                           index=None, placeholder="Selecciona…", key=f"{key}_del")
        if sel and st.checkbox("Confirmo que quiero eliminarlo", key=f"{key}_conf"):
            if st.button("Eliminar", key=f"{key}_btn"):
                with closing(conn()) as c, c:
                    if tabla == "compras":
                        r = c.execute("SELECT producto_id, cantidad FROM compras WHERE id=?", (sel,)).fetchone()
                        if r and r["producto_id"] and r["cantidad"]:
                            c.execute("UPDATE productos SET stock = MAX(stock - ?, 0) WHERE id=?",
                                      (r["cantidad"], r["producto_id"]))
                    c.execute(f"DELETE FROM {tabla} WHERE id=?", (sel,))
                flash("Registro eliminado.")
                st.rerun()


def page_compras():
    titulo("Compras", "Registra lo que compras a tus proveedores")
    prods = q("SELECT id, nombre FROM productos ORDER BY nombre COLLATE NOCASE")
    pmap = {p["id"]: p["nombre"] for p in prods}
    with st.form("form_compra", clear_on_submit=True):
        c1, c2 = st.columns(2)
        fecha = c1.date_input("Fecha", value=ahora().date())
        proveedor = c2.text_input("Proveedor")
        desc = st.text_input("Descripción de la compra")
        c3, c4 = st.columns(2)
        monto = c3.number_input("Monto total", min_value=0.0, step=1000.0)
        metodo = c4.selectbox("Método de pago", METODOS)
        pid = st.selectbox("Producto del inventario (opcional)", list(pmap), format_func=pmap.get,
                           index=None, placeholder="Ninguno")
        cant = st.number_input("Cantidad recibida (se suma al stock)", min_value=0, step=1)
        if st.form_submit_button("✅ Registrar compra", type="primary"):
            if monto <= 0:
                st.error("Indica el monto de la compra.")
            else:
                with closing(conn()) as c, c:
                    c.execute("INSERT INTO compras(fecha, proveedor, descripcion, monto, metodo, producto_id, cantidad) "
                              "VALUES (?,?,?,?,?,?,?)",
                              (con_hora(fecha), proveedor.strip(), desc.strip(), monto, metodo, pid, int(cant)))
                    con_var = bool(pid) and c.execute("SELECT 1 FROM producto_variantes WHERE producto_id=?",
                                                      (pid,)).fetchone() is not None
                    if pid and cant > 0 and not con_var:
                        c.execute("UPDATE productos SET stock = stock + ? WHERE id=?", (int(cant), pid))
                if pid and cant > 0 and con_var:
                    flash(f"Compra de {money(monto)} registrada. Ese producto tiene tallas/colores: suma el stock en "
                          "Inventario → Editar, en la variante que corresponda.", "warning")
                else:
                    flash(f"Compra de {money(monto)} registrada" + (" y stock actualizado." if pid and cant > 0 else "."))
                st.rerun()

    st.markdown("##### Compras del mes")
    ini, fin = selector_mes("cmp")
    filas = q("SELECT c.*, p.nombre AS producto FROM compras c LEFT JOIN productos p ON p.id=c.producto_id "
              "WHERE date(c.fecha) BETWEEN ? AND ? ORDER BY c.fecha DESC, c.id DESC",
              (ini.isoformat(), fin.isoformat()))
    kpi_grid([("Total comprado", money(sum(f["monto"] for f in filas)), "amber"),
              ("Compras registradas", len(filas), "blue")])
    if not filas:
        st.caption("No hay compras en este mes.")
        return
    st.dataframe(pd.DataFrame([{
        "Fecha": fecha_corta(f["fecha"]), "Proveedor": f["proveedor"], "Descripción": f["descripcion"],
        "Producto": f["producto"] or "", "Cant.": f["cantidad"] or "", "Método": f["metodo"],
        "Monto": money(f["monto"])} for f in filas]), hide_index=True)
    eliminar_ui("compras", filas,
                lambda f: f"{fecha_corta(f['fecha'])} · {f['proveedor'] or 'Sin proveedor'} · {money(f['monto'])}", "cmp")


# ── Abonos ──────────────────────────────────────────────────────
def page_abonos():
    titulo("Registrar Abonos", "Abonos parciales o totales a la cuenta única del cliente")
    clientes = q("SELECT id, nombre FROM clientes ORDER BY nombre COLLATE NOCASE")
    if not clientes:
        st.info("Primero crea un cliente en la sección Clientes.")
        return
    nombres = {c["id"]: c["nombre"] for c in clientes}
    if st.session_state.get("pago_cliente") not in nombres:
        st.session_state.pop("pago_cliente", None)
    cid = st.selectbox("Cliente", list(nombres), format_func=nombres.get, index=None,
                       placeholder="Selecciona un cliente", key="pago_cliente")

    if cid:
        ini, fin, _ = quincena(ahora().date())
        r = resumen_clientes(ini, fin, cid)[0]
        saldo, cuota = float(r["saldo"]), float(r["cuota_quincenal"])
        kpi_grid([
            kpi_saldo(saldo, "Saldo actual"),
            ("Cuota quincenal", money(cuota), "blue"),
            ("Abonado esta quincena", money(r["abonado_q"]), "green" if r["abonado_q"] > 0 else "amber"),
        ])
        if saldo < -0.005:
            st.info(f"Este cliente tiene {money(-saldo)} a favor. Si abona más, se suma a su saldo a favor.")
        elif saldo <= 0.005:
            st.info("Este cliente no debe nada. Si registras un abono, queda como saldo a favor "
                    "y se descuenta de su próxima compra a crédito.")
        liquidar = saldo > 0.005 and st.toggle("Liquidar saldo completo", key=f"liq_{cid}")
        sugerido = min(cuota, saldo) if (cuota > 0 and saldo > 0.005) else (saldo if saldo > 0.005 else cuota)
        entrada = st.number_input(
            "Monto del abono", min_value=0.0, value=float(max(sugerido, 0.0)), step=1000.0,
            disabled=liquidar, key=f"monto_{cid}_{int(saldo * 100)}")
        monto = saldo if liquidar else entrada
        metodo = st.radio("Método de pago", METODOS, horizontal=True, key="pago_metodo")
        nota = st.text_input("Nota (opcional)", key=f"nota_{cid}_{int(saldo * 100)}")
        nuevo = saldo - monto
        st.caption(f"Nuevo saldo después del abono: **{money(nuevo) if nuevo > 0.005 else ('A favor ' + money(-nuevo) if nuevo < -0.005 else money(0))}**")
        if saldo > 0.005 and monto > saldo + 0.005:
            st.warning(f"El abono supera lo que debe: {money(monto - saldo)} quedará como saldo a favor.")
        if st.button("✅ Registrar abono", type="primary"):
            try:
                pid = registrar_pago(cid, monto, metodo, nota.strip())
            except ValueError as e:
                st.error(str(e))
            else:
                st.session_state["ultimo_pago"] = pid
                flash(f"Abono de {money(monto)} registrado. El saldo fue actualizado.")
                st.rerun()

    ultimo = st.session_state.get("ultimo_pago")
    if ultimo:
        st.divider()
        st.markdown("##### 🧾 Comprobante generado")
        mostrar_comprobante(ultimo, "nuevo")
        if st.button("Ocultar comprobante"):
            st.session_state["ultimo_pago"] = None
            st.rerun()

    st.divider()
    st.markdown("##### Historial de abonos")
    pagos = q("SELECT p.id, p.fecha, p.monto, p.metodo, p.saldo_nuevo, c.nombre FROM pagos p "
              "JOIN clientes c ON c.id = p.cliente_id ORDER BY p.fecha DESC, p.id DESC LIMIT 100")
    if not pagos:
        st.caption("Todavía no hay abonos registrados.")
        return
    st.dataframe(pd.DataFrame([{
        "Recibo": recibo_num(p["id"]), "Fecha": fecha_larga(p["fecha"]), "Cliente": p["nombre"],
        "Abono": money(p["monto"]), "Método": p["metodo"], "Saldo restante": money(p["saldo_nuevo"]),
    } for p in pagos]), hide_index=True)
    etiquetas = {p["id"]: f"{recibo_num(p['id'])} · {p['nombre']} · {money(p['monto'])} · "
                          f"{fecha_corta(p['fecha'])}" for p in pagos}
    sel = st.selectbox("Ver comprobante de un recibo", list(etiquetas), format_func=etiquetas.get,
                       index=None, placeholder="Selecciona un recibo", key="hist_sel")
    if sel:
        mostrar_comprobante(sel, f"h{sel}")


# ── Gastos ──────────────────────────────────────────────────────
def page_gastos():
    titulo("Gastos", "Controla lo que gasta el negocio")
    with st.form("form_gasto", clear_on_submit=True):
        c1, c2 = st.columns(2)
        fecha = c1.date_input("Fecha", value=ahora().date())
        cat = c2.selectbox("Categoría", CATEGORIAS_GASTO)
        desc = st.text_input("Descripción")
        c3, c4 = st.columns(2)
        monto = c3.number_input("Monto", min_value=0.0, step=1000.0)
        metodo = c4.selectbox("Método de pago", METODOS)
        if st.form_submit_button("✅ Registrar gasto", type="primary"):
            if monto <= 0:
                st.error("Indica el monto del gasto.")
            else:
                ex("INSERT INTO gastos(fecha, categoria, descripcion, monto, metodo) VALUES (?,?,?,?,?)",
                   (con_hora(fecha), cat, desc.strip(), monto, metodo))
                flash(f"Gasto de {money(monto)} registrado.")
                st.rerun()

    st.markdown("##### Gastos del mes")
    ini, fin = selector_mes("gst")
    filas = q("SELECT * FROM gastos WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha DESC, id DESC",
              (ini.isoformat(), fin.isoformat()))
    kpi_grid([("Total gastado", money(sum(f["monto"] for f in filas)), "red"),
              ("Registros", len(filas), "blue")])
    if not filas:
        st.caption("No hay gastos en este mes.")
        return
    por_cat = {}
    for f in filas:
        por_cat[f["categoria"]] = por_cat.get(f["categoria"], 0) + f["monto"]
    st.bar_chart(pd.Series(por_cat, name="Gasto"), color="#f0529f")
    st.dataframe(pd.DataFrame([{
        "Fecha": fecha_corta(f["fecha"]), "Categoría": f["categoria"], "Descripción": f["descripcion"],
        "Método": f["metodo"], "Monto": money(f["monto"])} for f in filas]), hide_index=True)
    eliminar_ui("gastos", filas,
                lambda f: f"{fecha_corta(f['fecha'])} · {f['categoria']} · {money(f['monto'])}", "gst")


# ── Inventario ──────────────────────────────────────────────────
# ── Importar productos desde Excel / CSV ────────────────────────
COLUMNAS_IMPORT = [("Nombre", "nombre"), ("Categoría", "categoria"), ("Precio de venta", "precio"),
                   ("Costo", "costo"), ("Stock", "stock"), ("Tallas", "tallas"), ("Colores", "colores"),
                   ("Mostrar en catálogo", "visible")]
SINONIMOS = {
    "nombre": {"nombre", "producto", "articulo", "descripcion", "nombre del producto", "item"},
    "categoria": {"categoria", "tipo", "linea", "familia"},
    "precio": {"precio", "precio de venta", "precio venta", "venta", "pvp", "precio publico"},
    "costo": {"costo", "precio de costo", "precio costo", "costo unitario", "compra"},
    "stock": {"stock", "cantidad", "existencia", "existencias", "inventario", "unidades", "disponible"},
    "tallas": {"talla", "tallas", "size", "medida", "medidas"},
    "colores": {"color", "colores", "colour"},
    "visible": {"mostrar en catalogo", "visible", "mostrar", "catalogo", "publicar"},
}
MAX_FILAS_IMPORT = 2000


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.strip().lower())


def numero(v, defecto=0.0):
    """Lee precios como «₡12,500», «12.500», «12 500,50» o «$10.5»; vacío → defecto; ilegible → None."""
    if v is None or (isinstance(v, float) and v != v):
        return defecto
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    crudo = re.sub(r"(?i)colones|colon|crc|usd|cr\b", "", str(v))
    if re.search(r"[^\W\d_]", crudo):  # quedan letras (p. ej. «1e400» o «12 mil»): mejor marcar error que adivinar
        return None
    t = re.sub(r"[^\d,.\-]", "", str(v))
    if not t or t in "-.,":
        return defecto if not str(v).strip() else None  # vacío → defecto; texto sin números → ilegible
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        mil = "." if dec == "," else ","
        t = t.replace(mil, "").replace(dec, ".")
    elif "," in t:
        t = t.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", t) else t.replace(",", ".")
    elif "." in t and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def leer_productos(archivo):
    """Lee un .xlsx o .csv y devuelve (filas, avisos). Cada fila: dict con nombre, categoria, precio, costo,
    stock, tallas, colores, visible y «error» (texto o None)."""
    nombre_arch = (getattr(archivo, "name", "") or "").lower()
    if getattr(archivo, "size", 0) > 5 * 1024 * 1024:
        raise ValueError("El archivo pesa más de 5 MB.")
    try:
        if nombre_arch.endswith(".csv"):
            crudo = archivo.getvalue() if hasattr(archivo, "getvalue") else archivo.read()
            texto = crudo.decode("utf-8-sig", errors="replace")
            df = pd.read_csv(io.StringIO(texto), sep=None, engine="python", dtype=object)
        else:
            df = pd.read_excel(archivo, dtype=object)
    except Exception as e:  # noqa: BLE001
        raise ValueError("No se pudo leer el archivo. Usa la plantilla (Excel .xlsx o CSV).") from e
    if len(df) > MAX_FILAS_IMPORT:
        raise ValueError(f"El archivo tiene más de {MAX_FILAS_IMPORT} filas. Divídelo en partes.")
    mapa = {}
    for col in df.columns:
        n = _norm(col)
        for clave, sins in SINONIMOS.items():
            if n in sins and clave not in mapa:
                mapa[clave] = col
    if "nombre" not in mapa:
        raise ValueError("No encontré la columna «Nombre». Usa la plantilla para no equivocarte.")
    avisos = [f"No encontré la columna «{etq}»: se usará el valor por defecto."
              for etq, clave in COLUMNAS_IMPORT if clave not in mapa and clave in ("precio", "stock")]
    filas, vistos = [], set()
    for _, r in df.iterrows():
        def val(k):
            return r[mapa[k]] if k in mapa else None
        nom = str(val("nombre") or "").strip()
        if not nom or nom.lower() == "nan":
            continue
        precio, costo, stock = numero(val("precio")), numero(val("costo")), numero(val("stock"))
        error = None
        if precio is None or costo is None or stock is None:
            error = "Un número no se entiende (precio, costo o stock)."
        elif precio < 0 or costo < 0 or stock < 0:
            error = "No puede haber números negativos."
        elif _norm(nom) in vistos:
            error = "Nombre repetido dentro del archivo."
        vistos.add(_norm(nom))
        vis = _norm(val("visible"))
        filas.append({"nombre": nom[:120], "categoria": str(val("categoria") or "").replace("nan", "").strip()[:60],
                      "precio": precio or 0.0, "costo": costo or 0.0, "stock": int(stock or 0),
                      "tallas": str(val("tallas") or "").replace("nan", "").strip(),
                      "colores": str(val("colores") or "").replace("nan", "").strip(),
                      "visible": 0 if vis in ("no", "n", "0", "false", "oculto") else 1, "error": error})
    return filas, avisos


def importar_productos(filas, actualizar):
    """Guarda las filas sin error. Devuelve (nuevos, actualizados, omitidos)."""
    nuevos = actualizados = omitidos = 0
    with tx() as c:
        for f in filas:
            if f["error"]:
                omitidos += 1
                continue
            ya = c.execute("SELECT id FROM productos WHERE lower(trim(nombre))=?", (f["nombre"].lower(),)).fetchone()
            if ya and not actualizar:
                omitidos += 1
                continue
            if ya:
                pid = ya["id"]
                c.execute("UPDATE productos SET categoria=COALESCE(NULLIF(?, ''), categoria), precio=?, costo=?, "
                          "visible=? WHERE id=?", (f["categoria"], f["precio"], f["costo"], f["visible"], pid))
                if not c.execute("SELECT 1 FROM producto_variantes WHERE producto_id=?", (pid,)).fetchone() \
                        and not (f["tallas"] or f["colores"]):
                    c.execute("UPDATE productos SET stock=? WHERE id=?", (f["stock"], pid))
                actualizados += 1
            else:
                pid = c.execute("INSERT INTO productos(nombre, categoria, precio, stock, visible, costo) "
                                "VALUES (?,?,?,?,?,?)", (f["nombre"], f["categoria"], f["precio"], f["stock"],
                                                         f["visible"], f["costo"])).lastrowid
                nuevos += 1
            if f["tallas"] or f["colores"]:
                existentes = {(r["talla"].lower(), r["color"].lower()) for r in
                              c.execute("SELECT talla, color FROM producto_variantes WHERE producto_id=?", (pid,))}
                for t, col in combinaciones(f["tallas"], f["colores"]):
                    if (t.lower(), col.lower()) not in existentes:
                        c.execute("INSERT INTO producto_variantes(producto_id, talla, color, stock) VALUES (?,?,?,?)",
                                  (pid, t, col, f["stock"]))
                sync_stock(c, pid)
    return nuevos, actualizados, omitidos


def plantilla_productos_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Productos"
    ws.append([etq for etq, _ in COLUMNAS_IMPORT])
    ws.append(["Blusa floral", "Ropa", 12500, 7000, 3, "S, M, L", "Negro, Rojo", "Sí"])
    ws.append(["Bolso mediano", "Accesorios", 18000, 11000, 5, "", "", "Sí"])
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="EA4A9A")
    for col, ancho in zip("ABCDEFGH", (28, 16, 16, 12, 10, 16, 18, 20)):
        ws.column_dimensions[col].width = ancho
    nota = wb.create_sheet("Instrucciones")
    for linea in ("Borra las 2 filas de ejemplo y escribe tus productos, una por fila.",
                  "Solo «Nombre» es obligatorio. Precio y costo van sin símbolos (12500).",
                  "Si llenas Tallas y/o Colores (separados por coma), se crean todas las combinaciones y "
                  "«Stock» es el stock de CADA combinación.",
                  "«Mostrar en catálogo»: Sí o No.",
                  "Las fotos no se importan: súbelas luego en Inventario → Editar."):
        nota.append([linea])
    nota.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def seccion_importar_productos():
    st.caption("Sube tu lista en Excel (.xlsx) o CSV. Sirve para pasar tu catálogo de Treinta u otro programa: "
               "copia sus datos a la plantilla. Las fotos se suben después, producto por producto.")
    try:
        plantilla = plantilla_productos_xlsx()
        st.download_button("⬇️ Descargar plantilla de Excel", plantilla, "plantilla_productos.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="imp_plantilla")
    except ImportError:
        csv = ",".join(etq for etq, _ in COLUMNAS_IMPORT) + "\nBlusa floral,Ropa,12500,7000,3,\"S, M, L\",\"Negro, Rojo\",Sí\n"
        st.download_button("⬇️ Descargar plantilla (CSV)", csv.encode("utf-8-sig"), "plantilla_productos.csv",
                           "text/csv", key="imp_plantilla")
    arch = st.file_uploader("Archivo con tus productos", type=["xlsx", "csv"], key="imp_archivo")
    if not arch:
        return
    try:
        filas, avisos = leer_productos(arch)
    except ValueError as e:
        st.error(str(e))
        return
    for a in avisos:
        st.warning(a)
    if not filas:
        st.info("No encontré productos en el archivo.")
        return
    existentes = {r["n"] for r in q("SELECT lower(trim(nombre)) AS n FROM productos")}
    buenas = [f for f in filas if not f["error"]]
    nuevos = [f for f in buenas if f["nombre"].lower() not in existentes]
    repetidos = [f for f in buenas if f["nombre"].lower() in existentes]
    malas = [f for f in filas if f["error"]]
    kpi_grid([("Productos nuevos", len(nuevos), "green"), ("Ya existen", len(repetidos), "amber"),
              ("Con error", len(malas), "red" if malas else "green")])
    st.dataframe(pd.DataFrame([{
        "Estado": f["error"] or ("Ya existe" if f["nombre"].lower() in existentes else "Nuevo"),
        "Nombre": f["nombre"], "Categoría": f["categoria"], "Precio": money(f["precio"]),
        "Costo": money(f["costo"]), "Stock": f["stock"], "Tallas": f["tallas"], "Colores": f["colores"]}
        for f in filas]), hide_index=True)
    actualizar = False
    if repetidos:
        actualizar = st.radio("Los productos que ya existen (mismo nombre)",
                              ["Omitirlos", "Actualizar su precio, costo y stock"], key="imp_modo") != "Omitirlos"
    pendientes = len(nuevos) + (len(repetidos) if actualizar else 0)
    if st.button(_concordar(f"✅ Importar {pendientes} producto(s)"), type="primary", key="imp_ok", disabled=pendientes == 0):
        n, a, o = importar_productos(filas, actualizar)
        flash(f"Importación lista: {n} nuevos, {a} actualizados" + (f", {o} omitidos." if o else "."))
        st.rerun()


def page_inventario():
    titulo("Inventario", "Catálogo de productos y stock disponible")
    with st.expander("🔗 Enlace del catálogo para tus clientes"):
        bloque_enlace_catalogo("inv")
    with st.expander("📥 Importar productos desde Excel o CSV"):
        seccion_importar_productos()
    with st.expander("➕ Nuevo producto"):
        # La cámara solo se enciende si se pide: un interruptor fuera del formulario (así reacciona al instante)
        cam_nuevo_on = st.toggle("📸 Tomar foto con la cámara", key="tcam_nuevo")
        with st.form("nuevo_prod", clear_on_submit=True):
            nombre = st.text_input("Nombre")
            cat = st.text_input("Categoría", placeholder="Ej: Ropa, Calzado, Accesorios…")
            c1, c2 = st.columns(2)
            precio = c1.number_input("Precio de venta", min_value=0.0, step=1000.0)
            stock = c2.number_input("Stock disponible", min_value=0, step=1)
            costo = st.number_input("Precio de costo (solo lo ves tú, el cliente nunca lo ve)", min_value=0.0, step=1000.0)
            cam_nuevo = st.camera_input("Foto con la cámara", key="cam_nuevo") if cam_nuevo_on else None
            fotos = st.file_uploader(f"Imágenes (opcional, hasta {MAX_IMAGENES})", type=["png", "jpg", "jpeg", "webp"],
                                     accept_multiple_files=True)
            st.caption("Tallas y colores (opcional). Si los llenas, el stock se lleva por cada combinación.")
            v1, v2, v3 = st.columns(3)
            tallas_n = v1.text_input("Tallas", placeholder="S, M, L")
            colores_n = v2.text_input("Colores", placeholder="Negro, Rojo")
            stock_var = v3.number_input("Stock de cada una", min_value=0, step=1, value=0)
            visible = st.checkbox("Mostrar en el catálogo para clientes", value=True)
            if st.form_submit_button("Guardar producto", type="primary"):
                if not nombre.strip():
                    st.error("Escribe el nombre del producto.")
                else:
                    nuevo_id = ex("INSERT INTO productos(nombre, categoria, precio, stock, visible, costo) VALUES (?,?,?,?,?,?)",
                                  (nombre.strip(), cat.strip(), precio, int(stock), int(visible), costo))
                    guardar_imagenes(nuevo_id, ([cam_nuevo] if cam_nuevo else []) + list(fotos or []))
                    n_var = agregar_variantes(nuevo_id, tallas_n, colores_n, stock_var)
                    flash(f"Producto «{nombre.strip()}» agregado" + (f" con {n_var} variante(s)." if n_var else "."))
                    st.rerun()

    # Sin la columna imagen: las imágenes se leen aparte, solo las que se muestran, y quedan en caché
    prods = q("SELECT id, nombre, categoria, precio, stock, visible, costo FROM productos "
              "ORDER BY nombre COLLATE NOCASE")
    if not prods:
        st.info("Tu inventario está vacío. Agrega tu primer producto.")
        return
    mapa = mapa_imagenes()
    kpi_grid([("Productos", len(prods), "blue"),
              ("Unidades en stock", sum(p["stock"] for p in prods), "green"),
              ("Valor del inventario", money(sum(p["stock"] * p["precio"] for p in prods)), "amber"),
              ("Stock bajo / agotado", sum(1 for p in prods if p["stock"] <= 2),
               "red" if any(p["stock"] <= 2 for p in prods) else "green")])
    cats = sorted({p["categoria"] for p in prods if p["categoria"]})
    f1, f2 = st.columns([2, 1])
    buscar = f1.text_input("🔎 Buscar producto")
    cat_sel = f2.selectbox("Categoría", ["Todas"] + cats)
    for p in prods:
        if buscar and buscar.lower() not in p["nombre"].lower():
            continue
        if cat_sel != "Todas" and p["categoria"] != cat_sel:
            continue
        with st.container(border=True):
            ci, cd = st.columns([1, 4])
            refs = mapa.get(p["id"], [])
            portada = imagen_producto(p["id"], refs[0]) if refs else None
            if portada:
                ci.image(portada, width=90)
                if len(refs) > 1:
                    ci.caption(f"📷 {len(refs)} fotos")
            else:
                ci.markdown('<div class="noimg">🛍️</div>', unsafe_allow_html=True)
            tono = "red" if p["stock"] <= 0 else ("amber" if p["stock"] <= 2 else "green")
            etiqueta = "Agotado" if p["stock"] <= 0 else f"Stock: {p['stock']}"
            cd.markdown(flat(
                f'<div class="chead"><span class="cname">{h(p["nombre"])}</span>'
                f'<span class="badge {tono}">{etiqueta}</span></div>'
                f'<div class="cgrid"><div><small>Precio</small><b>{h(money(p["precio"]))}</b></div>'
                f'<div><small>Costo 🔒</small><b>{h(money(p["costo"] or 0))}</b></div>'
                f'<div><small>Ganancia</small><b>{h(money(p["precio"] - (p["costo"] or 0)))}</b></div>'
                f'<div><small>Categoría</small><b>{h(p["categoria"] or "—")}</b></div></div>'),
                unsafe_allow_html=True)
            vars_p = variantes(p["id"])
            if vars_p:
                cd.caption("Variantes: " + " · ".join(f"{etiqueta_variante(v)} ({v['stock']})" for v in vars_p))
            # Interruptor en vez de expander: el formulario y sus imágenes solo se cargan al abrirlo
            if st.toggle("✏️ Editar", key=f"tedit_{p['id']}"):
                imgs = imagenes_producto(p["id"], mapa)
                cam_on = st.toggle("📸 Tomar foto con la cámara", key=f"tcam_{p['id']}")
                with st.form(f"edit_prod_{p['id']}"):
                    n = st.text_input("Nombre", p["nombre"])
                    cg = st.text_input("Categoría", p["categoria"] or "")
                    e1, e2 = st.columns(2)
                    pr = e1.number_input("Precio de venta", min_value=0.0, step=1000.0, value=float(p["precio"]))
                    sk = e2.number_input("Stock" + (" (suma de las variantes)" if vars_p else ""), min_value=0, step=1,
                                         value=int(p["stock"]), disabled=bool(vars_p))
                    co = st.number_input("Precio de costo (privado)", min_value=0.0, step=1000.0,
                                         value=float(p["costo"] or 0), key=f"costo_{p['id']}")
                    nuevo_stock_var, quitar_var = {}, []
                    if vars_p:
                        st.markdown("**Tallas y colores**")
                        for v in vars_p:
                            w1, w2, w3 = st.columns([3, 2, 1])
                            w1.markdown(f"{h(etiqueta_variante(v))}", unsafe_allow_html=True)
                            nuevo_stock_var[v["id"]] = w2.number_input(
                                "Stock", min_value=0, step=1, value=max(int(v["stock"]), 0),
                                key=f"vs_{v['id']}", label_visibility="collapsed")
                            if w3.checkbox("Quitar", key=f"vq_{v['id']}"):
                                quitar_var.append(v["id"])
                    st.caption("Agregar tallas/colores nuevos (se crean las combinaciones que falten)")
                    a1, a2, a3 = st.columns(3)
                    add_t = a1.text_input("Tallas", key=f"vat_{p['id']}", placeholder="S, M, L")
                    add_c = a2.text_input("Colores", key=f"vac_{p['id']}", placeholder="Negro, Rojo")
                    add_s = a3.number_input("Stock de cada una", min_value=0, step=1, value=0, key=f"vas_{p['id']}")
                    quitar = []
                    if imgs:
                        st.caption("Imágenes actuales (marca las que quieras quitar)")
                        ccols = st.columns(min(len(imgs), 3))
                        for k, (iid, data) in enumerate(imgs):
                            with ccols[k % len(ccols)]:
                                st.image(data, use_container_width=True)
                                if st.checkbox("Quitar", key=f"rm_{p['id']}_{iid or 'main'}"):
                                    quitar.append(iid)
                    cam_foto = (st.camera_input("Foto con la cámara", key=f"cam_{p['id']}_{len(imgs)}")
                                if cam_on else None)
                    nuevas = st.file_uploader("Agregar imágenes", type=["png", "jpg", "jpeg", "webp"],
                                              accept_multiple_files=True, key=f"img_{p['id']}_{len(imgs)}")
                    vis = st.checkbox("Mostrar en el catálogo para clientes", value=bool(p["visible"]),
                                      key=f"vis_{p['id']}")
                    conf = st.checkbox("Confirmo eliminar este producto")
                    g, e = st.columns(2)
                    guardar = g.form_submit_button("Guardar", type="primary")
                    borrar = e.form_submit_button("Eliminar")
                    if guardar:
                        if not n.strip():
                            st.error("El nombre no puede quedar vacío.")
                        else:
                            ex("UPDATE productos SET nombre=?, categoria=?, precio=?, stock=?, visible=?, costo=? WHERE id=?",
                               (n.strip(), cg.strip(), pr, int(sk), int(vis), co, p["id"]))
                            with tx() as c:
                                for vid_, nuevo_s in nuevo_stock_var.items():
                                    c.execute("UPDATE producto_variantes SET stock=? WHERE id=?", (int(nuevo_s), vid_))
                                for vid_ in quitar_var:
                                    c.execute("DELETE FROM producto_variantes WHERE id=?", (vid_,))
                                sync_stock(c, p["id"])
                            agregar_variantes(p["id"], add_t, add_c, add_s)
                            for iid in quitar:
                                if iid is None:
                                    ex("UPDATE productos SET imagen=NULL WHERE id=?", (p["id"],))
                                else:
                                    ex("DELETE FROM producto_imagenes WHERE id=?", (iid,))
                            guardar_imagenes(p["id"], ([cam_foto] if cam_foto else []) + list(nuevas or []))
                            flash("Producto actualizado.")
                            st.rerun()
                    if borrar:
                        if conf:
                            ex("DELETE FROM producto_imagenes WHERE producto_id=?", (p["id"],))
                            ex("DELETE FROM producto_variantes WHERE producto_id=?", (p["id"],))
                            ex("DELETE FROM productos WHERE id=?", (p["id"],))
                            flash("Producto eliminado.")
                            st.rerun()
                        else:
                            st.warning("Marca la casilla de confirmación para eliminar.")


# ── Reportes ────────────────────────────────────────────────────
def page_reportes():
    titulo("Finanzas y Reportes", "Ventas, compras, gastos y resultado del negocio")
    hoy_q = ahora().date()
    quins = [quincena(hoy_q)]
    for _ in range(7):
        quins.append(quincena_anterior(quins[-1][0]))
    with st.container(border=True):
        st.markdown("##### 💰 Por quincena")
        iq = st.selectbox("Quincena", range(len(quins)), key="rep_quin",
                          format_func=lambda i: ("Esta quincena · " if i == 0 else "") + quincena_label(quins[i][0]))
        qi, qf, _ = quins[iq]
        q_ventas, q_compras, q_gastos = ventas_rango(qi, qf), compras_rango(qi, qf), gastos_rango(qi, qf)
        q_cobrado = abonos_rango(qi, qf) + _suma("SELECT SUM(total) FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ?", qi, qf)
        q_res = q_ventas - q_compras - q_gastos
        kpi_grid([
            ("Ventas de la quincena", money(q_ventas), "blue"),
            ("Cobrado (contado + abonos)", money(q_cobrado), "green"),
            ("Compras", money(q_compras), "amber"),
            ("Gastos", money(q_gastos), "red"),
            ("Resultado (ventas − compras − gastos)", money(q_res), "green" if q_res >= 0 else "red"),
        ])
        st.caption(f"Del {fecha_corta(qi.isoformat())} al {fecha_corta(qf.isoformat())}. Los cortes se cambian en Configuración.")
    ini, fin = selector_mes("rep")
    ventas, compras, gastos = ventas_rango(ini, fin), compras_rango(ini, fin), gastos_rango(ini, fin)
    cobrado = abonos_rango(ini, fin) + _suma("SELECT SUM(total) FROM ventas_contado "
                                             "WHERE date(fecha) BETWEEN ? AND ?", ini, fin)
    resultado = ventas - compras - gastos
    # Solo suma a quien debe: los saldos a favor no restan de lo que hay por cobrar
    por_cobrar = float(q1("SELECT COALESCE(SUM(s),0) FROM (SELECT SUM(CASE WHEN tipo='CARGO' THEN monto "
                          "ELSE -monto END) AS s FROM movimientos_credito GROUP BY cliente_id) WHERE s > 0.005")[0])
    kpi_grid([
        ("Ventas del mes", money(ventas), "blue"),
        ("Cobrado (contado + abonos)", money(cobrado), "green"),
        ("Compras", money(compras), "amber"),
        ("Gastos", money(gastos), "red"),
        ("Resultado (ventas − compras − gastos)", money(resultado), "green" if resultado >= 0 else "red"),
        ("Total por cobrar", money(por_cobrar), "amber"),
    ])

    st.markdown("##### Últimos 6 meses")
    hoy = ahora().date()
    serie = []
    for k in range(5, -1, -1):
        d = mes_atras(hoy, k)
        a, b = mes_rango(d)
        serie.append({"Mes": f"{d.year}-{d.month:02d}", "Ventas": ventas_rango(a, b),
                      "Compras": compras_rango(a, b), "Gastos": gastos_rango(a, b)})
    st.bar_chart(pd.DataFrame(serie).set_index("Mes"), color=["#f0529f", "#d4a24c", "#6b7280"])

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### Productos más vendidos")
        top = q("SELECT i.nombre, SUM(i.cantidad) AS cant, SUM(i.cantidad * i.precio) AS total "
                "FROM pedido_items i JOIN pedidos p ON p.id = i.pedido_id "
                "WHERE p.estado='Entregado' AND date(p.fecha_entrega) BETWEEN ? AND ? "
                "GROUP BY i.nombre ORDER BY total DESC LIMIT 10", (ini.isoformat(), fin.isoformat()))
        if top:
            st.dataframe(pd.DataFrame([{"Producto": t["nombre"], "Unidades": t["cant"],
                                        "Total": money(t["total"])} for t in top]), hide_index=True)
        else:
            st.caption("Sin pedidos entregados en este mes.")
    with c2:
        st.markdown("##### Clientes con mayor saldo")
        rs = [r for r in resumen_clientes(*quincena(hoy)[:2]) if r["saldo"] > 0.005]
        rs.sort(key=lambda r: r["saldo"], reverse=True)
        if rs:
            st.dataframe(pd.DataFrame([{"Cliente": r["nombre"], "Saldo": money(r["saldo"])}
                                       for r in rs[:10]]), hide_index=True)
        else:
            st.caption("Nadie tiene saldo pendiente.")

    st.markdown("##### Exportar a Excel")
    boton_excel(f"reporte de {ini:%Y-%m} (4 hojas)", hojas_del_mes(ini, fin), f"reporte_{ini:%Y_%m}.xlsx", "exp_mes")
    boton_excel("clientes con saldos", [hoja_clientes()], f"clientes_{hoy:%Y_%m_%d}.xlsx", "exp_clientes")
    boton_excel("inventario", [hoja_inventario()], f"inventario_{hoy:%Y_%m_%d}.xlsx", "exp_inv")


# ── Catálogo público (el enlace que se envía a los clientes) ────
def url_catalogo():
    base = (CFG.get("url_publica") or "").strip().rstrip("/")
    return f"{base}/?catalogo=1" if base else ""


def bloque_enlace_catalogo(prefijo):
    link = url_catalogo()
    if not link:
        st.info("Para generar el enlace, escribe la **Dirección pública de la app** en Configuración "
                "(la que te da Streamlit al publicarla, por ejemplo https://compulsivas.streamlit.app).")
        return
    st.code(link, language=None)
    st.caption("Copia este enlace y envíalo a tus clientes. Muestra primero «Cliente de crédito» o «Cliente»; nunca ven las cuentas de otros.")
    c1, c2 = st.columns(2)
    c1.link_button("👁️ Ver catálogo", link)
    texto = (f"Hola 👋 Te comparto el catálogo de {CFG['nombre_negocio']}. "
             f"Mira los productos y haz tu pedido por WhatsApp: {link}")
    c2.link_button("📲 Compartir por WhatsApp", f"https://wa.me/?text={quote(texto)}")
    if not CFG["pin"]:
        st.warning("Tu app no tiene PIN: quien conozca la dirección también podría entrar al panel de "
                   "administración. Define un PIN en Configuración.")


def logo_uri():
    try:
        return "data:image/jpeg;base64," + base64.b64encode(LOGO_PATH.read_bytes()).decode()
    except OSError:
        return ""


def logo_circ_uri():
    try:
        return "data:image/png;base64," + base64.b64encode(LOGO_CIRCULO.read_bytes()).decode()
    except OSError:
        return ""


def cat_cambiar(pid, delta, maximo):
    carro = st.session_state.setdefault("cat_cart", {})
    nuevo = max(0, carro.get(pid, 0) + delta)
    if delta > 0:  # el tope solo limita al sumar (si el stock bajó, «➖» resta de uno en uno)
        nuevo = min(nuevo, maximo)
    if nuevo:
        carro[pid] = nuevo
    else:
        carro.pop(pid, None)


CSS_PUBLICO = """<style>
    [data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="stToolbar"],
    [data-testid="stHeader"],footer{display:none!important}
    .block-container{max-width:760px;padding-top:.6rem}
    .cat-head{text-align:center}
    .cat-head img{width:100%;max-width:360px;border-radius:26px;box-shadow:0 8px 24px rgba(240,82,159,.18)}
    .cat-head h1{font-family:'Playfair Display',serif;color:#e0368f;margin:.5rem 0 0;font-size:1.9rem}
    .cat-head p{opacity:.75;margin:0 0 .8rem}
    .cat-sec{font-family:'Playfair Display',serif;font-weight:700;font-size:1.35rem;color:#e0368f;
      margin:1.2rem 0 .4rem;border-bottom:1.5px solid #f6bfdc;padding-bottom:.2rem}
    .cat-lema{text-align:center;font-family:'Great Vibes',cursive;font-size:2rem;color:#e0368f;margin:2rem 0 1rem}
    .cat-name{font-weight:600;line-height:1.25;min-height:2.5em}
    .cat-price{font-weight:700;color:#ea4a9a;font-size:1.1rem}
    .cat-out{color:#dc2626;font-weight:600}
    .st-key-catgrid [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.6rem}
    .st-key-catgrid [data-testid="stColumn"],.st-key-catgrid [data-testid="column"]{min-width:0!important;
      flex:1 1 0!important;width:auto!important}
    .pt-hello{font-family:'Playfair Display',serif;font-weight:700;font-size:1.7rem;color:#e0368f;margin:.2rem 0 .4rem}
    </style>"""


def catalogo_contenido(nombre_cliente=None, cliente_id=None):
    if nombre_cliente:
        st.session_state.setdefault("cat_nombre", nombre_cliente)
    prods = q("SELECT id, nombre, categoria, precio, stock FROM productos WHERE visible=1")
    pmap = {p["id"]: p for p in prods}
    vpor, vmap = {}, {}
    for v in q("SELECT id, producto_id, talla, color, stock FROM producto_variantes ORDER BY id"):
        vmap[v["id"]] = v
        vpor.setdefault(v["producto_id"], []).append(v)
    mapa = mapa_imagenes()
    carro = st.session_state.setdefault("cat_cart", {})
    carro = {k: v for k, v in carro.items()
             if isinstance(k, tuple) and k[0] in pmap and (k[1] in vmap or (k[1] == 0 and k[0] not in vpor))}
    st.session_state["cat_cart"] = carro
    aviso = st.session_state.pop("cat_aviso", None)
    if aviso:
        st.warning(aviso)

    web = st.session_state.get("cat_web_ok")
    if web and not cliente_id:
        st.success(f"✅ ¡Pedido #{web[0]} enviado! El negocio ya lo recibió y te contactará para confirmarte. "
                   "Si quieres, avísales también por WhatsApp.")
        if CFG["whatsapp_negocio"]:
            st.link_button("📲 Avisar al negocio por WhatsApp", wa_link(CFG["whatsapp_negocio"], web[1]), type="primary")
        if st.button("Seguir mirando el catálogo", key="cat_seguir_web"):
            st.session_state.pop("cat_web_ok", None)
            st.rerun()

    conf = st.session_state.get("cat_confirmado")
    if conf and cliente_id and conf[0] == cliente_id:
        st.success(f"✅ ¡Pedido #{conf[1]} registrado! Lo verás en «Mis pedidos». "
                   "Avísale al negocio por WhatsApp para que lo prepare.")
        if CFG["whatsapp_negocio"]:
            st.link_button("📲 Avisar al negocio por WhatsApp", wa_link(CFG["whatsapp_negocio"], conf[2]),
                           type="primary")
        if st.button("Seguir mirando el catálogo", key="cat_seguir"):
            st.session_state.pop("cat_confirmado", None)
            st.rerun()

    # ── Carrito ──
    n_items = sum(carro.values())
    with st.expander(f"🛒 Mi pedido ({n_items})", expanded=bool(n_items)):
        if not carro:
            st.caption("Aún no has agregado productos. Toca «Agregar» en los que te gusten.")
        else:
            total = 0.0
            lineas = []
            for clave, cant in carro.items():
                pid, vid = clave
                p = pmap[pid]
                nom = p["nombre"] + (f" ({etiqueta_variante(vmap[vid])})" if vid else "")
                sub = p["precio"] * cant
                total += sub
                lineas.append(f"• {cant} × {nom} — {money(sub)}")
                c1, c2, c3, c4 = st.columns([5, 1, 1, 1])
                c1.markdown(f"**{cant} ×** {h(nom)}  \n{h(money(sub))}", unsafe_allow_html=True)
                maxi = max(int(vmap[vid]["stock"] if vid else p["stock"]), 0)
                c2.button("➖", key=f"cm_{pid}_{vid}", on_click=cat_cambiar, args=(clave, -1, maxi))
                c3.button("➕", key=f"cp_{pid}_{vid}", on_click=cat_cambiar, args=(clave, 1, maxi),
                          disabled=cant >= maxi)
                c4.button("🗑️", key=f"cx_{pid}_{vid}", on_click=cat_cambiar, args=(clave, -cant, maxi))
            st.markdown(f"### Total: {h(money(total))}", unsafe_allow_html=True)
            nombre = st.text_input("Tu nombre", key="cat_nombre", placeholder="¿A nombre de quién?")
            nota = st.text_input("Nota (talla, color, entrega…)", key="cat_nota")
            msg = (f"Hola {CFG['nombre_negocio']} 👋, quiero hacer este pedido:\n" + "\n".join(lineas)
                   + f"\n\n*Total: {money(total)}*"
                   + (f"\nMi nombre: {nombre.strip()}" if nombre.strip() else "")
                   + (f"\nNota: {nota.strip()}" if nota.strip() else ""))
            if cliente_id:
                if st.button("✅ Confirmar mi pedido", type="primary", key="cat_confirmar"):
                    its = [{"pid": k[0], "vid": k[1] or None,
                            "nombre": pmap[k[0]]["nombre"] + (f" ({etiqueta_variante(vmap[k[1]])})" if k[1] else ""),
                            "precio": float(pmap[k[0]]["precio"]), "cant": v}
                           for k, v in carro.items()]
                    falt = faltantes_stock(its)
                    if falt:  # el stock cambió mientras armaba el pedido: se ajusta el carrito
                        for fpid, _, _, disp in falt:
                            if disp > 0:
                                carro[fpid] = disp
                            else:
                                carro.pop(fpid, None)
                        st.session_state["cat_aviso"] = (
                            "Algunos productos ya no tienen suficiente stock y ajustamos tu pedido: "
                            + ", ".join(f"{n} (quedan {d})" for _, n, _, d in falt)
                            + ". Revísalo y vuelve a confirmar.")
                        st.rerun()
                    npid = crear_pedido(cliente_id, "Por definir", None, its,
                                        "Desde el catálogo" + (f" · {nota.strip()}" if nota.strip() else ""), False)
                    st.session_state["cat_cart"] = {}
                    st.session_state["cat_confirmado"] = (cliente_id, npid,
                                                          msg + f"\n(Pedido #{npid} registrado en la app)")
                    st.rerun()
                st.caption("Al confirmar, tu pedido queda registrado y lo verás en «Mis pedidos».")
            else:
                tel = st.text_input("Tu teléfono / WhatsApp", key="cat_tel", placeholder="Para confirmarte el pedido")
                n_hechos = st.session_state.get("cat_web_pedidos", 0)
                if n_hechos >= 3:
                    st.warning("Ya enviaste varios pedidos. Escríbenos por WhatsApp para completar los siguientes.")
                elif st.button("✅ Confirmar mi pedido", type="primary", key="cat_confirmar_web"):
                    if not nombre.strip() or len(re.sub(r"\D", "", tel)) < 8:
                        st.error("Escribe tu nombre y tu teléfono para poder confirmarte el pedido.")
                    else:
                        its = [{"pid": k[0], "vid": k[1] or None,
                                "nombre": pmap[k[0]]["nombre"] + (f" ({etiqueta_variante(vmap[k[1]])})" if k[1] else ""),
                                "precio": float(pmap[k[0]]["precio"]), "cant": v}
                               for k, v in carro.items()]
                        falt = faltantes_stock(its)
                        if falt:
                            for fpid, _, _, disp in falt:
                                if disp > 0:
                                    carro[fpid] = disp
                                else:
                                    carro.pop(fpid, None)
                            st.session_state["cat_aviso"] = (
                                "Algunos productos ya no tienen suficiente stock y ajustamos tu pedido: "
                                + ", ".join(f"{n} (quedan {d})" for _, n, _, d in falt)
                                + ". Revísalo y vuelve a confirmar.")
                            st.rerun()
                        nota_w = ("Desde el catálogo · Nombre: " + nombre.strip()[:60] + " · Tel: " + tel.strip()[:25]
                                  + (f" · {nota.strip()[:200]}" if nota.strip() else ""))
                        npid = crear_pedido(None, "Por definir", None, its, nota_w, False)
                        st.session_state["cat_web_pedidos"] = n_hechos + 1
                        st.session_state["cat_cart"] = {}
                        st.session_state["cat_web_ok"] = (npid, msg + f"\n(Pedido #{npid} registrado en la app)")
                        st.rerun()
                st.caption("Al confirmar, tu pedido le llega al negocio y lo aparta mientras te contactan.")

    if not prods:
        st.info("Pronto tendremos productos disponibles. ¡Vuelve a visitarnos!")
        return

    # ── Búsqueda y orden ──
    f1, f2 = st.columns([2, 1])
    buscar = f1.text_input("Buscar", placeholder="🔎 Buscar producto", label_visibility="collapsed")
    orden = f2.selectbox("Ordenar", ["Alfabéticamente", "Precio: menor a mayor", "Precio: mayor a menor"],
                         label_visibility="collapsed")
    lista = [p for p in prods if not buscar or buscar.lower() in p["nombre"].lower()]
    if orden.startswith("Alfa"):
        lista.sort(key=lambda p: p["nombre"].lower())
    else:
        lista.sort(key=lambda p: p["precio"], reverse=orden.endswith("mayor a menor"))
    if not lista:
        st.info("No encontramos productos con ese nombre.")
        return

    grupos = {}
    for p in lista:
        grupos.setdefault(p["categoria"] or "Otros", []).append(p)
    for cat, items in sorted(grupos.items(), key=lambda kv: (kv[0] == "Otros", kv[0].lower())):
        st.markdown(f'<div class="cat-sec">{h(cat)}</div>', unsafe_allow_html=True)
        for i in range(0, len(items), 2):
            cols = st.columns(2)
            for col, p in zip(cols, items[i:i + 2]):
                with col, st.container(border=True):
                    refs = mapa.get(p["id"], [])
                    portada = imagen_producto(p["id"], refs[0]) if refs else None
                    if portada:
                        st.image(portada, use_container_width=True)
                        if len(refs) > 1:
                            with st.popover(f"📷 Ver {len(refs)} fotos", use_container_width=True):
                                for _, data in imagenes_producto(p["id"], mapa):
                                    st.image(data, use_container_width=True)
                    else:
                        st.markdown('<div class="noimg">🛍️</div>', unsafe_allow_html=True)
                    st.markdown(f'<div class="cat-name">{h(p["nombre"])}</div>'
                                f'<div class="cat-price">{h(money(p["precio"]))}</div>', unsafe_allow_html=True)
                    if p["stock"] <= 0:
                        st.markdown('<div class="cat-out">Agotado</div>', unsafe_allow_html=True)
                    else:
                        vid, disp = 0, int(p["stock"])
                        disponibles = [v for v in vpor.get(p["id"], []) if v["stock"] > 0]
                        if disponibles:
                            vid = st.selectbox("Talla / color", [v["id"] for v in disponibles],
                                               key=f"var_{p['id']}", label_visibility="collapsed",
                                               format_func=lambda i: etiqueta_variante(vmap[i]))
                            disp = int(vmap[vid]["stock"])
                        en = carro.get((p["id"], vid), 0)
                        st.button("➕ Agregar" if not en else f"➕ Agregar otro ({en})",
                                  key=f"add_{p['id']}", on_click=cat_cambiar,
                                  args=((p["id"], vid), 1, disp), disabled=en >= disp)

    if not nombre_cliente:
        st.markdown('<div class="cat-lema">' + h(CFG["lema"]) + '</div>', unsafe_allow_html=True)


def page_catalogo():
    st.markdown(CSS_PUBLICO, unsafe_allow_html=True)
    cid = st.session_state.get("cli_id")
    if cid and q1("SELECT 1 FROM clientes WHERE id=?", (cid,)):
        return portal_cliente(cid, con_salir=True)
    if st.session_state.get("modo_cat") == "visita":
        cabecera_publica()
        if st.button("← Volver al inicio", key="vis_volver"):
            cerrar_sesion_cliente()
            st.rerun()
        return catalogo_contenido()
    pantalla_entrada()


# ── Código del cliente y pantalla de entrada ────────────────────
def _codigo_nuevo():
    while True:
        c = "COMP" + "".join(secrets.choice("0123456789") for _ in range(4))
        if not q1("SELECT 1 FROM clientes WHERE codigo=?", (c,)):
            return c


def codigo_cliente(cid):
    r = q1("SELECT codigo FROM clientes WHERE id=?", (cid,))
    if r and r["codigo"]:
        return r["codigo"]
    c = _codigo_nuevo()
    ex("UPDATE clientes SET codigo=? WHERE id=?", (c, cid))
    return c


def regenerar_codigo(cid):
    ex("UPDATE clientes SET codigo=? WHERE id=?", (_codigo_nuevo(), cid))
    flash("Código nuevo generado. El anterior dejó de funcionar.")


def fmt_codigo(c):
    return f"{c[:4]}-{c[4:]}" if len(c) == 8 else c


MAX_FALLOS, VENTANA_FALLOS = 8, 15 * 60  # 8 intentos fallidos cada 15 min (para todos)


def intentos_bloqueado(tipo="codigo", maximo=MAX_FALLOS):
    import time
    ex("DELETE FROM accesos_fallidos WHERE ts<?", (time.time() - VENTANA_FALLOS,))
    n = q1("SELECT COUNT(*) AS n FROM accesos_fallidos WHERE tipo=?", (tipo,))["n"]
    return n >= maximo


def registrar_fallo(tipo="codigo"):
    import time
    ex("INSERT INTO accesos_fallidos(ts, tipo) VALUES (?,?)", (time.time(), tipo))


# ── PIN del panel (se guarda cifrado, nunca en texto plano) ─────
def hash_pin(pin):
    sal = secrets.token_hex(8)
    dig = hashlib.pbkdf2_hmac("sha256", pin.encode(), sal.encode(), 200_000).hex()
    return f"pbkdf2${sal}${dig}"


def pin_valido(pin):
    guardado = CFG["pin"]
    if guardado.startswith("pbkdf2$"):
        try:
            _, sal, dig = guardado.split("$")
        except ValueError:
            return False
        calc = hashlib.pbkdf2_hmac("sha256", pin.encode(), sal.encode(), 200_000).hex()
        return hmac.compare_digest(calc, dig)
    ok = hmac.compare_digest(pin.encode(), guardado.encode())
    if ok:  # PIN antiguo en texto plano: se cifra al primer acceso correcto
        save_cfg({"pin": hash_pin(pin)})
    return ok


def validar_codigo(texto):
    """Devuelve el id del cliente o None."""
    limpio = re.sub(r"[^A-Za-z0-9]", "", texto or "").upper()
    if not re.fullmatch(r"COMP\d{4}", limpio):
        return None
    r = q1("SELECT id FROM clientes WHERE codigo=?", (limpio,))
    return r["id"] if r else None


def cabecera_publica():
    logo = logo_uri()
    img = '<img src="' + logo + '" alt="logo">' if logo else ""
    st.markdown(flat(f'<div class="cat-head">{img}<h1>{h(CFG["nombre_negocio"])}</h1>'
                     f'<p>{h(CFG["ubicacion"])}</p></div>'), unsafe_allow_html=True)


def cerrar_sesion_cliente():
    for k in ("cli_id", "modo_cat", "cat_cart", "cat_nombre", "cat_confirmado"):
        st.session_state.pop(k, None)


def pantalla_entrada():
    cabecera_publica()
    st.markdown("<h3 style='text-align:center'>¿Cómo quieres entrar?</h3>", unsafe_allow_html=True)
    if st.session_state.get("modo_entrada") == "credito":
        with st.form("form_codigo"):
            st.markdown("**💳 Cliente de crédito**")
            cod = st.text_input("Escribe tu código de cliente", max_chars=12, placeholder="Ej: COMP-0000")
            ok = st.form_submit_button("Entrar a mi cuenta", type="primary")
        if ok:
            if intentos_bloqueado():
                st.error("Demasiados intentos fallidos. Espera unos minutos e inténtalo de nuevo.")
            else:
                cid = validar_codigo(cod)
                if cid:
                    st.session_state["cli_id"] = cid
                    st.session_state.pop("modo_entrada", None)
                    st.rerun()
                else:
                    registrar_fallo()
                    st.error("Código no válido. Revísalo o pídeselo al negocio.")
        if CFG["whatsapp_negocio"]:
            st.link_button("💬 No tengo mi código, pedirlo al negocio", wa_link(
                CFG["whatsapp_negocio"], "Hola, necesito mi código de cliente para ver mi cuenta."))
        if st.button("← Volver"):
            st.session_state.pop("modo_entrada", None)
            st.rerun()
    else:
        c1, c2 = st.columns(2)
        with c1.container(border=True):
            st.markdown("### 💳 Cliente de crédito")
            st.caption("Ya tengo cuenta: veo mi saldo, pedidos y recibos.")
            if st.button("Entrar con mi código", type="primary", key="ent_cred", use_container_width=True):
                st.session_state["modo_entrada"] = "credito"
                st.rerun()
        with c2.container(border=True):
            st.markdown("### 🛍️ Cliente")
            st.caption("Solo quiero ver el catálogo y pedir por WhatsApp.")
            if st.button("Ver catálogo", key="ent_vis", use_container_width=True):
                st.session_state["modo_cat"] = "visita"
                st.rerun()
    st.markdown('<div class="cat-lema">' + h(CFG["lema"]) + '</div>', unsafe_allow_html=True)


# ── Panel del cliente (enlace personal) ─────────────────────────
def token_cliente(cid):
    r = q1("SELECT token FROM clientes WHERE id=?", (cid,))
    if r and r["token"]:
        return r["token"]
    t = secrets.token_urlsafe(9)
    ex("UPDATE clientes SET token=? WHERE id=?", (t, cid))
    return t


def regenerar_token(cid):
    ex("UPDATE clientes SET token=? WHERE id=?", (secrets.token_urlsafe(9), cid))
    flash("Enlace nuevo generado. El anterior dejó de funcionar.")


def link_cliente(cid):
    base = (CFG.get("url_publica") or "").strip().rstrip("/")
    return f"{base}/?cliente={token_cliente(cid)}" if base else ""


def linea_link(cid):
    link = link_cliente(cid)
    return f"\n\n🔗 Mira tu cuenta, pedidos y recibos aquí: {link}" if link else ""


def texto_codigo_cliente(cid, nombre):
    cod = fmt_codigo(codigo_cliente(cid))
    cat = url_catalogo()
    entrada = (f"1️⃣ Entra aquí: {cat}\n2️⃣ Toca «Cliente de crédito»\n3️⃣ Escribe tu código: *{cod}*\n"
               if cat else f"Tu código de cliente es: *{cod}*\n(Lo escribes en «Cliente de crédito» al entrar a nuestra app.)\n")
    return (f"Hola {nombre} 👋 Te saluda {CFG['nombre_negocio']}.\n"
            f"Con tu código puedes ver tu saldo, tus pedidos y tus recibos cuando quieras 💖\n\n"
            f"{entrada}\n✨ _{CFG['lema'].strip('¡!')}_ ✨")


def bloque_enlace_cliente(cid, r):
    cod = fmt_codigo(codigo_cliente(cid))
    st.markdown(f"**Código de cliente:** `{cod}`")
    st.button("🔄 Generar código nuevo", key=f"regen_cod_{cid}", on_click=regenerar_codigo, args=(cid,),
              help="El código anterior dejará de funcionar.")
    link = link_cliente(cid)
    if not link:
        st.info("Para generar el enlace personal, escribe la **Dirección pública de la app** en Configuración.")
        return
    st.code(link, language=None)
    st.caption("Con este enlace el cliente ve solo su cuenta, sus pedidos y sus recibos, y puede ver el catálogo. "
               "No puede cambiar nada.")
    texto = (f"Hola {r['nombre']} 👋 Te saluda {CFG['nombre_negocio']}. Aquí puedes ver tu cuenta, tus pedidos "
             f"y tus recibos, y también nuestro catálogo: {link}\n✨ _{CFG['lema'].strip('¡!')}_ ✨")
    boton_whatsapp(texto, r["telefono"], "📲 Enviar enlace al cliente por WhatsApp")
    st.button("🔄 Generar enlace nuevo", key=f"regen_{cid}", on_click=regenerar_token, args=(cid,),
              help="Úsalo si el enlace llegó a alguien que no debía. El anterior dejará de funcionar.")


def proximo_corte(hoy):
    return quincena(hoy)[1] + timedelta(days=1)


def tarjeta_pedido_cliente(pd_):
    items = q("SELECT nombre, precio, cantidad FROM pedido_items WHERE pedido_id=? ORDER BY id", (pd_["id"],))
    fotos = fotos_pedido(pd_["id"])
    with st.container(border=True):
        detalle = "<br>".join(f"{i['cantidad']} × {h(i['nombre'])}" for i in items)
        pago = {"Contado": "Contado", "Crédito": "A crédito", "Por definir": "Por confirmar"}.get(
            pd_["forma_pago"], pd_["forma_pago"])
        st.markdown(
            flat(f'<div class="chead"><span class="cname">Pedido #{pd_["id"]}</span>'
                 f'<span class="badge {TONO_ESTADO[pd_["estado"]]}">{h(pd_["estado"])}</span></div>')
            + f'<div style="margin-bottom:6px">{detalle}</div>'
            + flat(f'<div class="cgrid"><div><small>Total</small><b>{h(money(pd_["total"]))}</b></div>'
                   f'<div><small>Pago</small><b>{h(pago)}</b></div>'
                   f'<div><small>Fecha</small><b>{fecha_corta(pd_["fecha"])}</b></div></div>'),
            unsafe_allow_html=True)
        if fotos:
            st.caption(f"📸 Fotos de tu pedido ({len(fotos)})")
            for i in range(0, len(fotos), 3):
                cols = st.columns(3)
                for col, f in zip(cols, fotos[i:i + 3]):
                    col.image(f["imagen"], use_container_width=True)


def page_portal(token):
    st.markdown(CSS_PUBLICO, unsafe_allow_html=True)
    cabecera_publica()
    cli = q1("SELECT id FROM clientes WHERE token=?", (token,)) if len(token) >= 8 else None
    if not cli:
        st.warning("Este enlace no es válido o ya fue renovado. Pídele uno nuevo al negocio.")
        if CFG["whatsapp_negocio"]:
            st.link_button("💬 Escribir al negocio", wa_link(CFG["whatsapp_negocio"],
                           "Hola, necesito un enlace nuevo para ver mi cuenta."), type="primary")
        return
    portal_cliente(cli["id"], con_salir=False, cabecera=False)


def portal_cliente(cid, con_salir=True, cabecera=True):
    if cabecera:
        cabecera_publica()
    if con_salir:
        if st.button("Cerrar sesión", key="pt_salir", icon=":material/logout:"):
            cerrar_sesion_cliente()
            st.rerun()
    hoy = ahora().date()
    ini, fin, n = quincena(hoy)
    r = resumen_clientes(ini, fin, cid)[0]
    saldo, cuota = float(r["saldo"]), float(r["cuota_quincenal"])
    primer = r["nombre"].split()[0]
    tot = q1("SELECT COALESCE(SUM(CASE WHEN tipo='ABONO' AND monto > 0 THEN monto END),0) AS abonos "
             "FROM movimientos_credito WHERE cliente_id=?", (cid,))

    st.markdown(f'<div class="pt-hello">Hola, {h(primer)} 👋</div>', unsafe_allow_html=True)
    kpi_grid([
        kpi_saldo(saldo),
        ("Tu cuota quincenal", money(cuota), "blue"),
        ("Total que has abonado", money(tot["abonos"]), "green"),
    ])
    corte = proximo_corte(hoy)
    if saldo < -0.005:
        st.success(f"💚 Tienes {money(-saldo)} a favor. Se descuenta de tu próxima compra.")
    elif saldo <= 0.005:
        st.success("🎉 ¡Estás al día! No tienes saldo pendiente.")
    elif r["abonado_q"] > 0:
        st.success(f"✅ Ya abonaste {money(r['abonado_q'])} en esta quincena. ¡Gracias! "
                   f"Próximo corte: {corte.day} de {MESES[corte.month - 1]}.")
    else:
        dias = (hoy - ini).days
        aviso = (f"⏰ Tu abono de esta quincena está pendiente (cuota {money(min(cuota, saldo))}). "
                 f"La quincena termina el {fin.day} de {MESES[fin.month - 1]}.")
        (st.error if dias >= 5 else st.warning)(aviso)
    if CFG["whatsapp_negocio"]:
        st.link_button("💬 Escribir al negocio", wa_link(CFG["whatsapp_negocio"],
                       f"Hola {CFG['nombre_negocio']}, soy {r['nombre']}."))

    en_curso = q("SELECT id, fecha, estado, forma_pago, total FROM pedidos WHERE cliente_id=? "
                 "AND estado IN ('Pendiente','Pedido a proveedor','Recibido') ORDER BY id DESC", (cid,))
    if en_curso:
        st.markdown("##### 🛍️ Tus pedidos en curso")
        for pd_ in en_curso:
            tarjeta_pedido_cliente(pd_)
    st.button("🔄 Actualizar", key="pt_refresh")

    t_cuenta, t_pedidos, t_recibos, t_cat = st.tabs(["Mi cuenta", "Mis pedidos", "Mis recibos", "Catálogo"])

    with t_cuenta:
        mov = q("SELECT fecha, tipo, monto, descripcion FROM movimientos_credito "
                "WHERE cliente_id=? ORDER BY fecha, id", (cid,))
        if not mov:
            st.info("Todavía no tienes movimientos.")
        else:
            acum, filas = 0.0, []
            for m in mov:
                acum += m["monto"] if m["tipo"] == "CARGO" else -m["monto"]
                filas.append({"Fecha": fecha_corta(m["fecha"]),
                              "Movimiento": etiqueta_mov(m),
                              "Detalle": m["descripcion"],
                              "Monto": money(abs(m["monto"])), "Saldo": saldo_txt(acum)})
            st.dataframe(pd.DataFrame(filas[::-1]), hide_index=True)
        if saldo > 0.005 and CFG["whatsapp_negocio"]:
            with st.expander("💵 Avisar que ya hice un pago"):
                monto = st.number_input("Monto que pagaste", min_value=0.0, step=1000.0,
                                        value=float(min(cuota, saldo)) if cuota > 0 else 0.0, key="pt_monto")
                metodo = st.selectbox("¿Cómo pagaste?", METODOS, key="pt_metodo")
                msg = (f"Hola {CFG['nombre_negocio']} 👋, soy {r['nombre']}. Hice un abono de {money(monto)} "
                       f"por {metodo}. Te envío el comprobante.")
                st.link_button("📲 Avisar por WhatsApp", wa_link(CFG["whatsapp_negocio"], msg), type="primary",
                               disabled=monto <= 0)
                st.caption("El negocio registra tu abono y te envía tu recibo.")

    with t_pedidos:
        peds = q("SELECT id, fecha, estado, forma_pago, total FROM pedidos WHERE cliente_id=? "
                 "ORDER BY id DESC LIMIT 30", (cid,))
        st.caption("Los pedidos de contado se pagan al recibirlos; solo los pedidos a crédito suman a tu cuenta.")
        if not peds:
            st.info("Aún no tienes pedidos. ¡Mira el catálogo!")
        for pd_ in peds:
            tarjeta_pedido_cliente(pd_)

    with t_recibos:
        pagos = q("SELECT id, fecha, monto, metodo, saldo_nuevo FROM pagos WHERE cliente_id=? "
                  "ORDER BY fecha DESC, id DESC LIMIT 30", (cid,))
        if not pagos:
            st.info("Cuando hagas un abono, aquí aparecerá tu recibo.")
        else:
            # Se genera solo el recibo elegido (antes se dibujaban todos en cada carga)
            etq = {pg["id"]: f"🧾 {recibo_num(pg['id'])} · {fecha_corta(pg['fecha'])} · {money(pg['monto'])}"
                   for pg in pagos}
            sel_r = st.selectbox("Elige un recibo", list(etq), format_func=etq.get, key="pt_recibo")
            datos = datos_recibo(sel_r) if sel_r else None
            if datos:
                png = comprobante_png(datos)
                st.image(png)
                st.download_button("⬇️ Descargar recibo", png, f"{recibo_num(sel_r)}.png", "image/png",
                                   key=f"pt_dl_{sel_r}")

    with t_cat:
        catalogo_contenido(nombre_cliente=r["nombre"], cliente_id=cid)

    st.markdown('<div class="cat-lema">' + h(CFG["lema"]) + '</div>', unsafe_allow_html=True)


# ── Configuración ───────────────────────────────────────────────
def page_config():
    titulo("Configuración", "Datos del negocio, seguridad y respaldo")
    with st.form("ajustes"):
        nombre = st.text_input("Nombre del negocio (sale en los comprobantes)", CFG["nombre_negocio"])
        c1, c2 = st.columns(2)
        moneda = c1.text_input("Símbolo de moneda", CFG["moneda"])
        pais = c2.text_input("Código de país para WhatsApp", CFG["pais_telefono"])
        zona = st.text_input("Zona horaria (IANA)", CFG["zona_horaria"],
                             help="Define cuándo cambia el día y la quincena. Ej: America/Costa_Rica")
        lema = st.text_input("Frase de la marca (sale en comprobantes y catálogo)", CFG["lema"])
        st.markdown("**Catálogo para clientes**")
        url_pub = st.text_input("Dirección pública de la app", CFG["url_publica"],
                                placeholder="https://compulsivas.streamlit.app",
                                help="La dirección que te da Streamlit al publicar la app. Con ella se arma el enlace del catálogo.")
        wa_neg = st.text_input("WhatsApp del negocio (recibe los pedidos)", CFG["whatsapp_negocio"],
                               placeholder="8888-8888")
        ubic = st.text_input("Ubicación (se muestra en el catálogo)", CFG["ubicacion"],
                             placeholder="La Rita de Guápiles")
        nombre_adm = st.text_input("Tu nombre (el Asistente te saluda con él)", CFG["nombre_admin"], placeholder="Kimberly")
        q_a, q_b = cortes()
        qc1, qc2 = st.columns(2)
        corte1 = qc1.number_input("Quincenas: día en que EMPIEZA la 1.ª", min_value=1, max_value=27, value=q_a, step=1,
                                  help="Lo normal es 1. Si pones 5, la 1.ª empieza el día 5.")
        corte2 = qc2.number_input("Quincenas: día en que EMPIEZA la 2.ª", min_value=2, max_value=28, value=q_b, step=1,
                                  help="Lo normal es 16. Debe ser mayor que el día de la 1.ª. Cada quincena termina el día antes de que empiece la siguiente. "
                                       "Ejemplos: 1 y 16 → 1 al 15 y 16 a fin de mes · 5 y 20 → 5 al 19 y 20 al 4 del mes siguiente.")
        st.caption("Cambia los cortes de Cobros, Finanzas, avisos y el Asistente. Las quincenas anteriores se recalculan con las nuevas fechas.")
        pin = st.text_input("PIN de acceso nuevo (déjalo vacío para no cambiarlo)", type="password",
                            help="Se guarda cifrado. Usa al menos 6 dígitos.")
        quitar_pin = st.checkbox("Quitar el PIN (la app quedará sin protección)", value=False) if CFG["pin"] else False
        if st.form_submit_button("Guardar configuración", type="primary"):
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(zona.strip())
            except Exception:
                st.error("Zona horaria no válida. Ejemplo: America/Costa_Rica")
            else:
                save_cfg({"nombre_negocio": nombre.strip() or DEFAULTS["nombre_negocio"],
                          "moneda": moneda.strip() or DEFAULTS["moneda"],
                          "pais_telefono": re.sub(r"\D", "", pais) or DEFAULTS["pais_telefono"],
                          "zona_horaria": zona.strip(),
                          "pin": "" if quitar_pin else (hash_pin(pin.strip()) if pin.strip() else CFG["pin"]),
                          "url_publica": url_pub.strip().rstrip("/"),
                          "whatsapp_negocio": wa_neg.strip(), "ubicacion": ubic.strip(),
                          "nombre_admin": nombre_adm.strip()[:30], "dia_corte": str(max(int(corte2), int(corte1) + 1)), "dia_corte1": str(int(corte1)),
                          "lema": lema.strip() or DEFAULTS["lema"]})
                flash("Configuración guardada.")
                st.rerun()
    st.markdown("##### Enlace del catálogo")
    bloque_enlace_catalogo("cfg")
    st.markdown("##### Respaldo")
    st.caption("Descarga una copia de toda tu información (clientes, créditos, pedidos, compras, gastos e inventario).")
    # La copia se prepara solo al pedirla (antes se copiaba toda la base cada vez que se abría esta página)
    if st.button("📦 Preparar respaldo", key="prep_resp"):
        st.session_state["respaldo_db"] = (f"respaldo_{ahora().strftime('%Y%m%d_%H%M')}.db",
                                           copia_consistente_db())
    if st.session_state.get("respaldo_db"):
        nombre_r, datos_r = st.session_state["respaldo_db"]
        st.download_button("⬇️ Descargar respaldo (.db)", datos_r, nombre_r, "application/octet-stream")
    seccion_respaldos_github()


def copia_consistente_db():
    """Copia de la base hecha con la API de SQLite (segura aunque se esté usando)."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        destino = Path(d) / "copia.db"
        with closing(sqlite3.connect(DB_PATH)) as origen, closing(sqlite3.connect(destino)) as copia:
            origen.backup(copia)
        return destino.read_bytes()


def estado_respaldo():
    if not RESPALDO_ESTADO:
        return None
    try:
        return json.loads(Path(RESPALDO_ESTADO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def seccion_respaldos_github():
    st.markdown("##### Respaldos automáticos en GitHub")
    if not RESPALDO_SCRIPT:
        st.info("Esta sección se activa cuando la app corre en tu servidor de DigitalOcean. Allí se hace un "
                "respaldo cifrado cada noche y se guarda en un repositorio privado de GitHub. "
                "Los pasos están en `deploy/LEEME.md`.")
        return
    est = estado_respaldo() or {}
    if not est:
        st.warning("Todavía no hay ningún respaldo registrado. Pulsa «Respaldar ahora».")
    elif est.get("ok"):
        st.success(f"Último respaldo correcto: {est.get('fecha', '—')} · {est.get('archivo', '')} "
                   f"({est.get('tamano', '?')})")
    else:
        st.error(f"El último respaldo FALLÓ ({est.get('fecha', '—')}): {est.get('mensaje', 'sin detalle')}")
    st.caption("Se guardan cifrados en tu repositorio privado de GitHub. Sin la clave de cifrado no se pueden "
               "abrir, así que guárdala en un lugar seguro, aparte del servidor.")
    if st.button("🔄 Respaldar ahora", key="resp_ahora"):
        with st.spinner("Haciendo el respaldo…"):
            try:
                r = subprocess.run([RESPALDO_SCRIPT], capture_output=True, text=True, timeout=300)
                if r.returncode == 0:
                    flash("Respaldo hecho y enviado a GitHub.")
                else:
                    flash("No se pudo respaldar: " + ((r.stderr or r.stdout).strip().splitlines() or ["error"])[-1],
                          "error")
            except Exception as e:  # noqa: BLE001
                flash(f"No se pudo respaldar: {e}", "error")
        st.rerun()


# ═══════════════════════════════════════════════════════════════
# Estilos
# ═══════════════════════════════════════════════════════════════
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Great+Vibes&family=Playfair+Display:ital,wght@0,600;0,700;1,600;1,700&family=Poppins:wght@400;500;600;700&display=swap');
:root{--m1:#f0529f;--m2:#e0368f;--ink:#3b1d24;--line:#f6bfdc;--gold:#d4a24c}
.stApp{background:linear-gradient(180deg,#fff8fb 0%,#fdeef5 100%);color:var(--ink)}
.stApp,.stApp p,.stApp label,.stApp input,.stApp textarea,.stApp button,.stApp li,.stApp small,
.stApp [data-baseweb="select"] *{font-family:'Poppins',sans-serif}
header[data-testid="stHeader"]{background:transparent}
.block-container{max-width:1100px;padding-top:1.4rem;padding-bottom:4rem}

/* ── Barra lateral ─────────────────────────────── */
section[data-testid="stSidebar"]>div:first-child{
  background:
   url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 295 300'><path d='M0 300V215C80 205 205 150 295 50V300Z' fill='%23ffffff' fill-opacity='.10'/><path d='M0 215C80 205 205 150 295 50' stroke='%23e8c27a' stroke-width='3' fill='none'/></svg>") bottom/100% auto no-repeat,
   linear-gradient(180deg,#ea4a9a 0%,#f0529f 55%,#f78cc2 100%);
}
@media (min-width:992px){section[data-testid="stSidebar"]{width:295px!important;min-width:295px!important}}
section[data-testid="stSidebar"] *{color:#fff}
section[data-testid="stSidebar"] .stButton>button{
  justify-content:flex-start;gap:14px;background:transparent;border:0;box-shadow:none;
  font-size:1.08rem;font-weight:500;padding:.62rem 1rem;border-radius:14px}
section[data-testid="stSidebar"] .stButton>button:hover{background:rgba(255,255,255,.14)}
section[data-testid="stSidebar"] .stButton>button[data-testid="stBaseButton-primary"],
section[data-testid="stSidebar"] .stButton>button[kind="primary"]{
  background:linear-gradient(90deg,#f9a8d4,#f472b6);box-shadow:0 4px 14px rgba(0,0,0,.12)}
section[data-testid="stSidebar"] button [data-testid="stIconMaterial"]{font-size:1.7rem!important}
section[data-testid="stSidebar"] .stButton{margin-bottom:-.35rem}
.side-logo{text-align:center;padding:.4rem 0 1rem}
.side-logo img{width:200px;max-width:80%;border-radius:50%;box-shadow:0 6px 20px rgba(0,0,0,.28)}
.login-logo{text-align:center;padding:1rem 0}
.login-logo img{width:260px;max-width:80%;border-radius:50%;box-shadow:0 8px 24px rgba(240,82,159,.25)}
.bnr-logo{flex:0 0 36%;max-width:36%;height:auto;border-radius:50%;margin:10px 0 10px 14px;
  box-shadow:0 6px 18px rgba(240,82,159,.25)}
.logo{text-align:center;padding:.3rem 0 1rem}
.logo .logo-bag{display:block;margin:0 auto -4px}
.logo .script{font-family:'Great Vibes',cursive;font-size:2.9rem;line-height:1;color:#fff}
.logo .sub{letter-spacing:.38em;color:#f5d9a8;font-size:.95rem;margin-top:2px;padding-left:.38em}
.logo .swoosh{display:block;margin:2px auto 0}
.logo.dark .script{color:#e0368f}.logo.dark .sub{color:#7a6a60}
hr.sep{border:0;border-top:1.5px solid rgba(255,255,255,.55);margin:.9rem .4rem .5rem}

/* ── Encabezado y tarjetas del inicio ──────────── */
.topbar{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.hello{font-family:'Playfair Display',serif;font-style:italic;font-weight:700;font-size:3.1rem;
  line-height:1.05;color:#e0368f}
.panel{font-family:'Playfair Display',serif;font-weight:600;font-size:1.55rem;color:var(--ink)}
.swoosh{max-width:100%;height:auto}
.topicons{display:flex;gap:14px;padding-top:.4rem}
.st-key-topbar [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;align-items:flex-start;gap:12px}
.st-key-topbar [data-testid="stColumn"]:first-child{flex:1 1 0!important;min-width:0!important}
.st-key-topbar [data-testid="stColumn"]:last-child{flex:0 0 auto!important;width:auto!important;min-width:0!important}
.st-key-topicons{flex-direction:row!important;gap:14px!important;padding-top:.4rem;position:relative;width:auto}
.st-key-topicons [data-testid="stPopover"]{width:auto}
.st-key-topicons [data-testid="stPopover"] button{width:56px;height:56px;min-height:56px;border-radius:50%;background:#fff;
  border:0;box-shadow:0 6px 16px rgba(240,82,159,.14);padding:0;justify-content:center;color:#3b1d24}
.st-key-topicons [data-testid="stPopover"] button [data-testid="stIconMaterial"]{font-size:1.9rem}
.st-key-topicons [data-testid="stPopover"] button svg{display:none}
.st-key-topicons .circ{position:static}
.st-key-topicons .dot{left:40px;right:auto;top:10px;pointer-events:none;z-index:5}
.circ{position:relative;width:56px;height:56px;border-radius:50%;background:#fff;display:flex;
  align-items:center;justify-content:center;box-shadow:0 4px 14px rgba(240,82,159,.18)}
.circ.pink{background:#f9c6df}
.dot{position:absolute;top:5px;right:6px;width:13px;height:13px;border-radius:50%;background:#ef4444;
  border:2px solid #fff}
.kgrid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:1.3rem 0 .4rem}
.kcard,.rcard{border:1.5px solid var(--line);box-shadow:0 6px 18px rgba(240,82,159,.12);
  background:linear-gradient(180deg,#fff,#fff0f7)}
.kcard{border-radius:22px;padding:14px 6px;text-align:center}
.kcard svg,.rcard svg{color:#ea4a9a}
.kl{font-size:.95rem}
.kv{font-weight:700;font-size:1.5rem;line-height:1.3}
.sec{display:flex;align-items:center;gap:10px;margin:1.4rem 0 .8rem;color:#ea4a9a;
  border-top:1.5px solid rgba(246,191,220,.6);padding-top:1.1rem}
.sec span{font-family:'Playfair Display',serif;font-weight:700;font-size:1.55rem;color:var(--ink)}
.rcard{display:grid;grid-template-columns:repeat(3,1fr);border-radius:22px;padding:18px 4px;text-align:center}
.rcard>div+div{border-left:1.5px solid #f3a8cd}
.banner{display:flex;align-items:center;gap:6px;margin-top:1.2rem;border-radius:26px;overflow:hidden;
  border:1.5px solid var(--line);background:linear-gradient(120deg,#fde3ef,#fff4f9 60%,#fbd0e4);
  box-shadow:0 6px 18px rgba(240,82,159,.12)}
.bnr-svg{flex:0 0 42%;max-width:42%;height:auto}
.bnr-text{flex:1;text-align:center;padding:10px 14px 10px 0}
.bnr-text .script{font-family:'Great Vibes',cursive;font-size:3.1rem;color:#e0368f;line-height:1.05}
.bnr-lema{font-family:'Great Vibes',cursive;font-size:1.6rem;color:#e0368f;margin-top:2px}
.bnr-text .sub{letter-spacing:.35em;color:#555;font-size:1.05rem;padding-left:.35em}

/* ── Accesos rápidos (botones como tarjetas) ───── */
.st-key-qa [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.8rem}
.st-key-qa [data-testid="stColumn"],.st-key-qa [data-testid="column"]{min-width:0!important;
  flex:1 1 0!important;width:auto!important}
.st-key-qa .stButton>button{height:150px;flex-direction:column;gap:.35rem;border-radius:22px;
  border:1.5px solid var(--line);background:linear-gradient(180deg,#fff2f8,#fbd9ea);color:#7a1043;
  box-shadow:0 6px 16px rgba(240,82,159,.14);padding:.5rem}
.st-key-qa .stButton>button>div{flex-direction:column;gap:.35rem}
.st-key-qa .stButton>button[data-testid="stBaseButton-primary"],
.st-key-qa .stButton>button[kind="primary"]{background:linear-gradient(180deg,#f0529f,#e0368f);color:#fff;border:0}
.st-key-qa button [data-testid="stIconMaterial"]{font-size:2.7rem!important}
.st-key-qa button p{font-size:1rem;font-weight:500;line-height:1.2;text-align:center}

/* ── Páginas internas ──────────────────────────── */
.ptitle{font-family:'Playfair Display',serif;font-weight:700;font-size:2rem;color:#e0368f;line-height:1.15}
.psub{opacity:.7;margin:.1rem 0 1rem}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:.4rem 0 1rem}
.kpi{border-radius:16px;padding:12px 16px;background:#fff;border:1.5px solid var(--line);
  border-left:6px solid #94a3b8;box-shadow:0 4px 12px rgba(240,82,159,.08)}
.kpi .l{font-size:.78rem;opacity:.72}
.kpi .v{font-size:1.45rem;font-weight:700;line-height:1.25}
.kpi.green{border-left-color:#16a34a}.kpi.green .v{color:#16a34a}
.kpi.red{border-left-color:#dc2626}.kpi.red .v{color:#dc2626}
.kpi.amber{border-left-color:#f59e0b}.kpi.amber .v{color:#d97706}
.kpi.blue{border-left-color:#ea4a9a}.kpi.blue .v{color:#ea4a9a}
.badge{display:inline-block;padding:3px 11px;border-radius:999px;font-size:.78rem;font-weight:700;white-space:nowrap}
.badge.green{background:rgba(22,163,74,.16);color:#16a34a}
.badge.red{background:rgba(220,38,38,.16);color:#dc2626}
.badge.amber{background:rgba(245,158,11,.2);color:#d97706}
.badge.blue{background:rgba(240,82,159,.14);color:#e0368f}
.chead{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
.cname{font-size:1.1rem;font-weight:600}
.cgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.cgrid small{display:block;opacity:.65;font-size:.72rem}
.cgrid b{font-size:.98rem}
.noimg{font-size:2.6rem;text-align:center;opacity:.6}
[data-testid="stVerticalBlockBorderWrapper"]{border-radius:20px;border-color:var(--line);
  background:rgba(255,255,255,.72)}
[data-testid="stExpander"]{border-radius:16px;border-color:var(--line);background:rgba(255,255,255,.6)}
.stButton>button,.stDownloadButton>button,.stLinkButton>a,[data-testid="stPopover"] button{
  width:100%;border-radius:12px;font-weight:600}
.stButton>button[data-testid="stBaseButton-primary"],.stButton>button[kind="primary"],
[data-testid="stFormSubmitButton"]>button[kind="primary"]{
  background:linear-gradient(135deg,#f0529f,#e0368f);border:0;color:#fff}
@media (max-width:640px){
  .block-container{padding-left:.8rem;padding-right:.8rem}
  .hello{font-size:2.2rem}.panel{font-size:1.15rem}
  .circ{width:44px;height:44px}
  .st-key-topicons [data-testid="stPopover"] button{width:44px;height:44px;min-height:44px}
  .kgrid{gap:8px}.kv{font-size:1.05rem}.kl{font-size:.78rem}
  .kpi-grid{grid-template-columns:1fr 1fr}.kpi .v{font-size:1.15rem}
  .cgrid{grid-template-columns:1fr 1fr}
  .st-key-qa .stButton>button{height:120px}
  .st-key-qa button [data-testid="stIconMaterial"]{font-size:2rem!important}
  .st-key-qa button p{font-size:.78rem}
  .bnr-text .script{font-size:2rem}
}
</style>
"""

# ═══════════════════════════════════════════════════════════════
# Asistente — responde preguntas sobre los datos y el uso de la app.
# Funciona 100 % dentro de la app: sin Claude, sin claves, sin costo y sin enviar datos a nadie.
# Solo consulta; nunca modifica nada.
# ═══════════════════════════════════════════════════════════════
def _fecha_ok(s, defecto):
    try:
        return date.fromisoformat(str(s)[:10])
    except (ValueError, TypeError):
        return defecto


def _lim(n, tope=40, defecto=20):
    try:
        return max(1, min(int(n), tope))
    except (ValueError, TypeError):
        return defecto


def _like(t):
    return "%" + str(t or "").strip().lower().replace("%", "").replace("_", "") + "%"


def herr_resumen(_a):
    hoy = ahora().date()
    ini_q, fin_q, n = quincena(hoy)
    filas = resumen_clientes(ini_q, fin_q)
    con_saldo = [r for r in filas if r["saldo"] > 0.005]
    ini_m, fin_m = mes_rango(hoy)
    ini_p, fin_p = mes_rango(mes_atras(hoy, 1))
    return {
        "hoy": hoy.isoformat(), "quincena_actual": f"{ini_q.isoformat()} a {fin_q.isoformat()}",
        "clientes_total": len(filas), "clientes_con_deuda": len(con_saldo),
        "total_por_cobrar": round(sum(r["saldo"] for r in con_saldo), 2),
        "clientes_con_deuda_que_no_han_abonado_esta_quincena": sum(1 for r in con_saldo if r["abonado_q"] <= 0),
        "clientes_con_saldo_a_favor": sum(1 for r in filas if r["saldo"] < -0.005),
        "mes_actual": {"ventas": ventas_rango(ini_m, fin_m), "abonos": abonos_rango(ini_m, fin_m),
                       "compras": compras_rango(ini_m, fin_m), "gastos": gastos_rango(ini_m, fin_m)},
        "mes_anterior": {"ventas": ventas_rango(ini_p, fin_p), "abonos": abonos_rango(ini_p, fin_p),
                         "compras": compras_rango(ini_p, fin_p), "gastos": gastos_rango(ini_p, fin_p)},
        "productos": q1("SELECT COUNT(*) FROM productos")[0],
        "productos_agotados": q1("SELECT COUNT(*) FROM productos WHERE stock<=0")[0],
        "pedidos_pendientes": q1("SELECT COUNT(*) FROM pedidos WHERE estado NOT IN ('Entregado','Cancelado')")[0],
    }


def herr_clientes(a):
    hoy = ahora().date()
    ini_q, fin_q, _ = quincena(hoy)
    filtro = a.get("filtro", "todos")
    buscar = str(a.get("buscar") or "").strip().lower()
    filas = list(resumen_clientes(ini_q, fin_q))
    if filtro == "deben":
        filas = [r for r in filas if r["saldo"] > 0.005]
    elif filtro == "no_pagaron_quincena":
        filas = [r for r in filas if r["saldo"] > 0.005 and r["abonado_q"] <= 0]
    elif filtro == "ya_pagaron_quincena":
        filas = [r for r in filas if r["saldo"] > 0.005 and r["abonado_q"] > 0]
    elif filtro == "sin_deuda":
        filas = [r for r in filas if r["saldo"] <= 0.005]
    elif filtro == "saldo_a_favor":
        filas = [r for r in filas if r["saldo"] < -0.005]
    if buscar:
        filas = [r for r in filas if buscar in r["nombre"].lower() or buscar in (r["telefono"] or "")]
    orden = a.get("orden", "saldo_desc")
    filas.sort(key=(lambda r: r["nombre"].lower()) if orden == "nombre" else (lambda r: -r["saldo"]))
    tope = _lim(a.get("limite"), 60, 25)
    return {"coincidencias": len(filas), "total_saldo": round(sum(r["saldo"] for r in filas), 2),
            "mostrando": min(tope, len(filas)),
            "clientes": [{"nombre": r["nombre"], "telefono": r["telefono"], "saldo": r["saldo"],
                          "cuota_quincenal": r["cuota_quincenal"], "abonado_esta_quincena": r["abonado_q"],
                          "ultimo_abono": (r["ultimo_abono"] or "")[:10]} for r in filas[:tope]]}


def herr_pedidos(a):
    sql = ("SELECT p.id, p.fecha, p.estado, p.forma_pago, p.total, p.nota, c.nombre AS cliente FROM pedidos p "
           "LEFT JOIN clientes c ON c.id=p.cliente_id WHERE 1=1")
    par = []
    if a.get("estado"):
        sql += " AND lower(p.estado)=?"
        par.append(str(a["estado"]).lower())
    if a.get("cliente"):
        sql += " AND lower(c.nombre) LIKE ?"
        par.append(_like(a["cliente"]))
    sql += " ORDER BY p.id DESC LIMIT ?"
    par.append(_lim(a.get("limite")))
    out = []
    for r in q(sql, par):
        items = q("SELECT nombre, cantidad, precio FROM pedido_items WHERE pedido_id=?", (r["id"],))
        out.append({"pedido": r["id"], "fecha": r["fecha"][:10], "estado": r["estado"], "pago": r["forma_pago"],
                    "total": r["total"], "cliente": r["cliente"], "nota": (r["nota"] or "")[:120],
                    "articulos": [f"{i['cantidad']} × {i['nombre']} (₡{i['precio']:,.0f})" for i in items]})
    return {"pedidos": out}


def herr_productos(a):
    sql = "SELECT id, nombre, categoria, precio, costo, stock, visible FROM productos WHERE 1=1"
    par = []
    if a.get("buscar"):
        sql += " AND (lower(nombre) LIKE ? OR lower(categoria) LIKE ?)"
        par += [_like(a["buscar"])] * 2
    if a.get("solo_agotados"):
        sql += " AND stock<=0"
    if a.get("stock_maximo") is not None:
        try:
            sql += " AND stock<=?"
            par.append(int(a["stock_maximo"]))
        except (ValueError, TypeError):
            pass
    sql += " ORDER BY nombre COLLATE NOCASE LIMIT ?"
    par.append(_lim(a.get("limite"), 60, 25))
    out = []
    for r in q(sql, par):
        vs = variantes(r["id"])
        out.append({"nombre": r["nombre"], "categoria": r["categoria"], "precio": r["precio"], "costo": r["costo"],
                    "ganancia": r["precio"] - r["costo"], "stock": r["stock"],
                    "variantes": [f"{etiqueta_variante(v)}: {v['stock']}" for v in vs],
                    "visible_en_catalogo": bool(r["visible"])})
    return {"productos": out}


def herr_movimientos(a):
    hoy = ahora().date()
    ini = _fecha_ok(a.get("desde"), hoy.replace(day=1))
    fin = _fecha_ok(a.get("hasta"), hoy)
    sql = ("SELECT m.fecha, m.tipo, m.monto, m.descripcion, c.nombre FROM movimientos_credito m "
           "JOIN clientes c ON c.id=m.cliente_id WHERE date(m.fecha) BETWEEN ? AND ?")
    par = [ini.isoformat(), fin.isoformat()]
    if a.get("cliente"):
        sql += " AND lower(c.nombre) LIKE ?"
        par.append(_like(a["cliente"]))
    if a.get("tipo") in ("CARGO", "ABONO"):
        sql += " AND m.tipo=?"
        par.append(a["tipo"])
    sql += " ORDER BY m.fecha DESC, m.id DESC LIMIT ?"
    par.append(_lim(a.get("limite"), 60, 30))
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(),
            "movimientos": [{"fecha": r["fecha"][:16], "cliente": r["nombre"], "tipo": r["tipo"], "monto": r["monto"],
                             "detalle": r["descripcion"]} for r in q(sql, par)]}


def herr_totales(a):
    hoy = ahora().date()
    ini = _fecha_ok(a.get("desde"), hoy.replace(day=1))
    fin = _fecha_ok(a.get("hasta"), hoy)
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(),
            "ventas_a_credito": _suma("SELECT SUM(monto) FROM movimientos_credito WHERE tipo='CARGO' AND "
                                      "descripcion NOT LIKE 'Saldo inicial%' AND date(fecha) BETWEEN ? AND ?", ini, fin),
            "ventas_de_contado": _suma("SELECT SUM(total) FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ?", ini, fin),
            "abonos_recibidos": abonos_rango(ini, fin), "compras": compras_rango(ini, fin),
            "gastos": gastos_rango(ini, fin),
            "gastos_por_categoria": {r["categoria"] or "Sin categoría": r["t"] for r in q(
                "SELECT categoria, SUM(monto) AS t FROM gastos WHERE date(fecha) BETWEEN ? AND ? GROUP BY categoria",
                (ini.isoformat(), fin.isoformat()))}}


def herr_top_productos(a):
    hoy = ahora().date()
    ini = _fecha_ok(a.get("desde"), hoy.replace(day=1))
    fin = _fecha_ok(a.get("hasta"), hoy)
    rows = q("SELECT i.nombre, SUM(i.cantidad) AS unidades, SUM(i.cantidad*i.precio) AS total FROM pedido_items i "
             "JOIN pedidos p ON p.id=i.pedido_id WHERE p.estado='Entregado' AND date(COALESCE(p.fecha_entrega,p.fecha)) "
             "BETWEEN ? AND ? GROUP BY i.nombre ORDER BY unidades DESC LIMIT ?",
             (ini.isoformat(), fin.isoformat(), _lim(a.get("limite"), 30, 10)))
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(),
            "mas_vendidos": [{"producto": r["nombre"], "unidades": r["unidades"], "total": r["total"]} for r in rows]}


def herr_cuenta_cliente(a):
    """Expediente completo de un cliente (por nombre o teléfono)."""
    t = str(a.get("cliente") or "").strip().lower()
    if not t:
        return {"error": "Indica el nombre o teléfono del cliente."}
    hoy = ahora().date()
    ini_q, fin_q, _ = quincena(hoy)
    cand = [r for r in resumen_clientes(ini_q, fin_q) if t in r["nombre"].lower() or t in (r["telefono"] or "")]
    if not cand:
        return {"error": "No encontré ningún cliente con ese nombre o teléfono."}
    if len(cand) > 5:
        return {"muchas_coincidencias": [r["nombre"] for r in cand[:15]], "total": len(cand)}
    out = []
    for r in cand:
        movs = q("SELECT fecha, tipo, monto, descripcion FROM movimientos_credito WHERE cliente_id=? "
                 "ORDER BY fecha DESC, id DESC LIMIT 25", (r["id"],))
        peds = q("SELECT id, fecha, estado, forma_pago, total FROM pedidos WHERE cliente_id=? ORDER BY id DESC LIMIT 10",
                 (r["id"],))
        out.append({"nombre": r["nombre"], "telefono": r["telefono"], "saldo_actual": r["saldo"],
                    "cuota_quincenal": r["cuota_quincenal"], "abonado_esta_quincena": r["abonado_q"],
                    "ultimo_abono": (r["ultimo_abono"] or "")[:10],
                    "ultimos_movimientos": [{"fecha": m["fecha"][:16], "tipo": m["tipo"], "monto": m["monto"],
                                             "detalle": m["descripcion"]} for m in movs],
                    "pedidos": [{"pedido": p["id"], "fecha": p["fecha"][:10], "estado": p["estado"],
                                 "pago": p["forma_pago"], "total": p["total"]} for p in peds]})
    return {"clientes": out}


def herr_registros(a):
    """Compras, gastos o ventas de contado en un rango de fechas."""
    tabla = a.get("tabla")
    hoy = ahora().date()
    ini = _fecha_ok(a.get("desde"), hoy.replace(day=1))
    fin = _fecha_ok(a.get("hasta"), hoy)
    cols = {"compras": "fecha, proveedor, descripcion, monto, metodo",
            "gastos": "fecha, categoria, descripcion, monto, metodo",
            "ventas_contado": "fecha, total, metodo, detalle"}.get(tabla)
    if not cols:
        return {"error": "tabla debe ser compras, gastos o ventas_contado"}
    rows = q(f"SELECT {cols} FROM {tabla} WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha DESC LIMIT ?",
             (ini.isoformat(), fin.isoformat(), _lim(a.get("limite"), 60, 30)))
    return {"tabla": tabla, "desde": ini.isoformat(), "hasta": fin.isoformat(),
            "registros": [{k: (str(v)[:16] if k == "fecha" else v) for k, v in dict(r).items()} for r in rows]}


def herr_info_negocio(_a):
    """Datos públicos del negocio (nunca el PIN ni claves)."""
    return {"nombre": CFG["nombre_negocio"], "moneda": CFG["moneda"], "lema": CFG["lema"],
            "whatsapp_negocio": CFG["whatsapp_negocio"] or "(sin configurar)",
            "direccion_publica_de_la_app": CFG["url_publica"] or "(sin configurar)",
            "tiene_pin": bool(CFG["pin"]), "ubicacion": CFG.get("ubicacion", "")}


MESES_ES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
            "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
PALABRAS_VACIAS = {"de", "la", "el", "los", "las", "del", "que", "cuanto", "cuantos", "cuantas", "debe", "deben",
                   "saldo", "tiene", "tengo", "hay", "para", "por", "con", "sin", "una", "uno", "mis", "mi", "su",
                   "esta", "este", "como", "cual", "quien", "pagado", "pago", "abono", "abonos", "telefono",
                   "pedido", "pedidos", "cliente", "clientes", "ultimo", "ultima", "cuando", "dame", "dime", "muestrame",
                   "profe", "amiga", "amigo", "mama", "prima", "hermana", "gym", "compañera", "cuesta", "precio",
                   "stock", "vale", "costo", "quedan", "queda", "existencia", "unidades", "tienes", "dame", "datos", "dato",
                   "inventario", "productos", "producto", "lista", "todos", "todas", "todo", "mostrar", "ver", "mis",
                   "informacion", "quiero", "necesito", "favor", "porfa", "puedes", "listado", "completo", "tienda", "negocio",
                   "clienta", "dinero", "mejor", "estrella", "popular"}


def _fd(d):
    return d.strftime("%d/%m/%Y")


def _periodo(t, hoy):
    """Lee un periodo en la pregunta ya normalizada (sin tildes). Devuelve (inicio, fin, etiqueta)."""
    from datetime import timedelta
    mes_rx = "|".join(MESES_ES)
    m = re.search(rf"del (\d{{1,2}}) al (\d{{1,2}}) de ({mes_rx})", t)
    if m:
        num = MESES_ES[m.group(3)]
        anio = hoy.year if num <= hoy.month else hoy.year - 1
        try:
            return date(anio, num, int(m.group(1))), date(anio, num, int(m.group(2))), f"del {m.group(1)} al {m.group(2)} de {m.group(3)}"
        except ValueError:
            pass
    m = re.search(rf"\b(?:el |dia )?(\d{{1,2}}) de ({mes_rx})", t)
    if m:
        num = MESES_ES[m.group(2)]
        anio = hoy.year if num <= hoy.month else hoy.year - 1
        try:
            d = date(anio, num, int(m.group(1)))
            return d, d, f"el {m.group(1)} de {m.group(2)}"
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if m:
        try:
            anio = int(m.group(3)) if m.group(3) else hoy.year
            anio += 2000 if anio < 100 else 0
            d = date(anio, int(m.group(2)), int(m.group(1)))
            return d, d, f"el {d.strftime('%d/%m/%Y')}"
        except ValueError:
            pass
    if "ayer" in t:
        d = hoy - timedelta(days=1)
        return d, d, "ayer"
    if re.search(r"\bhoy\b", t):
        return hoy, hoy, "hoy"
    if "semana pasada" in t:
        lunes = hoy - timedelta(days=hoy.weekday() + 7)
        return lunes, lunes + timedelta(days=6), "la semana pasada"
    if "semana" in t:
        return hoy - timedelta(days=hoy.weekday()), hoy, "esta semana"
    if "quincena pasada" in t or "quincena anterior" in t:
        ini_q, _, _ = quincena(hoy)
        fin = ini_q - timedelta(days=1)
        return quincena(fin)[0], fin, "la quincena pasada"
    if "quincena" in t:
        ini_q, fin_q, _ = quincena(hoy)
        return ini_q, fin_q, "esta quincena"
    if "mes pasado" in t or "mes anterior" in t:
        ini, fin = mes_rango(mes_atras(hoy, 1))
        return ini, fin, "el mes pasado"
    m = re.search(r"ultimos?\s+(\d{1,3})\s+dias", t)
    if m:
        n = int(m.group(1))
        return hoy - timedelta(days=n - 1), hoy, f"los últimos {n} días"
    for nombre, num in MESES_ES.items():
        if re.search(rf"\b{nombre}\b", t):
            anio = hoy.year if num <= hoy.month else hoy.year - 1
            ini = date(anio, num, 1)
            return ini, mes_rango(ini)[1], f"{nombre} {anio}"
    if re.search(r"\b(este )?ano\b", t):
        return date(hoy.year, 1, 1), hoy, f"el {hoy.year}"
    ini, fin = mes_rango(hoy)
    return ini, fin, "este mes"


def _periodo_previo(ini, fin):
    from datetime import timedelta
    dias = (fin - ini).days + 1
    if ini.day == 1 and fin == mes_rango(ini)[1]:
        a, b = mes_rango(mes_atras(ini, 1))
        return a, b
    return ini - timedelta(days=dias), ini - timedelta(days=1)


def _var(actual, previo):
    if abs(previo) < 0.005:
        return "—" if abs(actual) < 0.005 else "nuevo"
    return f"{(actual - previo) / abs(previo) * 100:+.0f}%"


def _stats_cliente(cid):
    comp = q1("SELECT COALESCE(SUM(monto),0) FROM movimientos_credito WHERE cliente_id=? AND tipo='CARGO' "
              "AND descripcion NOT LIKE 'Saldo inicial%'", (cid,))[0]
    cont = q1("SELECT COALESCE(SUM(total),0) FROM ventas_contado WHERE cliente_id=?", (cid,))[0]
    ab = q1("SELECT COALESCE(SUM(monto),0), COUNT(*) FROM movimientos_credito WHERE cliente_id=? AND tipo='ABONO' AND monto>0", (cid,))
    npeds = q1("SELECT COUNT(*) FROM pedidos WHERE cliente_id=? AND estado<>'Cancelado'", (cid,))[0]
    primero = q1("SELECT MIN(fecha) FROM movimientos_credito WHERE cliente_id=?", (cid,))[0]
    return comp + cont, ab[0], ab[1], npeds, primero


def _tabla_clientes(filas):
    return [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or "", "Debe": money(r["saldo"]),
             "Cuota": money(r["cuota_quincenal"]), "Abonó esta quincena": money(r["abonado_q"]),
             "Último abono": fecha_corta(r["ultimo_abono"]) if r["ultimo_abono"] else "—"} for r in filas]


def _clientes_en_texto(t, filas):
    """Clientes cuyo nombre aparece en la pregunta (por palabras del nombre)."""
    palabras = {w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in PALABRAS_VACIAS}
    puntuados = []
    for r in filas:
        nom = [w for w in _norm(r["nombre"]).split() if len(w) >= 3 and w not in PALABRAS_VACIAS]
        hit = [w for w in nom if w in palabras]
        if hit:
            puntuados.append((len(hit) / len(nom), len(hit), r))
    if not puntuados:
        return []
    mejor = max((n, sc) for sc, n, r in puntuados)  # primero cuántas palabras coinciden, luego qué fracción del nombre
    return [r for sc, n, r in puntuados if (n, sc) == mejor]


FAQ = [
    ({"abono", "abonar", "abonos", "pago", "pagar", "registrar"}, {"registro", "registrar", "hago", "hacer", "anoto", "pone"},
     "**Registrar un abono:** entra a **Abonos**, elige el cliente, escribe el monto (o activa *Liquidar saldo completo*), "
     "escoge el método de pago y toca **Registrar abono**. Abajo sale el comprobante: lo puedes descargar en PNG o PDF y "
     "enviarlo por WhatsApp. También puedes activar *enviar varios abonos juntos*. Si el cliente paga de más o no debe nada, "
     "el excedente queda como **saldo a favor** y se descuenta de su próxima compra a crédito.", "Abonos"),
    ({"codigo", "comp", "portal", "enlace", "link", "entrar"}, {"cliente", "clientes", "enviar", "mando", "mandar", "dar", "paso"},
     "**Código del cliente:** cada cliente tiene un código tipo **COMP-0000**. Abre **Clientes → Abrir expediente** y toca "
     "*Enviar código* (también hay botón en la lista). Con ese código entra a su portal: ve su saldo, pedidos, fotos y comprobantes. "
     "Se acepta con mayúsculas o minúsculas, con o sin guion.", "Clientes"),
    ({"pedido", "pedidos", "encargo", "encargar", "orden"}, {"nuevo", "crear", "hago", "hacer", "registro", "registrar", "foto", "fotos"},
     "**Nuevo pedido:** en **Pedidos** toca *Nuevo pedido*, elige el cliente, a contado o a crédito, agrega los artículos "
     "(con talla/color si el producto los tiene) y, si quieres, fotos de lo que encargó (cámara o galería; el cliente las ve en su portal). "
     "Apenas se guarda el pedido, el stock baja (queda apartado); si es a crédito también se suma a su cuenta. Al marcarlo **Entregado**, a contado queda como venta. Si lo cancelas, se quita de la cuenta y se devuelve el stock.",
     "Pedidos"),
    ({"cobro", "cobros", "quincena", "cortes", "corte"}, {"funciona", "que", "como", "cuando", "dias"},
     "**Cobros:** muestra quién debe y quién no ha pagado en la quincena actual. Los cortes son los días **1 y 16** de cada mes. "
     "Hay pestañas: *no han pagado*, *ya pagaron*, *todos los que deben* y *sin deuda*, con botón para recordar por WhatsApp y descargar Excel.",
     "Cobros"),
    ({"importar", "importo", "excel", "csv", "treinta", "subir", "cargar"}, {"productos", "producto", "inventario", "clientes", "cliente", "lista", "catalogo"},
     "**Importar desde Excel/CSV:** en **Inventario → Importar productos** y en **Clientes → Importar clientes con su saldo**. "
     "Descarga la plantilla, llénala, súbela, revisa la vista previa y toca *Importar*. Si algo ya existe (mismo nombre o teléfono) se omite. "
     "Las fotos no se importan: se suben después.", "Inventario"),
    ({"exportar", "descargar", "excel", "reporte", "reportes"}, {"exportar", "descargar", "bajar", "sacar", "reporte", "reportes", "descargo", "exporto", "bajo", "saco", "donde", "como"},
     "**Exportar a Excel:** en **Reportes → Exportar a Excel** (reporte del mes en 4 hojas, clientes con saldos e inventario) y en "
     "**Cobros → Todos los que deben**. Activa el interruptor *Preparar…* y baja el archivo.", "Reportes"),
    ({"respaldo", "respaldos", "backup", "copia", "seguridad"}, {"respaldo", "respaldos", "backup", "copia", "copias", "restaurar"},
     "**Respaldos:** en **Configuración** puedes descargar un respaldo (.db) y ver el estado de los **respaldos automáticos** "
     "cifrados que el servidor sube cada noche a un repositorio privado de GitHub. Guarda la clave de cifrado fuera del servidor.",
     "Configuración"),
    ({"pin", "contrasena", "clave", "proteger"}, {"pin", "contrasena", "clave", "poner", "cambiar", "proteger"},
     "**PIN del panel:** en **Configuración** escribe un PIN nuevo y guarda. Desde ese momento hay que escribirlo para entrar al panel. "
     "El catálogo público y el portal de cada cliente tienen su propio acceso y no usan el PIN.", "Configuración"),
    ({"catalogo", "publico", "enlace", "link", "vitrina"}, {"catalogo", "compartir", "enviar", "link", "enlace", "publico"},
     "**Catálogo público:** es un enlace (termina en `?catalogo=1`) para enviar a tus clientes. Lo ves y lo copias en **Inventario** "
     "o en **Configuración**. Los clientes ven los productos *visibles* y piden por WhatsApp; el **costo nunca se muestra**. "
     "Para que el enlace sirva, llena la *dirección pública de la app* en Configuración.", "Inventario"),
    ({"tallas", "talla", "colores", "color", "variantes", "variante"}, {"tallas", "talla", "colores", "color", "variantes", "variante", "stock"},
     "**Tallas y colores:** al crear o editar un producto escribe las *Tallas* y *Colores* separados por coma (S, M, L). "
     "Se crea una combinación por cada una y el stock se lleva por combinación (mismo precio). El stock total del producto es la suma. "
     "Las compras de productos con variantes no suman stock solas: ajústalo en Inventario → Editar.", "Inventario"),
    ({"foto", "fotos", "camara", "imagen", "imagenes"}, {"foto", "fotos", "camara", "imagen", "imagenes", "tomar", "subir", "poner"},
     "**Fotos:** en **Inventario**, al crear o editar un producto, activa *📸 Tomar foto con la cámara* o sube de la galería "
     "(hasta 6 por producto). En **Pedidos** puedes tomar fotos de lo que encargó el cliente con *📸 Fotos del pedido*.", "Inventario"),
    ({"favor", "devolucion", "devolver", "excedente"}, {"favor", "devolver", "devolucion", "excedente", "sobra", "pago de mas"},
     "**Saldo a favor:** si un cliente abona de más, queda a su favor y se descuenta de su próxima compra a crédito. "
     "Para devolverle el dinero, ábrelo en **Clientes → Abrir expediente** y usa *Devolver saldo a favor*.", "Clientes"),
    ({"costo", "ganancia", "privado", "margen"}, {"costo", "ganancia", "privado", "margen", "precio"},
     "**Costo y ganancia:** en **Inventario** cada producto tiene *Precio de costo* (privado: el cliente nunca lo ve). "
     "La ganancia por producto es precio − costo.", "Inventario"),
    ({"gasto", "gastos"}, {"registro", "registrar", "agregar", "anotar", "anoto", "hago", "hacer", "apunto", "apuntar", "agrego"},
     "**Registrar un gasto:** entra a **Gastos**, escribe la fecha, la categoría (transporte, empaques, publicidad…), la descripción, "
     "el monto y cómo lo pagaste, y toca guardar. Aparece en los reportes del mes y en el flujo de caja.", "Gastos"),
    ({"compra", "compras", "mercaderia", "proveedor"}, {"registro", "registrar", "agregar", "anotar", "anoto", "hago", "hacer", "apunto", "agrego"},
     "**Registrar una compra:** entra a **Compras**, elige el proveedor, escribe el monto, el método de pago y la descripción. "
     "Si compraste producto, puedes sumar las unidades al stock del producto (los que tienen tallas/colores se ajustan en Inventario → Editar).", "Compras"),
    ({"cuota", "cuotas"}, {"calcula", "calcular", "calcula", "funciona", "define", "pongo", "poner", "cambiar", "cambio", "editar"},
     "**Cuota quincenal:** es lo que cada clienta se compromete a abonar por quincena. La defines al crear o editar el cliente en **Clientes**. "
     "En **Cobros** se compara con lo abonado en la quincena actual para saber quién no ha pagado. Lo que falta por cobrar de una clienta es "
     "el menor entre su cuota (menos lo ya abonado) y su saldo.", "Clientes"),
    ({"ganancia", "margen", "utilidad"}, {"calcula", "calcular", "calcula", "funciona", "sale"},
     "**Ganancia:** por producto es precio − costo. En Reportes, la ganancia estimada del periodo es lo vendido menos el costo de lo vendido "
     "(usa el costo actual de cada producto) y se descuentan los gastos. Los productos sin costo no restan nada, por eso conviene ponerles su costo.", "Reportes"),
    ({"saldo", "favor"}, {"significa", "es", "quiere", "sirve"},
     "**Saldo a favor:** es cuando una clienta ha pagado más de lo que debe. Se muestra como saldo negativo y se descuenta de su próxima compra a crédito.", "Clientes"),
    ({"corte", "cortes", "quincena"}, {"significa", "funciona", "es", "calcula"},
     "**Corte y quincena:** los cortes son los días **1 y 16** de cada mes. Una quincena va del 1 al 15 y del 16 al fin de mes; "
     "en Cobros se revisa quién abonó dentro de la quincena actual.", "Cobros"),
    ({"logo", "logotipo"}, {"poner", "pongo", "cambiar", "cambio", "subir", "subo", "agregar", "agrego", "editar", "donde", "como"},
     "**Logo:** el logo de Compulsivas viene incluido en la app (archivo `assets/logo.jpg`) y sale en el menú, el catálogo y los comprobantes. "
     "Para cambiarlo hay que reemplazar ese archivo en el repositorio de GitHub y ejecutar `/opt/compulsivas/deploy/actualizar.sh` en el servidor.", "Configuración"),
    ({"sesion", "salir", "cerrar"}, {"cerrar", "salir", "sesion", "cierro", "salgo", "desconectar"},
     "**Cerrar sesión:** toca **Salir** al final del menú lateral. Se cierra tu sesión del panel y para volver a entrar hay que escribir el PIN.", "Inicio"),
    ({"entrar", "entro", "acceso", "ingresar", "ingreso", "abrir", "abro", "app", "panel"}, {"entrar", "entro", "ingresar", "ingreso", "abrir", "abro", "acceso", "dirección", "direccion", "link", "enlace"},
     "**Entrar a la app:** abre la dirección pública de la app en el navegador del celular o la computadora. Si tiene PIN, te lo pide; "
     "las clientas entran desde el catálogo con su código (COMP-0000).", "Inicio"),
    ({"codigo", "comp"}, {"que", "es", "significa", "sirve"},
     "**Código COMP:** cada clienta tiene un código tipo COMP-0000. Con ese código entra a su portal para ver su saldo, sus pedidos y comprobantes. "
     "Lo envías desde **Clientes → Abrir expediente → Enviar código**.", "Clientes"),
    ({"asistente"}, {"que", "hace", "sirve", "es", "puede", "puedes", "para"},
     "**Asistente:** es este chat. Le escribes preguntas sobre tus clientas, cobros, ventas, compras, gastos e inventario, o cómo hacer algo en la app, y responde con tus datos. Solo consulta: no registra ni cambia nada, y tus datos no salen del servidor.", "Asistente"),
    ({"respaldo", "respaldos", "respalda", "respaldan", "respaldamos", "backup", "copia", "copias"}, {"cada", "cuando", "cuanto", "frecuencia", "automatico", "automaticos", "hora", "noche", "donde", "guardan", "guarda"},
     "**Respaldos automáticos:** cada noche (2:30 a. m.) el servidor sube una copia cifrada de toda tu base de datos a tu repositorio **privado** de GitHub y guarda los últimos 60. "
     "Puedes ver el último y tocar **Respaldar ahora** en **Configuración**.", "Configuración"),
    ({"estado", "cuenta", "saldo"}, {"ver", "veo", "miro", "mirar", "consultar", "consulto", "donde"},
     "**Ver el estado de cuenta:** en **Clientes** abre el expediente de la clienta: ahí ves su saldo, sus cargos y abonos, y puedes descargar el estado de cuenta en imagen o enviarlo por WhatsApp.", "Clientes"),
    ({"error", "equivoque", "equivocado", "mal", "incorrecto"}, {"cuenta", "saldo", "corregir", "arreglar", "cambiar", "movimiento", "cargo", "abono"},
     "**Corregir un error en la cuenta:** abre el expediente de la clienta en **Clientes**, elige el movimiento equivocado en la sección de corrección, "
     "marca *Confirmo que quiero borrarlo* y toca **Borrar movimiento**. Luego registra el correcto (un abono en **Abonos** o un cargo con *Agregar a la cuenta*).", "Clientes"),
    ({"whatsapp", "wasap", "mensaje", "recordatorio"}, {"whatsapp", "wasap", "enviar", "mensaje", "recordatorio", "recordar"},
     "**WhatsApp:** llena el *WhatsApp del negocio* en Configuración. Los botones de enviar (comprobantes, estado de cuenta, código, "
     "recordatorios) abren WhatsApp con el mensaje listo. Desde el celular se puede compartir la imagen; en computadora se abre "
     "WhatsApp Web con el texto.", "Configuración"),
]


# Guías paso a paso: (palabras que identifican el tema, palabras que identifican la acción, texto, pantalla)
GUIAS = [
    ({"credito", "fiado", "fiar"}, {"vendo", "vender", "venta", "ventas", "dar", "doy", "pedido", "cargo", "cargar", "vendele", "vendo"},
     "**Vender a crédito a una clienta:** opción 1: en **Clientes**, abre su expediente y toca **🛍️ Nuevo pedido a crédito**. "
     "Opción 2: en **Pedidos → Nuevo pedido** elige *Crédito* y la clienta. Escoge el producto del inventario (y talla/color si tiene), "
     "la cantidad y toca **➕ Agregar artículo**; repite con otros artículos y toca **✅ Guardar pedido**. "
     "El total se suma a su cuenta apenas guardas y baja el stock. Después, en **Pedidos**, toca **✅ Entregar** cuando se lo des.", "Pedidos"),
    ({"inventario", "producto", "articulo", "algo", "mercaderia", "prenda", "ropa"}, {"vendo", "vender", "venta", "vendi"},
     "**Vender algo del inventario:** todo se hace en **Pedidos → Nuevo pedido**. Elige la forma de pago: *Crédito* (con la clienta; se suma a su cuenta) o *Contado* "
     "(efectivo, SINPE…; la clienta es opcional). Escoge el producto del inventario (y talla/color), la cantidad, toca **➕ Agregar artículo** y luego **✅ Guardar pedido**. "
     "El stock baja solo. Si es venta directa, marca *Entregar de inmediato*; si no, toca **✅ Entregar** después. "
     "También puedes empezar desde el expediente de la clienta con **🛍️ Nuevo pedido a crédito**.", "Pedidos"),
    ({"contado", "efectivo", "sinpe"}, {"vendo", "vender", "venta", "ventas", "vendi"},
     "**Vender de contado:** en **Pedidos → Nuevo pedido** elige *Contado*, agrega el artículo del inventario con **➕ Agregar artículo**, "
     "elige el método de pago (efectivo, SINPE…) y, si te lo pagan en el momento, marca **Entregar de inmediato (venta directa)** y toca **✅ Guardar pedido**. "
     "Queda como venta y baja el stock. La clienta es opcional.", "Pedidos"),
    ({"cliente", "clienta", "clientes", "clientas"}, {"agrego", "agregar", "crear", "creo", "nuevo", "nueva", "registro", "registrar", "anadir", "anado", "meter", "inscribir"},
     "**Agregar una clienta:** en **Clientes** llena el nombre, el teléfono/WhatsApp y la cuota quincenal y toca **Guardar cliente**. "
     "Si ya debe algo, usa **📥 Importar clientes con su saldo** para cargarla con su deuda inicial (puedes subir muchas a la vez desde Excel).", "Clientes"),
    ({"cliente", "clienta", "clientes", "clientas", "telefono", "nombre", "cuota"}, {"edito", "editar", "cambio", "cambiar", "corrijo", "corregir", "modifico", "modificar", "actualizar", "actualizo"},
     "**Editar una clienta (nombre, teléfono, cuota):** en **Clientes** abre su expediente, baja a la parte de edición, cambia los datos y toca **Guardar cambios**.", "Clientes"),
    ({"cliente", "clienta", "clientes", "clientas"}, {"borro", "borrar", "elimino", "eliminar", "quito", "quitar", "saco", "sacar"},
     "**Eliminar una clienta:** abre su expediente en **Clientes** → **✏️ Editar cliente**, marca *Confirmo que quiero eliminar este cliente* y toca **🗑️ Eliminar cliente**. "
     "**Solo se puede eliminar una clienta que no tenga movimientos ni pedidos.** Si ya tiene historial, corrige o cancela primero lo que haga falta (o déjala en la lista).", "Clientes"),
    ({"producto", "articulo", "inventario", "mercaderia", "prenda"}, {"agrego", "agregar", "crear", "creo", "nuevo", "nueva", "registro", "registrar", "anadir", "anado", "subo", "subir"},
     "**Agregar un producto:** en **Inventario** llena nombre, categoría, precio de venta, stock y precio de costo (privado). Si tiene tallas o colores, escríbelos separados por coma. "
     "Puedes subir fotos o tomarlas con **📸 Tomar foto con la cámara**. Deja marcado *Mostrar en el catálogo* si quieres que lo vean, y toca **Guardar producto**. "
     "Para muchos a la vez usa **📥 Importar productos desde Excel o CSV**.", "Inventario"),
    ({"producto", "articulo", "inventario", "precio", "costo", "stock", "nombre", "categoria"}, {"edito", "editar", "cambio", "cambiar", "corrijo", "corregir", "modifico", "modificar", "ajusto", "ajustar", "actualizar", "actualizo", "subo", "bajo", "subir", "bajar"},
     "**Editar un producto (precio, costo, stock, nombre, fotos):** en **Inventario** busca el producto y activa **✏️ Editar**. Cambia lo que necesites "
     "(en *Stock* pones la cantidad real que tienes) y toca **Guardar**. Si tiene tallas/colores, el stock se ajusta por cada combinación.", "Inventario"),
    ({"producto", "articulo", "inventario"}, {"borro", "borrar", "elimino", "eliminar", "quito", "quitar"},
     "**Eliminar un producto:** en **Inventario** activa **✏️ Editar** en el producto, marca *Confirmo eliminar este producto* y toca **Eliminar**.", "Inventario"),
    ({"producto", "articulo", "catalogo", "inventario"}, {"oculto", "ocultar", "esconder", "escondo", "visible", "visibles", "mostrar", "muestro", "quito", "quitar"},
     "**Ocultar o mostrar un producto en el catálogo:** en **Inventario** activa **✏️ Editar** en el producto y marca o desmarca *Mostrar en el catálogo para clientes*; luego **Guardar**.", "Inventario"),
    ({"abono", "abonos", "pago", "pagos", "comprobante", "recibo"}, {"anulo", "anular", "borro", "borrar", "elimino", "eliminar", "corrijo", "corregir", "equivoque", "error", "deshacer", "revertir", "quitar"},
     "**Anular o corregir un abono (o cualquier movimiento):** en **Clientes** abre el expediente de la clienta, en la sección de corrección elige el *Movimiento*, "
     "marca *Confirmo que quiero borrarlo* y toca **Borrar movimiento**. Después registra el abono correcto si hace falta.", "Clientes"),
    ({"pedido", "pedidos", "encargo"}, {"cancelo", "cancelar", "anulo", "anular", "borro", "borrar"},
     "**Cancelar un pedido:** en **Pedidos** busca el pedido y toca **Cancelar pedido**. Si era a crédito, se quita de la cuenta de la clienta y el stock vuelve al inventario.", "Pedidos"),
    ({"pedido", "pedidos", "encargo"}, {"entrego", "entregar", "entregado", "cierro", "cerrar", "marco", "marcar", "despacho", "despachar"},
     "**Entregar un pedido:** en **Pedidos** toca **✅ Entregar** en ese pedido. A crédito ya estaba en la cuenta de la clienta; a contado se registra la venta y baja el stock. "
     "Si vino del portal de la clienta, primero elige *Contado* o *Crédito*.", "Pedidos"),
    ({"estado", "cuenta", "saldo", "deuda"}, {"mando", "mandar", "envio", "enviar", "comparto", "compartir", "descargo", "descargar", "imprimo", "imprimir", "pasar", "paso"},
     "**Enviar el estado de cuenta:** en **Clientes** abre el expediente de la clienta; ahí puedes **⬇️ Descargar PNG** del estado de cuenta y enviarlo por WhatsApp, "
     "o mandarle su *código* para que lo vea ella misma en su portal.", "Clientes"),
    ({"comprobante", "recibo", "factura"}, {"imprimo", "imprimir", "mando", "mandar", "envio", "enviar", "descargo", "descargar", "saco", "sacar", "genero", "generar", "hago", "hacer"},
     "**Comprobante de abono:** al registrar un abono sale el recibo abajo. Toca **⬇️ Descargar PNG** (o PDF) para guardarlo, o el botón de WhatsApp para enviarlo con el mensaje listo.", "Abonos"),
    ({"reporte", "reportes", "resultado", "ganancia", "ventas"}, {"veo", "ver", "reviso", "revisar", "consulto", "consultar", "saco", "sacar", "donde", "miro", "mirar"},
     "**Ver reportes:** en **Reportes** elige el mes y verás ventas, abonos, compras, gastos y resultado. Ahí mismo puedes bajar el reporte en Excel.", "Reportes"),
    ({"stock", "inventario", "existencias", "unidades"}, {"ajusto", "ajustar", "actualizo", "actualizar", "cuento", "corrijo", "corregir", "cambio", "cambiar", "repongo", "reponer", "sumo", "sumar"},
     "**Ajustar el stock:** en **Inventario** activa **✏️ Editar** en el producto, cambia *Stock* a la cantidad real (o la de cada talla/color) y toca **Guardar**.", "Inventario"),
    ({"respaldo", "respaldos", "backup", "copia"}, {"restauro", "restaurar", "recupero", "recuperar", "vuelvo", "volver", "recuperacion"},
     "**Restaurar un respaldo:** los respaldos automáticos están cifrados en tu repositorio privado de GitHub. Para restaurar se usa el script del servidor (`restaurar.sh`) con tu clave de cifrado; "
     "es un paso técnico, así que hazlo con calma y con la guía de `deploy/LEEME.md`.", "Configuración"),
    ({"cuota", "quincenal"}, {"cambio", "cambiar", "edito", "editar", "pongo", "poner", "modifico", "modificar", "actualizo", "actualizar"},
     "**Cambiar la cuota de una clienta:** en **Clientes** abre su expediente, cambia *Cuota quincenal* y toca **Guardar cambios**.", "Clientes"),
    ({"saldo", "inicial", "deuda", "cargo"}, {"agrego", "agregar", "sumo", "sumar", "anoto", "anotar", "registro", "registrar", "cargo", "cargar", "manual"},
     "**Agregar un cargo manual a la cuenta:** abre el expediente de la clienta en **Clientes**, usa *Agregar a la cuenta* con una descripción y el monto.", "Clientes"),
    ({"venta", "ventas", "contado", "efectivo"}, {"registro", "registrar", "anoto", "anotar", "hago", "hacer"},
     "**Registrar una venta de contado:** en **Pedidos → Nuevo pedido** elige *Contado*, agrega los artículos y marca *Entregar de inmediato*.", "Pedidos"),
]


def _guia(t):
    palabras = set(re.findall(r"[a-z0-9]+", t)) | {_raiz(w) for w in re.findall(r"[a-z0-9]+", t)}
    mejor, puntos = None, 0
    for tema, acciones, texto, destino in GUIAS:
        pt, pa = len(palabras & tema), len(palabras & acciones)
        if pt >= 1 and pa >= 1 and pt * 2 + pa > puntos:
            mejor, puntos = (texto, destino), pt * 2 + pa
    return mejor



# ═══════════════════════════════════════════════════════════════
# Manual del Asistente: conocimiento completo de la app (pantalla por pantalla y regla por regla).
# Cada tema: (título, palabras clave extra, texto, pantalla). El buscador puntúa por palabras en común.
# ═══════════════════════════════════════════════════════════════
MANUAL = [
    ("Qué es Compulsivas", "app sistema programa para que sirve resumen general funciones todo lo que hace explicame la app pantallas menu",
     "**Compulsivas** es el panel de administración de tu negocio. Lleva **una cuenta de crédito por clienta** (cargos y abonos), los cobros por **quincena** "
     "(cortes los días 1 y 16), el **inventario** con fotos, tallas y colores, los **pedidos** (de contado o a crédito), **compras**, **gastos**, "
     "**reportes**, un **catálogo público** y un **portal** donde cada clienta ve su cuenta con su código.\n\n"
     "El menú tiene: **Inicio, Clientes, Pedidos, Compras, Abonos, Cobros, Gastos, Inventario, Reportes, Asistente y Configuración** (más **Salir**). "
     "Pregúntame «cómo funciona …» y el nombre de cualquiera para ver el detalle.", "Inicio"),
    ("Inicio", "inicio pantalla principal bienvenida panel accesos rapidos campana notificaciones avisos alertas botones",
     "**Inicio:** saluda y muestra el resumen del mes (ventas, abonos, compras, gastos, pedidos activos y número de clientas), seis accesos rápidos "
     "(*Registrar Compra, Clientes y Expedientes, Gestor de Pedidos, Registrar Abonos, Cobros, Finanzas y Reportes*) y la **campana 🔔** de notificaciones.\n\n"
     "La campana avisa cuando: hay **pedidos nuevos hechos por clientas desde su panel**, hay clientas **con deuda sin abonar** en la quincena, "
     "hay productos con **stock de 2 o menos**, o hay pedidos **Recibidos** listos para entregar. Cada aviso tiene un botón para ir a esa pantalla.", "Inicio"),
    ("Clientes", "clientes clienta pantalla lista buscar nuevo expediente agregar cuota telefono",
     "**Clientes:** lista de todas las clientas con su saldo. Arriba puedes **🔎 buscar** por nombre o teléfono, **➕ Nuevo cliente** (nombre completo, teléfono/WhatsApp y cuota quincenal pactada → *Guardar cliente*) "
     "o **📥 Importar clientes con su saldo** desde Excel/CSV. Cada clienta tiene **Abrir expediente** y **📲 Enviar código** (le manda por WhatsApp su código de acceso).", "Clientes"),
    ("Expediente de la clienta", "expediente cuenta clienta detalle movimientos historial editar eliminar corregir cargo manual estado de cuenta codigo enlaces devolver",
     "**Expediente:** es la cuenta completa de una clienta. Arriba: su saldo, **💵 Registrar abono** y **🛍️ Nuevo pedido a crédito**. Secciones:\n\n"
     "- **🔗 Código y enlaces para el cliente:** su código COMP-0000 y su enlace personal; puedes generar uno nuevo (el anterior deja de servir).\n"
     "- **🧾 Ver imagen del estado de cuenta:** la imagen con su saldo y movimientos (**⬇️ Descargar PNG**) para mandarla por WhatsApp.\n"
     "- **Movimientos:** todos sus cargos y abonos.\n"
     "- **➕ Cargo manual (artículo fuera del catálogo):** suma algo a su deuda con descripción y monto.\n"
     "- **↩️ Devolver saldo a favor:** si le debes dinero, registras que se lo devolviste (elige el método).\n"
     "- **✏️ Editar cliente:** nombre, teléfono y cuota (*Guardar cambios*). También permite **eliminarla**, pero **solo si no tiene movimientos ni pedidos**.\n"
     "- **🗑️ Corregir un movimiento:** borra un abono, devolución o cargo manual hecho por error (con casilla de confirmación).", "Clientes"),
    ("Código y portal de la clienta", "codigo comp portal clienta acceso entrar enlace token cliente de credito pin seguridad link personal pestana pestanas mi cuenta mis pedidos mis recibos intentos",
     "**Código COMP-0000:** cada clienta tiene uno. En el catálogo toca **Cliente de crédito**, escribe su código y entra a su **portal**: ve *Mi cuenta* (cuota, total abonado, saldo y si ya abonó la quincena), "
     "*Mis pedidos*, *Mis recibos* y el *Catálogo* para hacer pedidos. Se acepta en mayúsculas o minúsculas, con o sin guion. Hay **límite de intentos fallidos** (8 cada 15 minutos). "
     "También tiene un enlace personal; si lo renuevas, el viejo deja de funcionar. Nunca ve las cuentas de otras clientas.", "Clientes"),
    ("Catálogo público", "catalogo publico visitante enlace link compartir ver productos pedir whatsapp cliente normal entrada vitrina",
     "**Catálogo público:** se abre con el enlace que termina en `?catalogo=1` (lo copias en **Inventario → 🔗 Enlace del catálogo** o en **Configuración**; hace falta llenar la *Dirección pública de la app*). "
     "Al entrar hay dos opciones: **Cliente de crédito** (con su código, ve su cuenta y confirma pedidos que quedan registrados) o **Cliente/visitante** (solo ve los productos y envía su pedido por WhatsApp al negocio). "
     "Solo salen los productos marcados *Mostrar en el catálogo*; el **costo nunca se muestra**.", "Inventario"),
    ("Pedidos de las clientas desde el catálogo", "pedido catalogo clienta confirmar por definir forma de pago desde su panel portal confirmado",
     "Cuando una clienta con código toca **✅ Confirmar mi pedido**, el pedido queda registrado como **Pendiente** con la nota «Desde el catálogo» y forma de pago **Por definir**; "
     "el **stock baja de inmediato** y te llega un aviso en la 🔔. Tú entras a **Pedidos**, eliges *Contado* (con método) o *Crédito* y tocas **Guardar forma**; "
     "si es a crédito el monto se suma a su cuenta. Después lo entregas con **✅ Entregar**. El sistema no deja pedir más de lo que hay en stock.", "Pedidos"),
    ("Pedidos", "pedidos pedido pantalla gestor estados lista filtrar entregar cancelar comprobante fotos estado",
     "**Pedidos:** arriba **➕ Nuevo pedido / venta**. Abajo la lista, que puedes filtrar con *Mostrar* (Activos, Todos o un estado). Cada pedido muestra clienta, artículos, total y forma de pago, y permite: "
     "**📲 Enviar comprobante** por WhatsApp, **🧾 Ver comprobante** (imagen/PDF), **📸 Fotos del pedido**, cambiar el **Estado** (*Pendiente → Pedido a proveedor → Recibido → Entregado*, o *Cancelado*) con **Guardar estado**, "
     "**✅ Entregar** y **Cancelar pedido**.\n\n"
     "**Stock:** baja apenas guardas el pedido (de cualquier forma de pago) y vuelve si lo cancelas. **Crédito:** el total se suma a la cuenta al guardar. **Contado:** al entregar queda registrada la venta. "
     "El pedido de contado o a crédito se guarda con *Entregar de inmediato* si es venta directa.", "Pedidos"),
    ("Nuevo pedido o venta", "nuevo pedido venta vender crear articulo libre contado credito talla color cantidad entregar de inmediato fotos guardar",
     "**Nuevo pedido / venta:** (1) elige **Forma de pago**: *Contado* o *Crédito*; (2) si es crédito, elige la **clienta** (en contado es opcional); (3) elige el **Artículo** del inventario "
     "(muestra precio y stock; si tiene tallas/colores eliges la **Talla / color**) o **✍️ Artículo libre** escribiendo descripción y precio (este **no descuenta stock**); (4) **Cantidad** y **➕ Agregar artículo** "
     "(repite para más artículos, 🗑️ quita uno); (5) opcional: fotos y nota; método de pago si es contado; **Entregar de inmediato (venta directa)**; (6) **✅ Guardar pedido**. "
     "Te avisa si el stock no alcanza.", "Pedidos"),
    ("Abonos", "abonos abono pagar pago registrar cliente monto liquidar saldo completo metodo nota comprobante recibo varios juntos adelantado saldo a favor",
     "**Abonos:** elige la **clienta**, escribe el **monto** (o activa **Liquidar saldo completo**), el **método de pago** (Efectivo, SINPE Móvil, Transferencia, Tarjeta u Otro), una nota opcional y toca **✅ Registrar abono**. "
     "Se genera el **comprobante** (imagen PNG y PDF, con tu logo y frase) para descargar o enviar por WhatsApp. Puedes **ver el comprobante de cualquier recibo** y **enviar varios abonos juntos** en un solo mensaje.\n\n"
     "Si la clienta **no debe nada** o paga **de más**, se puede registrar igual: lo que sobra queda como **saldo a favor** y se descuenta de su próxima compra a crédito.", "Abonos"),
    ("Cobros y quincena", "cobros cobrar quincena corte pendientes no han pagado ya pagaron todos los que deben sin deuda recordatorio whatsapp cuota 1 16",
     "**Cobros:** muestra la quincena actual (**1 al 15** y **16 a fin de mes**; los cortes son los días 1 y 16). Arriba: total por cobrar, pendientes esta quincena, ya abonaron y cobrado en la quincena. "
     "Cuatro pestañas: **no han pagado** (deuda y sin abono en la quincena), **ya pagaron**, **todos los que deben** (con descarga a Excel) y **sin deuda**. "
     "Cada clienta tiene **💵 Registrar abono** y **📲 Enviar recordatorio por WhatsApp**. La **cuota quincenal** de cada una se compara con lo que abonó en la quincena.", "Cobros"),
    ("Compras", "compras compra proveedor mercaderia registrar stock sumar producto cantidad recibida eliminar borrar borro quitar",
     "**Compras:** registra lo que le compras a tus proveedores: **fecha, proveedor, descripción, monto total, método de pago**, y opcionalmente el **producto del inventario** y la **cantidad recibida** "
     "(esa cantidad **se suma al stock**; en productos con tallas/colores el stock se ajusta a mano en Inventario → Editar). Abajo ves las compras del mes y puedes **eliminar** una (con confirmación; si había sumado stock, lo resta).", "Compras"),
    ("Gastos", "gastos gasto registrar categoria alquiler servicios envios transporte publicidad empaques salarios otros eliminar borrar borro quitar",
     "**Gastos:** registra lo que gastas en el negocio con **fecha, categoría** (Alquiler, Servicios, Envíos y transporte, Publicidad, Empaques, Salarios u Otros), **descripción, monto y método de pago**. "
     "Salen en los reportes y en el flujo de caja; abajo ves los del mes y puedes eliminar uno (con confirmación).", "Gastos"),
    ("Inventario", "inventario productos pantalla buscar categoria nuevo producto editar eliminar fotos precio costo stock tallas colores catalogo visible",
     "**Inventario:** lista de productos con foto, precio, stock y categoría; **🔎 buscar** y filtro por *Categoría*. Arriba: **🔗 Enlace del catálogo**, **📥 Importar productos desde Excel o CSV** y **➕ Nuevo producto** "
     "(nombre, categoría, precio de venta, stock, **precio de costo privado**, tallas, colores, stock de cada una, *Mostrar en el catálogo*, fotos o **📸 cámara**). "
     "En cada producto, **✏️ Editar** permite cambiar todo, agregar o quitar imágenes (hasta **6**), agregar tallas/colores, ajustar el stock de cada combinación, ocultarlo del catálogo o **Eliminar** (con confirmación).", "Inventario"),
    ("Tallas y colores (variantes)", "tallas colores variantes talla color combinacion stock por talla",
     "**Tallas y colores:** al crear un producto escribe *Tallas* y *Colores* separados por coma (S, M, L / Negro, Rojo); se crea **una combinación por cada una** con su propio stock (mismo precio). "
     "El stock total del producto es la **suma**. En un pedido eliges la talla/color y baja el stock de esa combinación. Para agregar más después: **✏️ Editar → Agregar tallas/colores nuevos**.", "Inventario"),
    ("Costo, ganancia y margen", "costo precio de costo ganancia margen utilidad estimada privado como se calcula",
     "**Costo y ganancia:** cada producto tiene **precio de costo** (privado: la clienta nunca lo ve). La ganancia por unidad es **precio − costo**. En **Reportes**, la ganancia estimada del periodo es "
     "lo vendido menos el costo de lo vendido (con el costo actual de cada producto) y menos los gastos. Los productos **sin costo** (₡0) cuentan como costo cero, por eso conviene ponérselo.", "Reportes"),
    ("Reportes", "reportes reporte finanzas mes ventas resultado ultimos 6 meses mas vendidos mayor saldo exportar excel",
     "**Finanzas y Reportes:** elige el **mes** y ves ventas, abonos, compras, gastos y **resultado**; lo **cobrado** (contado + abonos) y lo **por cobrar**; una gráfica de los **últimos 6 meses**; "
     "los **productos más vendidos** y los **clientes con mayor saldo**. Abajo, **Exportar a Excel** (reporte del mes en 4 hojas, clientes con saldos e inventario).", "Reportes"),
    ("Exportar e importar Excel", "excel exportar importar importadores importacion xlsx csv descargar plantilla treinta duplicados repetido repetidos existentes dos veces subir lista saldo inicial importado",
     "**Excel:** *Exportar:* en **Reportes** (reporte del mes, clientes con saldos, inventario) y en **Cobros → todos los que deben**; activa *Preparar…* y baja el .xlsx. "
     "*Importar clientes* (Clientes): Nombre, Teléfono y Saldo; cada clienta se crea con un cargo «Saldo inicial (importado)» que no cuenta como venta; si el teléfono ya existe se omite. "
     "*Importar productos* (Inventario): nombre, categoría, precio, costo, stock, tallas, colores; si el nombre ya existe puedes omitirlo o actualizarlo. Las fotos no se importan. Descarga siempre la plantilla, revisa la vista previa y toca *Importar*.", "Inventario"),
    ("Configuración", "configuracion ajustes nombre del negocio moneda zona horaria whatsapp ubicacion pin lema direccion publica tu nombre",
     "**Configuración:** nombre del negocio (sale en comprobantes), símbolo de moneda, código de país para WhatsApp, zona horaria, frase de la marca, **dirección pública de la app** (para armar el enlace del catálogo), "
     "**WhatsApp del negocio** (recibe los pedidos), ubicación, **tu nombre** (con el que te saluda el Asistente) y el **PIN** de acceso. También: respaldo manual, respaldos automáticos y el enlace del catálogo.", "Configuración"),
    ("PIN y seguridad", "pin seguridad contrasena clave proteger acceso intentos bloqueo cifrado privacidad datos",
     "**PIN:** se pone en **Configuración** (mínimo 6 dígitos recomendado) y se guarda **cifrado**; sin él, cualquiera con la dirección entra al panel. Tras **8 intentos fallidos en 15 minutos** se bloquea temporalmente. "
     "El catálogo y el portal de cada clienta **no usan el PIN**: tienen su propio acceso. La app va por HTTPS y tus respaldos están cifrados.", "Configuración"),
    ("Respaldos", "respaldo respaldos backup copia seguridad automatico github cifrado restaurar descargar db noche clave",
     "**Respaldos:** (1) manual: **Configuración → 📦 Preparar respaldo → ⬇️ Descargar respaldo (.db)**; (2) automático: cada noche (2:30 a. m.) el servidor sube una copia **cifrada** a tu repositorio **privado** de GitHub y conserva los últimos 60; "
     "también puedes tocar **🔄 Respaldar ahora**. Sin la **clave de cifrado** no se pueden abrir, así que guárdala aparte. Restaurar se hace en el servidor con `restaurar.sh`.", "Configuración"),
    ("Saldo a favor", "saldo a favor sobrante pago de mas devolver excedente credito a favor negativo",
     "**Saldo a favor:** si una clienta paga de más (o abona sin deber nada), lo que sobra queda **a su favor** y se descuenta de su próxima compra a crédito. Se ve como saldo negativo y no cuenta como deuda. "
     "Si prefieres devolverle el dinero: expediente → **↩️ Registrar devolución**.", "Clientes"),
    ("Stock: cuándo baja y sube", "stock baja sube descuenta reserva apartar inventario pedido cancelar compra devolver unidades cuando",
     "**Stock:** baja **apenas guardas un pedido** (contado, crédito o por definir; los de contado ya no esperan a la entrega). Vuelve si **cancelas** el pedido. Sube cuando registras una **compra** con producto y cantidad, o al **editar** el stock a mano. "
     "No baja de 0. Los **artículos libres** no tocan el inventario. Si faltaba stock al guardar, te avisa.", "Inventario"),
    ("Cuota quincenal", "cuota quincenal pactada cuanto debe abonar cada quincena definir cambiar",
     "**Cuota quincenal:** lo que cada clienta se compromete a abonar por quincena. Se define al crear o editar la clienta. En **Cobros** se compara con lo abonado en la quincena para saber cuánto falta por cobrar "
     "(el menor entre su cuota menos lo abonado y su saldo).", "Clientes"),
    ("WhatsApp", "whatsapp wasap mensaje enviar recordatorio comprobante codigo estado de cuenta catalogo compartir",
     "**WhatsApp:** hay botones para enviar con el mensaje ya escrito: el **comprobante de abono** y de pedido, el **estado de cuenta**, el **código de acceso**, los **recordatorios de cobro** y el **catálogo**. "
     "Llena el *WhatsApp del negocio* en Configuración para recibir los pedidos. En el celular se abre la app; en la computadora, WhatsApp Web.", "Configuración"),
    ("Comprobantes", "comprobante recibo factura imagen png pdf logo frase abono pedido descargar imprimir",
     "**Comprobantes:** cada abono y cada pedido genera un comprobante en **imagen PNG y PDF**, con el logo, el nombre del negocio y la frase «¡Nunca dejes de elegirte!». Se descargan o se envían por WhatsApp; "
     "los recibos de abono llevan número (R-000001…), saldo anterior y nuevo saldo.", "Abonos"),
    ("Asistente", "asistente chat preguntas ayuda que puedes hacer nombre saludo privacidad",
     "**Asistente:** este chat. Escribes una pregunta libre y responde con tus datos actuales (clientas, cobros, ventas, compras, gastos, inventario, pedidos) o explica cómo usar la app. "
     "Solo **consulta**: no registra ni cambia nada, y tus datos no salen del servidor. No muestra PIN, claves ni códigos de clientas.", "Asistente"),
    ("Salir", "salir cerrar sesion logout desconectar",
     "**Salir:** el botón al final del menú cierra tu sesión del panel; para volver a entrar hay que escribir el PIN (si lo tiene).", "Inicio"),
    ("Métodos de pago", "metodos metodo de pago efectivo sinpe movil transferencia tarjeta otro formas de pago cuales hay",
     "**Métodos de pago:** *Efectivo, SINPE Móvil, Transferencia, Tarjeta y Otro*. Se eligen al registrar un abono, una venta de contado, una compra o un gasto, y sirven para ver en los reportes cuánto entró por cada uno. "
     "No confundir con la **forma de pago** de un pedido: *Contado*, *Crédito* o *Por definir* (los pedidos hechos por las clientas desde el catálogo).", "Reportes"),
    ("Cargo manual", "cargo manual agregar a la cuenta articulo fuera del catalogo sumar deuda descripcion monto expediente",
     "**Cargo manual:** en el expediente de la clienta, **➕ Cargo manual (artículo fuera del catálogo)**: escribes una descripción y un monto y toca **Agregar a la cuenta**. Sirve para sumar a su deuda algo que no está en el inventario. "
     "No toca el stock. Si fue un error, se borra desde **🗑️ Corregir un movimiento**.", "Clientes"),
    ("Qué hace cada botón", "boton botones entregar cancelar guardar estado guardar forma registrar abono enviar codigo abrir expediente respaldar ahora liquidar que hace",
     "**Botones principales:**\n\n- **✅ Entregar** (Pedidos): cierra el pedido como entregado (a contado registra la venta; a crédito ya estaba en la cuenta).\n"
     "- **Cancelar pedido:** lo anula, quita el cargo de la cuenta y devuelve el stock.\n- **Guardar estado:** cambia el estado (Pendiente, Pedido a proveedor, Recibido…).\n"
     "- **Guardar forma:** define *Contado* o *Crédito* en un pedido «por definir».\n- **✅ Registrar abono:** guarda el abono y genera el comprobante.\n"
     "- **Liquidar saldo completo:** pone el monto igual a todo lo que debe.\n- **📲 Enviar código:** manda a la clienta su código por WhatsApp.\n"
     "- **Abrir expediente:** abre la cuenta completa de la clienta.\n- **🔄 Respaldar ahora:** sube un respaldo cifrado a GitHub en el momento.\n"
     "- **📦 Preparar respaldo:** arma la copia para descargar tú el archivo .db.", "Pedidos"),
    ("Cosas que no se pueden", "no se puede limitaciones no hace imposible borrar historial editar abono modificar pedido entregado",
     "**Límites:** no se puede **editar** un abono: se borra el movimiento y se registra el correcto. Una clienta **con movimientos o pedidos no se puede eliminar** (se corrigen o cancelan primero). "
     "Un pedido **Entregado** o **Cancelado** está cerrado: no se puede entregar ni cancelar otra vez. Un producto eliminado no se recupera (para esconderlo usa *Mostrar en el catálogo*). Las fotos no se importan por Excel.", "Inicio"),
]


_IDF_MANUAL = None
_STOP_MANUAL = {"los", "las", "del", "que", "una", "uno", "unos", "unas", "con", "por", "para", "pero", "sus", "mis", "tus", "nos", "les", "esta", "este",
                "esto", "estos", "estas", "son", "ser", "fue", "hay", "tiene", "tienen", "tengo", "cuando", "como", "cual", "cuales", "pasa", "pasar", "paso",
                "hace", "hacer", "hago", "puedo", "puede", "pueden", "desde", "sobre", "muy", "mas", "menos", "todo", "toda", "todos", "todas", "ese", "esa",
                "ver", "dar", "algo", "cada", "tambien", "solo", "sino", "entre", "hasta", "hacia", "donde", "quien", "quienes", "porque", "segun", "ahi",
                "aqui", "alla", "ahora", "luego", "despues", "antes", "asi", "bien", "mal", "muchos", "muchas", "poco", "pocos", "otra", "otro", "otras", "otros",
                "dime", "dame", "oye", "favor", "porfa", "gracias", "hola"}


def _toks_manual(texto):
    return [_raiz(w)[:6] for w in re.findall(r"[a-z0-9]+", _norm(texto)) if len(w) >= 3 and w not in _STOP_MANUAL]


def _manual(t, minimo=3.0, otros=2, min_palabras=1):
    """Busca en el MANUAL la sección que mejor responde. Devuelve (texto, pantalla) o None."""
    global _IDF_MANUAL
    import math as _m
    if _IDF_MANUAL is None:
        docs = []
        for titulo_, claves, texto, _p in MANUAL:
            docs.append({"t": set(_toks_manual(titulo_)), "k": set(_toks_manual(claves)), "x": set(_toks_manual(texto))})
        n = len(docs)
        df = {}
        for d in docs:
            for w in d["t"] | d["k"] | d["x"]:
                df[w] = df.get(w, 0) + 1
        _IDF_MANUAL = (docs, {w: _m.log(1 + n / c) for w, c in df.items()})
    docs, idf = _IDF_MANUAL
    quiero = set(_toks_manual(t)) - {"como", "hago", "puedo", "para", "sirve", "funciona", "donde", "cual", "explica", "explicame", "app", "pantalla", "seccion", "quiero", "saber", "dime", "necesito", "ensename"}
    if not quiero:
        return None
    pts = []
    for i, d in enumerate(docs):
        sc = sum(idf.get(w, 0) * (3 if w in d["t"] else 2 if w in d["k"] else 1 if w in d["x"] else 0) for w in quiero)
        if sum(1 for w in quiero if w in d["t"] or w in d["k"] or w in d["x"]) < min_palabras:
            sc = 0
        pts.append((sc, i))
    pts.sort(reverse=True)
    if pts[0][0] < minimo:
        return None
    mejor = MANUAL[pts[0][1]]
    texto = mejor[2]
    cerca = [MANUAL[i][0] for sc, i in pts[1:1 + otros] if sc >= max(minimo, pts[0][0] * 0.55)]
    if cerca:
        texto += "\n\n_Mira también: " + " · ".join(cerca) + "._"
    return texto, mejor[3]

def _faq(t):
    palabras = set(re.findall(r"[a-z0-9]+", t))
    mejor, puntos = None, 0
    for tema, acciones, texto, destino in FAQ:
        pt = len(palabras & tema)
        pa = len(palabras & acciones)
        if pt >= 1 and pa >= 1 and pt + pa > puntos:
            mejor, puntos = (texto, destino), pt + pa
    return mejor


def _raiz(w):
    """Quita la s/es final para que «blusas» encuentre «blusa»."""
    if len(w) > 4 and w.endswith("es"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s"):
        return w[:-1]
    return w


ACCIONES = {"compras", "compra", "compre", "comprado", "compramos", "gastos", "gasto", "gaste", "gastado", "gastamos",
            "cuanto", "cuantos", "mes", "pasado", "este", "esta", "semana", "quincena", "hoy", "ayer", "hecho", "pague",
            "pagado", "total", "dame", "muestra", "todas", "todos", "hemos", "algun", "alguna", "sobre", "ano", "anterior",
            "proveedor", "categoria", "registros", "registrado", "registrados", "cuales", "fueron", "fue", "mas", "menos",
            "mayor", "principal", "principales", "donde", "en", "que", "cual", "contra", "comparar", "compara", "comparame",
            "salio", "salieron", "entro", "entraron", "oye", "pasada", "pasadas", "pasados", "hice", "hizo", "hicimos", "tengo", "tuve", "vendi", "vendido", "pague", "pagamos", "envios"}


def _tokens_libres(t):
    return [w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in PALABRAS_VACIAS and w not in ACCIONES
            and w not in MESES_ES]


def _items_vendidos(ini, fin, tokens=None):
    """Artículos de pedidos entregados en el periodo, con su costo actual."""
    rows = q("SELECT i.nombre, i.cantidad, i.precio, COALESCE(pr.costo, 0) AS costo, p.cliente_id FROM pedido_items i "
             "JOIN pedidos p ON p.id=i.pedido_id LEFT JOIN productos pr ON pr.id=i.producto_id "
             "WHERE p.estado='Entregado' AND date(COALESCE(p.fecha_entrega, p.fecha)) BETWEEN ? AND ?",
             (ini.isoformat(), fin.isoformat()))
    if tokens:
        rows = [r for r in rows if all(_raiz(w) in _norm(r["nombre"]) for w in tokens)]
    return rows


def _busqueda_general(t):
    """Último recurso: busca las palabras de la pregunta en todos los datos de la app."""
    ws0 = [w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in PALABRAS_VACIAS]
    if not ws0:
        return None
    ws = [_raiz(w) for w in ws0]
    def coincide(*campos):
        txt = _norm(" ".join(str(c or "") for c in campos))
        ws = [_raiz(w) for w in ws0]
        return all(w in txt for w in ws) or (len(ws) > 1 and sum(1 for w in ws if w in txt) >= len(ws) - 1 and len(ws) >= 3)
    partes, tablas = [], []
    cl = [r for r in q("SELECT nombre, telefono FROM clientes") if coincide(r["nombre"], r["telefono"])]
    if cl:
        partes.append(f"**Clientes:** {', '.join(r['nombre'] for r in cl[:8])}")
    pr = [r for r in q("SELECT nombre, categoria, precio, stock FROM productos") if coincide(r["nombre"], r["categoria"])]
    if pr:
        partes.append(f"**Productos:** {len(pr)} coincidencia(s)")
        tablas += [{"Dónde": "Producto", "Detalle": r["nombre"], "Dato": f"{money(r['precio'])} · stock {r['stock']}"} for r in pr[:8]]
    for etq, sql, fmt in (
        ("Compras", "SELECT fecha, proveedor, descripcion, monto FROM compras", lambda r: (r["fecha"], f"{r['proveedor']} {r['descripcion']}", r["monto"], r["proveedor"], r["descripcion"])),
        ("Gastos", "SELECT fecha, categoria, descripcion, monto FROM gastos", lambda r: (r["fecha"], f"{r['categoria']} {r['descripcion']}", r["monto"], r["categoria"], r["descripcion"])),
        ("Movimientos de crédito", "SELECT m.fecha, c.nombre, m.descripcion, m.monto FROM movimientos_credito m JOIN clientes c ON c.id=m.cliente_id",
         lambda r: (r["fecha"], f"{r['nombre']} · {r['descripcion']}", r["monto"], r["nombre"], r["descripcion"])),
        ("Ventas de contado", "SELECT fecha, detalle, total FROM ventas_contado", lambda r: (r["fecha"], r["detalle"], r["total"], r["detalle"])),
        ("Pedidos", "SELECT p.fecha, c.nombre, p.nota, p.total FROM pedidos p LEFT JOIN clientes c ON c.id=p.cliente_id",
         lambda r: (r["fecha"], f"{r['nombre'] or ''} · {r['nota'] or ''}", r["total"], r["nombre"], r["nota"])),
    ):
        hit = [fmt(r) for r in q(sql + " ORDER BY fecha DESC" if "p.fecha" not in sql and "m.fecha" not in sql else sql + " ORDER BY 1 DESC")]
        hit = [h_ for h_ in hit if coincide(*h_[3:] or h_[1:2])]
        if hit:
            partes.append(f"**{etq}:** {len(hit)} registro(s), suman {money(sum(h_[2] for h_ in hit))}")
            tablas += [{"Dónde": etq, "Detalle": f"{str(h_[0])[:10]} · {h_[1]}", "Dato": money(h_[2])} for h_ in hit[:8]]
    if not partes:
        return None
    return "Esto fue lo que encontré en la app:\n\n" + "\n".join(f"- {x}" for x in partes), tablas or None


def _proximo_corte(hoy):
    return proximo_corte(hoy)


SINONIMOS_PREGUNTA = [
    (r"\bcuant[oa]s (clientes )?(que )?(me )?(deben|adeudan)\b", "cuantos clientes me deben"),
    (r"\b(morosos?|morosas?)\b", "quienes me deben"),
    (r"\b(adeuda|adeudan|adeudado|fiado|fiados|fiada|fiadas|cuentas? por cobrar|pendientes? de pago|pendientes? de cobro|me quedan debiendo)\b", "debe"),
    (r"\b(mercaderia|mercancia|articulos|prendas|ropa|items|inventarios|existencias|catalogo de productos)\b", "productos"),
    (r"\b(facturado|facturacion|facture|ingresos|recaudado|recaude|entradas de dinero)\b", "ventas"),
    (r"\b(cobre|cobrado|cobramos|cobraron|recaudaron|abonaron|abonado|pagaron)\b", "abonos"),
    (r"\b(clientas?|compradores?|compradoras?|marchantes?)\b", "clientes"),
    (r"\b(plata|lana|billete|pisto|cash)\b", "dinero"),
    (r"\b(cuantos hay de|cuantas hay de|cuanto hay de|cuantos quedan de|cuantas quedan de|que tengo de)\b", "stock de"),
    (r"\b(sacamos|despachamos|despache)\b", "vendi"),
    (r"\b(inverti|invertimos|invertido|invierto)\b(?! en inventario)", "compre"),
    (r"\bentro por abonos\b", "abonos"),
    (r"\b(mas que antes|mejor que antes|peor que antes|mas que el periodo anterior)\b", "comparacion con el periodo anterior"),
    (r"\b(pague|pagamos) (de|en|por)\b", "gaste en"),
    (r"\b(cuanto me falta|cuanto falta|cuanto me adeudan)\b", "cuanto me deben"),
    (r"\b(egresos|salidas de dinero)\b", "gastos"),
    (r"\b(sobrante|saldos? positivos?)\b", "saldo a favor"),
    (r"\bmensual\b", "mes"),
    (r"\b(deudoras?|deudores?|morosas?|morosos?|atrasadas?|atrasados?)\b", "clientes que deben"),
    (r"\b(cual es la deuda total|deuda total|total de la deuda|total adeudado)\b", "cuanto me deben"),
    (r"\bquien me pago\b", "quienes abonaron"),
    (r"\b(ingreso|ingreso dinero|ingresaron?)\b", "ventas"),
    (r"\b(cuando cortamos|que dia es el corte|cuando es la quincena|cuando cambia la quincena)\b", "cuando es el proximo corte"),
    (r"\b(que debo reponer|que tengo que reponer|que me falta comprar|que debo comprar|que hay que comprar|que reponer|que tengo que comprar)\b", "productos agotados poco stock"),
    (r"\bcuota promedio\b", "promedio de cuota"),
]
VOCABULARIO = ["inventario", "productos", "clientes", "pedidos", "abonos", "gastos", "compras", "ventas", "vendi", "ganancia",
               "agotados", "quincena", "cobrar", "pagado", "deuda", "saldo", "telefono", "proveedor", "categoria", "categorias",
               "promedio", "resumen", "semana", "ayer", "hoy", "mensual", "pendientes", "entregado", "cancelado", "inactivos",
               "atrasados", "efectivo", "sinpe", "tarjeta", "transferencia", "cuanto", "cuantos", "cuantas", "quienes", "debe",
               "deben", "estado", "stock", "precio", "costo", "ganancias", "reporte", "reportes", "configuracion", "respaldo"] + list(MESES_ES)


def _lexico_app():
    """Palabras que la app conoce (de sus propios textos), para corregir errores de escritura."""
    global _LEXICO
    if _LEXICO is None:
        try:
            fuente = open(__file__, encoding="utf-8").read()
            lit = re.findall(r'"([^"\n]{3,60})"', fuente)
            _LEXICO = {w for w in re.findall(r"[a-z]{4,14}", _norm(" ".join(lit)))}
        except OSError:
            _LEXICO = set()
        _LEXICO |= set(VOCABULARIO) | {"cliente", "clienta", "abono", "pedido", "gasto", "compra", "producto", "venta", "catalogo", "respaldo",
                                        "tallas", "colores", "foto", "fotos", "sesion", "credito", "contado", "datos", "tengo", "pendiente",
                                        "abonar", "borrar", "editar", "agregar", "eliminar", "cambiar", "importar", "exportar", "excel"}
    return _LEXICO


_LEXICO = None


def _normalizar_pregunta(pregunta, filas):
    """Pasa a minúsculas sin tildes, unifica sinónimos y corrige errores de escritura frecuentes."""
    import difflib
    t = _norm(pregunta)
    for rx, nuevo in SINONIMOS_PREGUNTA:
        t = re.sub(rx, nuevo, t)
    vocab = set(VOCABULARIO)
    nombres = set()
    for r in filas:
        nombres.update(w for w in _norm(r["nombre"]).split() if len(w) >= 3)
    for r in q("SELECT nombre FROM productos"):
        vocab.update(w for w in _norm(r["nombre"]).split() if len(w) >= 5)
    lex = _lexico_app()
    propios = {w for x in (CFG.get("nombre_admin", ""), st.session_state.get("asis_nombre", "")) for w in _norm(x).split()}
    conocidas = vocab | lex | nombres | PALABRAS_VACIAS | ACCIONES | propios
    candidatas = sorted(vocab | lex)
    out = []
    for w in t.split():
        if w.isalpha() and len(w) >= 4 and w not in conocidas and _raiz(w) not in conocidas:
            c = difflib.get_close_matches(w, nombres, n=1, cutoff=0.88) if len(w) >= 5 else []
            if not c:
                c = [x for x in difflib.get_close_matches(w, candidatas, n=3, cutoff=0.8 if len(w) >= 5 else 0.74)
                     if x[0] == w[0] and abs(len(x) - len(w)) <= 1][:1]
            if c:
                w = c[0]
        out.append(w)
    t = " ".join(out)
    for rx, nuevo in SINONIMOS_PREGUNTA:  # otra vez, por si la corrección dejó una palabra con sinónimo
        t = re.sub(rx, nuevo, t)
    return t


def _responder_uno(pregunta):
    """Devuelve (texto_markdown, tabla (lista de dicts) o None, pantalla sugerida o None)."""
    hoy = ahora().date()
    ini_q, fin_q, _ = quincena(hoy)
    filas = list(resumen_clientes(ini_q, fin_q))
    t = _normalizar_pregunta(pregunta, filas)
    palabras = set(re.findall(r"[a-z0-9]+", t))
    con_saldo = sorted([r for r in filas if r["saldo"] > 0.005], key=lambda r: -r["saldo"])

    def tiene(*ws):
        return any(w in t for w in ws)

    n_top = None
    mt = re.search(r"\b(?:los|las|top|primeros|primeras|ultimos|ultimas)?\s*(\d{1,2})\s+(?:clientes|productos|pedidos|abonos|gastos|compras)", t)
    if not mt:
        mt = re.search(r"\b(?:top|los|las|primeros|primeras)\s+(\d{1,2})\b(?=\s+(?:que|mas|de|con|mejores|peores))", t)
    if mt:
        n_top = max(1, min(int(mt.group(1)), 50))

    # —— conversación: saludo por nombre, quién eres, hora, cálculos
    nombre_usuario = (st.session_state.get("asis_nombre") or CFG.get("nombre_admin") or "").strip()
    saludo_hora = "¡Buenos días" if ahora().hour < 12 else ("¡Buenas tardes" if ahora().hour < 19 else "¡Buenas noches")
    m_nom = re.match(r"\s*(?:hola\W+)?(?:yo\s+)?(?:soy|me llamo|mi nombre es|puedes llamarme|llamame)\s+([a-z]{2,20})\b", t)
    if m_nom and m_nom.group(1) not in {"el", "la", "un", "una", "dueno", "duena", "admin", "administradora", "administrador"}:
        st.session_state["asis_nombre"] = m_nom.group(1).capitalize()
        return (f"¡Mucho gusto, **{m_nom.group(1).capitalize()}**! 😊 Desde ahora te llamo así en esta conversación. ¿En qué te ayudo?", None, None)
    if tiene("como me llamo", "quien soy", "cual es mi nombre", "sabes mi nombre", "sabes como me llamo"):
        return ((f"Te llamo **{nombre_usuario}**. 😊 Si quieres que use otro nombre, dime «soy …» o cámbialo en Configuración."
                 if nombre_usuario else "Todavía no sé tu nombre. Dime «soy …» o escríbelo en Configuración."), None, None)
    if tiene("como te llamas", "quien eres", "cual es tu nombre", "que eres", "eres una ia", "eres un robot", "eres inteligencia artificial", "eres humano", "eres persona"):
        return (f"Soy el **asistente de {CFG['nombre_negocio']}**. 🤖 Conozco todos los datos de tu app (clientas, cobros, ventas, compras, gastos, inventario) y sé cómo se usa cada pantalla. "
                "No soy una inteligencia artificial abierta: no uso internet ni mando tus datos a nadie, y por eso solo respondo sobre tu negocio.", None, None)
    if tiene("como estas", "como te va", "que tal estas", "como andas", "como amaneciste") and len(t.split()) <= 6:
        return (f"¡Muy bien, gracias por preguntar{', ' + nombre_usuario if nombre_usuario else ''}! 😊 Listo para ayudarte con el negocio. ¿Qué necesitas?", None, None)
    if re.fullmatch(r"\s*(adios|chao|chau|hasta luego|hasta manana|nos vemos|bye|me voy|ya termine|eso es todo)\W*", t):
        return (f"¡Hasta luego{', ' + nombre_usuario if nombre_usuario else ''}! 👋 Aquí estaré cuando me necesites. ¡Nunca dejes de elegirte! ✨", None, None)
    if tiene("que hora es", "que dia es hoy", "que fecha es", "fecha de hoy", "a cuanto estamos", "que dia es") and not tiene("corte"):
        dias_ = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        return f"Hoy es **{dias_[ahora().weekday()]} {_fd(hoy)}** y son las **{ahora().strftime('%I:%M %p')}**.", None, None
    # saludo (con o sin nombre): resumen corto del día
    nombres_saludo = {_norm(x) for x in (nombre_usuario, CFG.get("nombre_admin", "")) if x}
    if t.split() and set(t.split()) <= ({"hola", "buenas", "buenos", "dias", "tardes", "noches", "hey", "ey", "ola", "saludos", "buen", "dia",
                                          "que", "tal", "como", "estas", "oye", "hi"} | nombres_saludo):
        sin_ab = [r for r in con_saldo if r["abonado_q"] <= 0]
        ped_p = q1("SELECT COUNT(*) n FROM pedidos WHERE estado NOT IN ('Entregado','Cancelado')")["n"]
        agot = q1("SELECT COUNT(*) n FROM productos WHERE stock<=0")["n"]
        txt = f"{saludo_hora}{', ' + nombre_usuario if nombre_usuario else ''}! 😊\n\n"
        txt += (f"Hoy es {_fd(hoy)}. Te cuento rápido cómo estás:\n\n"
                f"- **{len(sin_ab)}** clienta(s) {'que debe y todavía no ha abonado' if len(sin_ab) == 1 else 'que deben y todavía no han abonado'} en esta quincena (suman **{money(sum(r['saldo'] for r in sin_ab))}**).\n"
                f"- **{ped_p}** pedido(s) pendiente(s) de entregar.\n"
                f"- **{agot}** producto(s) agotado(s) (con stock en 0 en tu inventario).\n\n"
                "Pregúntame lo que quieras sobre tus clientas, cobros, ventas, inventario o cómo usar la app.")
        return txt, None, None
    if re.fullmatch(r"\s*(gracias|muchas gracias|mil gracias|te lo agradezco|genial|perfecto|excelente|buenisimo|ok|okay|listo|vale|dale)\W*", t):
        return (f"¡Con mucho gusto{', ' + nombre_usuario if nombre_usuario else ''}! 😊 Para lo que necesites.", None, None)
    # calculadora: «cuánto es 12500 por 3», «20% de 15000», «15000 menos 20%»
    mc = re.search(r"(?:cuanto es|cuanto da|calcula|calcular|cuanto seria|cuanto son|saca)?\s*([\d.,]+)\s*(%|por ciento)\s*de\s*([\d.,]+)", t)
    if mc and tiene("%", "por ciento"):
        a_, b_ = numero(mc.group(1)), numero(mc.group(3))
        if a_ is not None and b_ is not None:
            return f"El **{a_:g}%** de {money(b_)} es **{money(round(b_ * a_ / 100, 2))}**. (Con ese descuento quedaría en {money(round(b_ * (1 - a_ / 100), 2))}.)", None, None
    md = re.search(r"([\d.,]+)\s*(?:menos|con|de descuento|-)\s*([\d.,]+)\s*(%|por ciento)", t)
    if md:
        b_, a_ = numero(md.group(1)), numero(md.group(2))
        if a_ is not None and b_ is not None:
            return f"{money(b_)} con **{a_:g}%** de descuento queda en **{money(round(b_ * (1 - a_ / 100), 2))}** (descuento: {money(round(b_ * a_ / 100, 2))}).", None, None
    ma = re.fullmatch(r"\s*(?:cuanto es|cuanto da|cuanto son|calcula|calcular|cuanto seria)?\s*([\d.,]+)\s*(\+|mas|-|menos|x|\*|por|multiplicado por|/|entre|dividido entre|dividido)\s*([\d.,]+)\s*\??\s*", t)
    if ma:
        a_, b_ = numero(ma.group(1)), numero(ma.group(3))
        op = ma.group(2)
        if a_ is not None and b_ is not None:
            if op in ("+", "mas"):
                r_ = a_ + b_
            elif op in ("-", "menos"):
                r_ = a_ - b_
            elif op in ("x", "*", "por", "multiplicado por"):
                r_ = a_ * b_
            elif b_ != 0:
                r_ = a_ / b_
            else:
                return "No se puede dividir entre cero. 😅", None, None
            return f"**{a_:g} {op} {b_:g} = {money(round(r_, 2)) if abs(r_) >= 1000 else round(r_, 2)}**", None, None

    if tiene("explicame la app", "explicame todo", "como funciona la app", "como funciona el sistema", "que tiene la app", "que pantallas", "que secciones", "que funciones tiene", "el manual", "manual de uso", "para que sirve la app", "que es compulsivas", "como se usa la app", "tutorial", "guia de uso", "instrucciones"):
        return MANUAL[0][2], None, "Inicio"
    if tiene("que sabes", "que puedes", "que haces", "que sabe hacer", "en que me puedes ayudar", "como te uso", "como funciona el asistente", "ayuda") and \
            not tiene("como registro", "como hago"):
        return ("Puedo responder, con los datos de tu app, sobre:\n\n"
                "- **Cobros y clientes:** quién debe y cuánto, quién no ha pagado la quincena, clientes atrasados, el saldo, la cuota y el "
                "teléfono de un cliente, sus últimos movimientos, mejores clientes, saldos a favor, cuándo es el próximo corte.\n"
                "- **Ventas y dinero:** ventas, abonos, compras y gastos de hoy, ayer, la semana, la quincena, el mes o un mes específico; "
                "ganancia estimada, flujo de caja, pagos por SINPE o efectivo, ticket promedio.\n"
                "- **Inventario:** datos completos, productos agotados o con poco stock, precio y stock de un producto, valor del inventario, "
                "por categoría, productos sin costo, más vendidos.\n"
                "- **Pedidos, compras y gastos:** pendientes, por estado, los últimos, y filtros como «gastos de transporte» o «compras a Moda Express».\n"
                "- **Cómo usar la app:** registrar abonos y pedidos, enviar códigos, importar y exportar Excel, respaldos, PIN, catálogo, fotos, tallas y colores.\n\n"
                "Si me preguntas algo que no encaja con eso, busco tus palabras en todos los datos. Solo consulto: no registro ni cambio nada.", None, None)

    es_como = bool(re.match(r"\s*(como|donde|que es|para que|que significa|se puede|puedo)\b", t))
    es_concepto = bool(re.match(r"\s*(que (pasa|hace|significa|ve|es|son|diferencia|estados|categorias|metodos|muestra|incluye|tiene|pasaria|sucede)|por que|para que|se puede|se pueden|puedo|es seguro|cuando se|cuando baja|cuando sube|cuantas fotos|cuantos intentos|donde (veo|esta|pongo|se)|quien puede|que tan|sirve|que significa)\b", t))
    if not es_concepto and re.match(r"\s*(el|la|los|las|un|una)\b.*\b(baja|sube|ve|ven|muestra|cuenta|afecta|descuenta|suma|resta|aparece|sale|guarda|borra|cambia|bloquea)\b", t) \
            and not tiene("cuanto", "cuantos", "cuantas", "quien", "quienes", "total", "lista", "dame"):
        es_concepto = True
    if es_concepto and not es_como:
        r = _guia(t) or _faq(t) or _manual(t, minimo=4.0, min_palabras=2)
        if r:
            return r[0], None, r[1]
    if es_como or re.match(r"\s*(que hago para|como puedo|como se|me explicas|explicame|ensename|dime como|quiero saber como|necesito saber como|donde)\b", t):
        r = _guia(t) or _faq(t) or _manual(t)
        if r:
            return r[0], None, r[1]

    def _bloque_cliente():
        """Un cliente en particular (por nombre o teléfono). Devuelve (texto, tabla, pantalla) o None."""
        num = re.search(r"\b(\d{4})[\s-]?(\d{4})\b", pregunta)
        cand = ([r for r in filas if tel_normal(r["telefono"]) == num.group(1) + num.group(2)] if num else []) or _clientes_en_texto(t, filas)
        if cand and len(cand) <= 6:
            if len(cand) > 1:
                return ("Encontré varios clientes que coinciden; dime cuál:", _tabla_clientes(cand), "Clientes")
            r = cand[0]
            d = herr_cuenta_cliente({"cliente": r["nombre"]})["clientes"][0]
            if tiene("telefono", "numero", "celular", "whatsapp") and not tiene("debe", "saldo"):
                return f"El teléfono de **{r['nombre']}** es **{r['telefono'] or 'no registrado'}**.", None, "Clientes"
            estado = (f"debe **{money(r['saldo'])}**" if r["saldo"] > 0.005 else
                      (f"tiene **{money(-r['saldo'])} a favor**" if r["saldo"] < -0.005 else "está **al día**, no debe nada"))
            texto = (f"**{r['nombre']}** {estado}. Cuota quincenal: {money(r['cuota_quincenal'])}. "
                     f"Esta quincena abonó {money(r['abonado_q'])}"
                     + (f" · último abono: {fecha_corta(r['ultimo_abono'])}." if r["ultimo_abono"] else " · aún no tiene abonos.")
                     + (f" Teléfono: {r['telefono']}." if r["telefono"] else ""))
            comprado, abonado, n_ab, n_ped, primero = _stats_cliente(r["id"])
            texto += (f"\n\n**Historial:** ha comprado {money(comprado)} en {n_ped} pedido(s) y ha abonado {money(abonado)} en {n_ab} abono(s)"
                      + (f"; su cuenta empezó el {fecha_corta(primero)}." if primero else "."))
            if tiene("cuanto ha pagado", "ha pagado", "ha abonado", "cuantos abonos", "cuantas veces", "total pagado", "total abonado"):
                texto = (f"**{r['nombre']}** ha abonado **{money(abonado)}** en total ({n_ab} abono(s)). " + texto.split("\n\n")[0])
            elif tiene("ha comprado", "cuanto ha comprado", "total comprado", "ha pedido", "cuanto compro", "cuanto me ha comprado"):
                texto = (f"**{r['nombre']}** ha comprado **{money(comprado)}** en {n_ped} pedido(s). " + texto.split("\n\n")[0])
            if tiene("abon", "pag") and tiene("hoy", "ayer", "este mes", "mes pasado", "semana", "quincena", "este ano"):
                ini_c, fin_c, et_c = _periodo(t, hoy)
                ab_c = _suma("SELECT SUM(monto) FROM movimientos_credito WHERE tipo='ABONO' AND monto>0 AND cliente_id=" + str(int(r["id"]))
                             + " AND date(fecha) BETWEEN ? AND ?", ini_c, fin_c)
                texto = f"En **{et_c}**, **{r['nombre']}** abonó **{money(ab_c)}**. " + texto.split("\n\n")[0]
            movs = [{"Fecha": m["fecha"][:10], "Tipo": m["tipo"], "Monto": money(m["monto"]), "Detalle": m["detalle"]}
                    for m in d["ultimos_movimientos"][:12]]
            return texto, movs or None, "Clientes"
        if len(cand) > 6:
            return "Hay muchos clientes con ese nombre. Escribe nombre y apellido o el teléfono.", None, None
        return None

    if (_clientes_en_texto(t, filas) or re.search(r"\b\d{4}[\s-]?\d{4}\b", pregunta)) and tiene(
            "abon", "pag", "ultimo", "hace cuanto", "cuanto debe", "cuanto me debe", "saldo", "compro", "telefono", "celular", "cuota", "historial", "movimientos", "sin abonar"
    ) and not tiene("quienes", "quien me", "cuantos", "cuantas", "todos", "todas", "lista", "total", "clientes que", "clientas que"):
        rr_ = _bloque_cliente()
        if rr_:
            return rr_

    # —— quién debe / quién no ha pagado
    if tiene("no han pagado", "no ha pagado", "sin pagar", "no pagaron", "pendientes de cobro", "pendiente de cobro", "faltan por pagar", "no han abonado"):
        pend = [r for r in con_saldo if r["abonado_q"] <= 0]
        if not pend:
            return "Todos los clientes con deuda ya abonaron en esta quincena. 🎉", None, "Cobros"
        return (f"**{len(pend)} cliente(s)** con deuda no han abonado en esta quincena "
                f"({_fd(ini_q)} al {_fd(fin_q)}). Suman **{money(sum(r['saldo'] for r in pend))}** de saldo "
                "(top 25 por saldo):", _tabla_clientes(pend[:25]), "Cobros")
    if tiene("ya pagaron", "ya abonaron", "han pagado", "han abonado", "ya pago"):
        ya = [r for r in con_saldo if r["abonado_q"] > 0]
        return (f"**{len(ya)} cliente(s)** con deuda ya abonaron en esta quincena, por un total de "
                f"**{money(sum(r['abonado_q'] for r in ya))}**:", _tabla_clientes(ya[:25]), "Cobros") if ya else (
                "Nadie con deuda ha abonado todavía en esta quincena.", None, "Cobros")
    if tiene("saldo a favor", "a favor"):
        fav = [r for r in filas if r["saldo"] < -0.005]
        if not fav:
            return "Ningún cliente tiene saldo a favor.", None, None
        return (f"**{len(fav)} cliente(s)** con saldo a favor:", [{"Cliente": r["nombre"], "A favor": money(-r["saldo"])} for r in fav], None)
    if (tiene("quien", "quienes", "cuales clientes", "lista de clientes") and tiene("debe", "deben", "deuda", "saldo")) or \
            tiene("por cobrar", "cuanto me deben", "cuanto nos deben", "me deben", "nos deben", "me adeudan", "total de deudas", "clientes que deben", "mayores deudas", "mayor saldo", "mas debe"):
        tope = n_top or (10 if tiene("mayor", "mas debe", "top") else 25)
        return (f"Hay **{len(con_saldo)} cliente(s)** con deuda y en total te deben **{money(sum(r['saldo'] for r in con_saldo))}**. "
                f"Los {min(tope, len(con_saldo))} de mayor saldo:", _tabla_clientes(con_saldo[:tope]), "Cobros")
    if tiene("sin deuda", "al dia", "no deben") and tiene("cliente", "clientes", "quienes", "cuantos"):
        n0 = [r for r in filas if abs(r["saldo"]) <= 0.005]
        return f"**{len(n0)} cliente(s)** están al día, sin deuda.", None, None
    if tiene("cuantos clientes", "total de clientes", "numero de clientes"):
        return (f"Tienes **{len(filas)} {'cliente' if len(filas) == 1 else 'clientes'}** registrados; **{len(con_saldo)}** tienen deuda y **{len(filas) - len(con_saldo)}** están al día.", None, "Clientes")

    # —— unidades totales / proveedores / cuenta SINPE / cómo voy / agenda del día
    if tiene("unidades") and tiene("cuantas", "cuantos", "total", "tengo", "hay") and not tiene("vendi", "vendidas", "vendido"):
        r = q1("SELECT COUNT(*) n, COALESCE(SUM(stock),0) u FROM productos")
        return f"Tienes **{r['u']} unidades** en stock repartidas en **{r['n']} productos**.", None, "Inventario"
    if re.search(r"\bproveedor(es)?\b", t) and not re.search(r"\bproveedor(es)? (de|a) \w+", t) and not tiene("compras de", "compre a", "le debo"):
        rows = q("SELECT proveedor, COUNT(*) n, SUM(monto) tot, MAX(fecha) ult FROM compras WHERE COALESCE(proveedor,'')<>'' GROUP BY proveedor ORDER BY tot DESC")
        return ((f"Has comprado a **{len(rows)} proveedor(es)**:", [{"Proveedor": r["proveedor"], "Compras": r["n"], "Total": money(r["tot"]), "Última": fecha_corta(r["ult"])} for r in rows[:60]], "Compras")
                if rows else ("Todavía no hay compras con proveedor registradas.", None, "Compras"))
    if tiene("cuenta sinpe", "numero sinpe", "numero de sinpe", "sinpe del negocio", "cuenta bancaria", "cuenta del negocio", "numero del negocio", "cual es mi whatsapp", "mi whatsapp"):
        d = herr_info_negocio({})
        return (f"**WhatsApp del negocio:** {d['whatsapp_negocio']}. Si guardaste datos de pago, los ves en **Configuración**. "
                "(Por seguridad no muestro claves ni el PIN.)", None, "Configuración")
    if tiene("cuanto me queda", "cuanto llevo", "como voy", "como me va", "como me fue", "como nos fue", "como nos va", "como te fue", "cuanto dinero tengo", "cuanta plata tengo", "cuanto tengo hoy", "dinero hoy"):
        ini, fin, et = _periodo(t, hoy)
        if et == "este mes" and tiene("hoy", "dinero hoy", "tengo hoy"):
            ini, fin, et = hoy, hoy, "hoy"
        v, a_, c_, g_ = ventas_rango(ini, fin), abonos_rango(ini, fin), compras_rango(ini, fin), gastos_rango(ini, fin)
        cont = _suma("SELECT SUM(total) FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ?", ini, fin)
        return (f"**{et.capitalize()}** ({_fd(ini)} al {_fd(fin)}):\n\n- Ventas: **{money(v)}**\n- Abonos recibidos: **{money(a_)}**\n"
                f"- Entró en efectivo/SINPE (contado + abonos): **{money(cont + a_)}**\n- Compras: {money(c_)}\n- Gastos: {money(g_)}\n"
                f"- Queda (entró − compras − gastos): **{money(cont + a_ - c_ - g_)}**", None, "Reportes")
    if tiene("que debo hacer", "que hago hoy", "que tengo que hacer", "que tengo pendiente", "pendientes de hoy", "agenda", "tareas de hoy", "que me falta hacer"):
        sin = [r for r in filas if r["saldo"] > 0.005 and r["abonado_q"] <= 0]
        ped = q1("SELECT COUNT(*) n FROM pedidos WHERE estado NOT IN ('Entregado','Cancelado')")["n"]
        ago = q1("SELECT COUNT(*) n FROM productos WHERE stock<=0")["n"]
        sc = q1("SELECT COUNT(*) n FROM productos WHERE COALESCE(costo,0)<=0")["n"]
        lineas = [f"- Cobrar a **{len(sin)}** clienta(s) que aún no abonan esta quincena (debes **{money(sum(r['saldo'] for r in sin))}**).",
                  f"- Revisar **{ped}** pedido(s) pendiente(s).", f"- **{ago}** producto(s) agotado(s) por reponer.",
                  f"- **{sc}** producto(s) sin costo (ponles el costo para que la ganancia sea real)."]
        return "**Tu lista para hoy:**\n\n" + "\n".join(lineas), None, "Cobros"
    if tiene("a quien le toca pagar", "quien le toca pagar", "a quien le toca", "quien toca cobrar", "a quien cobro", "a quien debo cobrar", "a quien le debo cobrar"):
        return _responder_uno("quienes no han pagado esta quincena")

    # —— más preguntas específicas
    if tiene("gasto", "gastos", "gaste") and tiene("por categoria", "categorias", "por tipo", "en que gasto", "mayor gasto", "gasto mayor", "gasto mas grande"):
        ini, fin, et = _periodo(t, hoy)
        if et == "este mes" and not re.search(r"\b(este|mes)\b", t):
            ini, fin, et = date(2000, 1, 1), hoy, "todo el tiempo"
        rows = q("SELECT COALESCE(NULLIF(categoria,''),'Sin categoría') c, SUM(monto) t, COUNT(*) n FROM gastos WHERE date(fecha) BETWEEN ? AND ? GROUP BY c ORDER BY t DESC",
                 (ini.isoformat(), fin.isoformat()))
        return ((f"Gastos por categoría en **{et}** (total **{money(sum(r['t'] for r in rows))}**):",
                 [{"Categoría": r["c"], "Total": money(r["t"]), "Registros": r["n"]} for r in rows], "Gastos")
                if rows else (f"No hay gastos registrados en **{et}**.", None, "Gastos"))
    if tiene("pedido mas grande", "pedido mayor", "pedido mas caro", "venta mas grande", "mayor pedido", "mayor venta"):
        r = q1("SELECT p.id, p.fecha, p.total, p.forma_pago, c.nombre FROM pedidos p LEFT JOIN clientes c ON c.id=p.cliente_id "
               "WHERE p.estado<>'Cancelado' ORDER BY p.total DESC LIMIT 1")
        return ((f"El pedido más grande es el **#{r['id']}** del {fecha_corta(r['fecha'])}: **{money(r['total'])}** ({r['forma_pago']}"
                 + (f", {r['nombre']}" if r["nombre"] else "") + ").", None, "Pedidos") if r else ("Todavía no hay pedidos.", None, "Pedidos"))
    if tiene("pedidos del catalogo", "pedidos que hicieron las clientas", "pedidos de las clientas", "pedidos desde el catalogo", "pedidos desde el portal", "pedidos por el catalogo"):
        rows = q("SELECT p.id, p.fecha, p.estado, p.forma_pago, p.total, c.nombre FROM pedidos p LEFT JOIN clientes c ON c.id=p.cliente_id "
                 "WHERE p.nota LIKE 'Desde el catálogo%' ORDER BY p.id DESC LIMIT 40")
        return ((f"**{len(rows)} pedido(s)** hechos por las clientas desde el catálogo (los últimos 40):",
                 [{"#": r["id"], "Fecha": fecha_corta(r["fecha"]), "Cliente": r["nombre"] or "", "Estado": r["estado"], "Pago": r["forma_pago"], "Total": money(r["total"])} for r in rows], "Pedidos")
                if rows else ("Todavía ninguna clienta ha hecho un pedido desde el catálogo.", None, "Pedidos"))
    if tiene("a quien le compro mas", "a quien le compro", "proveedor principal", "mejor proveedor", "proveedor mas caro", "mayor proveedor"):
        return _responder_uno("proveedores")
    if tiene("ganancia", "margen", "utilidad") and tiene(" de ", " del ", " por ") and not tiene("mes", "semana", "hoy", "ayer", "quincena", "ano"):
        toks_m = [w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in PALABRAS_VACIAS and w not in ACCIONES and w not in {"ganancia", "margen", "utilidad", "dejan", "deja", "cada", "oye", "favor", "porfa", "por"}]
        hall = []
        if toks_m:
            for pr_ in q("SELECT nombre, categoria, precio, costo, stock FROM productos"):
                nn_ = _norm(f"{pr_['nombre']} {pr_['categoria'] or ''}")
                if all(_raiz(w) in nn_ for w in toks_m):
                    hall.append(pr_)
        if hall:
            return (f"Ganancia por unidad de **{len(hall)}** producto(s) que coinciden (precio − costo; sin costo no se puede calcular):",
                    [{"Producto": x["nombre"], "Precio": money(x["precio"]), "Costo": money(x["costo"]) if x["costo"] else "sin costo",
                      "Ganancia": money(x["precio"] - x["costo"]) if x["costo"] else "—", "Stock": x["stock"]} for x in hall[:40]], "Inventario")

    # —— comparaciones ("compara las ventas con el mes pasado", "vendí más que el mes pasado")
    if tiene("compar", "versus", " vs ", "mejor que", "peor que", "mas que el mes", "menos que el mes", "diferencia con", "subio", "bajo respecto", "crecio", "cayo"):
        base = re.sub(r"\b(con|contra|que|vs|versus|y|respecto a|respecto de)\s+(el|la)\s+(mes|semana|quincena)\s+(pasad[oa]|anterior)\b", " ", t)
        ini, fin, et = _periodo(base, hoy)
        ini2, fin2 = _periodo_previo(ini, fin)
        def tot(a, b):
            return {"Ventas": ventas_rango(a, b), "Abonos": abonos_rango(a, b), "Compras": compras_rango(a, b), "Gastos": gastos_rango(a, b)}
        x, y = tot(ini, fin), tot(ini2, fin2)
        return (f"Comparación de **{et}** ({_fd(ini)} al {_fd(fin)}) contra el periodo anterior ({_fd(ini2)} al {_fd(fin2)}):",
                [{"Concepto": k, "Ahora": money(x[k]), "Antes": money(y[k]), "Cambio": _var(x[k], y[k])} for k in x], "Reportes")

    # —— rankings con número ("los 5 clientes que más deben", "top 10 productos más caros")
    if tiene("mas caro", "mas caros", "mas cara", "mas baratos", "mas barato", "mas barata", "mayor precio", "menor precio"):
        barato = tiene("barat", "menor precio")
        rows = q(f"SELECT nombre, precio, stock FROM productos ORDER BY precio {'ASC' if barato else 'DESC'} LIMIT ?", (n_top or 10,))
        return (f"Los productos más {'baratos' if barato else 'caros'}:", [{"Producto": r["nombre"], "Precio": money(r["precio"]), "Stock": r["stock"]} for r in rows], "Inventario")
    if tiene("mas stock", "mayor stock", "mas unidades", "mas existencia", "mas inventario"):
        rows = q("SELECT nombre, stock, precio FROM productos ORDER BY stock DESC LIMIT ?", (n_top or 10,))
        return "Los productos con más stock:", [{"Producto": r["nombre"], "Stock": r["stock"], "Precio": money(r["precio"])} for r in rows], "Inventario"
    if tiene("mas ganancia", "mayor ganancia", "mayor margen", "mas margen", "mas rentable", "mas rentables", "mejor margen"):
        rows = q("SELECT nombre, precio, costo, precio-costo AS g, stock FROM productos WHERE costo>0 ORDER BY g DESC LIMIT ?", (n_top or 10,))
        return ("Los productos que más ganancia dejan por unidad (solo los que tienen costo):",
                [{"Producto": r["nombre"], "Precio": money(r["precio"]), "Costo": money(r["costo"]), "Ganancia": money(r["g"]), "Stock": r["stock"]} for r in rows], "Inventario")
    if tiene("ocultos", "oculto", "no visibles", "no se ven", "fuera del catalogo", "no estan en el catalogo"):
        rows = q("SELECT nombre, precio, stock FROM productos WHERE visible=0 ORDER BY nombre COLLATE NOCASE")
        return ((f"**{len(rows)} producto(s)** están ocultos del catálogo:", [{"Producto": r["nombre"], "Precio": money(r["precio"]), "Stock": r["stock"]} for r in rows[:80]], "Inventario")
                if rows else ("Todos los productos están visibles en el catálogo.", None, "Inventario"))
    if tiene("sin foto", "sin fotos", "sin imagen", "sin imagenes", "no tienen foto", "no tienen fotos", "falta foto", "faltan fotos"):
        rows = q("SELECT nombre, stock FROM productos p WHERE imagen IS NULL AND NOT EXISTS (SELECT 1 FROM producto_imagenes i WHERE i.producto_id=p.id) "
                 "ORDER BY nombre COLLATE NOCASE")
        return ((f"**{len(rows)} producto(s)** no tienen foto (muestro hasta 80):", [{"Producto": r["nombre"], "Stock": r["stock"]} for r in rows[:80]], "Inventario")
                if rows else ("Todos los productos tienen al menos una foto. 📸", None, "Inventario"))
    if tiene("sin categoria", "sin clasificar"):
        rows = q("SELECT nombre, precio FROM productos WHERE COALESCE(categoria,'')='' ORDER BY nombre COLLATE NOCASE")
        return ((f"**{len(rows)} producto(s)** no tienen categoría:", [{"Producto": r["nombre"], "Precio": money(r["precio"])} for r in rows[:80]], "Inventario")
                if rows else ("Todos los productos tienen categoría.", None, "Inventario"))
    if tiene("sin vender", "no se han vendido", "no se ha vendido", "no se venden", "nunca se han vendido", "sin ventas", "no han salido", "sin movimiento"):
        rows = q("SELECT nombre, stock, precio FROM productos p WHERE stock>0 AND NOT EXISTS (SELECT 1 FROM pedido_items i JOIN pedidos pe ON pe.id=i.pedido_id "
                 "WHERE i.producto_id=p.id AND pe.estado='Entregado') ORDER BY stock DESC")
        return ((f"**{len(rows)} producto(s)** con stock que nunca se han vendido (en pedidos entregados):", [{"Producto": r["nombre"], "Stock": r["stock"], "Precio": money(r["precio"])} for r in rows[:80]], "Inventario")
                if rows else ("Todos los productos con stock ya se han vendido al menos una vez.", None, "Inventario"))
    if tiene("sin telefono", "sin numero", "no tienen telefono", "sin whatsapp"):
        rows = [r for r in filas if not tel_normal(r["telefono"])]
        return ((f"**{len(rows)} cliente(s)** no tienen teléfono:", [{"Cliente": r["nombre"], "Debe": money(r["saldo"])} for r in rows[:80]], "Clientes")
                if rows else ("Todos los clientes tienen teléfono registrado.", None, "Clientes"))
    if tiene("clientes nuevos", "nuevos clientes", "clientes que se agregaron", "clientes registrados") and not tiene("cuantos"):
        ini, fin, et = _periodo(t, hoy)
        rows = q("SELECT nombre, telefono, creado FROM clientes WHERE date(creado) BETWEEN ? AND ? ORDER BY creado DESC", (ini.isoformat(), fin.isoformat()))
        return ((f"**{len(rows)} cliente(s)** nuevos en **{et}**:", [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or "", "Creado": fecha_corta(r["creado"])} for r in rows[:80]], "Clientes")
                if rows else (f"No se registraron clientes nuevos en **{et}**.", None, "Clientes"))
    if tiene("sin pedidos", "nunca han comprado", "no han comprado", "no han pedido", "nunca han pedido", "sin compras") and tiene("clientes"):
        rows = q("SELECT c.nombre, c.telefono FROM clientes c WHERE NOT EXISTS (SELECT 1 FROM pedidos p WHERE p.cliente_id=c.id AND p.estado<>'Cancelado') "
                 "ORDER BY c.nombre COLLATE NOCASE")
        return (f"**{len(rows)} cliente(s)** no tienen ningún pedido registrado (algunos solo traen su saldo inicial importado):",
                [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or ""} for r in rows[:80]], "Clientes")
    if (tiene("quienes abonaron", "quienes abonos", "quien abonos", "quienes abonado", "quien abono", "quienes me pagaron", "quienes pagaron", "quien pago", "quienes han abonado", "quienes han pagado") ) and not tiene("quincena"):
        ini, fin, et = _periodo(t, hoy)
        rows = q("SELECT c.nombre, SUM(m.monto) t, COUNT(*) n FROM movimientos_credito m JOIN clientes c ON c.id=m.cliente_id "
                 "WHERE m.tipo='ABONO' AND m.monto>0 AND date(m.fecha) BETWEEN ? AND ? GROUP BY c.id ORDER BY t DESC", (ini.isoformat(), fin.isoformat()))
        return ((f"**{len(rows)} cliente(s)** abonaron en **{et}**, por **{money(sum(r['t'] for r in rows))}**:", [{"Cliente": r["nombre"], "Abonó": money(r["t"]), "Veces": r["n"]} for r in rows[:80]], "Abonos")
                if rows else (f"Nadie abonó en **{et}**.", None, "Abonos"))
    if tiene("promedio") and tiene("abono", "abonos"):
        r = q1("SELECT COUNT(*) n, COALESCE(AVG(monto),0) a FROM movimientos_credito WHERE tipo='ABONO' AND monto>0")
        return f"Se han registrado **{r['n']}** abonos; el abono promedio es **{money(r['a'])}**.", None, "Abonos"
    if tiene("promedio") and tiene("deuda", "saldo", "debe", "deben"):
        return f"La deuda promedio entre los **{len(con_saldo)}** clientes que deben es **{money(sum(r['saldo'] for r in con_saldo) / len(con_saldo)) if con_saldo else money(0)}**.", None, "Cobros"
    if tiene("promedio de cuota", "cuota media"):
        r = q1("SELECT COUNT(*) n, COALESCE(AVG(cuota_quincenal),0) a FROM clientes WHERE cuota_quincenal>0")
        return (f"La cuota quincenal promedio es **{money(r['a'])}** (entre las **{r['n']}** clientas que tienen cuota definida)."
                if r["n"] else "Ninguna clienta tiene cuota quincenal definida todavía."), None, "Clientes"
    if tiene("precio promedio", "promedio de precio", "precio medio"):
        r = q1("SELECT COALESCE(AVG(precio),0) a, MIN(precio) mn, MAX(precio) mx FROM productos")
        return f"El precio promedio de tus productos es **{money(r['a'])}** (el más barato {money(r['mn'])}, el más caro {money(r['mx'])}).", None, "Inventario"

    # —— ganancia, caja, mejores clientes, inactivos, métodos de pago, categorías, cortes…
    if tiene("ganancia", "utilidad", "gane", "ganado", "ganamos", "margen", "rentab", "gano"):
        ini, fin, et = _periodo(t, hoy)
        ventas = ventas_rango(ini, fin)
        costo = sum(r["cantidad"] * r["costo"] for r in _items_vendidos(ini, fin))
        gastos = gastos_rango(ini, fin)
        return (f"**Ganancia estimada de {et}** ({_fd(ini)} al {_fd(fin)}):\n\n- Ventas: {money(ventas)}\n"
                f"- Costo de lo vendido (pedidos entregados): {money(costo)}\n- **Ganancia bruta: {money(ventas - costo)}**\n"
                f"- Gastos: {money(gastos)}\n- **Ganancia después de gastos: {money(ventas - costo - gastos)}**\n\n"
                "_Es una estimación: usa el costo actual de cada producto y los productos sin costo cuentan como ₡0._", None, "Reportes")
    if tiene("flujo de caja", "caja", "dinero en mano", "efectivo recibido", "cuanto entro", "cuanto entra"):
        ini, fin, et = _periodo(t, hoy)
        cont = _suma("SELECT SUM(total) FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ?", ini, fin)
        ab = abonos_rango(ini, fin)
        comp, gas = compras_rango(ini, fin), gastos_rango(ini, fin)
        return (f"**Flujo de caja de {et}:**\n\n- Entró: ventas de contado {money(cont)} + abonos {money(ab)} = **{money(cont + ab)}**\n"
                f"- Salió: compras {money(comp)} + gastos {money(gas)} = **{money(comp + gas)}**\n"
                f"- **Saldo del periodo: {money(cont + ab - comp - gas)}**", None, "Reportes")
    if tiene("mejores clientes", "mejor cliente", "quien compra mas", "quienes compran mas", "clientes que mas compran", "que mas compra"):
        ini, fin, et = _periodo(t, hoy) if re.search(r"hoy|ayer|semana|quincena|mes|ano|enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre", t) else (date(hoy.year, 1, 1), hoy, f"el {hoy.year}")
        rows = q("SELECT c.nombre, SUM(x.t) AS total FROM (SELECT cliente_id, monto AS t FROM movimientos_credito WHERE tipo='CARGO' "
                 "AND descripcion NOT LIKE 'Saldo inicial%' AND date(fecha) BETWEEN ?1 AND ?2 UNION ALL SELECT cliente_id, total FROM ventas_contado "
                 "WHERE cliente_id IS NOT NULL AND date(fecha) BETWEEN ?1 AND ?2) x JOIN clientes c ON c.id=x.cliente_id "
                 "GROUP BY c.id ORDER BY total DESC LIMIT 10", (ini.isoformat(), fin.isoformat()))
        if not rows:
            return f"No hay compras de clientes registradas en **{et}**.", None, "Clientes"
        return f"Los clientes que más compraron en **{et}**:", [{"Cliente": r["nombre"], "Compró": money(r["total"])} for r in rows], "Clientes"
    m_ina = re.search(r"(\d{1,3})\s*dias", t)
    if tiene("sin abonar", "no abonan", "no abona", "hace cuanto no", "inactivos", "atrasados", "morosos", "mas atrasados", "sin pagar hace", "no pagan") or (m_ina and tiene("sin abonar", "sin pagar", "no ha")):
        dias = int(m_ina.group(1)) if m_ina else 30
        lim = hoy.toordinal() - dias
        atras = [r for r in con_saldo if not r["ultimo_abono"] or date.fromisoformat(r["ultimo_abono"][:10]).toordinal() < lim]
        atras.sort(key=lambda r: (r["ultimo_abono"] or "0000"))
        if not atras:
            return f"Todos los clientes con deuda abonaron en los últimos {dias} días. 🎉", None, "Cobros"
        return (f"**{len(atras)} cliente(s)** con deuda llevan más de {dias} días sin abonar (o nunca han abonado), por **{money(sum(r['saldo'] for r in atras))}**:",
                [{"Cliente": r["nombre"], "Teléfono": r["telefono"] or "", "Debe": money(r["saldo"]),
                  "Último abono": fecha_corta(r["ultimo_abono"]) if r["ultimo_abono"] else "Nunca"} for r in atras[:40]], "Cobros")
    if tiene("metodo de pago", "metodos de pago", "sinpe", "efectivo", "tarjeta", "transferencia") and tiene("cuanto", "cuantos", "metodo", "por"):
        ini, fin, et = _periodo(t, hoy)
        ab = q("SELECT metodo, SUM(monto) t, COUNT(*) n FROM pagos WHERE date(fecha) BETWEEN ? AND ? GROUP BY metodo ORDER BY t DESC", (ini.isoformat(), fin.isoformat()))
        co = q("SELECT metodo, SUM(total) t, COUNT(*) n FROM ventas_contado WHERE date(fecha) BETWEEN ? AND ? GROUP BY metodo ORDER BY t DESC", (ini.isoformat(), fin.isoformat()))
        filas_m = [{"Origen": "Abonos", "Método": r["metodo"], "Total": money(r["t"]), "Veces": r["n"]} for r in ab] + \
                  [{"Origen": "Ventas de contado", "Método": r["metodo"], "Total": money(r["t"]), "Veces": r["n"]} for r in co]
        return (f"Dinero recibido por método de pago en **{et}**:", filas_m, "Reportes") if filas_m else (f"No hay pagos registrados en **{et}**.", None, "Reportes")
    if tiene("por categoria", "cada categoria", "categorias"):
        rows = q("SELECT COALESCE(NULLIF(categoria,''),'Sin categoría') c, COUNT(*) n, SUM(stock) u, SUM(precio*stock) v FROM productos GROUP BY c ORDER BY n DESC")
        return "Inventario por categoría:", [{"Categoría": r["c"], "Productos": r["n"], "Unidades": r["u"], "Valor a precio de venta": money(r["v"])} for r in rows], "Inventario"
    if tiene("cobrar") and tiene("quincena", "hoy", "semana", "faltan", "a quien", "a quienes", "quien", "quienes", "cuanto") and not _clientes_en_texto(t, filas):
        pend = [r for r in con_saldo if r["abonado_q"] <= 0]
        if not pend:
            return "No hay nada pendiente de cobro: todos los que deben ya abonaron esta quincena. 🎉", None, "Cobros"
        cuotas = sum(min(r["cuota_quincenal"], r["saldo"]) for r in pend)
        return (f"Por cobrar en esta quincena ({_fd(ini_q)} al {_fd(fin_q)}): **{len(pend)}** cliente(s) sin abonar. "
                f"Las cuotas pactadas suman **{money(cuotas)}** y su saldo total es **{money(sum(r['saldo'] for r in pend))}**:",
                _tabla_clientes(pend[:40]), "Cobros")
    if tiene("cuota") and tiene("cobrar", "cobrarle", "esperar", "total", "pendientes") and not _clientes_en_texto(t, filas):
        pend = [r for r in con_saldo if r["abonado_q"] <= 0]
        cuotas = sum(min(r["cuota_quincenal"], r["saldo"]) for r in pend)
        return (f"Esta quincena ({_fd(ini_q)} al {_fd(fin_q)}) faltan por cobrar **{money(cuotas)}** en cuotas de **{len(pend)}** cliente(s) que aún no han abonado.", None, "Cobros")
    if tiene("proximo corte", "siguiente corte", "cuando es el corte", "cuando toca cobrar", "cuando cobro", "que quincena", "en que quincena", "dias para el corte", "cuando es la quincena"):
        nc = _proximo_corte(hoy)
        return (f"Hoy es {_fd(hoy)}, estamos en la **quincena {quincena(hoy)[2]}** ({_fd(ini_q)} al {_fd(fin_q)}). "
                f"El próximo corte es el **{_fd(nc)}** (en {(nc - hoy).days} día(s)). Los cortes son los días {cortes()[0]} y {cortes()[1]}.", None, "Cobros")
    if tiene("estado de los pedidos", "pedidos por estado", "cuantos pedidos"):
        rows = q("SELECT estado, COUNT(*) n, SUM(total) t FROM pedidos GROUP BY estado ORDER BY n DESC")
        return "Pedidos por estado:", [{"Estado": r["estado"], "Cantidad": r["n"], "Total": money(r["t"])} for r in rows], "Pedidos"
    if tiene("ticket promedio", "venta promedio", "promedio de venta", "promedio por pedido"):
        ini, fin, et = _periodo(t, hoy)
        r = q1("SELECT COUNT(*) n, COALESCE(AVG(total),0) a FROM pedidos WHERE estado='Entregado' AND date(COALESCE(fecha_entrega,fecha)) BETWEEN ? AND ?", (ini.isoformat(), fin.isoformat()))
        return f"En **{et}** se entregaron **{r['n']}** pedido(s); el promedio por pedido es **{money(r['a'])}**.", None, "Pedidos"
    if tiene("ultimo pedido", "ultima venta", "ultimo abono", "ultima compra", "ultimo gasto", "ultimos abonos", "ultimos pedidos") and not _clientes_en_texto(t, filas):
        if tiene("abono"):
            d = herr_movimientos({"desde": "2000-01-01", "hasta": hoy.isoformat(), "tipo": "ABONO", "limite": 5})
            return "Los últimos abonos:", [{"Fecha": m["fecha"], "Cliente": m["cliente"], "Monto": money(m["monto"])} for m in d["movimientos"]], "Abonos"
        if tiene("compra"):
            d = herr_registros({"tabla": "compras", "desde": "2000-01-01", "hasta": hoy.isoformat(), "limite": 5})
            return "Las últimas compras:", [{"Fecha": r["fecha"][:10], "Proveedor": r["proveedor"], "Monto": money(r["monto"])} for r in d["registros"]], "Compras"
        if tiene("gasto"):
            d = herr_registros({"tabla": "gastos", "desde": "2000-01-01", "hasta": hoy.isoformat(), "limite": 5})
            return "Los últimos gastos:", [{"Fecha": r["fecha"][:10], "Categoría": r["categoria"], "Monto": money(r["monto"])} for r in d["registros"]], "Gastos"
        d = herr_pedidos({"limite": 5})
        return "Los últimos pedidos:", [{"#": x["pedido"], "Fecha": x["fecha"], "Cliente": x["cliente"], "Estado": x["estado"], "Total": money(x["total"])} for x in d["pedidos"]], "Pedidos"
    # unidades vendidas de un producto en particular
    if tiene("vendi", "vendimos", "vendido", "vendidas", "vendidos", "salido") and not tiene("mas vendido"):
        toks_v = [w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 4 and w not in PALABRAS_VACIAS and w not in
                  {"vendi", "vendimos", "vendido", "vendidas", "vendidos", "cuantas", "cuantos", "salido", "este", "esta", "mes", "ayer", "semana", "hoy", "pasado", "pasada", "quincena", "mio", "mias", "tengo", "hemos"}
                  and w not in MESES_ES]
        if toks_v:
            ini, fin, et = _periodo(t, hoy)
            if not re.search(r"\b(hoy|ayer|semana|quincena|mes|ano|dias|\d{1,2}/\d{1,2})\b", t) and not any(m_ in t for m_ in MESES_ES):
                ini, fin, et = date(2000, 1, 1), hoy, "todo el tiempo"
            its = _items_vendidos(ini, fin, [w[:-1] if w.endswith("s") and len(w) > 4 else w for w in toks_v])
            if its:
                return (f"En **{et}** se vendieron **{sum(r['cantidad'] for r in its)} unidad(es)** que coinciden con «{' '.join(toks_v)}», "
                        f"por **{money(sum(r['cantidad'] * r['precio'] for r in its))}**.", None, "Pedidos")
            return f"No encontré ventas de «{' '.join(toks_v)}» en **{et}** (solo cuento pedidos entregados).", None, "Pedidos"

    m_monto = re.search(r"(mas de|mas que|mayor a|mayores a|mayor que|superior a|menos de|menor a|menores a|menor que)\s*₡?\s*([\d.,]+)", t)
    if m_monto and tiene("debe", "deben", "saldo", "deuda", "adeuda"):
        n_ = numero(m_monto.group(2).rstrip(".,"))
        if n_ is not None:
            menos = m_monto.group(1).startswith("men")
            sel = [r for r in con_saldo if (r["saldo"] < n_ if menos else r["saldo"] > n_)]
            return (f"**{len(sel)} cliente(s)** deben {'menos' if menos else 'más'} de {money(n_)}, en total **{money(sum(r['saldo'] for r in sel))}**:",
                    _tabla_clientes(sel[:60]) or None, "Cobros")
    if tiene("a quien le vendi", "a quienes les vendi", "quien compro", "quienes compraron", "quien me compro", "quienes me compraron"):
        ini, fin, et = _periodo(t, hoy)
        rows = q("SELECT c.nombre, SUM(x.t) AS total, COUNT(*) AS n FROM (SELECT cliente_id, monto AS t FROM movimientos_credito WHERE tipo='CARGO' "
                 "AND descripcion NOT LIKE 'Saldo inicial%' AND date(fecha) BETWEEN ?1 AND ?2 UNION ALL SELECT cliente_id, total FROM ventas_contado "
                 "WHERE cliente_id IS NOT NULL AND date(fecha) BETWEEN ?1 AND ?2) x JOIN clientes c ON c.id=x.cliente_id GROUP BY c.id ORDER BY total DESC",
                 (ini.isoformat(), fin.isoformat()))
        return ((f"En **{et}** le vendiste a **{len(rows)} cliente(s)**, por **{money(sum(r['total'] for r in rows))}**:",
                 [{"Cliente": r["nombre"], "Compró": money(r["total"]), "Veces": r["n"]} for r in rows[:60]], "Clientes")
                if rows else (f"No hay ventas a clientes registrados en **{et}**.", None, "Pedidos"))
    # —— ventas, abonos, compras, gastos por periodo
    if tiene("mas vendido", "mas vendidos", "mejor producto", "producto estrella", "mas popular", "que mas se vende", "mas se vendio", "top de productos", "mejor vendido"):
        ini, fin, et = _periodo(t, hoy)
        d = herr_top_productos({"desde": ini.isoformat(), "hasta": fin.isoformat(), "limite": 10})
        if not d["mas_vendidos"]:
            return f"No hay pedidos entregados en **{et}** para armar el ranking.", None, "Reportes"
        return (f"Productos más vendidos de **{et}**:",
                [{"Producto": r["producto"], "Unidades": r["unidades"], "Total": money(r["total"])} for r in d["mas_vendidos"]], "Reportes")
    if tiene("vendi", "vendimos", "ventas", "vendio", "ingresos", "facturado", "facture"):
        ini, fin, et = _periodo(t, hoy)
        d = herr_totales({"desde": ini.isoformat(), "hasta": fin.isoformat()})
        total = d["ventas_a_credito"] + d["ventas_de_contado"]
        return (f"Ventas de **{et}** ({_fd(ini)} al {_fd(fin)}): **{money(total)}**\n\n"
                f"- A crédito: {money(d['ventas_a_credito'])}\n- De contado: {money(d['ventas_de_contado'])}\n"
                f"- Abonos recibidos en ese periodo: {money(d['abonos_recibidos'])}", None, "Reportes")
    if tiene("abono", "abonos", "cobre", "cobramos", "pagos recibidos", "me pagaron", "recibi"):
        ini, fin, et = _periodo(t, hoy)
        d = herr_movimientos({"desde": ini.isoformat(), "hasta": fin.isoformat(), "tipo": "ABONO", "limite": 30})
        tot = abonos_rango(ini, fin)
        if not d["movimientos"]:
            return f"No hay abonos registrados en **{et}**.", None, "Abonos"
        return (f"Abonos de **{et}**: **{money(tot)}** en total. Los más recientes:",
                [{"Fecha": m["fecha"][:10], "Cliente": m["cliente"], "Monto": money(m["monto"]), "Detalle": m["detalle"]}
                 for m in d["movimientos"]], "Abonos")
    if tiene("gasto", "gastos", "gaste", "gastamos", "gastado"):
        libres = _tokens_libres(t)
        explicito = bool(re.search(r"hoy|ayer|semana|quincena|mes |mes$|ano|ultimos|" + "|".join(MESES_ES), t))
        ini, fin, et = _periodo(t, hoy) if (explicito or not libres) else (date(2000, 1, 1), hoy, "todo el tiempo")
        rows = q("SELECT fecha, categoria, descripcion, monto, metodo FROM gastos WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha DESC",
                 (ini.isoformat(), fin.isoformat()))
        if libres:
            rows = [r for r in rows if all(_raiz(w) in _norm(f"{r['categoria']} {r['descripcion']}") for w in libres)]
        tot = sum(r["monto"] for r in rows)
        if not rows:
            return f"No encontré gastos{' de «' + ' '.join(libres) + '»' if libres else ''} en **{et}**.", None, "Gastos"
        if not libres:
            d = herr_totales({"desde": ini.isoformat(), "hasta": fin.isoformat()})
            cats = [{"Categoría": k, "Total": money(v)} for k, v in sorted(d["gastos_por_categoria"].items(), key=lambda x: -x[1])]
            return f"Gastos de **{et}**: **{money(d['gastos'])}**.", cats or None, "Gastos"
        return (f"Gastos de «{' '.join(libres)}» en **{et}**: **{money(tot)}** ({len(rows)} registro(s)).",
                [{"Fecha": r["fecha"][:10], "Categoría": r["categoria"], "Descripción": r["descripcion"], "Monto": money(r["monto"])} for r in rows[:40]], "Gastos")
    if tiene("compra", "compras", "compre", "compramos", "proveedor", "comprado") and not (
            tiene("ha comprado", "me ha comprado", "ha pedido", "cuanto compro", "me compro") and _clientes_en_texto(t, filas)):
        libres = _tokens_libres(t)
        explicito = bool(re.search(r"hoy|ayer|semana|quincena|mes |mes$|ano|ultimos|" + "|".join(MESES_ES), t))
        ini, fin, et = _periodo(t, hoy) if (explicito or not libres) else (date(2000, 1, 1), hoy, "todo el tiempo")
        rows = q("SELECT fecha, proveedor, descripcion, monto FROM compras WHERE date(fecha) BETWEEN ? AND ? ORDER BY fecha DESC",
                 (ini.isoformat(), fin.isoformat()))
        if libres:
            rows = [r for r in rows if all(_raiz(w) in _norm(f"{r['proveedor']} {r['descripcion']}") for w in libres)]
        if not rows:
            return f"No encontré compras{' de «' + ' '.join(libres) + '»' if libres else ''} en **{et}**.", None, "Compras"
        return (f"Compras{' de «' + ' '.join(libres) + '»' if libres else ''} en **{et}**: **{money(sum(r['monto'] for r in rows))}** ({len(rows)} registro(s)).",
                [{"Fecha": r["fecha"][:10], "Proveedor": r["proveedor"], "Descripción": r["descripcion"], "Monto": money(r["monto"])} for r in rows[:40]], "Compras")
    if tiene("resumen", "como va el negocio", "como vamos", "como estamos", "balance"):
        d = herr_resumen({})
        m, a = d["mes_actual"], d["mes_anterior"]
        return (f"**Resumen de hoy ({_fd(hoy)}):**\n\n"
                f"- Te deben **{money(d['total_por_cobrar'])}** ({d['clientes_con_deuda']} de {d['clientes_total']} clientes); "
                f"{d['clientes_con_deuda_que_no_han_abonado_esta_quincena']} no han abonado esta quincena.\n"
                f"- **Este mes:** ventas {money(m['ventas'])} · abonos {money(m['abonos'])} · compras {money(m['compras'])} · gastos {money(m['gastos'])}\n"
                f"- **Mes pasado:** ventas {money(a['ventas'])} · abonos {money(a['abonos'])} · compras {money(a['compras'])} · gastos {money(a['gastos'])}\n"
                f"- Inventario: {d['productos']} productos, {d['productos_agotados']} agotados.\n"
                f"- Pedidos pendientes: {d['pedidos_pendientes']}.", None, "Inicio")

    # —— inventario
    if tiene("agotado", "agotados", "sin stock", "se acabaron", "se acabo"):
        d = herr_productos({"solo_agotados": True, "limite": 60})
        return (f"Hay **{len(d['productos'])} producto(s) agotados**:" if d["productos"] else "No hay productos agotados.",
                [{"Producto": r["nombre"], "Precio": money(r["precio"])} for r in d["productos"]] or None, "Inventario")
    if tiene("poco stock", "stock bajo", "por agotarse", "quedan pocos", "poca existencia", "bajo stock"):
        d = herr_productos({"stock_maximo": 2, "limite": 60})
        pocos = [r for r in d["productos"] if r["stock"] > 0]
        return (f"**{len(pocos)} producto(s)** con 1 o 2 unidades:" if pocos else "No hay productos con poco stock.",
                [{"Producto": r["nombre"], "Stock": r["stock"], "Precio": money(r["precio"])} for r in pocos] or None, "Inventario")
    if tiene("sin costo", "costo cero", "sin precio de costo"):
        rows = q("SELECT nombre FROM productos WHERE costo<=0 ORDER BY nombre COLLATE NOCASE")
        return (f"**{len(rows)} producto(s)** no tienen costo (su ganancia saldrá inflada). Se lo pones en Inventario → Editar:",
                [{"Producto": r["nombre"]} for r in rows[:60]], "Inventario") if rows else ("Todos los productos tienen costo. ✅", None, None)
    if tiene("cuantos productos", "total de productos", "valor del inventario", "valor de inventario", "inventario total", "cuanto vale el inventario"):
        r = q1("SELECT COUNT(*) n, COALESCE(SUM(stock),0) u, COALESCE(SUM(costo*stock),0) c, COALESCE(SUM(precio*stock),0) v FROM productos")
        return (f"Tienes **{r['n']} productos** con **{r['u']} unidades** en total. Valor del inventario: **{money(r['c'])} a costo** "
                f"y **{money(r['v'])} a precio de venta**.", None, "Inventario")
    if tiene("pedidos pendientes", "pedidos sin entregar", "por entregar", "pedidos abiertos", "pendientes de entrega"):
        d = herr_pedidos({"estado": "Pendiente", "limite": 40})
        return (f"**{len(d['pedidos'])} pedido(s) pendiente(s)**:" if d["pedidos"] else "No hay pedidos pendientes.",
                [{"#": p["pedido"], "Fecha": p["fecha"], "Cliente": p["cliente"], "Total": money(p["total"]),
                  "Artículos": "; ".join(p["articulos"])} for p in d["pedidos"]] or None, "Pedidos")

    rr_ = _bloque_cliente()
    if rr_:
        return rr_

    # —— un producto en particular
    toks = [w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in PALABRAS_VACIAS]
    if toks:
        punt = []
        for pr in q("SELECT id, nombre, categoria, precio, costo, stock FROM productos"):
            nn = _norm(f"{pr['nombre']} {pr['categoria'] or ''}")
            n = sum(1 for w in toks if _raiz(w) in nn)
            if n:
                punt.append((n, pr))
        if punt:
            tope = max(n for n, _ in punt)
            hallados = [pr for n, pr in punt if n == tope]
            if len(hallados) <= 60:
                return (f"Encontré **{len(hallados)} producto(s)**:",
                        [{"Producto": pr["nombre"], "Precio": money(pr["precio"]), "Stock": pr["stock"],
                          "Categoría": pr["categoria"] or "—"} for pr in hallados], "Inventario")

    # —— listados generales ("dame los datos del inventario", "lista de clientes", "todos los pedidos"…)
    if tiene("inventario", "producto", "mercaderia", "articulos", "catalogo", "existencias", "stock"):
        rows = q("SELECT id, nombre, categoria, precio, costo, stock, visible FROM productos ORDER BY nombre COLLATE NOCASE")
        if not rows:
            return "Tu inventario está vacío todavía.", None, "Inventario"
        unidades = sum(r["stock"] for r in rows)
        return (f"**Inventario:** {len(rows)} productos, {unidades} unidades. Valor a costo **{money(sum(r['costo'] * r['stock'] for r in rows))}** "
                f"· a precio de venta **{money(sum(r['precio'] * r['stock'] for r in rows))}**. "
                f"{sum(1 for r in rows if r['stock'] <= 0)} agotados."
                + (f" (Muestro los primeros 100 de {len(rows)}.)" if len(rows) > 100 else "")
                + " Para bajarlo en Excel: Reportes → Exportar a Excel.",
                [{"Producto": r["nombre"], "Categoría": r["categoria"] or "—", "Precio": money(r["precio"]),
                  "Costo": money(r["costo"]), "Stock": r["stock"], "En catálogo": "Sí" if r["visible"] else "No"}
                 for r in rows[:100]], "Inventario")
    if tiene("cliente", "clientes", "deudores"):
        orden = sorted(filas, key=lambda r: -r["saldo"])
        return (f"**Clientes:** {len(filas)} en total; {len(con_saldo)} con deuda por **{money(sum(r['saldo'] for r in con_saldo))}**."
                + (f" (Muestro los primeros 100 de {len(filas)}.)" if len(filas) > 100 else "")
                + " Para bajarlo en Excel: Reportes → Exportar a Excel.", _tabla_clientes(orden[:100]), "Clientes")
    if tiene("pedido", "pedidos", "encargos"):
        d = herr_pedidos({"limite": 40})
        if not d["pedidos"]:
            return "Todavía no hay pedidos registrados.", None, "Pedidos"
        return ("Los pedidos más recientes:", [{"#": x["pedido"], "Fecha": x["fecha"], "Cliente": x["cliente"], "Estado": x["estado"],
                                               "Pago": x["pago"], "Total": money(x["total"]), "Artículos": "; ".join(x["articulos"])}
                                              for x in d["pedidos"]], "Pedidos")
    if tiene("configuracion", "datos del negocio", "datos de la tienda", "whatsapp del negocio", "direccion publica"):
        d = herr_info_negocio({})
        return ("**Datos del negocio:**\n\n" + f"- Nombre: {d['nombre']}\n- WhatsApp: {d['whatsapp_negocio']}\n"
                f"- Dirección pública de la app: {d['direccion_publica_de_la_app']}\n- PIN configurado: {'sí' if d['tiene_pin'] else 'no'}",
                None, "Configuración")
    r = _faq(t) or _manual(t, minimo=4.5, min_palabras=2)
    if r:
        return r[0], None, r[1]
    g_ = _busqueda_general(t)
    if g_:
        return g_[0], g_[1], None
    return ("No encontré eso en la app. Solo puedo responder sobre tus clientes, cobros, ventas, compras, gastos, inventario "
            "y cómo usar la app. Puedes preguntarme, por ejemplo: *¿quién no ha pagado esta quincena?*, "
            "*¿cuánto debe Ana?*, *¿cuánto vendí este mes?*, *¿qué productos están agotados?* o *¿cómo registro un abono?*.", None, None)


EJEMPLOS_CANONICOS = [
    "quién no ha pagado esta quincena", "cuánto me deben en total", "cuánto debe un cliente", "teléfono de un cliente",
    "clientes atrasados sin abonar hace 30 días", "cuánto vendí este mes", "cuánto vendí ayer", "ventas del mes pasado",
    "cuánto gasté este mes", "gastos de transporte", "compras a un proveedor", "abonos de hoy", "quiénes abonaron esta semana",
    "ganancia de este mes", "flujo de caja del mes", "compara este mes con el mes pasado", "productos agotados",
    "productos con poco stock", "cuánto cuesta un producto", "valor del inventario", "productos más vendidos",
    "productos más caros", "mejores clientes", "clientes con saldo a favor", "pedidos pendientes", "últimos pedidos",
    "cuándo es el próximo corte", "cuánto debo cobrar esta quincena", "cuánto recibí por sinpe", "cómo registro un abono",
    "cómo envío el código a un cliente", "cómo importo productos", "cómo exporto a excel", "datos del inventario",
    "datos de los clientes", "cómo va el negocio", "qué sabes hacer"]


def _quitar_periodo(t):
    t = re.sub(r"\b(hoy|ayer|esta semana|la semana pasada|esta quincena|la quincena pasada|este mes|el mes pasado|este ano|"
               r"ultimos? \d+ dias|de |en )(" + "|".join(MESES_ES) + r")?\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# Preguntas sobre la respuesta anterior: «¿qué son esos 19 productos?», «¿de dónde salió ese número?», «¿cuáles son?»
SEGUIMIENTO = [
    (r"agotad", "**Productos agotados:** son los productos de tu Inventario cuyo **stock es 0** (ya no te quedan unidades). "
                "Los de «poco stock» son los que tienen 2 o menos.", lambda: _responder_uno("productos agotados")),
    (r"(stock bajo|poco stock|pocas unidades)", "**Stock bajo:** productos con **2 unidades o menos** (incluye los agotados).",
     lambda: _responder_uno("productos con poco stock")),
    (r"(no han abonado|sin abonar|todavia no han abonado|no abonan|aun no abonan|que deben y todavia)",
     "**Clientas sin abonar:** son las clientas que **tienen saldo pendiente** y **no han hecho ningún abono dentro de la quincena actual** "
     "(del 1 al 15, o del 16 a fin de mes). La suma es lo que esas clientas deben en total, no lo que falta de cuota.",
     lambda: _responder_uno("quienes no han pagado esta quincena")),
    (r"pedido.{0,25}(pendiente|activo)|pendiente.{0,25}pedido",
     "**Pedidos pendientes:** son los pedidos que **no están Entregados ni Cancelados** (estados *Pendiente*, *Pedido a proveedor* o *Recibido*).",
     lambda: _pedidos_activos()),
    (r"(productos con \d+ unidades|\d+ productos)", "**Productos:** todos los que tienes en el Inventario, con su precio y stock.",
     lambda: _responder_uno("inventario")),
    (r"(\d+ clientes? registrad)", "**Clientes registrados:** todas las clientas guardadas en la app.", lambda: _responder_uno("lista de clientes")),
    (r"(sin costo)", "**Productos sin costo:** productos cuyo precio de costo está en ₡0; sin costo no se puede calcular la ganancia real.",
     lambda: _responder_uno("productos sin costo")),
    (r"(saldo a favor)", "**Saldo a favor:** clientas que pagaron de más y tienen crédito a su favor.", lambda: _responder_uno("clientas con saldo a favor")),
    (r"(con deuda|te deben|te debe|deben|debe)", "**Clientas con deuda:** las que tienen **saldo mayor a cero** (cargos menos abonos).",
     lambda: _responder_uno("quien me debe")),
    (r"(ventas|vendiste|vendi)", "**Ventas:** suma de los pedidos **a crédito** (se cuentan al guardarlos) más las ventas **de contado** del periodo; "
                                  "no incluye los saldos iniciales importados ni los abonos.", None),
    (r"(abonos|abonaron|cobrado|cobraste)", "**Abonos:** suma de los pagos que registraste en el periodo (sin las devoluciones).", None),
    (r"(gastos|gastaste|gasto)", "**Gastos:** suma de lo que registraste en la pantalla **Gastos** dentro del periodo.", None),
    (r"(compras|compraste)", "**Compras:** suma de lo que registraste en la pantalla **Compras** dentro del periodo.", None),
    (r"(ganancia|utilidad)", "**Ganancia estimada:** lo vendido menos el costo de lo vendido (usa el costo actual de cada producto) y menos los gastos; los productos sin costo cuentan como ₡0.", None),
]


def _pedidos_activos():
    rows = q("SELECT p.id, p.fecha, p.estado, p.forma_pago, p.total, c.nombre FROM pedidos p LEFT JOIN clientes c ON c.id=p.cliente_id "
             "WHERE p.estado NOT IN ('Entregado','Cancelado') ORDER BY p.id DESC LIMIT 60")
    if not rows:
        return "No hay pedidos pendientes.", None, "Pedidos"
    return (f"**{len(rows)} pedido(s)** pendiente(s) de entregar:",
            [{"#": r["id"], "Fecha": fecha_corta(r["fecha"]), "Cliente": r["nombre"] or "", "Estado": r["estado"], "Pago": r["forma_pago"], "Total": money(r["total"])} for r in rows], "Pedidos")


def _es_seguimiento(t):
    """¿La pregunta se refiere a la respuesta anterior? («¿qué son esos 19 productos?», «¿de dónde salió eso?», «¿cuáles son?»)"""
    palabras = t.split()
    if len(palabras) > 12:
        return False
    if re.search(r"\b(esos|esas|estos|estas|eso|esto|ese|esa|ellos|ellas)\b", t):
        return True
    # sin «eso/esos…» solo cuenta si la pregunta es corta («¿cuáles son?», «¿cómo se calculó?»)
    resto = re.sub(r"\b(cuales|quienes|que|son|de|donde|sale|salio|sacaste|viene|vienen|como|se|calculo|calcula|calculaste|llegaste|a|te|refiere|refieres|el|la|los|las|lo|y|ver|dame|detalle|lista|numero|total|cifra|dato)\b", " ", t)
    if re.search(r"[a-z]{4,}", resto) and not re.search(r"\d+", t):
        return False
    return len(palabras) <= 5 and bool(re.search(
        r"\b(cuales son|quienes son|que son|de donde (sale|salio|sacaste|viene|vienen)|como (se )?calcul\w*|como llegaste|a que se refiere|a que te refieres|"
        r"muestramelos|muestramelas|ensenamelos|ensenamelas|dame (la|el) (lista|detalle)|ver (la lista|el detalle)|detalle)\b", t))


def _guardar_respuesta(texto):
    """Recuerda las últimas respuestas para poder explicarlas si la usuaria pregunta «¿y esos qué son?»."""
    hist = list(st.session_state.get("asis_hist", []))
    st.session_state["asis_hist"] = ([texto] + hist)[:4]


def _responder_seguimiento(pregunta, historial):
    """Si la pregunta se refiere a una respuesta anterior, la explica y muestra el detalle. Devuelve (texto, tabla, pantalla) o None."""
    t = _norm(pregunta)
    if not historial or not _es_seguimiento(t):
        return None
    nums = re.findall(r"\b\d+\b", t)
    ignora = {"esos", "esas", "estos", "estas", "cuales", "quienes", "donde", "salio", "sale", "calcula", "calculo", "llegaste", "refiere", "detalle", "sacaste", "total", "numero", "cifra", "cantidad", "dato", "datos", "cuanto", "cuanta", "cuantos", "cuantas",
              "muestra", "muestrame", "lista", "salio", "viene", "vienen", "sacas"}
    palabras_q = {w for w in re.findall(r"[a-z]{5,}", t) if w not in ignora}
    lineas = [_norm(ln) for texto in historial for ln in re.split(r"\n+", texto) if ln.strip()]  # de la más reciente a la más antigua
    ultima = [_norm(ln) for ln in re.split(r"\n+", historial[0]) if ln.strip()]
    orden = []
    if nums:
        orden += [ln for ln in lineas if any(re.search(rf"\b{n}\b", ln) for n in nums)]
    if palabras_q:
        orden += [ln for ln in lineas if any(w[:5] in ln for w in palabras_q)]
    orden += ultima + lineas
    visto = set()
    for ln in orden:
        if ln in visto:
            continue
        visto.add(ln)
        for rx, expl, fn in SEGUIMIENTO:
            if re.search(rx, ln):
                if fn is None:
                    return expl + " Si quieres el detalle, pregúntame por ejemplo «ver los registros del mes».", None, "Reportes"
                texto, tabla, ir = fn()
                return expl + "\n\n" + texto, tabla, ir
    return None


def _concordar(texto):
    """Quita los «(s)»: «1 cliente(s)» → «1 cliente», «5 cliente(s)» → «5 clientes» (el número manda hasta el siguiente número)."""
    if not texto or ("(" not in texto and "1" not in texto):
        return texto
    n = [None]

    def cambio(m):
        if m.group(1):  # un número
            n[0] = int(m.group(1).replace(",", "").replace(".", "")) if re.fullmatch(r"[\d.,]+", m.group(1)) and len(re.sub(r"\D", "", m.group(1))) < 12 else None
            return m.group(0)
        palabra, suf = m.group(2), m.group(3)
        if n[0] is None:
            return palabra + suf
        return palabra if n[0] == 1 else palabra + suf

    texto = re.sub(r"(?<![\w₡])(\d[\d.,]*)(?!\w)|([A-Za-zÁÉÍÓÚáéíóúñÑ]+)\((s|es)\)", cambio, texto)
    # Con «1», los verbos y adjetivos que siguen también van en singular («1 cliente tiene deuda», «1 producto agotado»)
    sing = {"agotados": "agotado", "agotadas": "agotada", "registrados": "registrado", "registradas": "registrada", "tienen": "tiene", "están": "está",
            "han": "ha", "son": "es", "deben": "debe", "llevan": "lleva", "coinciden": "coincide", "pendientes": "pendiente", "suman": "suma",
            "quedan": "queda", "abonaron": "abonó", "pagaron": "pagó", "recibidos": "recibido", "nuevos": "nuevo", "hechos": "hecho",
            "atrasados": "atrasado", "entregados": "entregado", "visibles": "visible", "ocultos": "oculto", "compraron": "compró",
            "hicieron": "hizo", "existen": "existe", "encontraron": "encontró", "llegaron": "llegó", "dejan": "deja", "restantes": "restante"}
    partes = re.split(r"((?<![\w₡/.,])\*{0,2}\d[\d.,]*\*{0,2}(?![\w/]))", texto)
    for i in range(1, len(partes), 2):
        if re.fullmatch(r"\*{0,2}1\*{0,2}", partes[i]) and i + 1 < len(partes):
            partes[i + 1] = re.sub(r"\b(" + "|".join(sing) + r")\b", lambda m: sing[m.group(1)], partes[i + 1], count=3)
    texto = "".join(partes)
    return re.sub(r"\bLos \*{0,2}1\*{0,2} de ", "El de ", texto)


def responder_local(pregunta, anterior=None):
    r = _responder_local(pregunta, anterior)
    return (_ajustar_quincena(r[0]),) + tuple(r[1:]) if r and isinstance(r[0], str) else r


def _responder_local(pregunta, anterior=None):
    """Responde una pregunta. `anterior`: la pregunta previa de la conversación (para seguimientos como «¿y ayer?»)."""
    pregunta = pregunta.strip()
    tn = _norm(pregunta)
    sg = _responder_seguimiento(pregunta, st.session_state.get("asis_hist"))
    if sg:
        _guardar_respuesta(sg[0])
        return _concordar(sg[0]), sg[1], sg[2]
    # Seguimiento corto: «¿y el mes pasado?», «¿y ayer?», «¿y de Jenny?»
    if anterior and re.match(r"^\s*(y|e|y entonces|entonces|y en|y de|y del)\b", tn) and len(tn.split()) <= 6:
        previa = _norm(anterior)
        resto = re.sub(r"^\s*(y entonces|y en|y de|y del|y|e|entonces)\s+", "", tn)
        hoy = ahora().date()
        if _periodo(resto, hoy)[2] != "este mes" or "este mes" in resto:
            pregunta = _quitar_periodo(previa) + " " + resto
        else:
            filas = list(resumen_clientes(*quincena(hoy)[:2]))
            nuevo = _clientes_en_texto(resto, filas)
            if nuevo:
                pregunta = "cuánto debe " + nuevo[0]["nombre"]
            else:
                pregunta = previa + " " + resto
    # Preguntas dobles: «cuánto vendí y cuánto gasté este mes»
    partes = [x.strip() for x in re.split(r"\s+y\s+(?=cuant|cual|quien|que |como |dame|dime|las |los |el |la )|;|\?\s+(?=\S)", tn) if x and x.strip()]
    if 1 < len(partes) <= 3:
        periodo = ""
        m = re.search(r"(hoy|ayer|esta semana|la semana pasada|esta quincena|este mes|el mes pasado|este ano|del \d+ al \d+ de \w+)\W*$", partes[-1], re.I)
        if m:
            periodo = " " + m.group(1)
        res = []
        for x in partes:
            r = _responder_uno(x if (periodo and re.search(periodo.strip(), x, re.I)) else x + periodo)
            if not r[0].startswith("No encontré eso en la app"):
                res.append(r)
        if len(res) >= 2:
            textos = _concordar("\n\n---\n\n".join(r[0] for r in res))
            _guardar_respuesta(textos)
            tablas = [r[1] for r in res if r[1]]
            return textos, (tablas[0] if len(tablas) == 1 else (tablas or None)), res[0][2]
    texto, tabla, ir = _responder_uno(pregunta)
    texto = _concordar(texto)
    _guardar_respuesta(texto)
    if texto.startswith("No encontré eso en la app"):
        import difflib
        cerca = difflib.get_close_matches(_norm(pregunta), [_norm(e) for e in EJEMPLOS_CANONICOS], n=3, cutoff=0.25)
        orig = {_norm(e): e for e in EJEMPLOS_CANONICOS}
        if cerca:
            texto += "\n\n¿Quisiste decir…?\n" + "\n".join(f"- {orig[c]}" for c in cerca)
    return texto, tabla, ir


def page_asistente():
    titulo("Asistente", "Pregunta lo que quieras sobre tus clientes, cobros, ventas, inventario o cómo usar la app")
    st.session_state.setdefault("asis_msgs", [])
    msgs = st.session_state["asis_msgs"]
    st.caption("Solo consulta: no registra ni cambia nada. Todo se responde dentro de la app, sin enviar tus datos a nadie.")
    pendiente = None
    for i, m in enumerate(msgs):
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("tabla"):
                for tb in (m["tabla"] if isinstance(m["tabla"][0], list) else [m["tabla"]]):
                    st.dataframe(pd.DataFrame(tb), hide_index=True, use_container_width=True)
            if m.get("ir") and m["ir"] in RUTAS and m["ir"] != "Asistente":
                st.button(f"Abrir {m['ir']}", key=f"asis_ir_{i}", on_click=go, args=(m["ir"],))
    pregunta = st.chat_input("Escribe tu pregunta…", max_chars=300) or pendiente
    if pregunta:
        try:
            previas = [m["content"] for m in msgs if m["role"] == "user"]
            texto, tabla, ir = responder_local(pregunta, previas[-1] if previas else None)
        except Exception:  # noqa: BLE001
            texto, tabla, ir = "Ups, no pude consultar eso. Prueba con otra pregunta.", None, None
        msgs.append({"role": "user", "content": pregunta})
        msgs.append({"role": "assistant", "content": texto, "tabla": tabla, "ir": ir})
        del msgs[:-30]
        st.rerun()
    if msgs and st.button("🧹 Limpiar conversación", key="asis_limpiar"):
        st.session_state["asis_msgs"] = []
        st.rerun()


# ═══════════════════════════════════════════════════════════════
# Acceso y arranque
# ═══════════════════════════════════════════════════════════════
RUTAS = {"Inicio": page_inicio, "Clientes": page_clientes, "Pedidos": page_pedidos,
         "Compras": page_compras, "Abonos": page_abonos, "Cobros": page_cobros,
         "Gastos": page_gastos, "Inventario": page_inventario, "Reportes": page_reportes,
         "Asistente": page_asistente, "Configuración": page_config}


def pantalla_acceso():
    st.markdown('<style>section[data-testid="stSidebar"]{display:none}</style>', unsafe_allow_html=True)
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        if logo_circ_uri():
            st.markdown('<div class="login-logo"><img src="' + logo_circ_uri() + '" alt="logo"></div>',
                        unsafe_allow_html=True)
        else:
            st.markdown(logo_html(dark=True), unsafe_allow_html=True)
        if CFG["pin"]:
            pin = st.text_input("PIN de acceso", type="password")
            if st.button("Entrar", type="primary"):
                if intentos_bloqueado("pin", 6):
                    st.error("Demasiados intentos fallidos. Espera unos minutos e inténtalo de nuevo.")
                elif pin_valido(pin):
                    st.session_state["auth"] = True
                    st.rerun()
                else:
                    registrar_fallo("pin")
                    st.error("PIN incorrecto.")
        else:
            st.markdown("<p style='text-align:center'>Sesión cerrada.</p>", unsafe_allow_html=True)
            if st.button("Entrar", type="primary"):
                st.session_state["auth"] = True
                st.rerun()


def main():
    st.markdown(CSS, unsafe_allow_html=True)
    token = st.query_params.get("cliente")
    if token:
        return page_portal(str(token))
    if st.query_params.get("catalogo"):
        return page_catalogo()
    if "auth" not in st.session_state:
        st.session_state["auth"] = not CFG["pin"]
    if not st.session_state["auth"]:
        return pantalla_acceso()

    st.session_state.setdefault("nav", "Inicio")
    with st.sidebar:
        if logo_circ_uri():
            st.markdown('<div class="side-logo"><img src="' + logo_circ_uri() + '" alt="Compulsivas Showroom"></div>',
                        unsafe_allow_html=True)
        else:
            st.markdown(logo_html(), unsafe_allow_html=True)
        for i, (nombre, icono) in enumerate(PAGES):
            st.button(nombre, key=f"nav_{i}", icon=f":material/{icono}:", on_click=go, args=(nombre,),
                      type="primary" if st.session_state["nav"] == nombre else "secondary")
        st.markdown('<hr class="sep">', unsafe_allow_html=True)
        st.button("Salir", key="nav_salir", icon=":material/logout:", on_click=salir)

    if "flash" in st.session_state:
        kind, msg = st.session_state.pop("flash")
        {"success": st.success, "warning": st.warning}.get(kind, st.error)(msg)
    RUTAS[st.session_state["nav"]]()


main()
