"""Ponto de entrada do pipeline: coleta -> limpeza -> análise -> gráficos.

Exemplos:
    python main.py                          # pipeline completo
    python main.py --etapas analise graficos  # reaproveita dados já tratados
    python main.py --atualizar              # baixa os arquivos do IMDb novamente
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime

import analysis
import data_cleaning
import database
import scraper
import visualizations
from config import REQUIRED_DATASETS, PipelineConfig
from crawler import (AccessBlockedError, ImdbDatasetCrawler, PoliteHttpClient,
                     RobotsDisallowedError, WikidataCountryCrawler)

logger = logging.getLogger("pipeline")
STAGES = ("coleta", "limpeza", "analise", "graficos")


def setup_logging(config: PipelineConfig) -> None:
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = config.logs_dir / f"pipeline_{datetime.now():%Y%m%d_%H%M%S}.log"
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)-14s | %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logger.info("Log da execução: %s", log_file)


# --------------------------------------------------------------------------
def stage_collect(config: PipelineConfig) -> None:
    """Etapa 1: navegação, download e extração; grava os dados brutos."""
    client = PoliteHttpClient(min_interval=config.min_seconds_between_requests,
                              max_retries=config.max_retries, timeout=config.timeout_seconds)
    files = ImdbDatasetCrawler(client, config).download(REQUIRED_DATASETS)

    candidates = scraper.extract_movie_candidates(
        files["title.basics.tsv.gz"], files["title.ratings.tsv.gz"], config.years, config.title_types)
    selected = scraper.select_top_per_year(
        candidates, config.min_rating, config.min_votes, config.max_films_per_year)
    tconsts = set(selected["tconst"])

    directors = scraper.extract_directors(files["title.crew.tsv.gz"], tconsts)
    person_ids = {n for ids in directors.values() for n in ids}
    names = scraper.extract_person_names(files["name.basics.tsv.gz"], person_ids)
    logger.info("Diretores: %d filmes com diretor, %d nomes resolvidos de %d",
                len(directors), len(names), len(person_ids))

    countries = WikidataCountryCrawler(client, config).fetch(sorted(tconsts))
    raw = scraper.assemble_raw_records(selected, directors, names, countries)
    database.save_raw(raw, config.raw_dir)


def stage_clean(config: PipelineConfig) -> None:
    """Etapa 2: limpeza/validação; grava CSV, JSON e SQLite tratados."""
    raw = database.load_raw(config.raw_dir)
    films, report = data_cleaning.clean_films(raw, config.years, config.min_rating,
                                              config.max_films_per_year)
    films_countries = data_cleaning.explode_countries(films)
    report["parametros"] = {
        "anos": [config.start_year, config.end_year], "nota_minima": config.min_rating,
        "votos_minimos": config.min_votes, "limite_por_ano": config.max_films_per_year,
        "tipos_de_titulo": list(config.title_types),
    }
    database.save_processed(films, films_countries, config.processed_dir, report)


def stage_analyze(config: PipelineConfig) -> dict:
    films, films_countries = database.load_processed(config.processed_dir)
    report = database.load_quality_report(config.processed_dir)
    return analysis.run_analysis(films, films_countries, config.years, config.max_films_per_year,
                                 config.top_n_countries, config.rankings_dir,
                                 report.get("removidos_sem_pais_por_ano", {}), config.min_rating)


def stage_plot(config: PipelineConfig, results: dict | None) -> None:
    films, _ = database.load_processed(config.processed_dir)
    if results is None:
        results = stage_analyze(config)
    data_file = config.processed_dir / "filmes.csv"
    visualizations.generate_all(films, results, config.years, config.graphs_dir,
                                data_file, database.file_sha256(data_file),
                                config.min_rating, config.min_votes)


# --------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pipeline de análise cinematográfica (IMDb, 2016-2025)")
    p.add_argument("--etapas", nargs="+", choices=STAGES, default=list(STAGES),
                   help="etapas a executar (padrão: todas)")
    p.add_argument("--ano-inicial", type=int, default=2016)
    p.add_argument("--ano-final", type=int, default=2025)
    p.add_argument("--limite-por-ano", type=int, default=100)
    p.add_argument("--nota-minima", type=float, default=7.0)
    p.add_argument("--votos-minimos", type=int, default=1000)
    p.add_argument("--atualizar", action="store_true",
                   help="baixa novamente os arquivos e refaz as consultas (ignora o cache local)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = PipelineConfig(start_year=args.ano_inicial, end_year=args.ano_final,
                            max_films_per_year=args.limite_por_ano, min_rating=args.nota_minima,
                            min_votes=args.votos_minimos, refresh_downloads=args.atualizar)
    config.ensure_dirs()
    setup_logging(config)
    logger.info("Parâmetros: %s", {k: v for k, v in vars(config).items() if k != "base_dir"})

    results = None
    started = time.monotonic()
    try:
        for stage in STAGES:
            if stage not in args.etapas:
                continue
            t0 = time.monotonic()
            logger.info("=== Etapa: %s ===", stage)
            if stage == "coleta":
                stage_collect(config)
            elif stage == "limpeza":
                stage_clean(config)
            elif stage == "analise":
                results = stage_analyze(config)
            elif stage == "graficos":
                stage_plot(config, results)
            logger.info("Etapa %s concluída em %.1f s", stage, time.monotonic() - t0)
    except (RobotsDisallowedError, AccessBlockedError) as exc:
        logger.error("Coleta interrompida por política de acesso do site: %s", exc)
        return 2
    except FileNotFoundError as exc:
        logger.error("Arquivo necessário não encontrado (execute as etapas anteriores): %s", exc)
        return 1
    logger.info("Pipeline finalizado em %.1f s", time.monotonic() - started)
    return 0


if __name__ == "__main__":
    sys.exit(main())
