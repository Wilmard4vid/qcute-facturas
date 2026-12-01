"""Pruebas de: unificacion sin duplicados, marcas dinamicas y nombres cortos.

Ejecutar:  python -m pytest tests -q
"""
import io
import json
import sys
from pathlib import Path

import os
import pytest
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import marcas  # noqa: E402
from core.almacen import AlmacenJSON, AlmacenSupabase  # noqa: E402
from core.excel import Bloque, generar_excel  # noqa: E402
from core.nombres import articulo_corto, nombre_final  # noqa: E402
from core.unificar import LineaFactura, unificar  # noqa: E402

MUESTRAS = Path("/mnt/user-data/attachments/2a8536d2-6742-5758-804a-300c2b422b6d")


def L(archivo, local, ref, cant, costo=1000, desc="CAMISETA DAMA", marca="ENGOL", cat="HOGAR", sub="MEDIAS"):
    return LineaFactura(archivo=archivo, local=local, referencia=ref, descripcion=desc,
                        articulo=articulo_corto(desc, marca, ref), marca=marca, categoria=cat,
                        sub_categoria=sub, costo=costo, cantidad=cant)


def hojas(bloques, modo="unificado"):
    return load_workbook(io.BytesIO(generar_excel(bloques, modo)))


def bloque(lineas, local, archivo):
    return Bloque(titulo=f"FACTURA {archivo} — {local}", lineas=lineas, archivo=archivo, proveedor="ENGOL",
                  local=local, total_impreso=round(sum(l.costo * l.cantidad for l in lineas)))


# ---------------------------------------------------------------------------
# 1. Unificacion
# ---------------------------------------------------------------------------
def test_ejemplo_eng001_una_fila_con_cantidad_por_local_y_total():
    bloques = [bloque([L("f1.pdf", "ARRECIFE", "ENG001", 5)], "ARRECIFE", "f1.pdf"),
               bloque([L("f2.pdf", "LA 30", "ENG001", 3)], "LA 30", "f2.pdf"),
               bloque([L("f3.pdf", "PLAZA DEL SOL", "ENG001", 8)], "PLAZA DEL SOL", "f3.pdf")]
    productos, avisos = unificar([l for b in bloques for l in b.lineas])
    assert len(productos) == 1
    p = productos[0]
    assert p.cantidades == {"ARRECIFE": 5, "LA 30": 3, "PLAZA DEL SOL": 8}
    assert p.total == 16
    assert len(p.origenes) == 3 and not avisos

    wb = hojas(bloques)
    ws = wb["Consolidado"]
    filas = [r for r in ws.iter_rows(min_row=2, values_only=True) if r[3] == "ENG001"]
    assert len(filas) == 1, "ENG001 debe aparecer una sola vez en la hoja que se importa"
    assert filas[0][13:16] == (5, 3, 8)                     # CC_ADMARRECIFES, CC_ADMLA30STAMTA, CC_ADMPSOLQUILLA
    assert ws.max_column == 16                              # formato de la plantilla intacto
    u = [r for r in wb["Unificado"].iter_rows(min_row=2, values_only=True) if r[0] == "ENG001"]
    assert u[0][6:10] == (5, 3, 8, 16)                      # locales + TOTAL


def test_referencia_y_marca_escritas_distinto_se_unen():
    ls = [L("a", "ARRECIFE", "ENG001", 1, marca="Engol"), L("b", "LA 30", " eng 001", 2, marca="ENGOL "),
          L("c", "PLAZA DEL SOL", "ENG001", 3, marca="engol")]
    productos, _ = unificar(ls)
    assert len(productos) == 1 and productos[0].total == 6


def test_dos_facturas_del_mismo_local_se_suman_en_ese_local():
    productos, _ = unificar([L("a", "ARRECIFE", "X1", 4), L("b", "ARRECIFE", "X1", 6), L("c", "LA 30", "X1", 1)])
    assert len(productos) == 1
    assert productos[0].cantidades == {"ARRECIFE": 10, "LA 30": 1}
    assert len(productos[0].origenes) == 3  # se conserva el detalle de cada factura


