"""Gestion dinamica de marcas: listar, agregar, editar alias, activar/desactivar y detectar en facturas.

Cada marca:  {"nombre": "ENGOL", "alias": ["LUNA BARRANQUILLA"], "activa": true,
              "categoria_defecto": ["JUGUETES", "PELUCHES"] | null}
  - nombre: como se escribe en la columna "marca" del Excel (siempre en mayusculas).
  - alias: otros textos que, si aparecen en la factura, identifican esta marca/proveedor.
"""
from __future__ import annotations

import re

from . import config
from .almacen import obtener_almacen
from .extractor import normalizar


def canonico(nombre: str) -> str:
    """'  Engol  collections' -> 'ENGOL COLLECTIONS' (sin tildes, un espacio)."""
    return re.sub(r"\s+", " ", normalizar(str(nombre or ""))).strip()


def para_mostrar(nombre: str) -> str:
    """'DAY COLORS' -> 'Day Colors'; siglas de 1-2 letras se dejan en mayuscula ('SH', 'KF')."""
    menores = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "Y", "E"}
    partes = []
    for i, p in enumerate(str(nombre or "").split()):
        if p.upper() in menores and i > 0:
            partes.append(p.lower())
        elif len(p) <= 2:
            partes.append(p.upper())
        else:
            partes.append("-".join(s.capitalize() for s in p.lower().split("-")))
    return " ".join(partes)


def _semilla() -> list[dict]:
    """Marcas iniciales a partir de la configuracion historica (config.PROVEEDORES)."""
    por_marca: dict[str, set[str]] = {}
    for alias, marca in config.PROVEEDORES.items():
        por_marca.setdefault(canonico(marca), set()).add(canonico(alias))
    res = []
    for marca, alias in sorted(por_marca.items()):
        cat = config.CATEGORIA_POR_PROVEEDOR.get(marca)
        res.append({"nombre": marca, "alias": sorted(alias - {marca}), "activa": True,
                    "categoria_defecto": list(cat) if cat else None})
    return res


def listar(solo_activas: bool = False, almacen=None) -> list[dict]:
    alm = almacen or obtener_almacen()
    marcas = alm.listar_marcas()
    if not marcas:  # primera vez: sembrar con las marcas conocidas
        for m in _semilla():
            alm.guardar_marca(m)
        marcas = alm.listar_marcas()
    marcas = sorted(marcas, key=lambda m: m["nombre"])
    return [m for m in marcas if m.get("activa", True)] if solo_activas else marcas


def nombres(solo_activas: bool = True, almacen=None) -> list[str]:
    return [m["nombre"] for m in listar(solo_activas, almacen)]


def buscar(nombre: str, almacen=None) -> dict | None:
    c = canonico(nombre)
    return next((m for m in listar(False, almacen) if m["nombre"] == c), None)


def agregar(nombre: str, alias: list[str] | str = "", categoria_defecto: tuple | None = None,
            almacen=None) -> tuple[bool, str]:
    """Agrega una marca nueva. Devuelve (creada, mensaje). Si ya existe, no la duplica."""
    c = canonico(nombre)
    if len(c) < 2:
        return False, "Escribe un nombre de marca valido."
    if isinstance(alias, str):
        alias = [a for a in re.split(r"[,;\n]", alias)]
    alias = sorted({canonico(a) for a in alias if canonico(a)} - {c})
    alm = almacen or obtener_almacen()
    existente = buscar(c, alm)
    if existente:
        if not existente.get("activa", True):
            alm.guardar_marca({**existente, "activa": True})
            return False, f"La marca {c} ya existia y estaba desactivada: se reactivo."
        if alias and set(alias) - set(existente.get("alias") or []):
            alm.guardar_marca({**existente, "alias": sorted(set(existente.get("alias") or []) | set(alias))})
            return False, f"La marca {c} ya existe: se agregaron los alias nuevos."
        return False, f"La marca {c} ya existe."
    alm.guardar_marca({"nombre": c, "alias": alias, "activa": True,
                       "categoria_defecto": list(categoria_defecto) if categoria_defecto else None})
    return True, f"Marca {c} agregada."


def actualizar(nombre: str, *, alias: list[str] | None = None, activa: bool | None = None,
               categoria_defecto: tuple | None | str = "sin_cambio", almacen=None) -> None:
    alm = almacen or obtener_almacen()
    m = buscar(nombre, alm)
    if not m:
        raise ValueError(f"No existe la marca {nombre}")
    m = dict(m)
    if alias is not None:
        m["alias"] = sorted({canonico(a) for a in alias if canonico(a)} - {m["nombre"]})
    if activa is not None:
        m["activa"] = bool(activa)
    if categoria_defecto != "sin_cambio":
        m["categoria_defecto"] = list(categoria_defecto) if categoria_defecto else None
    m.pop("creado_en", None) if alm.tipo == "supabase" else None
    alm.guardar_marca(m)


def detectar(texto: str, archivo: str = "", almacen=None) -> str:
    """Marca cuyo nombre o alias aparece en la factura (o en el nombre del archivo)."""
    t = normalizar(texto[:3000]) + " " + normalizar(archivo)
    candidatos = []
    for m in listar(True, almacen):
        for clave in [m["nombre"], *(m.get("alias") or [])]:
            if clave and re.search(r"(?<![A-Z0-9])" + re.escape(clave) + r"(?![A-Z0-9])", t):
                candidatos.append((len(clave), m["nombre"]))
    return max(candidatos)[1] if candidatos else ""  # el texto mas largo (mas especifico) gana


def categorias_por_marca(almacen=None) -> dict[str, tuple[str, str]]:
    return {m["nombre"]: tuple(m["categoria_defecto"]) for m in listar(True, almacen)
            if m.get("categoria_defecto")}
