"""Validação dos dados REAIS gerados pelo pipeline (``python main.py``).

Estes testes são pulados se o pipeline ainda não tiver sido executado.
"""

import json
import sqlite3

import pandas as pd
import pytest

import data_cleaning
import database
from config import PipelineConfig

CFG = PipelineConfig()
FILMS_CSV = CFG.processed_dir / "filmes.csv"

pytestmark = pytest.mark.skipif(not FILMS_CSV.exists(), reason="execute `python main.py` antes")


@pytest.fixture(scope="module")
def data():
    return database.load_processed(CFG.processed_dir)


def test_years_within_period(data):
    films, _ = data
    assert films["ano"].between(CFG.start_year, CFG.end_year).all()


def test_all_ratings_at_least_minimum(data):
    films, _ = data
    assert films["nota"].notna().all()
    assert (films["nota"] >= CFG.min_rating).all()


def test_no_duplicate_films(data):
    films, fc = data
    assert films["tconst"].is_unique
    assert films["url"].is_unique
    assert not fc.duplicated(["tconst", "pais"]).any()


def test_limit_per_year(data):
    films, _ = data
    assert films.groupby("ano").size().max() <= CFG.max_films_per_year


def test_only_movies_collected():
    raw = database.load_raw(CFG.raw_dir)
    assert set(raw["tipo"]) <= set(CFG.title_types)


def test_countries_identified_consistently(data):
    films, fc = data
    # Todo filme analisado tem ao menos um país.
    assert (films["qtd_paises"] > 0).all() and (films["paises"] != "").all()
    # Cada filme aparece na tabela filme-país com exatamente os mesmos países.
    expected = films.set_index("tconst")["paises"].str.split("|").map(sorted)
    got = fc.groupby("tconst")["pais"].apply(sorted)
    assert got.sort_index().tolist() == expected.sort_index().tolist()
    assert (films["qtd_paises"] == films["paises"].str.split("|").map(len)).all()
    # Nenhum alias não padronizado sobreviveu.
    assert not fc["pais"].isin(list(data_cleaning.COUNTRY_ALIASES)).any()
    assert not fc["pais"].isin(["United States of America", "People's Republic of China"]).any()


def test_films_without_country_were_removed_and_counted(data):
    films, _ = data
    raw = database.load_raw(CFG.raw_dir)
    report = database.load_quality_report(CFG.processed_dir)
    raw_without_country = set(raw.loc[raw["paises"] == "", "tconst"])
    # Os eliminados são exatamente os filmes brutos sem país, e nenhum deles ficou nos dados tratados.
    assert set(report["removidos_sem_pais_ids"]) == raw_without_country
    assert report["removidos_sem_pais"] == len(raw_without_country)
    assert not films["tconst"].isin(raw_without_country).any()
    assert sum(report["removidos_sem_pais_por_ano"].values()) == report["removidos_sem_pais"]
    # Contabilidade fecha: brutos = tratados + todas as remoções.
    removed = sum(report[k] for k in report if k.startswith("removidos_") and isinstance(report[k], int))
    assert report["registros_brutos"] == report["registros_tratados"] + report["duplicados_removidos"] + removed


def test_ranking_matches_recomputation_from_collected_data(data):
    films, _ = data
    ranking = pd.read_csv(CFG.rankings_dir / f"ranking_top{CFG.top_n_countries}_por_ano.csv")
    # Recalcula a contagem diretamente de filmes.csv, sem usar o código de análise.
    manual = {}
    for row in films.itertuples():
        for country in row.paises.split("|"):
            manual[(row.ano, country)] = manual.get((row.ano, country), 0) + 1
    for r in ranking.itertuples():
        assert manual[(r.ano, r.pais)] == r.qtd_filmes
    for year, group in ranking.groupby("ano"):
        best_in_year = max(v for (y, _), v in manual.items() if y == year)
        assert group["qtd_filmes"].iloc[0] == best_in_year
        assert group["qtd_filmes"].is_monotonic_decreasing
        assert len(group) <= CFG.top_n_countries


def test_csv_json_sqlite_are_consistent(data):
    films, _ = data
    records = json.loads((CFG.processed_dir / "filmes.json").read_text(encoding="utf-8"))
    assert len(records) == len(films)
    assert {r["tconst"] for r in records} == set(films["tconst"])
    with sqlite3.connect(CFG.processed_dir / "filmes.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM filmes").fetchone()[0] == len(films)


def test_graphs_were_generated_from_current_data(data):
    films, _ = data
    meta = json.loads((CFG.graphs_dir / "graficos_metadata.json").read_text(encoding="utf-8"))
    assert meta["sha256_dados"] == database.file_sha256(FILMS_CSV)
    assert meta["filmes"] == len(films)
    for name in meta["graficos"]:
        assert (CFG.graphs_dir / name).stat().st_size > 10_000


def test_summary_documents_years_below_limit(data):
    films, _ = data
    summary = pd.read_csv(CFG.rankings_dir / "resumo_coleta_por_ano.csv")
    report = database.load_quality_report(CFG.processed_dir)
    assert summary["filmes_analisados"].sum() == len(films)
    assert summary["eliminados_sem_pais"].sum() == report["removidos_sem_pais"]
    assert (summary["filmes_encontrados"] == summary["filmes_analisados"] + summary["eliminados_sem_pais"]).all()
    assert (summary["atingiu_limite"] == (summary["filmes_analisados"] >= CFG.max_films_per_year)).all()
