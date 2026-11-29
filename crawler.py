"""Navegação e acesso à rede.

Este módulo concentra TUDO o que faz requisições HTTP:

* ``PoliteHttpClient``: cliente que consulta o robots.txt antes de cada acesso,
  respeita um intervalo mínimo entre requisições ao mesmo host, faz novas
  tentativas com espera exponencial em erros temporários e se recusa a
  prosseguir quando encontra um bloqueio (nunca tenta contorná-lo).
* ``ImdbDatasetCrawler``: navega até a página oficial de arquivos do IMDb,
  descobre os links (scraping com BeautifulSoup) e baixa os arquivos.
* ``WikidataCountryCrawler``: percorre a lista de filmes em lotes ("páginas")
  consultando o país de origem de cada filme no Wikidata.

A extração das informações (parsing) fica em ``scraper.py``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib import robotparser
from urllib.parse import urlsplit

import requests

import scraper
from config import IMDB_DATASETS_INDEX_URL, SPARQL_ENDPOINT, USER_AGENT, PipelineConfig

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class RobotsDisallowedError(RuntimeError):
    """A URL é proibida pelo robots.txt do site."""


class AccessBlockedError(RuntimeError):
    """O site respondeu com um mecanismo de proteção (CAPTCHA/WAF/autenticação)."""


class PoliteHttpClient:
    """Cliente HTTP que respeita robots.txt e limites de requisição."""

    def __init__(self, user_agent: str = USER_AGENT, min_interval: float = 1.0,
                 max_retries: int = 4, timeout: int = 120,
                 session: requests.Session | None = None):
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self._robots: dict[str, robotparser.RobotFileParser] = {}
        self._last_request: dict[str, float] = {}

    # --- robots.txt -------------------------------------------------------
    def _robots_for(self, url: str) -> robotparser.RobotFileParser:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]

        parser = robotparser.RobotFileParser()
        robots_url = f"{origin}/robots.txt"
        try:
            resp = self.session.get(robots_url, timeout=30)
            # Regras da RFC 9309: 4xx (exceto 401/403) => sem restrições;
            # 401/403 ou falha de servidor => assume tudo proibido (postura conservadora).
            if resp.status_code in (401, 403) or resp.status_code >= 500:
                parser.parse(["User-agent: *", "Disallow: /"])
            elif resp.status_code >= 400:
                parser.parse([])
            else:
                parser.parse(resp.text.splitlines())
            logger.info("robots.txt de %s lido (HTTP %s)", origin, resp.status_code)
        except requests.RequestException as exc:
            logger.warning("Não foi possível ler %s (%s); acesso será negado.", robots_url, exc)
            parser.parse(["User-agent: *", "Disallow: /"])
        self._robots[origin] = parser
        return parser

    def is_allowed(self, url: str) -> bool:
        return self._robots_for(url).can_fetch(self.user_agent, url)

    # --- limite de taxa -----------------------------------------------------
    def _throttle(self, url: str) -> None:
        host = urlsplit(url).netloc
        elapsed = time.monotonic() - self._last_request.get(host, 0.0)
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request[host] = time.monotonic()

    # --- requisição ---------------------------------------------------------
    def get(self, url: str, **kwargs) -> requests.Response:
        """GET com verificação de robots.txt, limite de taxa e novas tentativas."""
        if not self.is_allowed(url):
            raise RobotsDisallowedError(f"robots.txt proíbe o acesso a {url}")

        kwargs.setdefault("timeout", self.timeout)
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._throttle(url)
            try:
                resp = self.session.get(url, **kwargs)
            except requests.RequestException as exc:
                last_error = exc
                logger.warning("Falha de rede em %s (tentativa %d/%d): %s",
                               url[:120], attempt, self.max_retries, exc)
            else:
                if resp.status_code in (401, 403) or (
                        resp.status_code == 202 and not kwargs.get("stream") and not resp.content):
                    # 202 vazio é a assinatura do desafio anti-bot (AWS WAF) do IMDb.
                    raise AccessBlockedError(
                        f"Acesso bloqueado por mecanismo de proteção (HTTP {resp.status_code}) em {url}")
                if resp.status_code in RETRYABLE_STATUS:
                    last_error = requests.HTTPError(f"HTTP {resp.status_code}")
                    logger.warning("HTTP %s em %s (tentativa %d/%d)",
                                   resp.status_code, url[:120], attempt, self.max_retries)
                    retry_after = resp.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        time.sleep(min(int(retry_after), 120))
                else:
                    resp.raise_for_status()
                    return resp
            time.sleep(min(2 ** attempt, 60))  # espera exponencial
        raise RuntimeError(f"Falha após {self.max_retries} tentativas em {url}: {last_error}")

    def download(self, url: str, dest: Path, chunk_size: int = 1 << 20) -> Path:
        """Baixa um arquivo grande em partes, gravando primeiro num arquivo temporário."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        with self.get(url, stream=True) as resp:
            total = int(resp.headers.get("Content-Length", 0))
            written, next_log = 0, 0.25
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(chunk_size):
                    fh.write(chunk)
                    written += len(chunk)
                    if total and written / total >= next_log:
                        logger.info("  %s: %.0f%% (%.0f MB)", dest.name, 100 * written / total, written / 1e6)
                        next_log += 0.25
        if total and written != total:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Download incompleto de {url}: {written} de {total} bytes")
        tmp.replace(dest)
        return dest


