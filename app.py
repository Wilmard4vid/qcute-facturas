"""QCUTE · Facturas a plantilla
App web: sube facturas (PDF o foto) de cualquier proveedor, revisa/corrige, unifica los locales y
descarga el Excel.

Ejecutar en local:   streamlit run app.py
"""
from __future__ import annotations

import hashlib
import io
from datetime import datetime

import pandas as pd
import streamlit as st

from core import auth, marcas
from core.almacen import obtener_almacen
from core.categorias import cargar_memoria, cargar_taxonomia, guardar_memoria
from core.config import LOCALES, SIN_CATEGORIA
from core.excel import generar_excel
from core.extractor import OCR_DISPONIBLE
from core.ia import ia_disponible
from core.procesar import (COLS_TABLA, detectar_tipo_y_numero, documento_a_tabla, problemas_tabla,
                           procesar_archivo, tabla_a_bloque, titulo_bloque)
from core.unificar import tabla_unificada, unificar

st.set_page_config(page_title="QCUTE · Facturas", page_icon="🧾", layout="wide")
st.markdown("""
<style>
  .block-container {padding-top: 2rem; max-width: 1450px;}
  div[data-testid="stMetricValue"] {font-size: 1.25rem;}
</style>""", unsafe_allow_html=True)

sesion = auth.requerir_login()
ss = st.session_state
ss.setdefault("docs", {})          # id -> dict con el documento y sus ajustes
ss.setdefault("uploader_n", 0)


# ---------------------------------------------------------------------------
# Datos compartidos
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def _taxonomia(datos: bytes | None):
    return cargar_taxonomia(io.BytesIO(datos) if datos else None)


@st.cache_data(show_spinner=False, ttl=60)
def lista_marcas() -> list[dict]:
    return marcas.listar(solo_activas=False)


def refrescar_marcas():
    lista_marcas.clear()


def aplicar_ediciones(df: pd.DataFrame, estado: dict | None) -> pd.DataFrame:
    """Aplica al DataFrame base lo que el usuario cambio en st.data_editor (filas editadas/nuevas/borradas)."""
    if not estado:
        return df
    df = df.copy().reset_index(drop=True)
    for i, cambios in estado.get("edited_rows", {}).items():
        for col, val in cambios.items():
            df.at[int(i), col] = val
    if estado.get("deleted_rows"):
        df = df.drop(index=[int(i) for i in estado["deleted_rows"]], errors="ignore")
    nuevas = [r for r in estado.get("added_rows", []) if r]
    if nuevas:
        df = pd.concat([df, pd.DataFrame(nuevas)], ignore_index=True)
    return df.reset_index(drop=True)


def cambiar_marca_factura(did: str):
    """Al cambiar la marca de la factura, se aplica a todos sus productos que tenian la marca anterior."""
    d = ss.docs[did]
    nueva = ss.get(f"mar_{did}")
    if not nueva:
        return
    df = aplicar_ediciones(d["df"], ss.get(f"ed_{did}_{d['v']}"))
    anterior = d.get("marca", "")
    df.loc[df["marca"].fillna("").isin([anterior, ""]), "marca"] = nueva
    d.update(df=df, marca=nueva, v=d["v"] + 1)


# ---------------------------------------------------------------------------
# Barra lateral
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown(f"**{sesion['nombre']}**")
    if st.button("Cerrar sesión", use_container_width=True):
        auth.cerrar_sesion()
    st.divider()

    st.markdown("**Lectura de facturas**")
    opciones = {"auto": "Automático (reglas; IA solo si no cuadra)", "reglas": "Solo reglas (gratis)",
                "ia": "Siempre con IA"}
    if not ia_disponible():
        opciones = {"reglas": "Solo reglas (gratis)"}
    motor = st.radio("Motor", list(opciones), format_func=opciones.get, label_visibility="collapsed")
    if not ia_disponible():
        st.caption("IA desactivada: agrega ANTHROPIC_API_KEY en los secretos para leer fotos de papel "
                   "y remisiones a mano.")
    if not OCR_DISPONIBLE:
        st.caption("OCR no instalado: las fotos solo se pueden leer con IA.")
    st.divider()

    st.markdown("**Formato de la hoja Consolidado**")
    modo = st.radio("Salida", ["unificado", "por_factura"], label_visibility="collapsed",
                    format_func={"unificado": "Unificado: una fila por referencia (recomendado)",
                                 "por_factura": "Una sección por factura"}.get)
    st.divider()

    st.markdown("**Categorías**")
    tax_subida = st.file_uploader("Reemplazar taxonomía (xlsx)", type=["xlsx"], key="tax")
    if st.button("Limpiar facturas", use_container_width=True):
        ss.docs = {}
        st.rerun()

