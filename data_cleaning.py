"""Limpeza, padronização e validação dos dados brutos.

Entrada: DataFrame bruto (tudo texto) produzido por ``scraper.assemble_raw_records``.
Saída: DataFrame tratado + relatório de qualidade descrevendo cada correção.
"""

from __future__ import annotations

import logging
import re

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# Marcadores textuais de ausência (comparados em minúsculas). Lista curta de
# propósito: palavras como "None" ou "Null" podem ser títulos reais de filmes.
MISSING_TOKENS = {"", "\\n", "n/a", "<na>"}
RAW_SEP = "|"

# Variações de nomes de países -> nome padronizado.
# O Wikidata às vezes usa o nome do Estado soberano ou nomes oficiais/antigos.
COUNTRY_ALIASES = {
    "united states of america": "United States",
    "usa": "United States",
    "us": "United States",
    "uk": "United Kingdom",
    "great britain": "United Kingdom",
    "people's republic of china": "China",
    "prc": "China",
    "republic of china": "Taiwan",
    "kingdom of the netherlands": "Netherlands",
    "the netherlands": "Netherlands",
    "kingdom of denmark": "Denmark",
    "republic of ireland": "Ireland",
    "state of palestine": "Palestine",
    "palestinian territories": "Palestine",
    "czechia": "Czech Republic",
    "türkiye": "Turkey",
    "russian federation": "Russia",
    "republic of korea": "South Korea",
    "korea, south": "South Korea",
    "democratic people's republic of korea": "North Korea",
    "islamic republic of iran": "Iran",
    "hong kong sar": "Hong Kong",
    "viet nam": "Vietnam",
}


# --------------------------------------------------------------------------
# Conversões elementares
# --------------------------------------------------------------------------
def is_missing(value) -> bool:
    if value is None or value is pd.NA:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    return str(value).strip().lower() in MISSING_TOKENS


def to_float(value) -> float:
    """'8,3' / '8.3' / '8.3/10' -> 8.3; ausente ou inválido -> NaN."""
    if is_missing(value):
        return np.nan
    text = str(value).strip().split("/")[0].replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return np.nan


def to_int_count(value) -> float:
    """Quantidade de votos: '1,234' / '1.2K' / '3M' / '(45)' -> inteiro; inválido -> NaN."""
    if is_missing(value):
        return np.nan
    text = str(value).strip().upper().strip("()").replace(",", "").replace(" ", "")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([KM]?)", text)
    if not match:
        return np.nan
    number = float(match.group(1)) * {"": 1, "K": 1e3, "M": 1e6}[match.group(2)]
    return float(round(number))


def standardize_country(name: str) -> str | None:
    if is_missing(name):
        return None
    clean = re.sub(r"\s+", " ", str(name)).strip()
    return COUNTRY_ALIASES.get(clean.lower(), clean)


def standardize_country_list(raw: str) -> list[str]:
    """Separa, padroniza e remove repetições mantendo a ordem original."""
    if is_missing(raw):
        return []
    seen: list[str] = []
    for part in str(raw).split(RAW_SEP):
        country = standardize_country(part)
        if country and country not in seen:
            seen.append(country)
    return seen


def split_list(raw, sep: str = RAW_SEP) -> list[str]:
    if is_missing(raw):
        return []
    return [p.strip() for p in str(raw).split(sep) if not is_missing(p)]


def _count_by_year(df: pd.DataFrame) -> dict[int, int]:
    return {int(k): int(v) for k, v in df.groupby("ano").size().items()}


