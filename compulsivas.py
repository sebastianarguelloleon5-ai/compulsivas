"""
Cuentas y Cobros — gestión comercial y créditos (estilo Treinta)
Streamlit + SQLite.   Ejecutar:  streamlit run app.py
"""
import calendar
import html
import io
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from urllib.parse import quote

import pandas as pd
import streamlit as st
from PIL import Image, ImageDraw, ImageFont

st.set_page_config(page_title="Cuentas y Cobros", page_icon="🧾", layout="wide")

DB_PATH = "negocio.db"
FMT = "%Y-%m-%d %H:%M:%S"
METODOS = ["Efectivo", "SINPE Móvil", "Transferencia", "Tarjeta", "Otro"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DEFAULTS = {
    "nombre_negocio": "Mi Negocio",
    "moneda": "₡",
    "zona_horaria": "America/Costa_Rica",
    "pais_telefono": "506",
}
PAGES = ["🏠 Cobros", "👥 Clientes", "📦 Productos", "🛒 Vender", "💵 Pagos", "⚙️ Ajustes"]
esc = html.escape

# ═══════════════════════════════════════════════════════════════
# Base de datos
# ═══════════════════════════════════════════════════════════════
SCHEMA = """
CREATE TABLE IF NOT EXISTS config (clave TEXT PRIMARY KEY, valor TEXT);

CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    telefono TEXT DEFAULT '',
    cuota_quincenal REAL NOT NULL DEFAULT 0,
    creado TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    categoria TEXT DEFAULT '',
    precio REAL NOT NULL DEFAULT 0,
    stock INTEGER NOT NULL DEFAULT 0,
    imagen BLOB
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
    pago_id INTEGER REFERENCES pagos(id)
);

CREATE TABLE IF NOT EXISTS ventas_contado (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    total REAL NOT NULL,
    metodo TEXT NOT NULL,
    detalle TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_mov_cliente ON movimientos_credito(cliente_id, fecha);
CREATE INDEX IF NOT EXISTS idx_pagos_cliente ON pagos(cliente_id, fecha);
"""


def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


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
            "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
            list(d.items()),
        )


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


def fecha_corta(s):
    return datetime.strptime(s, FMT).strftime("%d/%m/%Y") if s else "Sin abonos"


def fecha_larga(s):
    return datetime.strptime(s, FMT).strftime("%d/%m/%Y  %I:%M %p")


def quincena(d):
    """Q1: del 1 al 15 · Q2: del 16 a fin de mes."""
    if d.day <= 15:
        return d.replace(day=1), d.replace(day=15), 1
    return d.replace(day=16), d.replace(day=calendar.monthrange(d.year, d.month)[1]), 2


def quincena_label(d):
    ini, fin, n = quincena(d)
    return f"Quincena {n} · {ini.day} al {fin.day} de {MESES[d.month - 1]} {d.year}"


def flash(msg, kind="success"):
    st.session_state["flash"] = (kind, msg)


def wa_link(tel, texto):
    digits = re.sub(r"\D", "", tel or "")
    if len(digits) == 8:
        digits = CFG["pais_telefono"] + digits
    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    return f"{base}?text={quote(texto)}"


