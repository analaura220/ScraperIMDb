"""Armazenamento dos dados em CSV, JSON e SQLite.

Dados brutos (data/raw) e tratados (data/processed) ficam em diretórios
separados para permitir rastrear e comparar as etapas.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path

import pandas as pd

from data_cleaning import RAW_SEP

logger = logging.getLogger(__name__)

RAW_BASENAME = "filmes_brutos"
PROCESSED_BASENAME = "filmes"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- dados brutos -----------------------------------------------------------
def save_raw(df: pd.DataFrame, raw_dir: Path) -> dict[str, Path]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    csv_path = raw_dir / f"{RAW_BASENAME}.csv"
    json_path = raw_dir / f"{RAW_BASENAME}.json"
    df.to_csv(csv_path, index=False, encoding="utf-8")
    df.to_json(json_path, orient="records", force_ascii=False, indent=2)
    logger.info("Dados brutos salvos: %s, %s (%d registros)", csv_path.name, json_path.name, len(df))
    return {"csv": csv_path, "json": json_path}


def load_raw(raw_dir: Path) -> pd.DataFrame:
    # Tudo como texto e sem converter "\N"/"NA" automaticamente: a limpeza decide.
    return pd.read_csv(raw_dir / f"{RAW_BASENAME}.csv", dtype=str, keep_default_na=False)


# --- dados tratados ----------------------------------------------------------
def _records_for_json(films: pd.DataFrame) -> list[dict]:
    """Converte colunas de lista para listas JSON reais e ausentes para null."""
    records = json.loads(films.to_json(orient="records", force_ascii=False))
    for rec in records:
        rec["paises"] = rec["paises"].split(RAW_SEP) if rec.get("paises") else []
        rec["generos"] = rec["generos"].split(", ") if rec.get("generos") else []
        rec["diretores"] = rec["diretores"].split(", ") if rec.get("diretores") else []
    return records


def save_processed(films: pd.DataFrame, films_countries: pd.DataFrame,
                   processed_dir: Path, quality_report: dict | None = None) -> dict[str, Path]:
    processed_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "csv": processed_dir / f"{PROCESSED_BASENAME}.csv",
        "json": processed_dir / f"{PROCESSED_BASENAME}.json",
        "paises_csv": processed_dir / "filmes_paises.csv",
        "sqlite": processed_dir / "filmes.db",
    }
    films.to_csv(paths["csv"], index=False, encoding="utf-8")
    paths["json"].write_text(json.dumps(_records_for_json(films), ensure_ascii=False, indent=2),
                             encoding="utf-8")
    films_countries.to_csv(paths["paises_csv"], index=False, encoding="utf-8")
    save_sqlite(films, films_countries, paths["sqlite"])

    if quality_report is not None:
        paths["relatorio"] = processed_dir / "relatorio_qualidade.json"
        paths["relatorio"].write_text(json.dumps(quality_report, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    logger.info("Dados tratados salvos em %s (%d filmes, %d vínculos filme-país)",
                processed_dir, len(films), len(films_countries))
    return paths


def save_sqlite(films: pd.DataFrame, films_countries: pd.DataFrame, db_path: Path) -> None:
    """Banco relacional simples: tabela de filmes + tabela associativa filme-país."""
    db_path.unlink(missing_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE filmes (
                tconst TEXT PRIMARY KEY, titulo TEXT NOT NULL, titulo_original TEXT,
                ano INTEGER NOT NULL, nota REAL NOT NULL, votos INTEGER, generos TEXT,
                diretores TEXT, duracao_min INTEGER, paises TEXT, qtd_paises INTEGER,
                wikidata_id TEXT, rank_votos_no_ano INTEGER, url TEXT)""")
        conn.execute("""
            CREATE TABLE filmes_paises (
                tconst TEXT NOT NULL REFERENCES filmes(tconst), pais TEXT NOT NULL,
                PRIMARY KEY (tconst, pais))""")
        conn.execute("CREATE INDEX idx_filmes_ano ON filmes(ano)")
        cols = ["tconst", "titulo", "titulo_original", "ano", "nota", "votos", "generos",
                "diretores", "duracao_min", "paises", "qtd_paises",
                "wikidata_id", "rank_votos_no_ano", "url"]
        rows = films[cols].astype(object).where(films[cols].notna(), None)
        conn.executemany(f"INSERT INTO filmes VALUES ({','.join('?' * len(cols))})",
                         rows.itertuples(index=False, name=None))
        conn.executemany("INSERT INTO filmes_paises VALUES (?, ?)",
                         films_countries[["tconst", "pais"]].itertuples(index=False, name=None))


def load_quality_report(processed_dir: Path) -> dict:
    path = processed_dir / "relatorio_qualidade.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def load_processed(processed_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    films = pd.read_csv(processed_dir / f"{PROCESSED_BASENAME}.csv", keep_default_na=False,
                        na_values={"votos": [""], "duracao_min": [""]})
    films_countries = pd.read_csv(processed_dir / "filmes_paises.csv", keep_default_na=False)
    return films, films_countries
