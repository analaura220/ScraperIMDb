"""Extração de informações.

Funções puras (sem acesso à rede) que transformam o conteúdo obtido pelo
``crawler.py`` em dados estruturados:

* HTML da página-índice do IMDb  -> links dos arquivos (BeautifulSoup);
* arquivos TSV do IMDb            -> filmes candidatos, diretores, nomes;
* respostas SPARQL do Wikidata    -> países de origem por filme;
* montagem dos registros brutos   -> um registro por filme, ainda como texto.

Os valores são mantidos como texto bruto ("\\N" = ausente, notas como string)
de propósito: a conversão e a limpeza ficam em ``data_cleaning.py``, o que
permite comparar o dado bruto com o tratado.
"""

from __future__ import annotations

import csv
import logging
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
from bs4 import BeautifulSoup

from config import IMDB_TITLE_URL

logger = logging.getLogger(__name__)

MISSING = "\\N"  # marcador de valor ausente usado nos arquivos do IMDb
CHUNK_SIZE = 500_000
LIST_SEP = "|"   # separador de listas (países, diretores) nos dados brutos


# --------------------------------------------------------------------------
# Página-índice (HTML)
# --------------------------------------------------------------------------
def parse_dataset_index(html: str, base_url: str) -> dict[str, str]:
    """Extrai {nome_do_arquivo: url_absoluta} dos links ``.tsv.gz`` da página."""
    soup = BeautifulSoup(html, "lxml")
    links: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        url = urljoin(base_url, anchor["href"].strip())
        name = url.rstrip("/").rsplit("/", 1)[-1]
        if name.endswith(".tsv.gz"):
            links[name] = url
    return links


# --------------------------------------------------------------------------
# Arquivos TSV do IMDb
# --------------------------------------------------------------------------
def _read_tsv(path: Path, usecols: list[str], chunksize: int | None = CHUNK_SIZE):
    """Leitura padronizada dos TSVs do IMDb: tudo como texto, sem aspas, '\\N' preservado."""
    return pd.read_csv(
        path, sep="\t", usecols=usecols, dtype=str, keep_default_na=False,
        quoting=csv.QUOTE_NONE, compression="infer", chunksize=chunksize,
        on_bad_lines="skip", encoding="utf-8",
    )


def extract_movie_candidates(basics_path: Path, ratings_path: Path, years: list[int],
                             title_types: tuple[str, ...]) -> pd.DataFrame:
    """Lê o catálogo do IMDb e devolve os filmes dos anos pedidos que têm avaliação.

    Filtros aplicados aqui: tipo de título (somente longas), ano de lançamento
    dentro do período e exclusão de títulos adultos. O filtro de nota é feito
    em ``select_top_per_year``.
    """
    year_strings = {str(y) for y in years}
    parts = []
    total_rows = 0
    for chunk in _read_tsv(basics_path, ["tconst", "titleType", "primaryTitle", "originalTitle",
                                         "isAdult", "startYear", "runtimeMinutes", "genres"]):
        total_rows += len(chunk)
        mask = (chunk["titleType"].isin(title_types)
                & chunk["startYear"].isin(year_strings)
                & (chunk["isAdult"] == "0"))
        parts.append(chunk.loc[mask])
    basics = pd.concat(parts, ignore_index=True)
    logger.info("title.basics: %d títulos lidos, %d longas-metragens entre %d e %d",
                total_rows, len(basics), min(years), max(years))

    ratings = _read_tsv(ratings_path, ["tconst", "averageRating", "numVotes"], chunksize=None)
    merged = basics.merge(ratings, on="tconst", how="inner")
    logger.info("%d desses filmes possuem avaliação no IMDb", len(merged))
    return merged


def select_top_per_year(candidates: pd.DataFrame, min_rating: float, min_votes: int,
                        max_per_year: int) -> pd.DataFrame:
    """Aplica nota mínima e piso de votos e mantém até ``max_per_year`` filmes por ano.

    Dentro de cada ano os filmes são ordenados pela quantidade de votos
    (decrescente) — o mesmo critério "Number of votes" da busca do IMDb —,
    priorizando os filmes mais conhecidos e com notas mais estáveis.
    """
    df = candidates.copy()
    rating = pd.to_numeric(df["averageRating"], errors="coerce")
    votes = pd.to_numeric(df["numVotes"], errors="coerce")
    df = df.assign(_rating=rating, _votes=votes)
    eligible = df[(df["_rating"] >= min_rating) & (df["_votes"] >= min_votes)]

    selected = (eligible.sort_values(["startYear", "_votes", "tconst"], ascending=[True, False, True])
                .groupby("startYear", sort=True).head(max_per_year))
    selected = selected.assign(
        rank_votos_no_ano=selected.groupby("startYear")["_votes"].rank(method="first", ascending=False)
        .astype(int))

    for year, n_eligible in eligible.groupby("startYear").size().items():
        n_sel = int((selected["startYear"] == year).sum())
        logger.info("Ano %s: %d filmes elegíveis (nota >= %.1f e >= %d votos), %d selecionados",
                    year, n_eligible, min_rating, min_votes, n_sel)
    return selected.drop(columns=["_rating", "_votes"]).reset_index(drop=True)