def test_variantes_de_una_misma_referencia_no_se_mezclan():
    # Ani-K: misma referencia CA1862 con tonos distintos dentro de la misma factura
    ls = [L("a", "ARRECIFE", "CA1862", 3, 25700, "BASE BONITA 00", "ANI-K"),
          L("a", "ARRECIFE", "CA1862", 6, 25700, "BASE BONITA 01", "ANI-K"),
          L("b", "LA 30", "CA1862", 2, 25700, "BASE BONITA 00", "ANI-K")]
    productos, _ = unificar(ls)
    assert len(productos) == 2
    por_nombre = {p.nombre: p for p in productos}
    assert por_nombre["BASE BONITA 00 - ANI-K - CA1862"].cantidades == {"ARRECIFE": 3, "LA 30": 2}
    assert por_nombre["BASE BONITA 01 - ANI-K - CA1862"].cantidades == {"ARRECIFE": 6}


def test_costo_distinto_no_duplica_y_avisa():
    productos, avisos = unificar([L("a", "ARRECIFE", "R9", 2, 1000), L("b", "LA 30", "R9", 10, 1200)])
    assert len(productos) == 1 and productos[0].costo == 1200 and productos[0].total == 12
    assert any("costo distinto" in a for a in avisos)


def test_misma_referencia_con_marcas_distintas_queda_separada_y_avisa():
    productos, avisos = unificar([L("a", "ARRECIFE", "100", 1, marca="SAMY"), L("b", "LA 30", "100", 1, marca="ENGOL")])
    assert len(productos) == 2
    assert any("marcas distintas" in a for a in avisos)


def test_productos_sin_referencia_se_unen_por_marca_y_articulo():
    productos, _ = unificar([L("a", "ARRECIFE", "", 15, 3700, "Pegas Salon pro", "MAKA"),
                             L("b", "LA 30", "", 24, 3700, "PEGAS SALON PRO", "MAKA")])
    assert len(productos) == 1 and productos[0].total == 39


def test_no_se_pierde_informacion_detalle_y_descripcion_original():
    desc = "CAMISETA MANGA CORTA CUELLO REDONDO PARA DAMA COLOR BLANCO MARCA ENGOL REFERENCIA ENG001"
    bloques = [bloque([L("f1.pdf", "ARRECIFE", "ENG001", 5, desc=desc)], "ARRECIFE", "f1.pdf"),
               bloque([L("f2.pdf", "LA 30", "ENG001", 3, desc=desc)], "LA 30", "f2.pdf")]
    wb = hojas(bloques)
    det = list(wb["Detalle por factura"].iter_rows(min_row=2, values_only=True))
    assert len(det) == 2
    assert {r[5] for r in det} == {desc}                     # descripcion completa conservada
    assert {r[4] for r in det} == {"CAMISETA DAMA - ENGOL - ENG001"}
    assert sum(r[7] for r in det) == 8


def test_modo_por_factura_sigue_funcionando():
    bloques = [bloque([L("f1.pdf", "ARRECIFE", "ENG001", 5)], "ARRECIFE", "f1.pdf"),
               bloque([L("f2.pdf", "LA 30", "ENG001", 3)], "LA 30", "f2.pdf")]
    ws = hojas(bloques, "por_factura")["Consolidado"]
    titulos = [r[0] for r in ws.iter_rows(min_row=2, values_only=True) if r[1] is None]
    assert titulos == ["FACTURA f1.pdf — ARRECIFE", "FACTURA f2.pdf — LA 30"]