# --------------------------------------------------------------------------
# Pipeline de limpeza
# --------------------------------------------------------------------------
def clean_films(raw: pd.DataFrame, years: list[int], min_rating: float,
                max_per_year: int) -> tuple[pd.DataFrame, dict]:
    """Executa todas as etapas de limpeza e devolve (dados_tratados, relatório)."""
    report: dict = {"registros_brutos": int(len(raw))}
    df = raw.copy()

    # 1) Texto: remove espaços extras.
    for col in df.columns:
        if df[col].dtype == object or pd.api.types.is_string_dtype(df[col]):
            df[col] = df[col].astype("string").str.strip()

    # 2) Duplicados: mesmo identificador IMDb conta uma única vez.
    before = len(df)
    df = df.drop_duplicates(subset="tconst", keep="first")
    report["duplicados_removidos"] = before - len(df)

    # 3) Conversões numéricas.
    df["nota"] = df["nota"].map(to_float).astype("float64")
    df["votos"] = df["votos"].map(to_int_count).astype("Int64")
    df["ano"] = pd.to_numeric(df["ano"].map(lambda v: np.nan if is_missing(v) else v),
                              errors="coerce").astype("Int64")
    df["duracao_min"] = pd.to_numeric(
        df["duracao_min"].map(lambda v: np.nan if is_missing(v) else v), errors="coerce").astype("Int64")

    # 4) Listas: países padronizados, gêneros e diretores.
    country_lists = df["paises"].map(standardize_country_list)
    df["paises"] = country_lists.map(RAW_SEP.join)
    df["qtd_paises"] = country_lists.map(len).astype("int64")
    df["generos"] = df["generos"].map(lambda v: ", ".join(split_list(v, ",")))
    df["diretores"] = df["diretores"].map(lambda v: ", ".join(split_list(v)))

    # 5) Valores ausentes: contabiliza antes de descartar registros.
    report["valores_ausentes"] = {
        "titulo": int(df["titulo"].map(is_missing).sum()),
        "ano": int(df["ano"].isna().sum()),
        "nota": int(df["nota"].isna().sum()),
        "votos": int(df["votos"].isna().sum()),
        "duracao_min": int(df["duracao_min"].isna().sum()),
        "generos": int((df["generos"] == "").sum()),
        "diretores": int((df["diretores"] == "").sum()),
        "paises": int((df["qtd_paises"] == 0).sum()),
    }

    # 6) Validação do ano de lançamento.
    year_ok = df["ano"].isin(years)
    report["removidos_ano_fora_do_periodo"] = int((~year_ok).sum())
    df = df[year_ok]

    # 7) Validação da nota mínima (registros sem nota não podem ser comprovados).
    rating_ok = df["nota"] >= min_rating
    report["removidos_nota_abaixo_do_minimo_ou_ausente"] = int((~rating_ok).sum())
    df = df[rating_ok]

    # 8) Registros sem título não são identificáveis.
    has_title = ~df["titulo"].map(is_missing)
    report["removidos_sem_titulo"] = int((~has_title).sum())
    df = df[has_title]

    # 9) Filmes sem país de produção na fonte: não podem entrar no ranking por país,
    #    então são eliminados (permanecem nos dados brutos para rastreabilidade).
    no_country = df["qtd_paises"] == 0
    removed = df[no_country]
    report["removidos_sem_pais"] = int(no_country.sum())
    report["removidos_sem_pais_por_ano"] = _count_by_year(removed)
    report["removidos_sem_pais_ids"] = sorted(removed["tconst"].astype(str))
    if len(removed):
        logger.warning("%d filmes eliminados por não terem país de produção na fonte: %s",
                       len(removed), report["removidos_sem_pais_por_ano"])
    df = df[~no_country]

    # 10) Limite por ano (defensivo: a coleta já respeita o limite).
    df = df.sort_values(["ano", "votos", "tconst"], ascending=[True, False, True])
    over = df.groupby("ano").cumcount() >= max_per_year
    report["removidos_acima_do_limite_anual"] = int(over.sum())
    df = df[~over]

    df["ano"] = df["ano"].astype("int64")
    columns = ["tconst", "titulo", "titulo_original", "ano", "nota", "votos", "generos",
               "diretores", "duracao_min", "paises", "qtd_paises",
               "wikidata_id", "rank_votos_no_ano", "url"]
    df = df[columns].reset_index(drop=True)

    report["registros_tratados"] = int(len(df))
    report["filmes_por_ano"] = _count_by_year(df)
    logger.info("Limpeza concluída: %d brutos -> %d tratados", report["registros_brutos"], len(df))
    return df, report


def explode_countries(films: pd.DataFrame) -> pd.DataFrame:
    """Tabela filme x país: um filme com 3 países gera 3 linhas (contagem integral)."""
    rows = films[["tconst", "ano", "titulo", "nota", "paises"]].copy()
    rows["pais"] = rows["paises"].str.split(RAW_SEP, regex=False)
    rows = rows.explode("pais").drop(columns="paises")
    rows = rows.dropna(subset=["pais"]).drop_duplicates(subset=["tconst", "pais"])
    return rows.reset_index(drop=True)