def extract_directors(crew_path: Path, tconsts: set[str]) -> dict[str, list[str]]:
    """Retorna {tconst: [nconst dos diretores]} para os filmes selecionados."""
    directors: dict[str, list[str]] = {}
    for chunk in _read_tsv(crew_path, ["tconst", "directors"]):
        hit = chunk[chunk["tconst"].isin(tconsts)]
        for tconst, value in zip(hit["tconst"], hit["directors"]):
            directors[tconst] = [] if value == MISSING else value.split(",")
    return directors


def extract_person_names(names_path: Path, nconsts: set[str]) -> dict[str, str]:
    """Retorna {nconst: nome} para as pessoas pedidas."""
    names: dict[str, str] = {}
    for chunk in _read_tsv(names_path, ["nconst", "primaryName"]):
        hit = chunk[chunk["nconst"].isin(nconsts)]
        names.update(zip(hit["nconst"], hit["primaryName"]))
    return names


# --------------------------------------------------------------------------
# Wikidata (SPARQL)
# --------------------------------------------------------------------------
def build_country_query(imdb_ids: list[str]) -> str:
    """Consulta SPARQL: item do Wikidata (P345 = ID IMDb) e país de origem (P495)."""
    for i in imdb_ids:  # proteção contra injeção: IDs do IMDb são sempre "tt" + dígitos
        if not (i.startswith("tt") and i[2:].isdigit()):
            raise ValueError(f"ID do IMDb inválido: {i!r}")
    values = " ".join(f'"{i}"' for i in imdb_ids)
    return f"""PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?imdb ?film ?country ?countryLabel WHERE {{
  VALUES ?imdb {{ {values} }}
  ?film wdt:P345 ?imdb .
  OPTIONAL {{
    ?film wdt:P495 ?country .
    OPTIONAL {{ ?country rdfs:label ?countryLabel . FILTER(LANG(?countryLabel) = "en") }}
  }}
}}"""


def _qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def parse_country_results(payload: dict) -> dict[str, dict]:
    """Converte a resposta SPARQL em {tconst: {"wikidata_ids": [...], "countries": [(qid, nome)]}}."""
    out: dict[str, dict] = {}
    for row in payload.get("results", {}).get("bindings", []):
        tconst = row["imdb"]["value"]
        entry = out.setdefault(tconst, {"wikidata_ids": [], "countries": []})
        film = _qid(row["film"]["value"])
        if film not in entry["wikidata_ids"]:
            entry["wikidata_ids"].append(film)
        if "country" in row:
            qid = _qid(row["country"]["value"])
            label = row.get("countryLabel", {}).get("value", qid)
            if (qid, label) not in entry["countries"]:
                entry["countries"].append((qid, label))
    return out


# --------------------------------------------------------------------------
# Montagem dos registros brutos
# --------------------------------------------------------------------------
def assemble_raw_records(selected: pd.DataFrame, directors: dict[str, list[str]],
                         person_names: dict[str, str], countries: dict[str, dict]) -> pd.DataFrame:
    """Junta as fontes num registro por filme, preservando os valores brutos."""
    collected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    records = []
    for row in selected.itertuples(index=False):
        director_ids = directors.get(row.tconst, [])
        wd = countries.get(row.tconst, {"wikidata_ids": [], "countries": []})
        records.append({
            "tconst": row.tconst,
            "titulo": row.primaryTitle,
            "titulo_original": row.originalTitle,
            "tipo": row.titleType,
            "ano": row.startYear,
            "nota": row.averageRating,
            "votos": row.numVotes,
            "generos": row.genres,
            "duracao_min": row.runtimeMinutes,
            "diretores": LIST_SEP.join(person_names.get(d, d) for d in director_ids),
            "paises": LIST_SEP.join(label for _, label in wd["countries"]),
            "paises_wikidata": LIST_SEP.join(qid for qid, _ in wd["countries"]),
            "wikidata_id": LIST_SEP.join(wd["wikidata_ids"]),
            "rank_votos_no_ano": row.rank_votos_no_ano,
            "url": IMDB_TITLE_URL.format(tconst=row.tconst),
            "fonte": "IMDb Non-Commercial Datasets + Wikidata (P495)",
            "coletado_em": collected_at,
        })
    return pd.DataFrame.from_records(records)
