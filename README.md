# Análise cinematográfica do IMDb: países com mais filmes bem avaliados (2016–2025)

Trabalho final de Mineração de Dados. O pipeline coleta dados reais de filmes do IMDb,
trata e armazena esses dados e gera um ranking anual dos **5 países com mais filmes de nota ≥ 8.0**,
com análise exploratória e gráficos.

> **Resumo dos resultados** (execução de 29/11/2026): 573 filmes encontrados com nota ≥ 8.0 e
> ≥ 1.000 votos; **100 eliminados por não terem país de produção na fonte**; **473 analisados**.
> A Índia lidera 9 dos 10 anos (os EUA lideram em 2020) e os EUA ficam em 1º ou 2º em todos os anos.
> Nenhum ano atingiu 100 filmes com os critérios adotados (ver [Limitações](#7-limitações)).

---

## 1. Como executar

Requisitos: Python 3.10+ e cerca de 700 MB livres em disco (arquivos oficiais do IMDb).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python main.py                     # pipeline completo (~1,5 min com rede boa)
python -m pytest                   # 43 testes
```

Opções úteis:

```bash
python main.py --etapas analise graficos   # refaz só análise e gráficos
python main.py --atualizar                 # baixa os arquivos de novo (ignora o cache)
python main.py --votos-minimos 500         # muda o piso de votos (padrão: 1000)
python main.py --ano-inicial 2018 --ano-final 2020 --limite-por-ano 50
```

As etapas são `coleta`, `limpeza`, `analise` e `graficos`. Cada execução grava um log em `logs/`.

---

## 2. Etapa 1: análise de viabilidade (por que não fazer scraping do site imdb.com)

Antes de implementar, verifiquei o acesso ao site. O resultado mudou a estratégia de coleta:

| Verificação | Resultado |
|---|---|
| `https://www.imdb.com/robots.txt` | Termina com `User-agent: * / Disallow: /`: **qualquer robô não listado é proibido em todo o site**. Até os buscadores liberados (Google, Bing…) são proibidos em `/search/title/*`, que é a busca usada para filtrar por ano e nota. |
| Cabeçalho do robots.txt | *"Use of any device, tool, or process designed to data mine or scrape the content using automated means is prohibited without prior written permission from IMDb."* |
| `GET /search/title/?...` com `requests` | **HTTP 202 com corpo vazio**: desafio anti-bot (AWS WAF), que exige JavaScript. |

O enunciado proíbe contornar `robots.txt`, CAPTCHAs e mecanismos de proteção. Por isso, **fazer scraping
de www.imdb.com (com requests, Selenium ou Playwright) não é uma opção legítima**. Usei a alternativa
que o próprio enunciado prevê: fontes compatíveis, com as limitações documentadas.

### Fontes adotadas

| Fonte | O que fornece | Por que é permitida |
|---|---|---|
| **IMDb Non-Commercial Datasets** (`datasets.imdbws.com`) | título, tipo, ano, duração, gêneros, **nota e nº de votos**, diretores | Arquivos publicados pelo próprio IMDb para uso pessoal/não comercial; o host não tem `robots.txt` restritivo. São os mesmos dados de nota exibidos no site. |
| **Wikidata**, via endpoint SPARQL público **QLever** (`qlever.dev`, Univ. de Freiburg) | **país de origem** (propriedade P495), ligado ao filme pelo ID do IMDb (P345) | Os arquivos do IMDb **não têm país de produção**. O Wikidata é aberto (CC0); o `robots.txt` do próprio Wikidata bloqueia agentes genéricos, mas o QLever é um endpoint público para consultas automatizadas, sem `robots.txt` restritivo. |

Assim, os dados de avaliação continuam vindo do IMDb, como pede o trabalho, e o país vem de uma base aberta que
referencia o mesmo ID do IMDb. A URL de cada filme (`https://www.imdb.com/title/ttXXXXXXX/`) é
registrada, mas **nunca acessada**.

---

## 3. Arquitetura

```text
TrabalhoFinal/
├── main.py              # orquestra o pipeline (CLI, logs, etapas)
├── config.py            # parâmetros e caminhos (PipelineConfig)
├── crawler.py           # TODA a rede: robots.txt, limite de taxa, retentativas, navegação
├── scraper.py           # extração/parsing: HTML (BeautifulSoup), TSV do IMDb, JSON SPARQL
├── data_cleaning.py     # limpeza, padronização, validação
├── database.py          # CSV / JSON / SQLite
├── analysis.py          # contagens e rankings (Pandas)
├── visualizations.py    # gráficos (Matplotlib + Seaborn)
├── tests/               # 43 testes (pytest)
├── data/
│   ├── raw/             # dados brutos (nunca alterados pela limpeza)
│   │   ├── imdb/        # .tsv.gz oficiais, index.html raspado, manifest.json
│   │   ├── wikidata/    # respostas SPARQL brutas, uma por lote
│   │   ├── filmes_brutos.csv / .json
│   └── processed/       # filmes.csv, filmes.json, filmes_paises.csv, filmes.db, relatorio_qualidade.json
├── results/
│   ├── rankings/        # rankings.md, ranking_top5_por_ano.csv, total_por_pais.csv, ...
│   └── graphs/          # 5 gráficos PNG + graficos_metadata.json
└── logs/
```

Ajustes em relação à estrutura sugerida no enunciado:
- `config.py` centraliza os parâmetros (anos, nota mínima, limites, URLs) para manter o experimento reproduzível.
- `crawler.py` concentra tudo o que acessa a rede, e `scraper.py` contém só funções puras de extração. Assim
  a extração pode ser testada sem internet.

### Fluxo

```text
coleta   : crawler raspa datasets.imdbws.com (BeautifulSoup) → descobre os links .tsv.gz
           → baixa 4 arquivos (streaming, cache local) → scraper filtra longas 2016–2025
           → nota ≥ 8.0 e ≥ 1.000 votos → até 100 por ano (ordem: nº de votos)
           → diretores (title.crew + name.basics) → países (Wikidata, lotes de 50)
           → data/raw/filmes_brutos.csv/.json
limpeza  : duplicados, tipos numéricos, padronização de países, validações,
           eliminação dos filmes sem país → data/processed/*
analise  : contagem por (ano, país) → top 5 por ano → results/rankings/*
graficos : 5 PNGs + metadados com o hash SHA-256 dos dados usados
```

---

## 4. Decisões técnicas

**Acesso "educado" à rede (`PoliteHttpClient`)**
- Lê e respeita o `robots.txt` de cada host antes de qualquer requisição (`urllib.robotparser`, regras da RFC 9309).
  Uma URL proibida gera `RobotsDisallowedError` e **não é requisitada**.
- Mantém pelo menos 1 s entre requisições ao mesmo host, faz até 4 tentativas com espera exponencial
  em 429/5xx e respeita o cabeçalho `Retry-After`.
- Se encontra um bloqueio (401/403 ou o 202 vazio do WAF), **para** (`AccessBlockedError`) em vez de tentar contornar.
- Usa um `User-Agent` que identifica o projeto acadêmico.

**Navegação ("crawling")**
1. Raspa a página-índice HTML `datasets.imdbws.com` com BeautifulSoup e descobre os links dos arquivos.
   Nenhuma URL de arquivo fica fixa no código.
2. Baixa os arquivos em streaming (230–310 MB cada), grava num `.part` e confere o `Content-Length`.
   Arquivos já baixados ficam em cache.
3. Consulta o Wikidata **em lotes paginados de 50 IDs** (12 páginas para 573 filmes). Cada resposta bruta é
   salva em `data/raw/wikidata/`. Um lote com erro é registrado no log e ignorado, sem interromper a execução.

**Filtros da coleta**
- `titleType == "movie"`: só longas-metragens. Ficam de fora `tvSeries`, `tvEpisode`, `tvMovie`,
  `tvMiniSeries`, `short`, `video` etc. Títulos adultos (`isAdult = 1`) também são excluídos.
- Ano = `startYear` (ano de lançamento) entre 2016 e 2025.
- **Piso de 1.000 votos.** Sem ele há mais de 1.000 filmes "elegíveis" por ano, a maioria com dezenas de votos
  e notas instáveis (um filme com 10 votos e nota 9.9 não é um "filme bem avaliado" comparável).
  O valor é configurável (`--votos-minimos`). Sensibilidade (filmes com nota ≥ 8.0 por ano, antes do limite de 100):

  | Ano | ≥0 votos | ≥100 | ≥500 | **≥1.000** | ≥5.000 | ≥25.000 |
  |---|---|---|---|---|---|---|
  | 2016 | 1192 | 119 | 64 | **50** | 31 | 16 |
  | 2017 | 1237 | 128 | 54 | **36** | 19 | 7 |
  | 2018 | 1138 | 146 | 72 | **58** | 28 | 16 |
  | 2019 | 1123 | 160 | 82 | **57** | 33 | 16 |
  | 2020 | 1028 | 108 | 51 | **43** | 29 | 11 |
  | 2021 | 1261 | 158 | 67 | **53** | 31 | 13 |
  | 2022 | 1614 | 197 | 100 | **62** | 24 | 11 |
  | 2023 | 1698 | 233 | 92 | **50** | 19 | 8 |
  | 2024 | 1726 | 284 | 129 | **85** | 22 | 10 |
  | 2025 | 1730 | 269 | 131 | **79** | 18 | 5 |

- Até 100 por ano, ordenados por **nº de votos (desc.)**, o mesmo critério "Number of votes" da busca do IMDb.

**Limpeza (`data_cleaning.py`)**: cada passo é contabilizado em `data/processed/relatorio_qualidade.json`.
1. Remove espaços extras e **duplicados** pelo ID do IMDb (`tconst`).
2. Converte nota para `float` e votos para inteiro. Os conversores aceitam `8,3`, `8.3/10`, `1,234`, `1.2K`, `3M` e `\N`.
3. **Padroniza países** (ex.: *United States of America* → *United States*, *People's Republic of China* →
   *China*, *Kingdom of the Netherlands* → *Netherlands*) e remove repetições dentro do mesmo filme.
4. Conta valores ausentes por coluna.
5. Valida o ano (fora de 2016–2025 → removido), a nota (< 8.0 ou ausente → removido) e o título.
6. **Elimina os filmes sem país de produção** e registra quantos foram, por ano e quais IDs.
   Esses filmes continuam em `data/raw/` para rastreabilidade.
7. Reaplica, por segurança, o limite de 100 por ano.

**Armazenamento**: dados brutos em `data/raw/`, separados dos tratados em `data/processed/`. Formatos:
CSV, JSON (com listas reais para países, gêneros e diretores) e SQLite (`filmes.db`, com uma tabela `filmes` e a
tabela associativa `filmes_paises`, chave `(tconst, pais)`).

---

## 5. Metodologia do ranking

1. Cria a tabela **filme × país** (`filmes_paises.csv`). Um filme coproduzido por N países gera N linhas.
2. **Contagem integral:** cada país recebe o filme inteiro (não 1/N). Assim nenhuma coprodução fica
   atribuída a um único país, como pede o enunciado. Por isso a soma das contagens de um ano pode passar do
   número de filmes do ano (38 dos 473 filmes são coproduções).
3. Agrupa por `(ano, país)` e conta filmes distintos.
4. Ordena por quantidade (desc.). **Desempates:** nota média dos filmes do país no ano (desc.) e depois o nome do país.
5. Seleciona os 5 primeiros **de cada ano, independentemente**.
6. Quando o 5º colocado empata com o 6º, a coluna `empate_no_corte` sinaliza o empate (marcado em `rankings.md`).

O ranking completo, no formato do enunciado, está em [`results/rankings/rankings.md`](results/rankings/rankings.md).

### Resultado: top 5 por ano

| Ano | 1º | 2º | 3º | 4º | 5º | Analisados |
|---|---|---|---|---|---|---|
| 2016 | India (22) | United States (10) | United Kingdom (5) | Bangladesh (2)* | Nepal (2)* | 48 |
| 2017 | India (14) | United States (12) | United Kingdom (3) | Turkey (2) | Russia (1)* | 34 |
| 2018 | India (24) | United States (14) | United Kingdom (3) | South Korea (2)* | Japan (2)* | 54 |
| 2019 | India (25) | United States (11) | United Kingdom (4) | South Korea (2)* | Turkey (2)* | 52 |
| 2020 | United States (11) | India (10) | United Kingdom (6) | Japan (5) | France (3) | 38 |
| 2021 | India (23) | United States (10) | Japan (5) | United Kingdom (3) | Canada (3) | 45 |
| 2022 | India (31) | United States (6) | Japan (3) | Australia (1)* | Israel (1)* | 49 |
| 2023 | India (21) | United States (7) | South Korea (4) | United Kingdom (2) | Indonesia (2) | 39 |
| 2024 | India (36) | United States (10) | Japan (2)* | Jordan (2)* | Norway (2)* | 58 |
| 2025 | India (33) | United States (8) | United Kingdom (4) | Ukraine (2)* | Japan (2)* | 56 |

\* empate em quantidade com o primeiro país fora do top 5; nesses casos a posição foi decidida pelo desempate.

**Totais no período** (`total_por_pais.csv`): India 239 · United States 99 · United Kingdom 32 ·
Japan 24 · South Korea 12 · France 11 · Turkey 10.

### Interpretação

- **Índia e EUA são consistentemente os dois primeiros.** O 3º lugar costuma ser do Reino Unido ou do Japão.
- Do 4º lugar em diante as contagens são pequenas (1–3 filmes) e há muitos empates. **Essas posições
  são instáveis** e não sustentam conclusões fortes.
- O domínio indiano **não é um artefato de filmes com poucos votos**: a mediana de votos dos filmes indianos
  (5.174) é próxima à dos demais (5.866), e mesmo entre filmes com ≥ 25.000 votos a Índia tem 48 dos 113.
  Ainda assim, o critério mede **filmes com nota alta no IMDb**, não qualidade absoluta. A nota depende de
  quem vota, e produções regionais com público engajado tendem a receber notas altas.

---

## 6. Gráficos (`results/graphs/`)

| Arquivo | Conteúdo |
|---|---|
| `1_ranking_anual_paises.png` | Top 5 de cada ano (pequenos múltiplos, mesma escala) |
| `2_evolucao_paises.png` | Evolução anual dos 6 países que mais apareceram nos rankings |
| `3_total_por_pais.png` | Total de filmes bem avaliados por país (15 primeiros) e vezes no top 5 |
| `4_distribuicao_notas.png` | Histograma das notas (média 8,26; mediana 8,20) e boxplot por ano |
| `5_cobertura_coleta.png` | Filmes analisados × eliminados por falta de país, por ano, frente ao limite de 100 |

`graficos_metadata.json` registra o hash SHA-256 de `filmes.csv`. Um teste confere que os gráficos foram
gerados a partir dos dados atuais.

---

## 7. Limitações

1. **Sem scraping de www.imdb.com**, por proibição do `robots.txt` e bloqueio anti-bot (seção 2). Os dados
   de nota vêm dos arquivos oficiais do IMDb. Eles são atualizados diariamente e podem diferir alguns
   décimos da página do site em determinado momento.
2. **Nenhum ano atingiu 100 filmes.** Com nota ≥ 8.0 e ≥ 1.000 votos foram encontrados entre 36 (2017) e
   85 (2024) filmes por ano. Coletamos todos e **não completamos com dados fictícios**. Baixar o piso de
   votos aumentaria a quantidade, mas incluiria notas pouco confiáveis (tabela da seção 4).
3. **100 filmes eliminados por falta de país** (17% dos 573). O Wikidata não tinha item ou país de origem
   para eles, com concentração nos anos recentes:

   | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | Total |
   |---|---|---|---|---|---|---|---|---|---|---|
   | 2 | 2 | 4 | 5 | 5 | 8 | 13 | 11 | 27 | 23 | **100** |

   Pela inspeção dos títulos, são em geral produções pequenas e recentes (muitas indianas regionais) ainda
   não catalogadas no Wikidata. A contagem de alguns países, sobretudo a Índia em 2024–2025, provavelmente
   está **subestimada**. Os IDs eliminados estão em `relatorio_qualidade.json` (`removidos_sem_pais_ids`).
   - *Alternativa testada e descartada:* inferir o país pelo idioma dos títulos alternativos do IMDb
     (`title.akas`). Medida nos filmes de país conhecido, a regra errava muito: o IMDb registra títulos
     em japonês, turco, hebraico etc. para lançamentos internacionais, então o japonês indicava o país
     certo em apenas ~10–17% dos casos. A eliminação foi preferida para não introduzir países incorretos.
4. **"País de origem" (Wikidata P495) ≠ ficha do IMDb.** É o conceito equivalente ao campo *Countries of
   origin* do IMDb, mas mantido por outra comunidade, e pode divergir em coproduções.
5. **Rankings de 4º e 5º lugar são frágeis**, com 1–3 filmes e muitos empates (sinalizados).
6. 2025 é o ano corrente da coleta: filmes recentes ainda acumulam votos, e a lista pode mudar.

---

## 8. Testes (`python -m pytest`: 43 testes)

| Arquivo | O que valida |
|---|---|
| `test_scraper.py` | Parsing do HTML do índice; filtro só de longas (exclui série, episódio, telefilme, adulto); período; nota ≥ 8.0 inclusive; piso de votos; limite e ordenação por votos; consulta SPARQL protegida contra injeção; coproduções na resposta SPARQL |
| `test_cleaning.py` | Conversões numéricas; padronização de países; duplicados; anos e notas inválidos; eliminação e contagem dos filmes sem país; limite anual; contagem integral das coproduções |
| `test_analysis_and_storage.py` | Ranking (ordem, desempate, empate no corte, independência por ano); totais; resumo; CSV/JSON/SQLite; cliente HTTP **não requisita URL proibida pelo robots.txt** e **para no desafio anti-bot** |
| `test_output_validation.py` | Sobre os **dados reais** gerados: anos no período, notas ≥ 8.0, sem duplicados, ≤ 100 por ano, só longas, países consistentes e padronizados, eliminados = brutos sem país, **ranking recalculado à mão a partir de `filmes.csv`**, CSV = JSON = SQLite, gráficos gerados a partir dos dados atuais (hash) |

---

## 9. Bibliotecas utilizadas

| Biblioteca | Uso |
|---|---|
| `requests` | HTTP (sessão, streaming, retentativas) |
| `beautifulsoup4` + `lxml` | Scraping da página-índice dos datasets |
| `urllib.robotparser` (stdlib) | Interpretação do robots.txt |
| `pandas` | Leitura em blocos dos TSVs, limpeza, agrupamentos, rankings |
| `numpy` | Operações numéricas e tratamento de ausentes |
| `matplotlib` + `seaborn` | Gráficos |
| `sqlite3` (stdlib) | Banco relacional |
| `pytest` | Testes |

Selenium/Playwright **não** foram usados: o site que exigiria navegação dinâmica (imdb.com) proíbe
acesso automatizado, e as fontes adotadas não precisam de JavaScript.

---

## 10. Uso de Inteligência Artificial

- **Ferramenta:** Claude Code (modelo Claude Opus 5.5, Anthropic), agente de programação executado no terminal/VS Code.
- **Prompt principal:** o enunciado completo do trabalho (seções 1–13: persona, contexto, requisitos de coleta,
  tratamento, análise, visualizações, arquitetura, testes, entregáveis e metodologia), colado integralmente.
- **Interações durante o desenvolvimento (orientações da autora):**
  1. Diante dos filmes sem país, a autora pediu primeiro que o país fosse inferido pelo idioma, com sinalização.
  2. Depois da análise de precisão dessa inferência, a autora decidiu: *"não analise pelo idioma mais, os filmes
     sem país você elimina e informa quantos foram eliminados"*. Essa é a regra implementada.
- **Etapas em que a IA atuou:**
  - Viabilidade: verificação do `robots.txt`, do bloqueio anti-bot e das fontes alternativas (seção 2).
  - Planejamento da arquitetura e implementação de todos os módulos Python.
  - Testes automatizados, execução do pipeline com dados reais e inspeção dos gráficos gerados.
  - Investigação de qualidade: sensibilidade ao piso de votos, cobertura de países, teste da inferência por idioma.
  - Redação deste README.
- **Responsabilidade:** decisões de critério (eliminar filmes sem país, piso de votos) e a interpretação dos
  resultados devem ser revisadas pela autora. Todos os números deste README vêm da execução real registrada em `logs/`.
