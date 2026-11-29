"""Testes da limpeza e padronização."""

import math

import pandas as pd
import pytest

import data_cleaning as dc

YEARS = list(range(2016, 2026))


@pytest.mark.parametrize("raw,expected", [
    ("8.3", 8.3), ("8,3", 8.3), ("8.3/10", 8.3), (" 9 ", 9.0), ("\\N", None), ("", None), ("abc", None)])
def test_to_float(raw, expected):
    value = dc.to_float(raw)
    assert (math.isnan(value) if expected is None else value == expected)


@pytest.mark.parametrize("raw,expected", [
    ("1234", 1234), ("1,234", 1234), ("1.2K", 1200), ("3M", 3_000_000), ("(45)", 45),
    ("\\N", None), ("muitos", None)])
def test_to_int_count(raw, expected):
    value = dc.to_int_count(raw)
    assert (math.isnan(value) if expected is None else value == expected)


def test_country_standardization_and_dedup():
    raw = "United States of America|People's Republic of China| United States |Kingdom of the Netherlands"
    assert dc.standardize_country_list(raw) == ["United States", "China", "Netherlands"]
    assert dc.standardize_country_list("\\N") == []


def _raw_frame():
    base = {"titulo_original": "o", "tipo": "movie", "generos": "Drama,Crime", "duracao_min": "100",
            "diretores": "A|B", "paises_wikidata": "", "wikidata_id": "Q1", "rank_votos_no_ano": "1",
            "url": "u", "fonte": "f", "coletado_em": "c"}
    rows = [
        {"tconst": "tt1", "titulo": "Um", "ano": "2020", "nota": "8.5", "votos": "5000", "paises": "United States of America|Mexico"},
        {"tconst": "tt1", "titulo": "Um (dup)", "ano": "2020", "nota": "8.5", "votos": "5000", "paises": "Mexico"},
        {"tconst": "tt2", "titulo": "Dois", "ano": "2015", "nota": "9.0", "votos": "5000", "paises": "Brazil"},
        {"tconst": "tt3", "titulo": "Tres", "ano": "2021", "nota": "7.9", "votos": "5000", "paises": "Brazil"},
        {"tconst": "tt4", "titulo": "Quatro", "ano": "2021", "nota": "\\N", "votos": "5000", "paises": "Brazil"},
        {"tconst": "tt5", "titulo": "Cinco", "ano": "2021", "nota": "8.0", "votos": "\\N", "paises": "Brazil"},
        {"tconst": "tt6", "titulo": "None", "ano": "2021", "nota": "8.1", "votos": "7000", "paises": "Japan"},
        {"tconst": "tt7", "titulo": "Sete", "ano": "2022", "nota": "8.2", "votos": "3000", "paises": ""},
        {"tconst": "tt8", "titulo": "Oito", "ano": "2022", "nota": "8.4", "votos": "3500", "paises": "\\N"},
    ]
    return pd.DataFrame([{**base, **r} for r in rows])


def test_clean_films_full_pipeline():
    films, report = dc.clean_films(_raw_frame(), years=YEARS, min_rating=8.0, max_per_year=100)
    assert list(films["tconst"]) == ["tt1", "tt6", "tt5"]  # ordenado por ano e votos
    assert report["duplicados_removidos"] == 1
    assert report["removidos_ano_fora_do_periodo"] == 1
    assert report["removidos_nota_abaixo_do_minimo_ou_ausente"] == 2
    assert films["nota"].dtype == "float64"
    assert films.loc[films["tconst"] == "tt1", "paises"].item() == "United States|Mexico"
    assert films.loc[films["tconst"] == "tt1", "generos"].item() == "Drama, Crime"
    assert pd.isna(films.loc[films["tconst"] == "tt5", "votos"].item())
    assert "None" in set(films["titulo"])  # título real não é confundido com ausente


def test_films_without_country_are_removed_and_reported():
    films, report = dc.clean_films(_raw_frame(), years=YEARS, min_rating=8.0, max_per_year=100)
    assert not films["tconst"].isin(["tt7", "tt8"]).any()
    assert (films["qtd_paises"] > 0).all()
    assert report["removidos_sem_pais"] == 2
    assert report["removidos_sem_pais_por_ano"] == {2022: 2}
    assert report["removidos_sem_pais_ids"] == ["tt7", "tt8"]
    assert report["valores_ausentes"]["paises"] == 2


def test_clean_films_enforces_year_limit():
    films, report = dc.clean_films(_raw_frame(), years=YEARS, min_rating=8.0, max_per_year=1)
    assert films.groupby("ano").size().max() == 1
    assert report["removidos_acima_do_limite_anual"] == 1


def test_explode_countries_counts_coproduction_for_each_country():
    films, _ = dc.clean_films(_raw_frame(), years=YEARS, min_rating=8.0, max_per_year=100)
    fc = dc.explode_countries(films)
    assert sorted(fc.loc[fc["tconst"] == "tt1", "pais"]) == ["Mexico", "United States"]
    assert len(fc) == 4  # tt1 (2 países) + tt5 + tt6
