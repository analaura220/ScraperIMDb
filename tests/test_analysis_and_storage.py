"""Testes do ranking, do armazenamento e do cliente HTTP (sem rede)."""

import json
import sqlite3

import pandas as pd
import pytest
import requests

import analysis
import database
from crawler import AccessBlockedError, PoliteHttpClient, RobotsDisallowedError


def _films_countries():
    # 2020: US em 3 filmes, UK em 2 (um deles coprodução com US), FR 1, DE 1, JP 1, BR 1
    rows = [("a", 2020, "US", 8.1), ("b", 2020, "US", 8.2), ("c", 2020, "US", 8.3),
            ("c", 2020, "UK", 8.3), ("d", 2020, "UK", 8.0),
            ("e", 2020, "FR", 9.0), ("f", 2020, "DE", 8.5), ("g", 2020, "JP", 8.4), ("h", 2020, "BR", 8.1),
            ("i", 2021, "BR", 8.6)]
    return pd.DataFrame(rows, columns=["tconst", "ano", "pais", "nota"])


def test_ranking_counts_coproductions_and_orders():
    counts = analysis.country_counts_by_year(_films_countries())
    top = analysis.top_countries_by_year(counts, top_n=5)
    y2020 = top[top["ano"] == 2020]
    assert list(y2020["pais"]) == ["US", "UK", "FR", "DE", "JP"]  # desempate pela nota média
    assert list(y2020["qtd_filmes"]) == [3, 2, 1, 1, 1]
    assert list(y2020["posicao"]) == [1, 2, 3, 4, 5]
    # BR (1 filme) ficou de fora empatado com FR/DE/JP -> empate no corte sinalizado
    assert y2020.loc[y2020["qtd_filmes"] == 1, "empate_no_corte"].all()
    assert not y2020.loc[y2020["qtd_filmes"] > 1, "empate_no_corte"].any()
    # Ranking independente por ano
    assert list(top[top["ano"] == 2021]["pais"]) == ["BR"]


def test_totals_by_country():
    fc = _films_countries()
    top = analysis.top_countries_by_year(analysis.country_counts_by_year(fc))
    totals = analysis.totals_by_country(fc, top).set_index("pais")
    assert totals.loc["US", "qtd_filmes"] == 3
    assert totals.loc["BR", "qtd_filmes"] == 2
    assert totals.loc["BR", "vezes_no_top"] == 1


def test_collection_summary_reports_removed_films():
    films = pd.DataFrame({"ano": [2020, 2020, 2021], "nota": [8.1, 8.3, 8.0],
                          "votos": [1000, 2000, 3000], "qtd_paises": [1, 2, 1]})
    s = analysis.collection_summary(films, [2020, 2021, 2022], 2, {"2021": 4}).set_index("ano")
    assert s.loc[2020, "filmes_analisados"] == 2 and s.loc[2020, "atingiu_limite"]
    assert s.loc[2021, "eliminados_sem_pais"] == 4 and s.loc[2021, "filmes_encontrados"] == 5
    assert s.loc[2022, "filmes_analisados"] == 0 and pd.isna(s.loc[2022, "nota_media"])
    assert s.loc[2020, "filmes_coproducao"] == 1


def _films():
    return pd.DataFrame([
        {"tconst": "tt1", "titulo": "Um", "titulo_original": "Um", "ano": 2020, "nota": 8.5,
         "votos": 5000, "generos": "Drama, Crime", "diretores": "A, B", "duracao_min": 100,
         "paises": "United States|Mexico", "qtd_paises": 2, "wikidata_id": "Q1",
         "rank_votos_no_ano": 1, "url": "https://www.imdb.com/title/tt1/"},
        {"tconst": "tt2", "titulo": "Dois", "titulo_original": "Dois", "ano": 2021, "nota": 8.0,
         "votos": pd.NA, "generos": "", "diretores": "", "duracao_min": pd.NA,
         "paises": "Brazil", "qtd_paises": 1, "wikidata_id": "Q2",
         "rank_votos_no_ano": 1, "url": "https://www.imdb.com/title/tt2/"},
    ]).astype({"votos": "Int64", "duracao_min": "Int64"})


def test_save_processed_writes_csv_json_sqlite(tmp_path):
    films = _films()
    fc = pd.DataFrame([("tt1", 2020, "Um", 8.5, "United States"), ("tt1", 2020, "Um", 8.5, "Mexico"),
                       ("tt2", 2021, "Dois", 8.0, "Brazil")],
                      columns=["tconst", "ano", "titulo", "nota", "pais"])
    paths = database.save_processed(films, fc, tmp_path, {"ok": True})

    loaded, loaded_fc = database.load_processed(tmp_path)
    assert list(loaded["tconst"]) == ["tt1", "tt2"]
    assert loaded["nota"].tolist() == [8.5, 8.0]
    assert len(loaded_fc) == 3

    records = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert records[0]["paises"] == ["United States", "Mexico"]
    assert records[1]["paises"] == ["Brazil"] and records[1]["votos"] is None
    assert records[1]["generos"] == []

    with sqlite3.connect(paths["sqlite"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM filmes").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM filmes_paises WHERE tconst='tt1'").fetchone()[0] == 2
        assert conn.execute("SELECT votos FROM filmes WHERE tconst='tt2'").fetchone()[0] is None


# --- cliente HTTP -----------------------------------------------------------------
class _FakeResponse:
    def __init__(self, status, text="", content=b"x"):
        self.status_code, self.text, self.content, self.headers = status, text, content, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class _FakeSession:
    def __init__(self, routes):
        self.routes, self.headers, self.calls = routes, {}, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        for prefix, resp in self.routes.items():
            if url.startswith(prefix):
                return resp
        return _FakeResponse(404, content=b"")


def test_client_respects_robots_txt_and_never_requests_disallowed_url():
    session = _FakeSession({"https://site.test/robots.txt": _FakeResponse(200, "User-agent: *\nDisallow: /\n")})
    client = PoliteHttpClient(min_interval=0, session=session)
    with pytest.raises(RobotsDisallowedError):
        client.get("https://site.test/search/title/")
    assert session.calls == ["https://site.test/robots.txt"]


def test_client_stops_on_waf_challenge_instead_of_retrying():
    session = _FakeSession({"https://site.test/robots.txt": _FakeResponse(404, content=b""),
                            "https://site.test/page": _FakeResponse(202, content=b"")})
    client = PoliteHttpClient(min_interval=0, session=session)
    with pytest.raises(AccessBlockedError):
        client.get("https://site.test/page")
    assert session.calls.count("https://site.test/page") == 1
