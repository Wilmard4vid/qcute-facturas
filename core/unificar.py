"""Unificacion de facturas de varios locales SIN duplicar referencias.

Regla principal: misma referencia + misma marca = un solo producto -> una sola fila,
con la cantidad de cada local en su columna y el total general.
Se conserva de donde salio cada cantidad (factura y local) para poder rastrearla.

Casos especiales:
  * Una misma factura trae la misma referencia con descripciones distintas (p. ej. tonos 00, 01, 02
    de la referencia CA1862): son variantes, NO se mezclan entre si.
  * La misma referencia llega con costos distintos en facturas diferentes: se usa el costo con mayor
    cantidad pedida y se genera un aviso.
  * Productos sin referencia: se unen por marca + nombre del articulo.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .config import LOCALES, SIN_CATEGORIA
from .extractor import normalizar
from .marcas import canonico
from .nombres import nombre_final


@dataclass
class LineaFactura:
    """Un producto tal como viene en UNA factura de UN local (despues de la revision del usuario)."""
    archivo: str
    local: str
    referencia: str
    descripcion: str        # texto original del proveedor (se conserva siempre)
    articulo: str           # nombre corto editable
    marca: str
    categoria: str
    sub_categoria: str
    costo: float
    cantidad: float
    ean: str = ""


@dataclass
class ProductoUnificado:
    referencia: str
    articulo: str
    marca: str
    categoria: str
    sub_categoria: str
    costo: float
    ean: str = ""
    cantidades: dict[str, float] = field(default_factory=dict)        # local -> cantidad
    origenes: list[tuple[str, str, float]] = field(default_factory=list)  # (archivo, local, cantidad)
    descripciones: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return sum(self.cantidades.values())

    @property
    def nombre(self) -> str:
        return nombre_final(self.articulo, self.marca, self.referencia)


def ref_normalizada(ref: str) -> str:
    """'eng 001 ' -> 'ENG001'. Mayusculas y sin espacios (el guion se respeta)."""
    return normalizar(str(ref or "")).replace(" ", "").strip()


def _variantes(lineas: list[LineaFactura]) -> set[tuple[str, str]]:
    """(marca, referencia) que dentro de UNA misma factura aparecen con descripciones distintas."""
    por_archivo: dict[tuple, set[str]] = defaultdict(set)
    for l in lineas:
        r = ref_normalizada(l.referencia)
        if r:
            por_archivo[(l.archivo, canonico(l.marca), r)].add(normalizar(l.descripcion or l.articulo).strip())
    return {(m, r) for (_, m, r), descs in por_archivo.items() if len(descs) > 1}


def _llave(l: LineaFactura, variantes: set) -> tuple:
    m, r = canonico(l.marca), ref_normalizada(l.referencia)
    if not r:
        return ("SIN-REF", m, normalizar(l.articulo or l.descripcion).strip())
    if (m, r) in variantes:
        return ("VAR", m, r, normalizar(l.descripcion or l.articulo).strip())
    return ("REF", m, r)


def _sufijo_variante(desc: str, otras: list[str]) -> str:
    """Palabras que distinguen esta variante de las demas (p. ej. el tono '03')."""
    propias = normalizar(desc).split()
    comunes = set.intersection(*(set(normalizar(o).split()) for o in otras)) if otras else set()
    dif = [p for p in propias if p not in comunes]
    return " ".join(dif[:2])


def unificar(lineas: list[LineaFactura]) -> tuple[list[ProductoUnificado], list[str]]:
    variantes = _variantes(lineas)
    grupos: dict[tuple, list[LineaFactura]] = defaultdict(list)
    for l in lineas:
        if l.cantidad <= 0 and not (l.referencia or l.articulo):
            continue
        grupos[_llave(l, variantes)].append(l)

    avisos: list[str] = []
    descs_por_ref: dict[tuple, list[str]] = defaultdict(list)
    for k, ls in grupos.items():
        if k[0] == "VAR":
            descs_por_ref[(k[1], k[2])].append(ls[0].descripcion)

    productos: list[ProductoUnificado] = []
    for k, ls in grupos.items():
        base = ls[0]
        # costo: el de mayor cantidad pedida
        peso: Counter = Counter()
        for l in ls:
            peso[round(float(l.costo), 2)] += float(l.cantidad) or 1
        costo = peso.most_common(1)[0][0]
        if len(peso) > 1:
            lista = ", ".join(f"${c:,.0f}" for c in sorted(peso))
            avisos.append(f"{base.referencia or base.articulo}: costo distinto entre facturas ({lista}); "
                          f"se usó ${costo:,.0f}")
        # categoria: la mas usada que no sea SIN CATEGORIZAR
        cats = Counter((l.categoria, l.sub_categoria) for l in ls if l.categoria.strip() != SIN_CATEGORIA[0])
        cat, sub = cats.most_common(1)[0][0] if cats else (base.categoria, base.sub_categoria)
        if len(cats) > 1:
            avisos.append(f"{base.referencia}: tenía categorías distintas entre facturas; se usó {cat.strip()} / {sub.strip()}")

        articulo = next((l.articulo for l in ls if str(l.articulo).strip()), base.descripcion)
        if k[0] == "VAR":
            otras = [d for d in descs_por_ref[(k[1], k[2])] if normalizar(d) != normalizar(base.descripcion)]
            suf = _sufijo_variante(base.descripcion, otras)
            if suf and normalizar(suf) not in normalizar(articulo):
                articulo = f"{articulo} {suf}"

        p = ProductoUnificado(referencia=str(base.referencia).strip(), articulo=articulo, marca=canonico(base.marca),
                              categoria=cat, sub_categoria=sub, costo=costo,
                              ean=next((l.ean for l in ls if l.ean), ""))
        for l in ls:
            p.cantidades[l.local] = p.cantidades.get(l.local, 0) + float(l.cantidad)
            p.origenes.append((l.archivo, l.local, float(l.cantidad)))
            if l.descripcion and l.descripcion not in p.descripciones:
                p.descripciones.append(l.descripcion)
        productos.append(p)

    # referencias iguales con marcas distintas: no se unen (pueden ser productos distintos), pero se avisa
    por_ref = defaultdict(set)
    for p in productos:
        if p.referencia:
            por_ref[ref_normalizada(p.referencia)].add(p.marca)
    for r, ms in por_ref.items():
        if len(ms) > 1:
            avisos.append(f"La referencia {r} aparece con marcas distintas ({', '.join(sorted(ms))}): "
                          f"quedó en filas separadas; si es el mismo producto, unifica la marca.")

    productos.sort(key=lambda p: (p.categoria.strip(), p.sub_categoria.strip(), p.articulo.upper(),
                                  ref_normalizada(p.referencia)))
    return productos, avisos


def tabla_unificada(productos: list[ProductoUnificado]):
    """DataFrame para mostrar en pantalla: referencia, nombre, cantidad por local y total."""
    import pandas as pd
    filas = []
    for p in productos:
        f = {"Referencia": p.referencia, "Nombre": p.nombre, "Marca": p.marca,
             "Categoría": p.categoria.strip(), "Costo": p.costo}
        for loc in LOCALES:
            f[loc] = p.cantidades.get(loc, 0)
        f["Total"] = p.total
        f["Facturas"] = len({o[0] for o in p.origenes})
        filas.append(f)
    return pd.DataFrame(filas)
