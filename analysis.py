"""Análise exploratória e ranking dos países por ano.

Metodologia do ranking (ver README):
1. Usa a tabela filme x país, em que um filme coproduzido por N países gera
   N linhas — cada país recebe o filme integralmente (contagem integral).
2. Agrupa por (ano, país) e conta filmes distintos.
3. Ordena por quantidade de filmes (desc). Desempates: nota média dos filmes
   do país naquele ano (desc) e, por fim, nome do país (ordem alfabética).
4. Seleciona os N primeiros (padrão: 5) de cada ano, de forma independente.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)


def country_counts_by_year(films_countries: pd.DataFrame) -> pd.DataFrame:
    """Quantidade de filmes (>= nota mínima) por país em cada ano."""
    counts = (films_countries.groupby(["ano", "pais"])
              .agg(qtd_filmes=("tconst", "nunique"), nota_media=("nota", "mean"))
              .reset_index())
    counts["nota_media"] = counts["nota_media"].round(2)
    return counts.sort_values(["ano", "qtd_filmes", "nota_media", "pais"],
                              ascending=[True, False, False, True]).reset_index(drop=True)


def top_countries_by_year(counts: pd.DataFrame, top_n: int = 5) -> pd.DataFrame:
    """Ranking independente dos ``top_n`` países de cada ano.

    A coluna ``empate_no_corte`` indica se o último colocado empata em
    quantidade com o primeiro país que ficou de fora (informação relevante
    para interpretar o ranking com honestidade).
    """
    columns = ["ano", "posicao", "pais", "qtd_filmes", "nota_media", "empate_no_corte"]
    frames = []
    for _, group in counts.groupby("ano", sort=True):
        group = group.sort_values(["qtd_filmes", "nota_media", "pais"],
                                  ascending=[False, False, True]).reset_index(drop=True)
        top = group.head(top_n).copy()
        top.insert(1, "posicao", range(1, len(top) + 1))
        top["empate_no_corte"] = False
        if len(group) > top_n and group.loc[top_n - 1, "qtd_filmes"] == group.loc[top_n, "qtd_filmes"]:
            top.loc[top["qtd_filmes"] == group.loc[top_n, "qtd_filmes"], "empate_no_corte"] = True
        frames.append(top)
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)[columns]


def totals_by_country(films_countries: pd.DataFrame, top: pd.DataFrame) -> pd.DataFrame:
    """Total de filmes bem avaliados por país no período e nº de vezes no top-N."""
    totals = (films_countries.groupby("pais")
              .agg(qtd_filmes=("tconst", "nunique"), nota_media=("nota", "mean"),
                   anos_com_filmes=("ano", "nunique"))
              .reset_index())
    appearances = top.groupby("pais").size().rename("vezes_no_top")
    totals = totals.merge(appearances, on="pais", how="left").fillna({"vezes_no_top": 0})
    totals["vezes_no_top"] = totals["vezes_no_top"].astype(int)
    totals["nota_media"] = totals["nota_media"].round(2)
    return totals.sort_values(["qtd_filmes", "pais"], ascending=[False, True]).reset_index(drop=True)


def collection_summary(films: pd.DataFrame, years: list[int], max_per_year: int,
                       removed_no_country: dict | None = None) -> pd.DataFrame:
    """Resumo da coleta por ano, para documentar anos que não atingiram o limite."""
    removed_no_country = {int(k): int(v) for k, v in (removed_no_country or {}).items()}
    rows = []
    for year in years:
        f = films[films["ano"] == year]
        removed = removed_no_country.get(year, 0)
        rows.append({
            "ano": year,
            "filmes_encontrados": len(f) + removed,
            "eliminados_sem_pais": removed,
            "filmes_analisados": len(f),
            "limite": max_per_year,
            "atingiu_limite": len(f) >= max_per_year,
            "filmes_coproducao": int((f["qtd_paises"] > 1).sum()),
            "nota_media": round(float(f["nota"].mean()), 2) if len(f) else None,
            "nota_maxima": float(f["nota"].max()) if len(f) else None,
            "votos_mediana": int(f["votos"].median()) if len(f) else None,
        })
    return pd.DataFrame(rows)


def rating_statistics(films: pd.DataFrame) -> pd.DataFrame:
    stats = films["nota"].describe().round(3)
    return stats.rename_axis("estatistica").reset_index(name="nota")


def ranking_markdown(top: pd.DataFrame, summary: pd.DataFrame, min_rating: float = 7.0) -> str:
    """Tabelas em Markdown no formato pedido no enunciado (uma por ano)."""
    lines = ["# Ranking dos países por ano", "",
             f"Critério: quantidade de filmes com nota IMDb >= {min_rating:.1f} em que o país aparece "
             "como país de origem (coproduções contam para todos os países envolvidos). "
             "Filmes sem país de produção na fonte foram eliminados da análise.", "",
             f"Total eliminado por falta de país: {int(summary['eliminados_sem_pais'].sum())} filmes.", ""]
    for year, group in top.groupby("ano"):
        info = summary[summary["ano"] == year].iloc[0]
        lines += [f"## Ranking de países — {year}", "",
                  f"Filmes analisados: {info['filmes_analisados']} "
                  f"(encontrados: {info['filmes_encontrados']}; "
                  f"eliminados sem país: {info['eliminados_sem_pais']})", "",
                  "| Posição | País | Quantidade de filmes | Nota média |",
                  "|---|---|---|---|"]
        for r in group.itertuples():
            tie = " *(empate no corte)*" if r.empate_no_corte else ""
            lines.append(f"| {r.posicao}º | {r.pais}{tie} | {r.qtd_filmes} | {r.nota_media:.2f} |")
        lines.append("")
    return "\n".join(lines)


def run_analysis(films: pd.DataFrame, films_countries: pd.DataFrame, years: list[int],
                 max_per_year: int, top_n: int, out_dir: Path,
                 removed_no_country: dict | None = None,
                 min_rating: float = 7.0) -> dict[str, pd.DataFrame]:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = country_counts_by_year(films_countries)
    top = top_countries_by_year(counts, top_n)
    totals = totals_by_country(films_countries, top)
    summary = collection_summary(films, years, max_per_year, removed_no_country)
    stats = rating_statistics(films)

    counts.to_csv(out_dir / "contagem_paises_por_ano.csv", index=False)
    top.to_csv(out_dir / f"ranking_top{top_n}_por_ano.csv", index=False)
    totals.to_csv(out_dir / "total_por_pais.csv", index=False)
    summary.to_csv(out_dir / "resumo_coleta_por_ano.csv", index=False)
    stats.to_csv(out_dir / "estatisticas_notas.csv", index=False)
    (out_dir / "rankings.md").write_text(ranking_markdown(top, summary, min_rating), encoding="utf-8")

    for year, group in top.groupby("ano"):
        logger.info("Top %d de %d: %s", top_n, year,
                    "; ".join(f"{r.pais} ({r.qtd_filmes})" for r in group.itertuples()))
    logger.info("Filmes eliminados por falta de país: %d", int(summary["eliminados_sem_pais"].sum()))
    for r in summary[~summary["atingiu_limite"]].itertuples():
        logger.warning("Ano %d não atingiu o limite: %d de %d filmes analisados",
                       r.ano, r.filmes_analisados, max_per_year)
    return {"counts": counts, "top": top, "totals": totals, "summary": summary, "stats": stats}
