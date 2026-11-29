"""Geração dos gráficos (Matplotlib + Seaborn).

Todos os gráficos são construídos a partir dos DataFrames produzidos pela
análise. Ao final, ``graficos_metadata.json`` registra o hash do arquivo de
dados tratados usado, permitindo verificar que os gráficos correspondem aos
dados efetivamente coletados.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # renderização sem interface gráfica
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402

logger = logging.getLogger(__name__)

# Paleta categórica validada para daltonismo (ordem fixa; a cor segue o país, não a posição).
CATEGORICAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
PRIMARY = CATEGORICAL[0]
REMOVED = "#b5b5b5"   # cinza neutro: filmes eliminados por falta de país
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e5e5e5"
DPI = 150

# Critério exibido nos textos dos gráficos (definido em generate_all a partir da configuração).
_RATING = "7.0"
_VOTES = "1.000"


def _style() -> None:
    sns.set_theme(style="whitegrid", rc={
        "axes.edgecolor": GRID, "grid.color": GRID, "axes.titleweight": "bold",
        "axes.titlesize": 12, "axes.labelcolor": TEXT, "text.color": TEXT,
        "xtick.color": TEXT_MUTED, "ytick.color": TEXT_MUTED, "font.size": 10,
        "axes.spines.top": False, "axes.spines.right": False,
    })


def _save(fig, path: Path) -> Path:
    fig.savefig(path, dpi=DPI, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    logger.info("Gráfico salvo: %s", path.name)
    return path


def _source_note(fig, text: str) -> None:
    fig.text(0.01, -0.01, text, fontsize=8, color=TEXT_MUTED, ha="left", va="top")


SOURCE = ("Fonte: IMDb Non-Commercial Datasets (notas/votos) + Wikidata P495 (país de origem). "
           "Filmes sem país na fonte foram eliminados.")


# --------------------------------------------------------------------------
def plot_annual_rankings(top: pd.DataFrame, summary: pd.DataFrame, path: Path) -> Path:
    """1) Top-5 países por ano: pequenos múltiplos com a mesma escala horizontal."""
    years = sorted(top["ano"].unique())
    ncols = 5
    nrows = int(np.ceil(len(years) / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(4.2 * ncols, 3.0 * nrows + 0.8),
                             sharex=True, squeeze=False)
    xmax = top["qtd_filmes"].max() * 1.22
    for ax, year in zip(axes.flat, years):
        g = top[top["ano"] == year].sort_values("posicao")
        labels = [f"{p}º {c}" for p, c in zip(g["posicao"], g["pais"])]
        ax.barh(labels, g["qtd_filmes"], color=PRIMARY, height=0.62)
        ax.invert_yaxis()
        for y, v in enumerate(g["qtd_filmes"]):
            ax.text(v + xmax * 0.015, y, str(v), va="center", fontsize=9, color=TEXT)
        n = int(summary.loc[summary["ano"] == year, "filmes_analisados"].iloc[0])
        ax.set_title(f"{year}  (n = {n} filmes)", fontsize=11)
        ax.set_xlim(0, xmax)
        ax.grid(axis="y", visible=False)
        ax.tick_params(axis="y", labelsize=9)
    for ax in axes.flat[len(years):]:
        ax.axis("off")
    for ax in axes[-1]:
        ax.set_xlabel(f"Quantidade de filmes com nota ≥ {_RATING}")
    fig.suptitle(f"Os 5 países com mais filmes bem avaliados (nota IMDb ≥ {_RATING}), por ano",
                 fontsize=15, fontweight="bold", y=1.0)
    fig.tight_layout()
    _source_note(fig, SOURCE + " Coproduções contam para todos os países envolvidos.")
    return _save(fig, path)


def plot_country_evolution(counts: pd.DataFrame, top: pd.DataFrame, years: list[int],
                           path: Path, max_countries: int = 6) -> Path:
    """2) Evolução anual dos países que mais apareceram nos rankings."""
    appearances = (top.groupby("pais").agg(vezes=("ano", "nunique"), total=("qtd_filmes", "sum"))
                   .sort_values(["vezes", "total"], ascending=False))
    countries = list(appearances.index[:max_countries])
    pivot = (counts[counts["pais"].isin(countries)]
             .pivot_table(index="ano", columns="pais", values="qtd_filmes", aggfunc="sum")
             .reindex(index=years, columns=countries).fillna(0))

    fig, ax = plt.subplots(figsize=(12, 6.5))
    for color, country in zip(CATEGORICAL, countries):
        series = pivot[country]
        ax.plot(series.index, series.values, color=color, linewidth=2, marker="o",
                markersize=6, markeredgecolor="white", markeredgewidth=1.5, label=country)

    # Rótulos diretos no último ano, afastados verticalmente para não se sobreporem.
    min_gap = max(pivot.values.max(), 1) * 0.045
    ends = sorted(((pivot[c].iloc[-1], c) for c in countries))
    label_y, last = [], -np.inf
    for value, country in ends:
        y = max(value, last + min_gap)
        label_y.append((y, value, country))
        last = y
    for y, value, country in label_y:
        ax.annotate(f"{country} ({int(value)})", (years[-1], value), xytext=(years[-1] + 0.15, y),
                    textcoords="data", va="center", fontsize=9, color=TEXT)
    ax.set_xticks(years)
    ax.set_xlim(years[0] - 0.3, years[-1] + 1.6)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("Ano de lançamento")
    ax.set_ylabel(f"Quantidade de filmes com nota ≥ {_RATING}")
    ax.set_title(f"Evolução dos {len(countries)} países mais presentes nos rankings anuais (2016–2025)"
                 if years[0] == 2016 and years[-1] == 2025 else
                 f"Evolução dos {len(countries)} países mais presentes nos rankings anuais")
    ax.legend(title="País (vezes no top 5)",
              labels=[f"{c} ({int(appearances.loc[c, 'vezes'])})" for c in countries],
              loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    _source_note(fig, SOURCE)
    return _save(fig, path)


def plot_country_totals(totals: pd.DataFrame, path: Path, limit: int = 15) -> Path:
    """3) Total de filmes bem avaliados por país no período inteiro."""
    data = totals.head(limit).iloc[::-1]
    fig, ax = plt.subplots(figsize=(11, 0.42 * len(data) + 1.6))
    ax.barh(data["pais"], data["qtd_filmes"], color=PRIMARY, height=0.65)
    xmax = data["qtd_filmes"].max()
    for y, (v, t) in enumerate(zip(data["qtd_filmes"], data["vezes_no_top"])):
        ax.text(v + xmax * 0.01, y, f"{v}  · {t}× no top 5", va="center", fontsize=9, color=TEXT)
    ax.set_xlim(0, xmax * 1.25)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"Quantidade total de filmes com nota ≥ {_RATING} no período")
    ax.set_ylabel("País de origem")
    ax.set_title(f"Comparação geral: os {len(data)} países com mais filmes bem avaliados (todos os anos)")
    _source_note(fig, SOURCE + " Um filme coproduzido conta para cada país.")
    return _save(fig, path)


def plot_rating_distribution(films: pd.DataFrame, path: Path) -> Path:
    """4) Distribuição das notas: histograma geral + distribuição por ano."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 5.8), gridspec_kw={"width_ratios": [1.1, 1]})
    bins = np.round(np.arange(films["nota"].min() - 0.05, films["nota"].max() + 0.15, 0.1), 2)
    ax1.hist(films["nota"], bins=bins, color=PRIMARY, edgecolor="white", linewidth=1.5)
    mean, median = films["nota"].mean(), films["nota"].median()
    ax1.axvline(mean, color=TEXT, linestyle="--", linewidth=1.5)
    ax1.axvline(median, color=TEXT_MUTED, linestyle=":", linewidth=1.5)
    ymax = ax1.get_ylim()[1]
    ax1.text(mean + 0.02, ymax * 0.95, f"média = {mean:.2f}", fontsize=9, color=TEXT)
    ax1.text(median - 0.02, ymax * 0.87, f"mediana = {median:.2f}", fontsize=9, color=TEXT_MUTED, ha="right")
    ax1.set_xlabel("Nota IMDb")
    ax1.set_ylabel("Quantidade de filmes")
    ax1.set_title(f"Distribuição das notas dos {len(films)} filmes coletados")

    order = sorted(films["ano"].unique())
    sns.boxplot(data=films, x="ano", y="nota", order=order, ax=ax2, color="#cfe2f8",
                linecolor=PRIMARY, linewidth=1.2, fliersize=3)
    ax2.set_xlabel("Ano de lançamento")
    ax2.set_ylabel("Nota IMDb")
    ax2.set_title("Distribuição das notas por ano")
    fig.tight_layout()
    _source_note(fig, SOURCE)
    return _save(fig, path)


