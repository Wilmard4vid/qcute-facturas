-- Esquema para guardar marcas y memoria de categorias de forma permanente.
-- Ejecutar UNA vez en Supabase -> SQL Editor. Es seguro volver a ejecutarlo:
-- no borra ni reemplaza registros existentes (if not exists / on conflict do nothing).

create table if not exists public.marcas (
  id bigint generated always as identity primary key,
  nombre text not null unique,
  alias text[] not null default '{}',
  activa boolean not null default true,
  categoria_defecto text[],
  creado_en timestamptz not null default now()
);

create table if not exists public.memoria_categorias (
  referencia text primary key,
  categoria text not null,
  sub_categoria text not null,
  actualizado_en timestamptz not null default now()
);

-- Seguridad: RLS activo y SIN politicas publicas. Solo la app (clave secreta/service_role) puede leer y escribir.
alter table public.marcas enable row level security;
alter table public.memoria_categorias enable row level security;

-- Marcas iniciales (las que ya conoce la app)
insert into public.marcas (nombre, alias, categoria_defecto) values
  ('ANI-K', array['KOPPED']::text[], null),
  ('BAMBELLA', '{}', null),
  ('CAPRICHOS', array['CAPRICHOS MAKEUP']::text[], null),
  ('DAY COLORS', '{}', null),
  ('DULCERIA LOS PARAGUITAS', array['PARAGUITAS']::text[], array['HOGAR','DULCES']::text[]),
  ('ENGOL', array['LUNA BARRANQUILLA']::text[], null),
  ('FREDY BUSTAMANTE', array['BUSTAMANTE']::text[], null),
  ('GLASEYIS', '{}', array['ACCESORIOS BELLEZA','GAFAS']::text[]),
  ('HADARA', '{}', null),
  ('IMPORTADORA DE BELLEZA', '{}', null),
  ('LOREAL', array['L''OREAL']::text[], null),
  ('LOVERS', '{}', array['JUGUETES','PELUCHES']::text[]),
  ('MAFFICK', array['AVENTURINA']::text[], null),
  ('MAKASTORE', '{}', null),
  ('MALU', '{}', null),
  ('MAQUILLAJE SYS', '{}', null),
  ('PANDA MEDELLIN', '{}', null),
  ('RYOMED', '{}', null),
  ('SAMY', array['COSMETICOS SAMY']::text[], null),
  ('SANTUS', array['ERIKA MARIA GIRALDO']::text[], null),
  ('SH MAQUILLAJE', '{}', null)
on conflict (nombre) do nothing;
