"""Testes da extração (sem rede): HTML do índice, TSVs do IMDb e SPARQL."""

import gzip

import pandas as pd
import pytest

import scraper

INDEX_HTML = """
<html><body><ul>
  <li><a href="https://datasets.imdbws.com/title.basics.tsv.gz">title.basics.tsv.gz</a></li>
  <li><a href="/title.ratings.tsv.gz">title.ratings.tsv.gz</a></li>
  <li><a href="https://developer.imdb.com/non-commercial-datasets/">docs</a></li>
</ul></body></html>
"""


def test_parse_dataset_index_extracts_only_tsv_links_and_resolves_relative():
    links = scraper.parse_dataset_index(INDEX_HTML, "https://datasets.imdbws.com/")
    assert links == {
        "title.basics.tsv.gz": "https://datasets.imdbws.com/title.basics.tsv.gz",
        "title.ratings.tsv.gz": "https://datasets.imdbws.com/title.ratings.tsv.gz",
    }


def _write_tsv_gz(path, header, rows):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("\t".join(header) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")


@pytest.fixture
def imdb_files(tmp_path):
    basics = tmp_path / "title.basics.tsv.gz"
    ratings = tmp_path / "title.ratings.tsv.gz"
    hdr = ["tconst", "titleType", "primaryTitle", "originalTitle", "isAdult",
           "startYear", "endYear", "runtimeMinutes", "genres"]
    _write_tsv_gz(basics, hdr, [
        ["tt0000001", "movie", "Filme A", "Filme A", "0", "2020", "\\N", "120", "Drama"],
        ["tt0000002", "movie", 'Filme "B"', "Filme B", "0", "2020", "\\N", "\\N", "Comedy"],
        ["tt0000003", "tvSeries", "Serie", "Serie", "0", "2020", "2022", "50", "Drama"],
        ["tt0000004", "tvEpisode", "Episodio", "Episodio", "0", "2020", "\\N", "40", "Drama"],
        ["tt0000005", "movie", "Antigo", "Antigo", "0", "2010", "\\N", "90", "Drama"],
        ["tt0000006", "movie", "Adulto", "Adulto", "1", "2020", "\\N", "90", "Adult"],
        ["tt0000007", "movie", "Nota baixa", "Nota baixa", "0", "2020", "\\N", "90", "Drama"],
        ["tt0000008", "movie", "Poucos votos", "Poucos votos", "0", "2021", "\\N", "90", "Drama"],
        ["tt0000009", "movie", "Filme C", "Filme C", "0", "2021", "\\N", "100", "Action"],
        ["tt0000010", "tvMovie", "Telefilme", "Telefilme", "0", "2021", "\\N", "90", "Drama"],
    ])
    _write_tsv_gz(ratings, ["tconst", "averageRating", "numVotes"], [
        ["tt0000001", "8.5", "5000"], ["tt0000002", "8.0", "9000"], ["tt0000003", "9.0", "9999"],
        ["tt0000004", "9.5", "9999"], ["tt0000005", "9.0", "9999"], ["tt0000006", "9.0", "9999"],
        ["tt0000007", "7.9", "9999"], ["tt0000008", "9.9", "10"], ["tt0000009", "8.1", "2000"],
        ["tt0000010", "9.0", "9999"],
    ])
    return basics, ratings


def test_extract_candidates_keeps_only_movies_in_period(imdb_files):
    cand = scraper.extract_movie_candidates(*imdb_files, years=[2020, 2021], title_types=("movie",))
    assert set(cand["tconst"]) == {"tt0000001", "tt0000002", "tt0000007", "tt0000008", "tt0000009"}
    # Aspas no título não quebram a leitura (QUOTE_NONE).
    assert 'Filme "B"' in set(cand["primaryTitle"])


def test_select_top_per_year_applies_rating_votes_and_limit(imdb_files):
    cand = scraper.extract_movie_candidates(*imdb_files, years=[2020, 2021], title_types=("movie",))
    sel = scraper.select_top_per_year(cand, min_rating=8.0, min_votes=1000, max_per_year=1)
    # 2020: B (9000 votos) vence A (5000); nota 7.9 excluída. 2021: só C (o de 10 votos cai).
    assert list(sel["tconst"]) == ["tt0000002", "tt0000009"]
    assert list(sel["rank_votos_no_ano"]) == [1, 1]


def test_select_top_per_year_includes_exact_threshold(imdb_files):
    cand = scraper.extract_movie_candidates(*imdb_files, years=[2020], title_types=("movie",))
    sel = scraper.select_top_per_year(cand, min_rating=8.0, min_votes=1000, max_per_year=100)
    assert "tt0000002" in set(sel["tconst"])  # nota exatamente 8.0 entra


def test_build_country_query_rejects_injection():
    with pytest.raises(ValueError):
        scraper.build_country_query(['tt1" } DELETE {'])
    q = scraper.build_country_query(["tt0111161"])
    assert '"tt0111161"' in q and "wdt:P495" in q


def test_parse_country_results_handles_coproduction_and_missing_country():
    payload = {"results": {"bindings": [
        {"imdb": {"value": "tt1"}, "film": {"value": "http://www.wikidata.org/entity/Q1"},
         "country": {"value": "http://www.wikidata.org/entity/Q30"}, "countryLabel": {"value": "United States"}},
        {"imdb": {"value": "tt1"}, "film": {"value": "http://www.wikidata.org/entity/Q1"},
         "country": {"value": "http://www.wikidata.org/entity/Q145"}, "countryLabel": {"value": "United Kingdom"}},
        {"imdb": {"value": "tt2"}, "film": {"value": "http://www.wikidata.org/entity/Q2"}},
    ]}}
    parsed = scraper.parse_country_results(payload)
    assert parsed["tt1"]["countries"] == [("Q30", "United States"), ("Q145", "United Kingdom")]
    assert parsed["tt2"] == {"wikidata_ids": ["Q2"], "countries": []}


def test_assemble_raw_records_joins_sources():
    selected = pd.DataFrame([{"tconst": "tt1", "titleType": "movie", "primaryTitle": "X",
                              "originalTitle": "X", "startYear": "2020", "averageRating": "8.2",
                              "numVotes": "1500", "genres": "Drama", "runtimeMinutes": "\\N",
                              "rank_votos_no_ano": 1}])
    raw = scraper.assemble_raw_records(
        selected, {"tt1": ["nm1", "nm2"]}, {"nm1": "Diretora Um"},
        {"tt1": {"wikidata_ids": ["Q1"], "countries": [("Q155", "Brazil"), ("Q96", "Mexico")]}})
    rec = raw.iloc[0]
    assert rec["paises"] == "Brazil|Mexico"
    assert rec["diretores"] == "Diretora Um|nm2"  # nome não resolvido mantém o ID
    assert rec["url"] == "https://www.imdb.com/title/tt1/"
    assert rec["duracao_min"] == "\\N"  # bruto preserva o marcador
