"""Configurações centrais do pipeline.

Todos os parâmetros que influenciam a coleta e a análise ficam aqui, num único
lugar, para que o experimento seja reproduzível e fácil de ajustar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --- Fontes de dados -------------------------------------------------------
# Página oficial do IMDb com os arquivos de dados para uso não comercial.
IMDB_DATASETS_INDEX_URL = "https://datasets.imdbws.com/"
# Arquivos necessários para montar cada registro de filme.
REQUIRED_DATASETS = (
    "title.basics.tsv.gz",   # título, tipo, ano, duração, gêneros
    "title.ratings.tsv.gz",  # nota média e quantidade de votos
    "title.crew.tsv.gz",     # identificadores dos diretores
    "name.basics.tsv.gz",    # nomes das pessoas (diretores)
)
# URL pública da página do filme (apenas registrada, nunca acessada).
IMDB_TITLE_URL = "https://www.imdb.com/title/{tconst}/"

# Endpoint SPARQL público (QLever, Universidade de Freiburg) sobre o Wikidata.
# Usado para obter o "país de origem" (propriedade P495) a partir do ID do IMDb (P345).
SPARQL_ENDPOINT = "https://qlever.dev/api/wikidata"

USER_AGENT = (
    "ImdbAcademicPipeline/1.0 "
    "(trabalho academico de Mineracao de Dados; python-requests)"
)


@dataclass
class PipelineConfig:
    """Parâmetros de execução. Os valores padrão seguem o enunciado do trabalho."""

    start_year: int = 2016
    end_year: int = 2025
    max_films_per_year: int = 100
    min_rating: float = 7.0
    # Piso de votos para evitar notas infladas por pouquíssimos avaliadores
    # (ver README, seção "Decisões técnicas").
    min_votes: int = 1000
    # Somente longas-metragens: exclui tvSeries, tvEpisode, tvMovie, short, video etc.
    title_types: tuple[str, ...] = ("movie",)
    top_n_countries: int = 5

    # Comportamento de rede
    min_seconds_between_requests: float = 1.0
    max_retries: int = 4
    timeout_seconds: int = 120
    sparql_batch_size: int = 50
    refresh_downloads: bool = False

    base_dir: Path = field(default=BASE_DIR)

    @property
    def years(self) -> list[int]:
        return list(range(self.start_year, self.end_year + 1))

    # --- Diretórios --------------------------------------------------------
    @property
    def raw_dir(self) -> Path:
        return self.base_dir / "data" / "raw"

    @property
    def raw_imdb_dir(self) -> Path:
        return self.raw_dir / "imdb"

    @property
    def raw_wikidata_dir(self) -> Path:
        return self.raw_dir / "wikidata"

    @property
    def processed_dir(self) -> Path:
        return self.base_dir / "data" / "processed"

    @property
    def rankings_dir(self) -> Path:
        return self.base_dir / "results" / "rankings"

    @property
    def graphs_dir(self) -> Path:
        return self.base_dir / "results" / "graphs"

    @property
    def logs_dir(self) -> Path:
        return self.base_dir / "logs"

    def ensure_dirs(self) -> None:
        for d in (self.raw_imdb_dir, self.raw_wikidata_dir, self.processed_dir,
                  self.rankings_dir, self.graphs_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