class ImdbDatasetCrawler:
    """Navega pela página oficial de arquivos do IMDb e baixa os datasets."""

    def __init__(self, client: PoliteHttpClient, config: PipelineConfig,
                 index_url: str = IMDB_DATASETS_INDEX_URL):
        self.client = client
        self.config = config
        self.index_url = index_url

    def discover(self) -> dict[str, str]:
        """Faz o scraping da página-índice e retorna {nome_do_arquivo: url}."""
        logger.info("Acessando a página-índice dos dados do IMDb: %s", self.index_url)
        html = self.client.get(self.index_url).text
        (self.config.raw_imdb_dir / "index.html").write_text(html, encoding="utf-8")
        links = scraper.parse_dataset_index(html, self.index_url)
        logger.info("%d arquivos encontrados na página: %s", len(links), ", ".join(sorted(links)))
        return links

    def download(self, required: Iterable[str]) -> dict[str, Path]:
        links = self.discover()
        paths: dict[str, Path] = {}
        manifest = []
        for name in required:
            if name not in links:
                raise RuntimeError(f"Arquivo {name} não está mais listado em {self.index_url}")
            dest = self.config.raw_imdb_dir / name
            if dest.exists() and not self.config.refresh_downloads:
                logger.info("Usando cópia local de %s (use --atualizar para baixar de novo)", name)
            else:
                logger.info("Baixando %s ...", links[name])
                self.client.download(links[name], dest)
            paths[name] = dest
            manifest.append({
                "arquivo": name, "url": links[name], "bytes": dest.stat().st_size,
                "modificado_em": datetime.fromtimestamp(dest.stat().st_mtime, timezone.utc).isoformat(),
            })
        (self.config.raw_imdb_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        return paths


class WikidataCountryCrawler:
    """Consulta o país de origem dos filmes no Wikidata, em lotes paginados."""

    def __init__(self, client: PoliteHttpClient, config: PipelineConfig,
                 endpoint: str = SPARQL_ENDPOINT):
        self.client = client
        self.config = config
        self.endpoint = endpoint

    def fetch(self, imdb_ids: list[str]) -> dict[str, dict]:
        """Retorna {tconst: {"wikidata_ids": [...], "countries": [(qid, nome), ...]}}.

        Um lote com erro é registrado no log e ignorado; os filmes desse lote
        ficam sem país (tratados depois como valor ausente) em vez de
        interromper toda a execução.
        """
        ids = sorted(set(imdb_ids))
        size = self.config.sparql_batch_size
        batches = [ids[i:i + size] for i in range(0, len(ids), size)]
        result: dict[str, dict] = {}
        failed = 0
        for n, batch in enumerate(batches, start=1):
            key = hashlib.sha1(",".join(batch).encode()).hexdigest()[:12]
            cache = self.config.raw_wikidata_dir / f"lote_{n:03d}_{key}.json"
            try:
                if cache.exists() and not self.config.refresh_downloads:
                    payload = json.loads(cache.read_text(encoding="utf-8"))
                else:
                    query = scraper.build_country_query(batch)
                    resp = self.client.get(
                        self.endpoint, params={"query": query},
                        headers={"Accept": "application/sparql-results+json"})
                    payload = resp.json()
                    cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                parsed = scraper.parse_country_results(payload)
                result.update(parsed)
                logger.info("Wikidata lote %d/%d: %d filmes consultados, %d encontrados",
                            n, len(batches), len(batch), len(parsed))
            except (RobotsDisallowedError, AccessBlockedError):
                raise
            except Exception as exc:  # noqa: BLE001 - registrar e seguir para o próximo lote
                failed += 1
                logger.error("Erro no lote %d/%d do Wikidata: %s", n, len(batches), exc)
        if failed:
            logger.warning("%d lote(s) do Wikidata falharam; filmes afetados ficarão sem país.", failed)
        return result
