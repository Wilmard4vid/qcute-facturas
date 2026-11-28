"""Genera el Excel con el formato de la plantilla QCUTE.

Hojas:
  * Consolidado          -> la que se importa. 16 columnas exactas de la plantilla.
                            Modo "unificado" (por defecto): una fila por producto, cantidad por local.
                            Modo "por_factura": una seccion por factura (formato anterior).
  * Unificado            -> referencia, nombre, cantidad por local y TOTAL, con facturas de origen.
  * Detalle por factura  -> cada linea de cada factura, con la descripcion original del proveedor.
  * Verificacion         -> costo x cantidad vs total impreso en cada factura.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import COLUMNAS, LOCALES, VALORES_FIJOS
from .nombres import nombre_final
from .unificar import LineaFactura, unificar

FUENTE = Font(name="Calibri", size=12)
FUENTE_TITULO = Font(name="Calibri", size=12, bold=True)
RELLENO_TITULO = PatternFill("solid", start_color="FFF2CC")
ANCHOS = [16, 32, 40, 14, 14, 7, 5, 15, 6, 19, 10, 16, 22, 17, 19, 19]


@dataclass
class Bloque:
    """Una factura revisada: sus lineas + datos para la verificacion."""
    titulo: str
    lineas: list[LineaFactura]
    archivo: str = ""
    proveedor: str = ""
    local: str = ""
    total_impreso: int | None = None
    resumen: dict = field(default_factory=dict)


def _numero(v: float):
    v = round(float(v), 2)
    return int(v) if v == int(v) else v


def _fila_plantilla(ws, r: int, *, categoria, sub_categoria, nombre, referencia, marca, costo, ean,
                    cantidades: dict[str, float]):
    valores = {**VALORES_FIJOS, "categoria": categoria, "sub_categoria": sub_categoria, "nombre": nombre,
               "referencia": str(referencia), "marca": marca, "ean": ean or None, "costo": _numero(costo)}
    for loc, col in LOCALES.items():
        valores[col] = _numero(cantidades.get(loc, 0))
    for c, nombre_col in enumerate(COLUMNAS, start=1):
        celda = ws.cell(row=r, column=c, value=valores.get(nombre_col))
        celda.font = FUENTE
        if nombre_col in ("referencia", "ean"):
            celda.number_format = "@"


def _encabezado(ws, columnas: list[str], anchos: list[int], negrita: bool = True):
    for c, h in enumerate(columnas, start=1):
        ws.cell(row=1, column=c, value=h).font = FUENTE_TITULO if negrita else FUENTE
    for i, w in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def _orden_linea(l: LineaFactura):
    return (l.categoria.strip(), l.sub_categoria.strip(), l.articulo.upper(), str(l.referencia))


def generar_excel(bloques: list[Bloque], modo: str = "unificado") -> bytes:
    wb = Workbook()
    todas = [l for b in bloques for l in b.lineas]
    productos, avisos = unificar(todas)

    # ---------------- Consolidado (formato plantilla) ----------------
    ws = wb.active
    ws.title = "Consolidado"
    _encabezado(ws, COLUMNAS, ANCHOS, negrita=False)
    ws.freeze_panes = None
    r = 2
    if modo == "por_factura":
        for b in bloques:
            for c in range(1, len(COLUMNAS) + 1):
                ws.cell(row=r, column=c).fill = RELLENO_TITULO
            t = ws.cell(row=r, column=1, value=b.titulo)
            t.font, t.alignment = FUENTE_TITULO, Alignment(horizontal="left")
            r += 1
            for l in sorted(b.lineas, key=_orden_linea):
                _fila_plantilla(ws, r, categoria=l.categoria, sub_categoria=l.sub_categoria,
                                nombre=nombre_final(l.articulo, l.marca, l.referencia), referencia=l.referencia,
                                marca=l.marca, costo=l.costo, ean=l.ean, cantidades={l.local: l.cantidad})
                r += 1
    else:
        for p in productos:
            _fila_plantilla(ws, r, categoria=p.categoria, sub_categoria=p.sub_categoria, nombre=p.nombre,
                            referencia=p.referencia, marca=p.marca, costo=p.costo, ean=p.ean,
                            cantidades=p.cantidades)
            r += 1

    # ---------------- Unificado (con total) ----------------
    u = wb.create_sheet("Unificado")
    cols = ["Referencia", "Nombre", "Marca", "Categoría", "Subcategoría", "Costo", *LOCALES, "TOTAL",
            "Facturas de origen"]
    _encabezado(u, cols, [16, 44, 18, 20, 30, 11, *[14] * len(LOCALES), 10, 70])
    n_loc = len(LOCALES)
    for i, p in enumerate(productos, start=2):
        origen = "; ".join(f"{a} ({loc}: {_numero(q)})" for a, loc, q in p.origenes)
        valores = [p.referencia, p.nombre, p.marca, p.categoria.strip(), p.sub_categoria.strip(), _numero(p.costo),
                   *[_numero(p.cantidades.get(loc, 0)) for loc in LOCALES], _numero(p.total), origen]
        for c, v in enumerate(valores, start=1):
            cel = u.cell(row=i, column=c, value=v)
            cel.font = FUENTE_TITULO if c == 7 + n_loc else FUENTE
            if c == 1:
                cel.number_format = "@"
            if c == 6:
                cel.number_format = "#,##0"
    fila_t = len(productos) + 2
    u.cell(row=fila_t, column=1, value="TOTAL GENERAL").font = FUENTE_TITULO
    for j, loc in enumerate(LOCALES):
        u.cell(row=fila_t, column=7 + j, value=_numero(sum(p.cantidades.get(loc, 0) for p in productos))).font = FUENTE_TITULO
    u.cell(row=fila_t, column=7 + n_loc, value=_numero(sum(p.total for p in productos))).font = FUENTE_TITULO
    if avisos:
        u.cell(row=fila_t + 2, column=1, value="Avisos de la unificación:").font = FUENTE_TITULO
        for k, a in enumerate(avisos, start=fila_t + 3):
            u.cell(row=k, column=1, value=a).font = FUENTE

    # ---------------- Detalle por factura (nada se pierde) ----------------
    d = wb.create_sheet("Detalle por factura")
    cols = ["Factura", "Archivo", "Local", "Referencia", "Nombre", "Descripción original del proveedor",
            "Marca", "Cantidad", "Costo", "Subtotal"]
    _encabezado(d, cols, [44, 34, 15, 16, 40, 60, 18, 10, 11, 13])
    i = 2
    for b in bloques:
        for l in b.lineas:
            valores = [b.titulo, b.archivo, l.local, l.referencia, nombre_final(l.articulo, l.marca, l.referencia),
                       l.descripcion, l.marca, _numero(l.cantidad), _numero(l.costo), round(l.costo * l.cantidad)]
            for c, v in enumerate(valores, start=1):
                cel = d.cell(row=i, column=c, value=v)
                cel.font = FUENTE
                if c == 4:
                    cel.number_format = "@"
                if c in (9, 10):
                    cel.number_format = "#,##0"
            i += 1

    # ---------------- Verificacion ----------------
    v = wb.create_sheet("Verificacion")
    enc = ["archivo", "proveedor", "local", "productos", "unidades", "suma costo x cantidad",
           "total impreso en la factura", "diferencia", "estado"]
    _encabezado(v, enc, [45, 22, 16, 11, 11, 20, 26, 12, 24])
    for i, b in enumerate(bloques, start=2):
        suma = sum(l.costo * l.cantidad for l in b.lineas)
        unidades = sum(l.cantidad for l in b.lineas)
        dif = None if b.total_impreso is None else round(suma - b.total_impreso)
        estado = "SIN TOTAL PARA COMPARAR" if dif is None else ("OK" if abs(dif) <= max(2, len(b.lineas)) else "REVISAR")
        for c, val in enumerate([b.archivo, b.proveedor, b.local, len(b.lineas), _numero(unidades), round(suma),
                                 b.total_impreso, dif, estado], start=1):
            cel = v.cell(row=i, column=c, value=val)
            cel.font = FUENTE
            if c in (6, 7, 8):
                cel.number_format = "#,##0"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