def kpi_grid(items):
    """items: lista de (etiqueta, valor, tono) → rejilla de tarjetas (2 columnas en móvil)."""
    cards = "".join(
        f'<div class="kpi {tono}"><div class="l">{esc(label)}</div><div class="v">{esc(str(value))}</div></div>'
        for label, value, tono in items
    )
    st.markdown(f'<div class="kpi-grid">{cards}</div>', unsafe_allow_html=True)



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
        WHERE m.cliente_id = c.id AND m.tipo='ABONO') AS ultimo_abono,
      COALESCE((SELECT SUM(m.monto) FROM movimientos_credito m
        WHERE m.cliente_id = c.id AND m.tipo='ABONO'
          AND date(m.fecha) BETWEEN ? AND ?), 0) AS abonado_q
    FROM clientes c
    """
    params = [ini.isoformat(), fin.isoformat()]
    if cliente_id:
        sql += " WHERE c.id = ?"
        params.append(cliente_id)
    sql += " ORDER BY c.nombre COLLATE NOCASE"
    return q(sql, params)


def registrar_pago(cid, monto, metodo, nota=""):
    monto = round(float(monto), 2)
    if monto <= 0:
        raise ValueError("El monto debe ser mayor a cero.")
    with closing(conn()) as c, c:
        saldo = c.execute(
            "SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto ELSE -monto END),0) "
            "FROM movimientos_credito WHERE cliente_id=?", (cid,)).fetchone()[0]
        if monto > saldo + 0.005:
            raise ValueError("El abono supera el saldo pendiente.")
        nuevo = round(saldo - monto, 2)
        f = ahora().strftime(FMT)
        pid = c.execute(
            "INSERT INTO pagos(cliente_id, fecha, monto, metodo, saldo_anterior, saldo_nuevo, nota) "
            "VALUES (?,?,?,?,?,?,?)", (cid, f, monto, metodo, saldo, nuevo, nota)).lastrowid
        c.execute(
            "INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion, pago_id) "
            "VALUES (?,?,?,?,?,?)", (cid, f, "ABONO", monto, f"Abono · {metodo}", pid))
    return pid


def procesar_venta(items, cliente_id, metodo):
    """Descuenta stock y registra la venta (contado) o el cargo en la cuenta única del cliente."""
    with closing(conn()) as c, c:
        for it in items:
            row = c.execute("SELECT stock FROM productos WHERE id=?", (it["pid"],)).fetchone()
            if row is None or row["stock"] < it["cant"]:
                raise ValueError(f"Stock insuficiente para «{it['nombre']}».")
        f = ahora().strftime(FMT)
        for it in items:
            c.execute("UPDATE productos SET stock = stock - ? WHERE id=?", (it["cant"], it["pid"]))
            if cliente_id:
                c.execute(
                    "INSERT INTO movimientos_credito(cliente_id, fecha, tipo, monto, descripcion, producto_id, cantidad) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (cliente_id, f, "CARGO", round(it["precio"] * it["cant"], 2),
                     f"{it['cant']} × {it['nombre']}", it["pid"], it["cant"]))
        if not cliente_id:
            total = sum(it["precio"] * it["cant"] for it in items)
            detalle = ", ".join(f"{it['cant']} × {it['nombre']}" for it in items)
            c.execute("INSERT INTO ventas_contado(fecha, total, metodo, detalle) VALUES (?,?,?,?)",
                      (f, round(total, 2), metodo, detalle))


def procesar_imagen(archivo):
    if archivo is None:
        return None
    img = Image.open(archivo).convert("RGB")
    img.thumbnail((500, 500))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


# ═══════════════════════════════════════════════════════════════
# Comprobante de pago (PNG / PDF / texto)
# ═══════════════════════════════════════════════════════════════


@lru_cache(maxsize=16)
def font(size, bold=False):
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


def recibo_num(pid):
    return f"R-{pid:06d}"


def datos_recibo(pid):
    return q1("SELECT p.*, c.nombre AS cliente, c.telefono FROM pagos p "
              "JOIN clientes c ON c.id = p.cliente_id WHERE p.id=?", (pid,))


def comprobante_png(p):
    W, H, PAD = 800, 1080, 60
    VERDE, ROJO = (22, 163, 74), (220, 38, 38)
    OSCURO, GRIS, CLARO = (17, 24, 39), (107, 114, 128), (243, 244, 246)

    img = Image.new("RGB", (W, H), (229, 231, 235))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((30, 30, W - 30, H - 30), radius=28, fill="white")
    d.rounded_rectangle((30, 30, W - 30, 240), radius=28, fill=VERDE)
    d.rectangle((30, 140, W - 30, 240), fill=VERDE)

    nombre = CFG["nombre_negocio"][:30]
    d.text((W / 2, 95), nombre, font=font(44, True), fill="white", anchor="mm")
    d.text((W / 2, 155), "COMPROBANTE DE PAGO", font=font(24), fill=(220, 252, 231), anchor="mm")
    d.text((W / 2, 200), f"Recibo N° {recibo_num(p['id'])}", font=font(28, True), fill="white", anchor="mm")

    d.text((W / 2, 300), "MONTO ABONADO", font=font(22), fill=GRIS, anchor="mm")
    d.text((W / 2, 370), money(p["monto"]), font=font(76, True), fill=VERDE, anchor="mm")

    def fila(y, etiqueta, valor, color=OSCURO):
        d.text((PAD + 20, y), etiqueta, font=font(26), fill=GRIS, anchor="lm")
        d.text((W - PAD - 20, y), valor, font=font(28, True), fill=color, anchor="rm")
        d.line((PAD, y + 36, W - PAD, y + 36), fill=(229, 231, 235), width=2)

    fila(480, "Fecha y hora", fecha_larga(p["fecha"]))
    fila(555, "Cliente", p["cliente"][:26])
    fila(630, "Método de pago", p["metodo"])
    fila(705, "Saldo anterior", money(p["saldo_anterior"]))
    fila(780, "Monto abonado", money(p["monto"]), VERDE)

    d.rounded_rectangle((PAD, 850, W - PAD, 960), radius=20, fill=CLARO)
    d.text((W / 2, 885), "NUEVO SALDO RESTANTE", font=font(22), fill=GRIS, anchor="mm")
    if p["saldo_nuevo"] <= 0.005:
        d.text((W / 2, 931), "¡Cuenta al día!", font=font(44, True), fill=VERDE, anchor="mm")
    else:
        d.text((W / 2, 931), money(p["saldo_nuevo"]), font=font(44, True), fill=ROJO, anchor="mm")

    d.text((W / 2, 1010), "¡Gracias por su pago!", font=font(24), fill=GRIS, anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def png_a_pdf(png_bytes):
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=110)
    return buf.getvalue()


def texto_recibo(p):
    estado = "✅ Cuenta al día" if p["saldo_nuevo"] <= 0.005 else f"*Nuevo saldo: {money(p['saldo_nuevo'])}*"
    return (
        f"🧾 *Comprobante de pago {recibo_num(p['id'])}*\n"
        f"*{CFG['nombre_negocio']}*\n"
        f"📅 {fecha_larga(p['fecha'])}\n"
        f"👤 {p['cliente']}\n\n"
        f"Saldo anterior: {money(p['saldo_anterior'])}\n"
        f"*Abono recibido: {money(p['monto'])}* ({p['metodo']})\n"
        f"{estado}\n\n"
        f"¡Gracias por su pago! 🙏"
    )


def texto_recordatorio(r, n):
    cuota = min(float(r["cuota_quincenal"]), float(r["saldo"]))
    cuota_txt = f"tu cuota quincenal de {money(cuota)} " if cuota > 0 else "tu abono quincenal "
    return (
        f"Hola {r['nombre']} 👋, te saluda {CFG['nombre_negocio']}. "
        f"Te recordamos que {cuota_txt}de la quincena {n} está pendiente. "
        f"Tu saldo actual es {money(r['saldo'])}. "
        f"Puedes pagar por SINPE Móvil o en efectivo. ¡Gracias por tu confianza! 🙏"
    )


def mostrar_comprobante(pid, prefijo):
    p = datos_recibo(pid)
    if p is None:
        st.warning("No se encontró el comprobante.")
        return
    png = comprobante_png(p)
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        st.image(png)
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ Descargar PNG", png, f"{recibo_num(pid)}.png", "image/png", key=f"png_{prefijo}")
    c2.download_button("📄 Descargar PDF", png_a_pdf(png), f"{recibo_num(pid)}.pdf",
                       "application/pdf", key=f"pdf_{prefijo}")
    txt = texto_recibo(p)
    with st.popover("📋 Copiar resumen para WhatsApp"):
        st.code(txt, language=None, wrap_lines=True)
        st.link_button("Abrir en WhatsApp", wa_link(p["telefono"], txt))


# ═══════════════════════════════════════════════════════════════
# Navegación (callbacks)
# ═══════════════════════════════════════════════════════════════


def ir_a_pago(cid):
    st.session_state["pago_cliente"] = cid
    st.session_state["nav"] = "💵 Pagos"


def ir_a_venta(cid):
    st.session_state["venta_tipo"] = "Crédito a cuenta de cliente"
    st.session_state["venta_cliente"] = cid
    st.session_state["nav"] = "🛒 Vender"


def abrir_cuenta(cid):
    st.session_state["cli_sel"] = cid
    st.session_state["nav"] = "👥 Clientes"


def cerrar_cuenta():
    st.session_state["cli_sel"] = None


# ═══════════════════════════════════════════════════════════════
# Páginas
# ═══════════════════════════════════════════════════════════════


def page_cobros():
    hoy = ahora().date()
    ini, fin, n = quincena(hoy)
    filas = resumen_clientes(ini, fin)
    con_saldo = [r for r in filas if r["saldo"] > 0.005]
    pendientes = [r for r in con_saldo if r["abonado_q"] <= 0]
    al_dia = [r for r in con_saldo if r["abonado_q"] > 0]
    cuotas_pend = sum(min(r["cuota_quincenal"], r["saldo"]) for r in pendientes)

    st.subheader("Pendientes de Cobro (Quincena Actual)")
    st.caption(f"{quincena_label(hoy)} · Hoy {hoy.strftime('%d/%m/%Y')}")

    kpi_grid([
        ("Total por cobrar", money(sum(r["saldo"] for r in con_saldo)), "blue"),
        ("Pendientes esta quincena", len(pendientes), "red" if pendientes else "green"),
        ("Ya abonaron", len(al_dia), "green"),
        ("Cobrado en la quincena", money(sum(r["abonado_q"] for r in filas)), "green"),
    ])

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
            ult = fecha_corta(r["ultimo_abono"])
            with st.container(border=True):
                st.markdown(
                    f'<div class="chead"><span class="cname">{esc(r["nombre"])}</span>'
                    f'<span class="badge {tono}">{esc(estado)}</span></div>'
                    f'<div class="cgrid">'
                    f'<div><small>Cuota quincenal</small><b>{money(r["cuota_quincenal"])}</b></div>'
                    f'<div><small>Saldo total</small><b>{money(r["saldo"])}</b></div>'
                    f'<div><small>Último abono</small><b>{ult}</b></div></div>',
                    unsafe_allow_html=True)
                b1, b2 = st.columns(2)
                b1.button("💵 Registrar abono", key=f"ab_{r['id']}", type="primary",
                          on_click=ir_a_pago, args=(r["id"],))
                txt = texto_recordatorio(r, n)
                with b2.popover("📋 Copiar recordatorio WhatsApp"):
                    st.code(txt, language=None, wrap_lines=True)
                    st.link_button("Abrir en WhatsApp", wa_link(r["telefono"], txt))

    if al_dia:
        with st.expander(f"✅ Clientes que ya abonaron esta quincena ({len(al_dia)})"):
            for r in al_dia:
                st.markdown(
                    f'<div class="chead"><span class="cname">{esc(r["nombre"])}</span>'
                    f'<span class="badge green">Abonó {money(r["abonado_q"])}</span></div>',
                    unsafe_allow_html=True)


def page_clientes():
    if st.session_state.get("cli_sel"):
        return page_cuenta(st.session_state["cli_sel"])

    st.subheader("Clientes")
    with st.expander("➕ Nuevo cliente"):
        with st.form("nuevo_cliente", clear_on_submit=True):
            nombre = st.text_input("Nombre completo")
            tel = st.text_input("Teléfono / WhatsApp", placeholder="8888-8888")
            cuota = st.number_input("Cuota quincenal pactada", min_value=0.0, step=1000.0)
            if st.form_submit_button("Guardar cliente", type="primary"):
                if not nombre.strip():
                    st.error("Escribe el nombre del cliente.")
                else:
                    ex("INSERT INTO clientes(nombre, telefono, cuota_quincenal, creado) VALUES (?,?,?,?)",
                       (nombre.strip(), tel.strip(), cuota, ahora().strftime(FMT)))
                    flash(f"Cliente «{nombre.strip()}» creado.")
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
            badge = (f'<span class="badge red">Debe {money(r["saldo"])}</span>' if debe
                     else '<span class="badge green">Al día</span>')
            st.markdown(
                f'<div class="chead"><span class="cname">{esc(r["nombre"])}</span>{badge}</div>'
                f'<div class="cgrid"><div><small>Cuota quincenal</small><b>{money(r["cuota_quincenal"])}</b></div>'
                f'<div><small>Teléfono</small><b>{esc(r["telefono"] or "—")}</b></div>'
                f'<div><small>Último abono</small><b>{fecha_corta(r["ultimo_abono"])}</b></div></div>',
                unsafe_allow_html=True)
            st.button("Abrir cuenta", key=f"cta_{r['id']}", on_click=abrir_cuenta, args=(r["id"],))


def page_cuenta(cid):
    ini, fin, _ = quincena(ahora().date())
    res = resumen_clientes(ini, fin, cid)
    if not res:
        st.session_state["cli_sel"] = None
        st.rerun()
    r = res[0]
    st.button("← Volver a clientes", on_click=cerrar_cuenta)
    st.subheader(r["nombre"])
    st.caption(f"📞 {r['telefono'] or 'Sin teléfono'}")

    tot = q1("SELECT COALESCE(SUM(CASE WHEN tipo='CARGO' THEN monto END),0) AS cargos, "
             "COALESCE(SUM(CASE WHEN tipo='ABONO' THEN monto END),0) AS abonos "
             "FROM movimientos_credito WHERE cliente_id=?", (cid,))
    kpi_grid([
        ("Saldo pendiente", money(r["saldo"]), "red" if r["saldo"] > 0.005 else "green"),
        ("Cuota quincenal", money(r["cuota_quincenal"]), "blue"),
        ("Total comprado", money(tot["cargos"]), "amber"),
        ("Total abonado", money(tot["abonos"]), "green"),
    ])

    a, b = st.columns(2)
    a.button("💵 Registrar abono", on_click=ir_a_pago, args=(cid,), type="primary", key="cu_ab")
    b.button("🛒 Cargar venta a crédito", on_click=ir_a_venta, args=(cid,), key="cu_vt")

    st.markdown("##### Historial de la cuenta")
    mov = q("SELECT fecha, tipo, monto, descripcion FROM movimientos_credito "
            "WHERE cliente_id=? ORDER BY fecha, id", (cid,))
    if not mov:
        st.info("Esta cuenta todavía no tiene movimientos.")
    else:
        saldo, filas = 0.0, []
        for m in mov:
            if m["tipo"] == "CARGO":
                saldo += m["monto"]
            else:
                saldo -= m["monto"]
            filas.append({
                "Fecha": fecha_larga(m["fecha"]),
                "Movimiento": "🔴 Compra" if m["tipo"] == "CARGO" else "🟢 Abono",
                "Detalle": m["descripcion"],
                "Cargo": money(m["monto"]) if m["tipo"] == "CARGO" else "",
                "Abono": money(m["monto"]) if m["tipo"] == "ABONO" else "",
                "Saldo": money(saldo),
            })
        st.dataframe(pd.DataFrame(filas[::-1]), hide_index=True)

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
                else:
                    ex("UPDATE clientes SET nombre=?, telefono=?, cuota_quincenal=? WHERE id=?",
                       (nombre.strip(), tel.strip(), cuota, cid))
                    flash("Cliente actualizado.")
                    st.rerun()
        if mov:
            st.caption("Solo se pueden eliminar clientes sin movimientos.")
        else:
            if st.checkbox("Confirmo que quiero eliminar este cliente", key=f"conf_del_cli_{cid}"):
                if st.button("🗑️ Eliminar cliente", key=f"del_cli_{cid}"):
                    ex("DELETE FROM clientes WHERE id=?", (cid,))
                    st.session_state["cli_sel"] = None
                    flash("Cliente eliminado.")
                    st.rerun()


def page_productos():
    st.subheader("Catálogo de productos")
    with st.expander("➕ Nuevo producto"):
        with st.form("nuevo_prod", clear_on_submit=True):
            nombre = st.text_input("Nombre")
            cat = st.text_input("Categoría", placeholder="Ej: Ropa, Electrodomésticos…")
            c1, c2 = st.columns(2)
            precio = c1.number_input("Precio", min_value=0.0, step=1000.0)
            stock = c2.number_input("Stock disponible", min_value=0, step=1)
            foto = st.file_uploader("Imagen (opcional)", type=["png", "jpg", "jpeg", "webp"])
            if st.form_submit_button("Guardar producto", type="primary"):
                if not nombre.strip():
                    st.error("Escribe el nombre del producto.")
                else:
                    ex("INSERT INTO productos(nombre, categoria, precio, stock, imagen) VALUES (?,?,?,?,?)",
                       (nombre.strip(), cat.strip(), precio, int(stock), procesar_imagen(foto)))
                    flash(f"Producto «{nombre.strip()}» agregado.")
                    st.rerun()

    prods = q("SELECT * FROM productos ORDER BY nombre COLLATE NOCASE")
    if not prods:
        st.info("Tu catálogo está vacío. Agrega tu primer producto.")
        return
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
            if p["imagen"]:
                ci.image(p["imagen"], width=90)
            else:
                ci.markdown('<div class="noimg">📦</div>', unsafe_allow_html=True)
            tono = "red" if p["stock"] <= 0 else ("amber" if p["stock"] <= 3 else "green")
            etiqueta = "Agotado" if p["stock"] <= 0 else f"Stock: {p['stock']}"
            cd.markdown(
                f'<div class="chead"><span class="cname">{esc(p["nombre"])}</span>'
                f'<span class="badge {tono}">{etiqueta}</span></div>'
                f'<div class="cgrid"><div><small>Precio</small><b>{money(p["precio"])}</b></div>'
                f'<div><small>Categoría</small><b>{esc(p["categoria"] or "—")}</b></div></div>',
                unsafe_allow_html=True)
            with st.expander("✏️ Editar"):
                with st.form(f"edit_prod_{p['id']}"):
                    n = st.text_input("Nombre", p["nombre"])
                    cg = st.text_input("Categoría", p["categoria"] or "")
                    e1, e2 = st.columns(2)
                    pr = e1.number_input("Precio", min_value=0.0, step=1000.0, value=float(p["precio"]))
                    sk = e2.number_input("Stock", min_value=0, step=1, value=int(p["stock"]))
                    nueva = st.file_uploader("Cambiar imagen", type=["png", "jpg", "jpeg", "webp"],
                                             key=f"img_{p['id']}")
                    conf = st.checkbox("Confirmo eliminar este producto")
                    g, e = st.columns(2)
                    guardar = g.form_submit_button("Guardar", type="primary")
                    borrar = e.form_submit_button("Eliminar")
                    if guardar:
                        if not n.strip():
                            st.error("El nombre no puede quedar vacío.")
                        else:
                            ex("UPDATE productos SET nombre=?, categoria=?, precio=?, stock=?, "
                               "imagen=COALESCE(?, imagen) WHERE id=?",
                               (n.strip(), cg.strip(), pr, int(sk), procesar_imagen(nueva), p["id"]))
                            flash("Producto actualizado.")
                            st.rerun()
                    if borrar:
                        if conf:
                            ex("DELETE FROM productos WHERE id=?", (p["id"],))
                            flash("Producto eliminado.")
                            st.rerun()
                        else:
                            st.warning("Marca la casilla de confirmación para eliminar.")


def quitar_item(i):
    st.session_state["carrito"].pop(i)


def page_ventas():
    st.subheader("Vender")
    st.session_state.setdefault("carrito", [])
    carrito = st.session_state["carrito"]

    tipo = st.radio("Tipo de venta", ["Contado", "Crédito a cuenta de cliente"],
                    horizontal=True, key="venta_tipo")
    credito = tipo.startswith("Crédito")
    cid = None
    if credito:
        clientes = q("SELECT id, nombre FROM clientes ORDER BY nombre COLLATE NOCASE")
        if not clientes:
            st.warning("Primero crea un cliente en la pestaña Clientes.")
            return
        nombres = {c["id"]: c["nombre"] for c in clientes}
        if st.session_state.get("venta_cliente") not in nombres:
            st.session_state.pop("venta_cliente", None)
        cid = st.selectbox("Cliente", list(nombres), format_func=nombres.get, index=None,
                           placeholder="Selecciona un cliente", key="venta_cliente")
        if cid:
            ini, fin, _ = quincena(ahora().date())
            rc = resumen_clientes(ini, fin, cid)[0]
            st.caption(f"Saldo actual: **{money(rc['saldo'])}** · Cuota quincenal: **{money(rc['cuota_quincenal'])}**")

    prods = q("SELECT id, nombre, precio, stock FROM productos WHERE stock > 0 ORDER BY nombre COLLATE NOCASE")
    if not prods:
        st.warning("No hay productos con stock. Agrégalos en el catálogo.")
    else:
        pmap = {p["id"]: p for p in prods}
        if st.session_state.get("venta_prod") not in pmap:
            st.session_state.pop("venta_prod", None)
        pid = st.selectbox(
            "Producto", list(pmap), key="venta_prod",
            format_func=lambda i: f"{pmap[i]['nombre']} — {money(pmap[i]['precio'])} (stock {pmap[i]['stock']})")
        p = pmap[pid]
        disp = p["stock"] - sum(it["cant"] for it in carrito if it["pid"] == pid)
        if disp <= 0:
            st.caption("Ya agregaste todo el stock disponible de este producto.")
        else:
            cant = st.number_input("Cantidad", min_value=1, max_value=int(disp), value=1, step=1,
                                   key=f"vc_{pid}_{disp}")
            if st.button("➕ Agregar al carrito"):
                for it in carrito:
                    if it["pid"] == pid:
                        it["cant"] += int(cant)
                        break
                else:
                    carrito.append({"pid": pid, "nombre": p["nombre"], "precio": float(p["precio"]),
                                    "cant": int(cant)})
                st.rerun()

    st.markdown("##### Carrito")
    if not carrito:
        st.caption("Aún no has agregado productos.")
        return
    for i, it in enumerate(carrito):
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{it['cant']} × {esc(it['nombre'])}** — {money(it['precio'] * it['cant'])}")
        c2.button("🗑️", key=f"rm_{i}_{it['pid']}", on_click=quitar_item, args=(i,))
    total = sum(it["precio"] * it["cant"] for it in carrito)
    kpi_grid([("Total de la venta", money(total), "blue")])

    metodo = None
    if not credito:
        metodo = st.selectbox("Método de pago", METODOS, key="venta_metodo")
    listo = bool(carrito) and (not credito or cid)
    if st.button("✅ Confirmar venta", type="primary", disabled=not listo):
        try:
            procesar_venta(carrito, cid, metodo)
        except ValueError as e:
            st.error(str(e))
        else:
            msg = (f"Venta a crédito registrada: {money(total)} sumados a la cuenta del cliente."
                   if credito else f"Venta de contado registrada: {money(total)}.")
            st.session_state["carrito"] = []
            flash(msg)
            st.rerun()


def page_pagos():
    st.subheader("Registrar pago")
    clientes = q("SELECT id, nombre FROM clientes ORDER BY nombre COLLATE NOCASE")
    if not clientes:
        st.info("Primero crea un cliente en la pestaña Clientes.")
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
            ("Saldo actual", money(saldo), "red" if saldo > 0.005 else "green"),
            ("Cuota quincenal", money(cuota), "blue"),
            ("Abonado esta quincena", money(r["abonado_q"]), "green" if r["abonado_q"] > 0 else "amber"),
        ])
        if saldo <= 0.005:
            st.success("Este cliente está al día, no tiene saldo pendiente.")
        else:
            liquidar = st.toggle("Liquidar saldo completo", key=f"liq_{cid}")
            sugerido = min(cuota, saldo) if cuota > 0 else saldo
            entrada = st.number_input(
                "Monto del abono", min_value=0.0, max_value=saldo, value=float(sugerido), step=1000.0,
                disabled=liquidar, key=f"monto_{cid}_{int(saldo * 100)}")
            monto = saldo if liquidar else entrada
            metodo = st.radio("Método de pago", METODOS, horizontal=True, key="pago_metodo")
            nota = st.text_input("Nota (opcional)", key=f"nota_{cid}_{int(saldo * 100)}")
            st.caption(f"Nuevo saldo después del abono: **{money(max(saldo - monto, 0))}**")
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
    st.markdown("##### Historial de pagos")
    pagos = q("SELECT p.id, p.fecha, p.monto, p.metodo, p.saldo_nuevo, c.nombre FROM pagos p "
              "JOIN clientes c ON c.id = p.cliente_id ORDER BY p.fecha DESC, p.id DESC LIMIT 100")
    if not pagos:
        st.caption("Todavía no hay pagos registrados.")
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


def page_ajustes():
    st.subheader("Ajustes")
    with st.form("ajustes"):
        nombre = st.text_input("Nombre del negocio (sale en los comprobantes)", CFG["nombre_negocio"])
        c1, c2 = st.columns(2)
        moneda = c1.text_input("Símbolo de moneda", CFG["moneda"])
        pais = c2.text_input("Código de país para WhatsApp", CFG["pais_telefono"])
        zona = st.text_input("Zona horaria (IANA)", CFG["zona_horaria"],
                             help="Define cuándo cambia el día y la quincena. Ej: America/Costa_Rica")
        if st.form_submit_button("Guardar ajustes", type="primary"):
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(zona.strip())
            except Exception:
                st.error("Zona horaria no válida. Ejemplo: America/Costa_Rica")
            else:
                save_cfg({"nombre_negocio": nombre.strip() or DEFAULTS["nombre_negocio"],
                          "moneda": moneda.strip() or DEFAULTS["moneda"],
                          "pais_telefono": re.sub(r"\D", "", pais) or DEFAULTS["pais_telefono"],
                          "zona_horaria": zona.strip()})
                flash("Ajustes guardados.")
                st.rerun()
    st.markdown("##### Respaldo")
    st.caption("Descarga una copia de toda tu información (clientes, créditos, pagos y productos).")
    with open(DB_PATH, "rb") as f:
        st.download_button("⬇️ Descargar respaldo (.db)", f.read(),
                           f"respaldo_{ahora().strftime('%Y%m%d_%H%M')}.db", "application/octet-stream")


# ═══════════════════════════════════════════════════════════════
# Estilos y arranque
# ═══════════════════════════════════════════════════════════════
CSS = """
<style>
.block-container{max-width:1100px;padding-top:1.2rem;padding-bottom:4rem}
.app-title{font-size:1.5rem;font-weight:800;margin:0 0 .4rem 0}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin:.4rem 0 1rem}
.kpi{border-radius:16px;padding:12px 16px;background:rgba(128,128,128,.09);border-left:6px solid #94a3b8}
.kpi .l{font-size:.78rem;opacity:.72}
.kpi .v{font-size:1.55rem;font-weight:800;line-height:1.25}
.kpi.green{border-left-color:#16a34a}.kpi.green .v{color:#16a34a}
.kpi.red{border-left-color:#dc2626}.kpi.red .v{color:#dc2626}
.kpi.amber{border-left-color:#f59e0b}.kpi.amber .v{color:#d97706}
.kpi.blue{border-left-color:#2563eb}.kpi.blue .v{color:#2563eb}
.badge{display:inline-block;padding:3px 11px;border-radius:999px;font-size:.78rem;font-weight:700;white-space:nowrap}
.badge.green{background:rgba(22,163,74,.16);color:#16a34a}
.badge.red{background:rgba(220,38,38,.16);color:#dc2626}
.badge.amber{background:rgba(245,158,11,.2);color:#d97706}
.chead{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
.cname{font-size:1.12rem;font-weight:700}
.cgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.cgrid small{display:block;opacity:.65;font-size:.72rem}
.cgrid b{font-size:.98rem}
.noimg{font-size:2.6rem;text-align:center;opacity:.5}
.stButton>button,.stDownloadButton>button,.stLinkButton>a,[data-testid="stPopover"] button{
  width:100%;border-radius:12px;font-weight:600}
@media (max-width:640px){
  .block-container{padding-left:.8rem;padding-right:.8rem}
  .kpi-grid{grid-template-columns:1fr 1fr}
  .kpi .v{font-size:1.2rem}
  .cgrid{grid-template-columns:1fr 1fr}
}
</style>
"""


def main():
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="app-title">🧾 {esc(CFG["nombre_negocio"])}</div>', unsafe_allow_html=True)
    st.session_state.setdefault("nav", PAGES[0])
    st.radio("Menú", PAGES, horizontal=True, key="nav", label_visibility="collapsed")

    if "flash" in st.session_state:
        kind, msg = st.session_state.pop("flash")
        (st.success if kind == "success" else st.error)(msg)

    {
        "🏠 Cobros": page_cobros,
        "👥 Clientes": page_clientes,
        "📦 Productos": page_productos,
        "🛒 Vender": page_ventas,
        "💵 Pagos": page_pagos,
        "⚙️ Ajustes": page_ajustes,
    }[st.session_state["nav"]]()


main()