taxonomia = _taxonomia(tax_subida.getvalue() if tax_subida else None)
todas_subs = sorted({s.strip() for subs in taxonomia.values() for s in subs})
todas_cats = [c.strip() for c in taxonomia]
try:
    MARCAS = lista_marcas()
except Exception as e:  # noqa: BLE001
    st.error(f"No se pudo leer la lista de marcas ({e}). Revisa la conexión con la base de datos.")
    MARCAS = []
marcas_activas = [m["nombre"] for m in MARCAS if m.get("activa", True)]

tab_facturas, tab_marcas = st.tabs(["🧾 Facturas", "🏷️ Marcas"])

# ===========================================================================
# PESTAÑA MARCAS
# ===========================================================================
with tab_marcas:
    st.markdown("### Marcas")
    alm = obtener_almacen()
    if alm.tipo == "supabase":
        st.caption("Guardadas en la base de datos: disponibles para todos los usuarios y no se pierden.")
    else:
        st.caption("Guardadas en un archivo de la app. ⚠️ En Streamlit Cloud ese archivo se reinicia cuando la "
                   "app se reinicia; conecta la base de datos (ver README) para que queden permanentes.")

    with st.form("nueva_marca", clear_on_submit=True):
        st.markdown("**Agregar marca**")
        c1, c2, c3 = st.columns([1, 1.4, 1.2])
        nombre_nueva = c1.text_input("Nombre de la marca", placeholder="Ej. ENGOL")
        alias_nueva = c2.text_input("Otros nombres con los que aparece en las facturas (opcional)",
                                    placeholder="Ej. LUNA BARRANQUILLA, ENGOL COLLECTIONS")
        opciones_cat = [""] + [f"{c.strip()} / {s.strip()}" for c, subs in taxonomia.items() for s in subs]
        cat_nueva = c3.selectbox("Categoría por defecto (opcional)", opciones_cat,
                                 help="Se usa cuando ningún producto de esta marca se puede categorizar solo")
        if st.form_submit_button("Agregar marca", type="primary"):
            creada, msg = marcas.agregar(nombre_nueva, alias_nueva,
                                         tuple(cat_nueva.split(" / ")) if cat_nueva else None)
            refrescar_marcas()
            (st.success if creada else st.info)(msg)

    buscar_m = st.text_input("Buscar marca", placeholder="Escribe parte del nombre o de un alias")
    tabla_m = pd.DataFrame([{
        "Marca": m["nombre"], "Activa": bool(m.get("activa", True)),
        "Otros nombres (alias)": ", ".join(m.get("alias") or []),
        "Categoría por defecto": " / ".join(m["categoria_defecto"]) if m.get("categoria_defecto") else ""}
        for m in MARCAS])
    if buscar_m and len(tabla_m):
        q = marcas.canonico(buscar_m)
        tabla_m = tabla_m[tabla_m["Marca"].str.contains(q, regex=False) |
                          tabla_m["Otros nombres (alias)"].str.contains(q, regex=False)]
    st.caption(f"{len(MARCAS)} marcas registradas · {len(marcas_activas)} activas. "
               "Desactivar una marca la oculta de las listas sin borrarla.")
    editada_m = st.data_editor(
        tabla_m, hide_index=True, use_container_width=True, disabled=["Marca"], key="ed_marcas",
        column_config={"Categoría por defecto": st.column_config.SelectboxColumn(options=opciones_cat)})
    if st.button("Guardar cambios de marcas"):
        cambios = 0
        originales = {m["nombre"]: m for m in MARCAS}
        for _, r in editada_m.iterrows():
            m = originales[r["Marca"]]
            alias = [a for a in str(r["Otros nombres (alias)"] or "").split(",") if a.strip()]
            cat = tuple(r["Categoría por defecto"].split(" / ")) if r["Categoría por defecto"] else None
            if (bool(r["Activa"]) != bool(m.get("activa", True)) or
                    sorted(marcas.canonico(a) for a in alias) != sorted(m.get("alias") or []) or
                    (list(cat) if cat else None) != (m.get("categoria_defecto") or None)):
                marcas.actualizar(r["Marca"], alias=alias, activa=bool(r["Activa"]), categoria_defecto=cat)
                cambios += 1
        refrescar_marcas()
        st.success(f"{cambios} marca(s) actualizada(s).") if cambios else st.info("No había cambios.")
        st.rerun()

