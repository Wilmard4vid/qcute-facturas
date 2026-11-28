"""Almacenamiento de datos que deben sobrevivir entre sesiones: marcas y memoria de categorias.

Dos modos, misma interfaz:
  * Supabase (recomendado en la nube): si existen SUPABASE_URL y SUPABASE_KEY en los secretos.
    Datos permanentes y compartidos por todos los usuarios.
  * Archivo JSON en data/ (por defecto): sirve en local. En Streamlit Cloud se reinicia cuando
    la app se reinicia.
Nunca se borran registros: las marcas se desactivan, no se eliminan.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"


def _secreto(nombre: str) -> str | None:
    try:
        import streamlit as st
        v = st.secrets.get(nombre)
        if v:
            return str(v)
    except Exception:  # noqa: BLE001
        pass
    return os.environ.get(nombre)


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AlmacenJSON:
    tipo = "archivo"

    def __init__(self, carpeta: Path = DATA):
        self.carpeta = Path(carpeta)
        self.f_marcas = self.carpeta / "marcas.json"
        self.f_memoria = self.carpeta / "memoria_categorias.json"

    def _leer(self, f: Path, defecto):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return defecto

    def _escribir(self, f: Path, datos) -> None:
        self.carpeta.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(f)

    # --- marcas ---
    def listar_marcas(self) -> list[dict]:
        return self._leer(self.f_marcas, [])

    def guardar_marca(self, marca: dict) -> None:
        """Inserta o actualiza por nombre (no borra nada)."""
        marcas = self.listar_marcas()
        for m in marcas:
            if m["nombre"] == marca["nombre"]:
                m.update(marca)
                break
        else:
            marcas.append({"creado_en": _ahora(), **marca})
        self._escribir(self.f_marcas, marcas)

    # --- memoria de categorias: referencia -> [categoria, sub_categoria] ---
    def leer_memoria(self) -> dict[str, list[str]]:
        return self._leer(self.f_memoria, {})

    def guardar_memoria(self, nuevas: dict[str, list[str]]) -> None:
        mem = self.leer_memoria()
        mem.update(nuevas)
        self._escribir(self.f_memoria, mem)


class AlmacenSupabase:
    """Usa la API REST de Supabase (PostgREST). Requiere la clave secreta (service role) del proyecto,
    que solo vive en el servidor de la app; las tablas tienen RLS activo y sin politicas publicas."""
    tipo = "supabase"

    def __init__(self, url: str, clave: str, cliente=None):
        import httpx

        self.http = cliente or httpx.Client(
            base_url=url.rstrip("/") + "/rest/v1",
            headers={"apikey": clave, "Authorization": f"Bearer {clave}",
                     "Content-Type": "application/json"},
            timeout=15)

    def _get(self, ruta: str, **params):
        r = self.http.get(ruta, params=params)
        r.raise_for_status()
        return r.json()

    def _upsert(self, tabla: str, filas: list[dict], conflicto: str) -> None:
        if not filas:
            return
        r = self.http.post(f"/{tabla}", params={"on_conflict": conflicto}, content=json.dumps(filas),
                           headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
        r.raise_for_status()

    def listar_marcas(self) -> list[dict]:
        filas = self._get("/marcas", select="nombre,alias,activa,categoria_defecto,creado_en", order="nombre")
        return [{**f, "alias": f.get("alias") or []} for f in filas]

    def guardar_marca(self, marca: dict) -> None:
        self._upsert("marcas", [marca], "nombre")

    def leer_memoria(self) -> dict[str, list[str]]:
        filas = self._get("/memoria_categorias", select="referencia,categoria,sub_categoria")
        return {f["referencia"]: [f["categoria"], f["sub_categoria"]] for f in filas}

    def guardar_memoria(self, nuevas: dict[str, list[str]]) -> None:
        self._upsert("memoria_categorias",
                     [{"referencia": k, "categoria": c, "sub_categoria": s, "actualizado_en": _ahora()}
                      for k, (c, s) in nuevas.items()], "referencia")


_almacen = None


def obtener_almacen():
    """Devuelve el almacen configurado (se crea una sola vez por proceso)."""
    global _almacen
    if _almacen is None:
        url, clave = _secreto("SUPABASE_URL"), _secreto("SUPABASE_KEY")
        _almacen = AlmacenSupabase(url, clave) if url and clave else AlmacenJSON()
    return _almacen