# ---------------------------------------------------------------------------
# 2. Facturas reales: las 3 de Bambella (una por local, comparten referencias)
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not MUESTRAS.exists(), reason="sin facturas de muestra")
def test_facturas_reales_bambella_tres_locales():
    from core.categorias import cargar_taxonomia
    from core.extractor import extraer
    from core.procesar import documento_a_tabla, tabla_a_bloque

    tax = cargar_taxonomia()
    archivos = {"1564bd52-MAKA-ARRECIFE.pdf": "ARRECIFE", "a96fd35d-MAKA-_LA_30.pdf": "LA 30",
                "48469294-MAKA-PLAZA_DEL_SOL.pdf": "PLAZA DEL SOL"}
    bloques, refs_por_factura, totales = [], [], {}
    for nombre, local in archivos.items():
        doc = extraer(nombre, (MUESTRAS / nombre).read_bytes())
        assert doc.local == local
        df = documento_a_tabla(doc, tax, {})
        b = tabla_a_bloque(df, titulo=nombre, marca=doc.proveedor, local=local, sumar_iva=False,
                           archivo=nombre, total_impreso=doc.total_que_cuadra, taxonomia=tax)
        bloques.append(b)
        refs_por_factura.append({l.referencia for l in b.lineas})
        totales[local] = (sum(l.cantidad for l in b.lineas), round(sum(l.cantidad * l.costo for l in b.lineas)))

    wb = hojas(bloques)
    ws = wb["Consolidado"]
    filas = list(ws.iter_rows(min_row=2, values_only=True))
    refs = [r[3] for r in filas]
    assert len(refs) == len(set(refs)), "no debe haber referencias repetidas"
    assert set(refs) == set.union(*refs_por_factura)
    assert len(refs) < sum(len(s) for s in refs_por_factura)   # antes salian repetidas
    for j, local in enumerate(["ARRECIFE", "LA 30", "PLAZA DEL SOL"]):
        unidades = sum(r[13 + j] for r in filas)
        valor = round(sum(r[13 + j] * r[10] for r in filas))
        assert (unidades, valor) == totales[local], f"cantidades/valor de {local} no se conservaron"
    assert totales == {"ARRECIFE": (199, 788700), "LA 30": (201, 793400), "PLAZA DEL SOL": (210, 843200)}
    assert all(" - BAMBELLA - ".upper() in r[2].upper() for r in filas)


# ---------------------------------------------------------------------------
# 3. Nombres cortos
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("desc,marca,ref,esperado", [
    ("CAMISETA MANGA CORTA CUELLO REDONDO PARA DAMA COLOR BLANCO MARCA ENGOL REFERENCIA ENG001", "ENGOL",
     "ENG001", "Camiseta Dama - Engol - ENG001"),
    ("TOPO RF TAN-11", "BAMBELLA", "TAN-11", "Topo - Bambella - TAN-11"),
    ("SA LABIAL BARRA HUMECTANTE # 145", "SAMY", "7703378005860", "Labial Barra Humectante - Samy - 7703378005860"),
    ("TINTA CHERRY TAPE (APLICADOR GRUESO TONOS ROJOS)", "IMPORTADORA DE BELLEZA", "MK371",
     "Tinta Cherry Tape - Importadora de Belleza - MK371"),
    ("COLLAR INFANTIL", "MALU", "24-779", "Collar Infantil - Malu - 24-779"),
    ("OSO CORAZON MOÑO 30CM", "LOVERS", "OSO0037-30LOV", "Oso Corazon Moño - Lovers - OSO0037-30LOV"),
])
def test_nombre_corto(desc, marca, ref, esperado):
    assert nombre_final(articulo_corto(desc, marca, ref), marca, ref) == esperado.upper()


def test_nombre_sin_marca_o_sin_referencia():
    assert nombre_final("Caiman", "", "CAI-3901") == "CAIMAN - CAI-3901"
    assert nombre_final("Pegas Salon Pro", "MAKA", "") == "PEGAS SALON PRO - MAKA"


# ---------------------------------------------------------------------------
# 4. Marcas dinamicas
# ---------------------------------------------------------------------------
@pytest.fixture
def alm(tmp_path):
    return AlmacenJSON(tmp_path)


def test_marcas_se_siembran_con_las_conocidas(alm):
    nombres = marcas.nombres(almacen=alm)
    assert {"ENGOL", "BAMBELLA", "SAMY", "MAFFICK"} <= set(nombres)
    assert "LUNA BARRANQUILLA" in marcas.buscar("ENGOL", alm)["alias"]


def test_agregar_marca_nueva_sin_tocar_codigo(alm):
    creada, _ = marcas.agregar("Nueva Moda", "Nueva Moda S.A.S, NM Import", almacen=alm)
    assert creada and "NUEVA MODA" in marcas.nombres(almacen=alm)
    assert marcas.detectar("REMISION 12 NM IMPORT NIT 900", "factura.pdf", alm) == "NUEVA MODA"
    # persistencia: un almacen nuevo sobre la misma carpeta la sigue viendo
    assert "NUEVA MODA" in marcas.nombres(almacen=AlmacenJSON(alm.carpeta))


def test_no_se_duplican_marcas(alm):
    marcas.agregar("Engol", almacen=alm)
    creada, msg = marcas.agregar("  engol ", "ENGOL COLLECTIONS", almacen=alm)
    assert not creada and "alias" in msg
    assert marcas.nombres(False, alm).count("ENGOL") == 1
    assert "ENGOL COLLECTIONS" in marcas.buscar("ENGOL", alm)["alias"]


