# Análise cinematográfica do IMDb: países com mais filmes bem avaliados (2016–2025)

Trabalho final de Mineração de Dados. O pipeline coleta dados reais de filmes do IMDb,
trata e armazena esses dados e gera um ranking anual dos **5 países com mais filmes de nota ≥ 7.0**,
com análise exploratória e gráficos.

> **Resumo dos resultados** (execução de 29/11/2026): 1.000 filmes coletados (100 por ano, os mais
> votados entre os de nota ≥ 7.0); **12 eliminados por não terem país de produção na fonte**;
> **988 analisados**. Os **EUA lideram todos os anos**; a Índia é 2ª em 8 dos 10 anos e o Reino Unido
> aparece no top 3 em todos os anos.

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
python main.py --nota-minima 8.0           # muda a nota mínima (padrão: 7.0)
python main.py --votos-minimos 500         # muda o piso de votos (padrão: 1000)
python main.py --ano-inicial 2018 --ano-final 2020 --limite-por-ano 50
```

As etapas são `coleta`, `limpeza`, `analise` e `graficos`. Cada execução grava um log em `logs/`.
Os arquivos `.tsv.gz` do IMDb não estão no repositório (passam de 100 MB). O `python main.py` os baixa automaticamente.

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
│   │   ├── imdb/        # .tsv.gz oficiais (fora do git), index.html raspado, manifest.json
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
           → nota ≥ 7.0 e ≥ 1.000 votos → até 100 por ano (os mais votados)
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
2. Baixa os arquivos em streaming (80–310 MB cada), grava num `.part` e confere o `Content-Length`.
   Arquivos já baixados ficam em cache.
3. Consulta o Wikidata **em lotes paginados de 50 IDs** (20 páginas para 1.000 filmes). Cada resposta bruta é
   salva em `data/raw/wikidata/`. Um lote com erro é registrado no log e ignorado, sem interromper a execução.

**Filtros da coleta**
- `titleType == "movie"`: só longas-metragens. Ficam de fora `tvSeries`, `tvEpisode`, `tvMovie`,
  `tvMiniSeries`, `short`, `video` etc. Títulos adultos (`isAdult = 1`) também são excluídos.
- Ano = `startYear` (ano de lançamento) entre 2016 e 2025.
- Nota IMDb **≥ 7.0** (`--nota-minima`).
- **Até 100 por ano, ordenados por nº de votos (desc.)**, o mesmo critério "Number of votes" da busca do IMDb.
  Todo ano tem bem mais de 100 filmes elegíveis, então a seleção fica com os 100 mais votados.
- Piso de 1.000 votos (`--votos-minimos`), para não considerar notas apoiadas em pouquíssimos votos.
  Com nota ≥ 7.0 o piso **não chega a atuar**: o 100º filme de cada ano tem entre 6.412 (2020) e 22.413 (2016) votos.
  Filmes com nota ≥ 7.0 por ano, conforme o piso:

  | Ano | ≥0 votos | ≥100 | **≥1.000** | ≥5.000 | ≥25.000 |
  |---|---|---|---|---|---|
  | 2016 | 3455 | 886 | **376** | 196 | 94 |
  | 2017 | 3640 | 947 | **377** | 171 | 88 |
  | 2018 | 3484 | 964 | **419** | 193 | 80 |
  | 2019 | 3530 | 995 | **406** | 196 | 83 |
  | 2020 | 2937 | 687 | **260** | 117 | 44 |
  | 2021 | 3279 | 809 | **351** | 148 | 70 |
  | 2022 | 4056 | 982 | **420** | 167 | 72 |
  | 2023 | 4173 | 1070 | **410** | 155 | 67 |
  | 2024 | 4159 | 1084 | **437** | 135 | 49 |
  | 2025 | 4101 | 960 | **363** | 123 | 46 |

**Limpeza (`data_cleaning.py`)**: cada passo é contabilizado em `data/processed/relatorio_qualidade.json`.
1. Remove espaços extras e **duplicados** pelo ID do IMDb (`tconst`).
2. Converte nota para `float` e votos para inteiro. Os conversores aceitam `8,3`, `8.3/10`, `1,234`, `1.2K`, `3M` e `\N`.
3. **Padroniza países** (ex.: *United States of America* → *United States*, *People's Republic of China* →
   *China*, *Kingdom of the Netherlands* → *Netherlands*) e remove repetições dentro do mesmo filme.
4. Conta valores ausentes por coluna.
5. Valida o ano (fora de 2016–2025 → removido), a nota (abaixo do mínimo ou ausente → removido) e o título.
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
   número de filmes do ano (238 dos 988 filmes são coproduções).
3. Agrupa por `(ano, país)` e conta filmes distintos.
4. Ordena por quantidade (desc.). **Desempates:** nota média dos filmes do país no ano (desc.) e depois o nome do país.
5. Seleciona os 5 primeiros **de cada ano, independentemente**.
6. Quando o 5º colocado empata com o 6º, a coluna `empate_no_corte` sinaliza o empate (marcado em `rankings.md`).

O ranking completo, no formato do enunciado, está em [`results/rankings/rankings.md`](results/rankings/rankings.md).

### Resultado: top 5 por ano

| Ano | 1º | 2º | 3º | 4º | 5º | Analisados |
|---|---|---|---|---|---|---|
| 2016 | United States (61) | United Kingdom (16) | India (13) | France (12) | Germany (6) | 100 |
| 2017 | United States (62) | United Kingdom (17) | India (14) | France (11) | Germany (5) | 100 |
| 2018 | United States (52) | India (23) | United Kingdom (10) | France (6) | Japan (5) | 100 |
| 2019 | United States (57) | India (17) | United Kingdom (14) | France (10) | Spain (3)* | 100 |
| 2020 | United States (43) | India (18) | United Kingdom (13) | Japan (7) | Sweden (4)* | 98 |
| 2021 | United States (52) | India (21) | United Kingdom (12) | France (8) | Japan (6) | 100 |
| 2022 | United States (48) | India (31) | United Kingdom (13) | France (8) | Germany (6) | 100 |
| 2023 | United States (47) | India (23) | United Kingdom (15) | France (8) | Japan (7) | 98 |
| 2024 | United States (41) | India (31) | United Kingdom (13) | France (8) | Japan (4)* | 97 |
| 2025 | United States (38) | India (26) | United Kingdom (13) | France (11) | Germany (7) | 95 |

\* empate em quantidade com o primeiro país fora do top 5; nesses casos a posição foi decidida pelo desempate.

**Totais no período** (`total_por_pais.csv`): United States 501 · India 217 · United Kingdom 136 ·
France 85 · Germany 46 · Japan 45 · Canada 26 · Sweden 26.

### Interpretação

- **EUA em 1º em todos os anos**, Reino Unido sempre no top 3, França no top 5 em 9 anos.
- **A Índia cresce no período:** 13–14 filmes em 2016–2017 (3º lugar), 2º lugar de 2018 em diante e
  31 filmes em 2022 e 2024. Já a participação dos EUA cai de 61–62 para 38 filmes em 2025.
- A Índia tem a maior nota média entre os grandes produtores (7,72, contra 7,41 dos EUA): proporcionalmente,
  seus filmes entram com notas mais altas.
- **Atenção ao critério:** como cada ano tem 260–437 filmes elegíveis e só os 100 mais votados entram, o
  ranking mede **filmes bem avaliados e populares no IMDb**. Isso favorece países cujos filmes recebem
  mais votos, como os EUA, cuja base de usuários é maior. Um país com muitos filmes de nota ≥ 7.0 mas pouco votados
  fica sub-representado.
- Do 4º lugar em diante as contagens são menores (3–12) e há empates em 2019, 2020 e 2024.

---

## 6. Gráficos (`results/graphs/`)

| Arquivo | Conteúdo |
|---|---|
| `1_ranking_anual_paises.png` | Top 5 de cada ano (pequenos múltiplos, mesma escala) |
| `2_evolucao_paises.png` | Evolução anual dos 6 países que mais apareceram nos rankings |
| `3_total_por_pais.png` | Total de filmes bem avaliados por país (15 primeiros) e vezes no top 5 |
| `4_distribuicao_notas.png` | Histograma das notas (média 7,50; mediana 7,40) e boxplot por ano |
| `5_cobertura_coleta.png` | Filmes analisados × eliminados por falta de país, por ano, frente ao limite de 100 |

`graficos_metadata.json` registra o hash SHA-256 de `filmes.csv`. Um teste confere que os gráficos foram
gerados a partir dos dados atuais.

---

## 7. Limitações

1. **Sem scraping de www.imdb.com**, por proibição do `robots.txt` e bloqueio anti-bot (seção 2). Os dados
   de nota vêm dos arquivos oficiais do IMDb. Eles são atualizados diariamente e podem diferir alguns
   décimos da página do site em determinado momento.
2. **Viés de popularidade:** o limite de 100 por ano é preenchido pelos filmes mais votados (seção 5).
3. **12 filmes eliminados por falta de país** (1,2% dos 1.000). O Wikidata não tinha item ou país de origem
   para eles. Por isso 4 anos ficaram com menos de 100 filmes analisados:

   | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | Total |
   |---|---|---|---|---|---|---|---|---|---|---|
   | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 2 | 3 | 5 | **12** |

   Não completamos com outros filmes nem com dados fictícios. Os IDs eliminados estão em
   `relatorio_qualidade.json` (`removidos_sem_pais_ids`).
   - *Alternativa testada e descartada:* inferir o país pelo idioma dos títulos alternativos do IMDb
     (`title.akas`). Medida nos filmes de país conhecido, a regra errava muito: o IMDb registra títulos
     em japonês, turco, hebraico etc. para lançamentos internacionais, então o japonês indicava o país
     certo em apenas ~10–17% dos casos. A eliminação foi preferida para não introduzir países incorretos.
4. **"País de origem" (Wikidata P495) ≠ ficha do IMDb.** É o conceito equivalente ao campo *Countries of
   origin* do IMDb, mas mantido por outra comunidade, e pode divergir em coproduções.
5. 2025 é o ano corrente da coleta: filmes recentes ainda acumulam votos, e a lista pode mudar.
6. **Critério anterior (nota ≥ 8.0):** numa versão anterior, com nota ≥ 8.0, nenhum ano chegava a 100 filmes
   (36–85 por ano) e a Índia liderava 9 dos 10 anos. Com nota ≥ 7.0 os EUA lideram todos os anos. O ranking
   é, portanto, **sensível ao corte de nota**. Para reproduzir: `python main.py --nota-minima 8.0`.

---

## 8. Testes (`python -m pytest`: 43 testes)

| Arquivo | O que valida |
|---|---|
| `test_scraper.py` | Parsing do HTML do índice; filtro só de longas (exclui série, episódio, telefilme, adulto); período; nota mínima inclusive; piso de votos; limite e ordenação por votos; consulta SPARQL protegida contra injeção; coproduções na resposta SPARQL |
| `test_cleaning.py` | Conversões numéricas; padronização de países; duplicados; anos e notas inválidos; eliminação e contagem dos filmes sem país; limite anual; contagem integral das coproduções |
| `test_analysis_and_storage.py` | Ranking (ordem, desempate, empate no corte, independência por ano); totais; resumo; CSV/JSON/SQLite; cliente HTTP **não requisita URL proibida pelo robots.txt** e **para no desafio anti-bot** |
| `test_output_validation.py` | Sobre os **dados reais** gerados: anos no período, notas ≥ nota mínima, sem duplicados, ≤ 100 por ano, só longas, países consistentes e padronizados, eliminados = brutos sem país, **ranking recalculado à mão a partir de `filmes.csv`**, CSV = JSON = SQLite, gráficos gerados a partir dos dados atuais (hash) |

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
  3. Ajuda para corrigir o `git push` recusado pelo GitHub (arquivos acima de 100 MB): criação do `.gitignore`
     e refação do commit local sem os arquivos do IMDb.
  4. Mudança do critério de nota mínima de 8.0 para **7.0** (*"a nota agora é 7"*), com nova execução do
     pipeline e atualização dos resultados.
- **Etapas em que a IA atuou:**
  - Viabilidade: verificação do `robots.txt`, do bloqueio anti-bot e das fontes alternativas (seção 2).
  - Planejamento da arquitetura e implementação de todos os módulos Python.
  - Testes automatizados, execução do pipeline com dados reais e inspeção dos gráficos gerados.
  - Investigação de qualidade: sensibilidade ao piso de votos, cobertura de países, teste da inferência por idioma.
  - Redação deste README.
- **Responsabilidade:** decisões de critério (nota mínima, eliminar filmes sem país, piso de votos) e a
  interpretação dos resultados devem ser revisadas pela autora. Todos os números deste README vêm da
  execução real registrada em `logs/`.