def plot_collection_coverage(summary: pd.DataFrame, path: Path) -> Path:
    """5) Filmes por ano versus limite de 100, com os eliminados por falta de país."""
    fig, ax = plt.subplots(figsize=(11, 5.4))
    kept, removed = summary["filmes_analisados"], summary["eliminados_sem_pais"]
    ax.bar(summary["ano"], kept, color=PRIMARY, width=0.62, label="Analisados (com país)")
    ax.bar(summary["ano"], removed, bottom=kept, color=REMOVED, width=0.62,
           edgecolor="white", linewidth=0, label="Eliminados (sem país na fonte)")
    limit = int(summary["limite"].iloc[0])
    ax.axhline(limit, color=TEXT, linestyle="--", linewidth=1.2)
    # Rótulo do limite bem acima da linha, para não encostar nos valores das barras.
    ax.text(summary["ano"].max() + 0.3, limit * 1.09, f"limite = {limit} filmes/ano",
            ha="right", va="bottom", fontsize=9, color=TEXT)
    for x, k, r in zip(summary["ano"], kept, removed):
        ax.text(x, k / 2, str(k), ha="center", va="center", fontsize=9, color="white", fontweight="bold")
        if r:
            ax.text(x, k + r + limit * 0.015, f"−{r}", ha="center", fontsize=9, color=TEXT_MUTED)
    ax.set_xticks(summary["ano"])
    ax.set_ylim(0, limit * 1.22)
    ax.set_xlabel("Ano de lançamento")
    ax.set_ylabel(f"Quantidade de filmes (nota ≥ {_RATING}, ≥ {_VOTES} votos)")
    ax.set_title(f"Filmes encontrados por ano: {int(kept.sum())} analisados e "
                 f"{int(removed.sum())} eliminados por falta de país")
    ax.legend(loc="upper left", frameon=False)
    ax.grid(axis="x", visible=False)
    _source_note(fig, SOURCE)
    return _save(fig, path)


def generate_all(films: pd.DataFrame, results: dict[str, pd.DataFrame], years: list[int],
                 out_dir: Path, data_file: Path, data_sha256: str,
                 min_rating: float = 7.0, min_votes: int = 1000) -> list[Path]:
    global _RATING, _VOTES
    _RATING = f"{min_rating:.1f}"
    _VOTES = f"{min_votes:,}".replace(",", ".")
    _style()
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [
        plot_annual_rankings(results["top"], results["summary"], out_dir / "1_ranking_anual_paises.png"),
        plot_country_evolution(results["counts"], results["top"], years, out_dir / "2_evolucao_paises.png"),
        plot_country_totals(results["totals"], out_dir / "3_total_por_pais.png"),
        plot_rating_distribution(films, out_dir / "4_distribuicao_notas.png"),
        plot_collection_coverage(results["summary"], out_dir / "5_cobertura_coleta.png"),
    ]
    metadata = {
        "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "arquivo_de_dados": data_file.name,
        "sha256_dados": data_sha256,
        "filmes": int(len(films)),
        "graficos": [p.name for p in paths],
    }
    (out_dir / "graficos_metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False),
                                                    encoding="utf-8")
    return paths