# ===========================================================================
# PESTAÑA FACTURAS
# ===========================================================================
with tab_facturas:
    st.markdown("### Facturas a plantilla")
    st.caption("Sube PDF o fotos de cualquier proveedor y local. Revisa cada factura; al final se unifican "
               "sin repetir referencias y descargas el Excel.")

    archivos = st.file_uploader("Arrastra aquí las facturas", accept_multiple_files=True,
                                type=["pdf", "jpg", "jpeg", "png", "webp"], key=f"up_{ss.uploader_n}")
    if archivos and st.button(f"Procesar {len(archivos)} archivo(s)", type="primary"):
        memoria = cargar_memoria()
        defectos = marcas.categorias_por_marca()
        barra = st.progress(0.0)
        for n, f in enumerate(archivos, start=1):
            datos = f.getvalue()
            did = hashlib.md5(datos).hexdigest()[:10]
            if did in ss.docs:
                continue
            try:
                doc = procesar_archivo(f.name, datos, motor)
            except Exception as e:  # noqa: BLE001
                st.error(f"No se pudo leer **{f.name}**: {e}")
                continue
            tipo, numero = detectar_tipo_y_numero(doc.texto, f.name)
            marca_doc = marcas.canonico(doc.proveedor)
            ss.docs[did] = {
                "archivo": f.name, "doc": doc, "tipo": tipo, "numero": numero, "marca": marca_doc, "v": 0,
                "df": documento_a_tabla(doc, taxonomia, memoria, marca_doc, defectos),
                "total": doc.total_que_cuadra or (doc.totales_impresos[0] if doc.totales_impresos else None),
                "iva_en_linea": any(i.total_con_iva for i in doc.items),
            }
            barra.progress(n / len(archivos), text=f.name)
        barra.empty()
        ss.uploader_n += 1
        st.rerun()

    if not ss.docs:
        st.info("Aún no hay facturas cargadas.")
        st.stop()

    bloques, nuevas_categorias, pendientes = [], {}, 0
    for did, d in list(ss.docs.items()):
        doc = d["doc"]
        local_def = doc.local if doc.local in LOCALES else None
        if d.get("marca_pendiente"):            # marca recien creada desde el boton +
            ss[f"mar_{did}"] = d.pop("marca_pendiente")
            cambiar_marca_factura(did)
        ss.setdefault(f"mar_{did}", d["marca"] or None)
        opciones_marca = sorted(set(marcas_activas) | {m for m in [d["marca"], ss.get(f"mar_{did}")] if m})
        cfg_cols = {
            "categoria": st.column_config.SelectboxColumn("Categoría", options=todas_cats, required=True, width="small"),
            "sub_categoria": st.column_config.SelectboxColumn("Subcategoría", options=todas_subs, required=True, width="medium"),
            "referencia": st.column_config.TextColumn("Referencia", width="small"),
            "articulo": st.column_config.TextColumn("Artículo (nombre corto)", width="medium",
                                                    help="El nombre final será: Artículo - Marca - Referencia"),
            "marca": st.column_config.SelectboxColumn("Marca", options=opciones_marca, width="small"),
            "cantidad": st.column_config.NumberColumn("Cant.", min_value=0, step=1, width="small"),
            "costo": st.column_config.NumberColumn("Costo unit.", min_value=0, format="$ %,.0f", width="small"),
            "descripcion": st.column_config.TextColumn("Descripción del proveedor", disabled=True, width="medium"),
        }
        with st.container(border=True):
            c1, c2, c2b, c3, c4 = st.columns([1.05, 1.1, 0.35, 0.95, 0.55])
            local = c1.selectbox("Local", list(LOCALES), key=f"loc_{did}",
                                 index=list(LOCALES).index(local_def) if local_def else None,
                                 placeholder="Elige el local")
            c2.selectbox("Marca de la factura", opciones_marca, key=f"mar_{did}",
                         placeholder="Elige o crea la marca", on_change=cambiar_marca_factura, args=(did,))
            with c2b.popover("＋", help="Crear una marca nueva"):
                nueva = st.text_input("Nueva marca", key=f"nm_{did}")
                alias = st.text_input("Otros nombres (opcional)", key=f"na_{did}")
                if st.button("Crear y usar", key=f"nb_{did}", type="primary") and len(marcas.canonico(nueva)) >= 2:
                    marcas.agregar(nueva, alias)
                    refrescar_marcas()
                    d["marca_pendiente"] = marcas.canonico(nueva)
                    st.rerun()
            total = c3.number_input("Total de la factura (para verificar)", value=float(d["total"] or 0),
                                    min_value=0.0, step=100.0, format="%.0f", key=f"tot_{did}")
            sumar_iva = c4.checkbox("Costo + IVA", key=f"iva_{did}", help="Multiplica el costo por 1.19 en el Excel")
            if c4.button("Quitar", key=f"del_{did}"):
                del ss.docs[did]
                st.rerun()

            edit = st.data_editor(d["df"][COLS_TABLA], key=f"ed_{did}_{d['v']}", num_rows="dynamic",
                                  use_container_width=True, hide_index=True, column_config=cfg_cols)
            edit = edit.fillna({"referencia": "", "articulo": "", "descripcion": "", "cantidad": 0, "costo": 0,
                                "marca": d["marca"], "categoria": SIN_CATEGORIA[0], "sub_categoria": SIN_CATEGORIA[1]})
            if "ean" in d["df"].columns:
                edit["ean"] = d["df"]["ean"].reindex(edit.index).fillna("")

            suma = float((edit["cantidad"] * edit["costo"]).sum())
            unidades = float(edit["cantidad"].sum())
            dif = suma - total if total else None
            cuadra = dif is not None and abs(dif) <= max(2, len(edit))
            titulo_def = titulo_bloque(d["tipo"], d["numero"], d["marca"], local, len(edit), unidades)
            titulo = st.text_input("Título en el Excel", value=titulo_def,
                                   key=f"tit_{did}_{local}_{d['marca']}_{len(edit)}_{unidades}")

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Archivo", d["archivo"][:28], help=d["archivo"])
            m2.metric("Productos", len(edit))
            m3.metric("Unidades", f"{unidades:,.0f}")
            m4.metric("Costo × cantidad", f"${suma:,.0f}")
            if dif is None:
                m5.metric("Verificación", "sin total", help="Escribe el total de la factura para comparar")
            else:
                m5.metric("Verificación", "Cuadra ✅" if cuadra else f"Dif ${dif:,.0f} ⚠️")

            avisos = problemas_tabla(edit, taxonomia)
            if local is None:
                avisos.insert(0, "elige el local")
            if not d["marca"]:
                avisos.insert(0, "elige la marca de la factura")
            if d["iva_en_linea"] and not sumar_iva:
                avisos.append("esta factura trae el IVA dentro del total de cada línea: el costo quedó SIN IVA")
            if avisos:
                st.warning(" · ".join(avisos))
            if doc.lineas_no_leidas and (not cuadra or not len(edit)):
                with st.expander(f"Líneas del documento que no se reconocieron ({len(doc.lineas_no_leidas)})"):
                    st.caption("Si alguna es un producto, agrégalo en la tabla con el botón + al final.")
                    st.code("\n".join(doc.lineas_no_leidas[:80]), language=None)

        if local is None:
            pendientes += 1
            continue
        bloques.append(tabla_a_bloque(edit, titulo=titulo, marca=d["marca"], local=local, sumar_iva=sumar_iva,
                                      archivo=d["archivo"], proveedor=d["marca"],
                                      total_impreso=int(total) if total else None, taxonomia=taxonomia))
        for r in edit.itertuples():
            if r.referencia and r.categoria != SIN_CATEGORIA[0]:
                nuevas_categorias[r.referencia] = (r.categoria, r.sub_categoria)

    # -----------------------------------------------------------------------
    # Unificacion de todos los locales
    # -----------------------------------------------------------------------
    st.divider()
    st.markdown("### Unificación de locales")
    if pendientes:
        st.error(f"{pendientes} factura(s) sin local asignado: no se incluirán hasta que elijas el local.")
    if bloques:
        productos, avisos_u = unificar([l for b in bloques for l in b.lineas])
        lineas_total = sum(len(b.lineas) for b in bloques)
        k1, k2, k3, *k_loc = st.columns(3 + len(LOCALES))
        k1.metric("Facturas", len(bloques))
        k2.metric("Productos únicos", len(productos),
                  help=f"{lineas_total} líneas en las facturas → {len(productos)} referencias sin repetir")
        k3.metric("Unidades totales", f"{sum(p.total for p in productos):,.0f}")
        for col, loc in zip(k_loc, LOCALES):
            col.metric(loc, f"{sum(p.cantidades.get(loc, 0) for p in productos):,.0f}")

        tabla = tabla_unificada(productos)
        buscar = st.text_input("Buscar producto", placeholder="Referencia, artículo o marca",
                               key="buscar_unificado")
        if buscar and len(tabla):
            q = buscar.strip().upper()
            tabla = tabla[tabla["Referencia"].astype(str).str.upper().str.contains(q, regex=False) |
                          tabla["Nombre"].str.upper().str.contains(q, regex=False) |
                          tabla["Marca"].str.contains(q, regex=False)]
        st.dataframe(tabla, hide_index=True, use_container_width=True, height=380,
                     column_config={"Costo": st.column_config.NumberColumn(format="$ %,.0f"),
                                    "Total": st.column_config.NumberColumn(format="%d")})
        if avisos_u:
            with st.expander(f"Avisos de la unificación ({len(avisos_u)})"):
                for a in avisos_u:
                    st.write("• " + a)

        nombre = f"plantilla_{datetime.now():%Y%m%d_%H%M}.xlsx"
        st.download_button(f"Descargar Excel ({len(productos) if modo == 'unificado' else lineas_total} filas)",
                           data=generar_excel(bloques, modo), file_name=nombre, type="primary",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           on_click=guardar_memoria, args=(nuevas_categorias,),
                           help="Al descargar, la app recuerda las categorías que corregiste para la próxima vez")