def test_desactivar_no_borra(alm):
    marcas.listar(almacen=alm)
    marcas.actualizar("SAMY", activa=False, almacen=alm)
    assert "SAMY" not in marcas.nombres(True, alm)
    assert "SAMY" in marcas.nombres(False, alm)
    creada, msg = marcas.agregar("Samy", almacen=alm)
    assert not creada and "reactivo" in msg and "SAMY" in marcas.nombres(True, alm)


def test_backend_supabase_con_servidor_simulado():
    import httpx
    tablas = {"marcas": {}, "memoria_categorias": {}}

    def manejar(req: httpx.Request):
        tabla = req.url.path.rsplit("/", 1)[-1]
        if req.method == "GET":
            return httpx.Response(200, json=list(tablas[tabla].values()))
        assert req.headers["apikey"] == "clave" and "merge-duplicates" in req.headers["Prefer"]
        llave = req.url.params["on_conflict"]
        for fila in json.loads(req.content):
            tablas[tabla][fila[llave]] = {**tablas[tabla].get(fila[llave], {}), **fila}
        return httpx.Response(201)

    cliente = httpx.Client(base_url="https://x.supabase.co/rest/v1", transport=httpx.MockTransport(manejar),
                           headers={"apikey": "clave"})
    alm = AlmacenSupabase("https://x.supabase.co", "clave", cliente=cliente)
    marcas.agregar("Nueva Moda", almacen=alm)
    assert "NUEVA MODA" in marcas.nombres(almacen=alm) and "ENGOL" in marcas.nombres(almacen=alm)
    alm.guardar_memoria({"ENG001": ["HOGAR", "MEDIAS"]})
    assert alm.leer_memoria() == {"ENG001": ["HOGAR", "MEDIAS"]}


# ---------------- Docenas -> unidades ----------------
from core.extractor import leer_linea  # noqa: E402

PDF_DOCENAS = "/mnt/user-data/attachments/2a8536d2-6742-5758-804a-300c2b422b6d/f9d73cc4-QCUTE_-_LA_30.pdf"


@pytest.mark.parametrize("linea,q,p", [
    ("PIN-4995 PINZA DOC 1 17,808.00 17,808", 12, 1484),        # unidad antes de la cantidad
    ("PIN-1 PINZA 2 DOC 24.000 48.000", 24, 2000),               # unidad despues de la cantidad
    ("PIN-2 PINZA 3DZ 12.000 36.000", 36, 1000),                 # pegada a la cantidad
    ("BO-2309 BOLSO UN 6 23,000.00 138,000", 6, 23000),          # UN no cambia
    ("GOR-4401 GORRA 6 10,000.00 60,000", 6, 10000),             # sin unidad no cambia
])
def test_docenas_se_convierten(linea, q, p):
    it = leer_linea(linea)
    assert it.cantidad == q and it.costo == p
    assert round(it.cantidad * it.costo) == it.total  # el total de la linea no cambia


def test_docenas_ia():
    from core.ia import interpretar_respuesta
    d = interpretar_respuesta("x.jpg", '{"items":[{"referencia":"PIN-1","nombre":"PINZA","cantidad":1,'
                                       '"unidad":"DOC","costo":17808,"total":17808},'
                                       '{"referencia":"BO-1","nombre":"BOLSO","cantidad":2,"unidad":"UN",'
                                       '"costo":5000,"total":10000}]}')
    assert (d.items[0].cantidad, d.items[0].costo) == (12, 1484)
    assert (d.items[1].cantidad, d.items[1].costo) == (2, 5000)


@pytest.mark.skipif(not os.path.exists(PDF_DOCENAS), reason="sin la factura de muestra")
def test_factura_real_con_docenas():
    from core.procesar import documento_a_tabla, procesar_archivo
    d = procesar_archivo("QCUTE - LA 30.pdf", open(PDF_DOCENAS, "rb").read(), "reglas")
    assert d.total_que_cuadra == 374068
    pin = {i.referencia: (i.cantidad, i.costo) for i in d.items if i.referencia.startswith("PIN")}
    assert pin == {"PIN-4995": (12, 1484), "PIN-4670": (12, 1855)}
    t = documento_a_tabla(d, {}, {})
    assert "1 DOC" in t[t.referencia == "PIN-4995"].descripcion.iloc[0]   # queda constancia
