"""Nombres cortos de producto con la estructura:  Articulo - Marca - Referencia

Ejemplo:
  "CAMISETA MANGA CORTA CUELLO REDONDO PARA DAMA COLOR BLANCO MARCA ENGOL REFERENCIA ENG001"
  -> articulo "Camiseta Dama"  -> nombre "Camiseta Dama - Engol - ENG001"

La descripcion original del proveedor NO se pierde: se guarda aparte (columna "descripcion" en la
app y hoja "Detalle por factura" en el Excel).
"""
from __future__ import annotations

import re

from .extractor import normalizar
from .marcas import para_mostrar

MAX_PALABRAS = 3

# Palabras que se quitan pero no cortan el nombre
RELLENO = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "Y", "E", "EN", "A", "AL", "UN", "UNA", "RF", "REF",
           "REFERENCIA", "MARCA", "COD", "CODIGO", "UND", "UNIDAD", "UNIDADES", "PCS", "DZ", "DOC",
           "PAQ", "ST", "NEW", "NUEVO", "NUEVA", "TESTER"}
# Palabras donde termina el "articulo" (lo que sigue son detalles: color, tamano, tono, uso...)
CORTE = {"CON", "PARA", "X", "TONO", "TONOS", "COLOR", "COLORES", "SURTIDO", "SURTIDOS", "SURTIDA",
         "SURTIDAS", "MODELO", "MODELOS", "TALLA", "MEDIDA", "#", "POR", "SIN", "TIPO", "REFERENCIA",
         "MARCA", "REF"}
# Destinatario: si aparece en la descripcion, se agrega al articulo (Camiseta + Dama)
DESTINO = {"DAMA": "Dama", "DAMAS": "Dama", "MUJER": "Mujer", "HOMBRE": "Hombre", "CABALLERO": "Caballero",
           "NINA": "Niña", "NINAS": "Niña", "NINO": "Niño", "NINOS": "Niño", "INFANTIL": "Infantil",
           "BEBE": "Bebé", "UNISEX": "Unisex"}
# Palabras que no deben quedar al final del nombre
DEBILES = {"ANTI", "MINI", "SUPER", "EXTRA", "MAS", "MUY", "TIPO", "DOBLE"}


def _titulo(palabra: str) -> str:
    """'CAMISETA' -> 'Camiseta', 'MASCA-PESTA' -> 'Masca-Pesta'."""
    return "-".join(p[:1].upper() + p[1:].lower() for p in palabra.split("-"))


def articulo_corto(descripcion: str, marca: str = "", referencia: str = "") -> str:
    texto = re.sub(r"\([^)]*\)", " ", str(descripcion or ""))         # quita parentesis
    texto = re.sub(r"[,;:/|]+", " ", texto)
    texto = re.sub(r"(?<=[A-Za-zÁÉÍÓÚÑáéíóúñ])\.(?=[A-Za-zÁÉÍÓÚÑáéíóúñ])", " ", texto)  # MOD.DORADO
    toks = texto.split()
    ref_n = normalizar(referencia).strip()
    palabras_marca = set(normalizar(marca).split()) if marca else set()

    # prefijos de 1-2 letras al inicio (V de Vogue, SA de Samy, KF, HK...)
    while len(toks) > 1 and re.fullmatch(r"[A-Za-z]{1,2}", toks[0]) and len(toks[1]) >= 3:
        toks = toks[1:]

    elegidas: list[str] = []
    for t in toks:
        n = normalizar(t).strip(".-")
        if not n:
            continue
        if ref_n and (n == ref_n or n.replace("-", "") == ref_n.replace("-", "")):
            continue
        if n in palabras_marca and elegidas:
            continue
        if n in RELLENO:
            continue
        if n in CORTE or n.startswith("#") or any(c.isdigit() for c in n):
            if elegidas:
                break
            continue
        if n in DESTINO:
            continue  # se agrega al final
        elegidas.append(t.strip(".-"))
        if len(elegidas) >= MAX_PALABRAS:
            break

    while len(elegidas) > 1 and normalizar(elegidas[-1]) in DEBILES:
        elegidas.pop()

    destinos = [DESTINO[normalizar(t).strip(".-")] for t in toks if normalizar(t).strip(".-") in DESTINO]
    if destinos and elegidas:
        elegidas = elegidas[:1] + [destinos[0]]          # "Camiseta" + "Dama"
    elif destinos:
        elegidas = [destinos[0]]

    if not elegidas:  # no quedo nada util: primeras palabras de la descripcion original
        elegidas = [t for t in toks if not any(c.isdigit() for c in t)][:2] or toks[:1]
    return " ".join(elegidas).strip().upper()


def nombre_final(articulo: str, marca: str, referencia: str) -> str:
    """ARTICULO - MARCA - REFERENCIA, todo en mayusculas (omite las partes vacias)."""
    partes = [str(articulo or "").strip(), str(marca or "").strip(), str(referencia or "").strip()]
    return " - ".join(p for p in partes if p).upper()
