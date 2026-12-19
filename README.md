# Topy

**Topy** é um assistente pessoal local construído em Python, SQLite, FastAPI e HTML/CSS/JavaScript puros. Ele usa técnicas de IA clássica — grafo de conhecimento, TF-IDF, classificação de intenções, regras determinísticas, recuperação de informações e cinco agentes especializados — sem depender de um modelo de linguagem (LLM).

A interface funciona no navegador e oferece chat, histórico persistente, conhecimento, debates entre agentes, notas e temas claro/escuro. O processamento e os dados pessoais permanecem no ambiente local, salvo quando um comando solicitado pelo usuário consulta serviços externos (por exemplo, clima, localização aproximada ou pesquisa na web).

## Funcionalidades

- **Chat contextual:** classificação de intenções, contexto de conversa, respostas determinísticas e sugestões de comandos.
- **Memória e conhecimento:** grafo de conceitos e relações armazenado em SQLite, fatos ensinados pelo usuário, conceitos pesquisados, flashcards e resumos.
- **Grafo de conhecimento inteligente:** relaciona conceitos, identifica contradições, conecta assuntos e descobre relações entre os conhecimentos armazenados (`relacione <A> com <B>`, `qual a relação entre <A> e <B>`, `associações de <conceito>`, `contradicoes`).
- **TF-IDF:** apoio à identificação de termos, relevância, recuperação e comparação de conteúdo.
- **Cinco agentes:** Nexo, Dúvida, Faísca, Forja e Eco; podem debater temas usando o conhecimento disponível.
- **Conselho de agentes:** os cinco agentes discutem problemas, apresentam perspectivas diferentes e chegam a uma conclusão fundamentada (`raciocine sobre <problema>`, `treine os agentes` e aba **Cognição**).
- **Conversa entre agentes (aba Conversa):** os cinco agentes pesquisam em fontes diferentes, discutem ao vivo, se contestam e fecham com uma síntese fundamentada em fontes (veja a seção abaixo).
- **Estudo:** pesquisa sob demanda, resumos, flashcards e agendamento de ciclos de estudo.
- **Histórico:** conversas persistidas em banco local e opção de iniciar uma nova conversa sem apagar as anteriores.
- **Rotina:** clima, localização, lembretes, notas e briefing.
- **Desenvolvimento:** aliases de projetos, auditoria, compactação e operações Git com confirmação quando necessário.
- **Sistema:** informações de CPU/RAM, portas locais, arquivos, organização de Downloads, geração de senhas e utilitários locais. Ações potencialmente destrutivas solicitam confirmação.
- **Cognição:** memória associativa, motor de raciocínio com os cinco agentes e laboratório de experimentação isolado, integrados num ciclo contínuo, com indicadores e histórico de operações.
- **Interface adaptável:** layout desktop e mobile, drawer para o histórico, abas, tema claro/escuro e respeito à preferência de movimento reduzido do sistema.

## Comandos

Digite `ajuda` no chat para ver a lista disponível na própria aplicação. Os comandos abaixo são reconhecidos pela versão atual; argumentos entre `< >` devem ser substituídos pelos valores desejados.

### Estudo & Memória

| Comando | Descrição |
|---|---|
| `estude sobre <tema>` | Pesquisa o tema, registra conhecimento e prepara material de estudo. |
| `agende estudo de <tema>` | Agenda um ciclo de estudo recorrente. |
| `estudos agendados` | Lista os temas agendados. |
| `o que é <X>` | Consulta a definição disponível na memória/conhecimento. |
| `aprenda que <X é Y>` | Ensina e registra um fato no grafo. |
| `pesquise <termo>` | Solicita uma pesquisa/notícias sobre o termo. |
| `treine os agentes` | Executa um debate entre os cinco agentes. Pode informar um tema. |
| `limpar ruido` | Remove ruído identificado na base de conhecimento. |

### Clima & Rotina

| Comando | Descrição |
|---|---|
| `clima` | Consulta o clima para a localização configurada. |
| `minha cidade é <cidade>` | Define manualmente a cidade de referência. |
| `onde estou?` | Mostra a localização atual disponível. |
| `usar localização automática` | Retorna à localização automática por GPS/IP, quando disponível. |
| `briefing` | Reúne clima, notícias locais, repositórios e lembretes. |
| `anote que <texto>` | Salva uma nota. |
| `lembre-me de <algo> amanhã às 9h` | Cria um lembrete com data e horário. |
| `minhas notas` | Lista as notas salvas. |
| `meus lembretes` | Lista os lembretes. |

### Dev & Git

| Comando | Descrição |
|---|---|
| `alias <nome> = <caminho>` | Cria um atalho para uma pasta de projeto. |
| `meus aliases` | Lista os aliases cadastrados. |
| `audite <projeto>` | Procura possíveis segredos e problemas no projeto. |
| `zip <projeto>` | Compacta um projeto, ignorando diretórios e arquivos configurados como excluídos. |
| `git status <projeto>` | Mostra o estado do repositório. |
| `git diff <projeto>` | Resume as alterações do repositório. |
| `commit <projeto>` | Prepara commit e push conforme o fluxo de confirmação. |
| `push <projeto>` | Envia a branch ao remoto, com as proteções configuradas. |

### Sistema

| Comando | Descrição |
|---|---|
| `status pc` | Mostra uso de CPU, RAM e tempo ligado. |
| `portas` | Lista portas TCP locais e processos associados. |
| `matar <porta ou processo>` | Solicita confirmação antes de encerrar o processo associado. |
| `maiores arquivos <pasta>` | Lista os dez maiores arquivos encontrados na pasta. |
| `organize downloads` | Exibe uma prévia e solicita confirmação antes de mover arquivos para subpastas por tipo. |
| `senha <tamanho>` | Gera uma senha aleatória forte e tenta copiá-la para o clipboard. |
| `disco` | Mostra informações de espaço em disco. |
| `clipboard` | Lê o conteúdo disponibilizado no clipboard. |
| `limpe pycache <projeto>` | Solicita confirmação antes de remover diretórios `__pycache__`. |
| `abra pasta <projeto>` | Abre a pasta do projeto no explorador de arquivos. |
| `abra vscode <projeto>` | Abre o projeto no Visual Studio Code, se instalado. |

> **Segurança:** revise os caminhos e processos antes de confirmar operações. O Topy pede confirmação para ações destrutivas ou que alteram arquivos/processos. Execute o assistente com as permissões mínimas necessárias; não o exponha diretamente à internet.

### Memória, Raciocínio & Laboratório (aba **Cognição**)

| Comando | Descrição |
|---|---|
| `raciocine sobre <problema>` | Executa o ciclo completo: recuperar → raciocinar → experimentar → validar → aprender. Também: `resolva`, `analise`, `pense`, `investigue`. |
| `recupere <assunto>` | Recupera fatos, experiências e resumos por significado e contexto da conversa. |
| `associações de <conceito>` | Conceitos ligados por ativação espalhada no grafo. |
| `relacione <A> com <B>` | Cria uma associação entre dois conhecimentos. |
| `qual a relação entre <A> e <B>` | Mostra o caminho entre dois conceitos no grafo. |
| `contradicoes` | Detecta e lista contradições (negação, valores numéricos, relações de valor único). |
| `resolva contradicao <n> mantendo a\|b` | Mantém um lado (ou o mais confiável) e enfraquece o outro. |
| `crie uma função que calcule o fatorial` | Gera código a partir de modelos verificados e testa no laboratório. |
| `crie f(2)=4, f(3)=9` | Sintetiza o código a partir de exemplos de entrada/saída e valida. |
| `experimente <código>` | Executa o código em sandbox; linhas `assert ...` no fim viram testes; erros são corrigidos automaticamente quando possível. |
| `experimentos` · `indicadores` · `historico cognitivo` | Histórico do laboratório, indicadores e operações registradas. |

**Como funciona (sem LLM):**

- **Memória associativa** (`memory.py`): reaproveita o grafo de `brain.py`; cada fato tem confiabilidade calculada pela origem e pelas confirmações; experiências guardam origem, resultado e confiabilidade bayesiana (sucessos/falhas). A recuperação combina TF-IDF de palavras, n-gramas de caracteres (formas próximas, como "programar"/"programação"), ativação espalhada no grafo e os conceitos recentes da conversa.
- **Motor de raciocínio** (`reasoning.py`): analisa o tipo de problema (definição, comparação, decisão, verificação, causal, procedimento, código), divide em etapas e formula hipóteses. Os agentes trabalham num quadro-negro compartilhado: **TBlue** (Nexo) junta evidências, **TYellow** (Faísca) busca associações e alternativas, **TGray** (Dúvida) aponta contradições e fontes fracas, **TGreen** (Forja) testa no laboratório e **TPink** (Eco) compara por critérios ponderados e conclui, informando a confiança e os fundamentos.
- **Laboratório** (`lab.py`, `sandbox.py`, `synth.py`): cria código (modelos verificados, síntese por exemplos ou código reaproveitado da memória), executa em processo isolado, roda os testes, diagnostica e corrige erros (sintaxe, nomes, tipos e mutações guiadas pelos testes) e registra os resultados. As estratégias de correção que deram certo passam a ser tentadas primeiro.
- **Ciclo** (`cognition.py`): conecta os três módulos e transforma conclusões em experiências, reforçando as relações que sustentaram conclusões confiáveis.
- **Isolamento do código executado:** análise estática (só módulos da biblioteca padrão de uma lista permitida; nada de `eval`/`exec`/`open`/atributos internos), processo separado `python -I -S -B` em pasta temporária descartável, *audit hook* bloqueando rede, subprocessos, `ctypes` e acesso a arquivos fora da pasta, limite de tempo total e por teste, saída truncada e, no Linux/macOS, `setrlimit` (CPU/memória/arquivo); no Windows, Job Object com limite de memória e de processos.

### Topy Intelligence 2.0: Orquestrador e Habilidades

Dois módulos novos que **reutilizam** os agentes e a memória que já existem (sem LLM, sem rede por padrão):

**Agent Orchestrator** (`orquestre <pedido>`; `POST /api/orchestrator/run`)

1. **Plano**: divide o pedido em tarefas (`;`, "e depois", ou verbos de ação encadeados) e classifica cada uma com o motor de raciocínio.
2. **Delegação**: cada tipo de tarefa tem líder e equipe por especialidade (ex.: código → Forja; decisão → Eco; verificação → Dúvida). O líder muda se um colega tiver histórico real bem melhor na área. O validador é sempre outro agente.
3. **Execução e colaboração**: os agentes trabalham no quadro-negro (`reasoning`); tarefas dependentes ("com base nisso") herdam o contexto das anteriores.
4. **Validação**: conhecimento, confiança mínima, evidência direta, coerência (sem contradição aberta) e, para código, testes no laboratório.
5. **Retentativa**: se reprovar, repete com **outra** estratégia: `direta` → `ampliar` (recuperação ampliada) → `debater` (o conselho de agentes discute e vota). A pesquisa externa (`pesquisar`) só entra com `allow_research`. Erro de um agente vira tentativa falha, não queda do pedido.
6. **Evidências**: o resultado traz referências reais (`edge:`, `exp:`, `lab:`) com origem e confiabilidade, o rastro de quem fez o quê e as habilidades usadas. Conclusões antigas do próprio Topy (sem teste) não contam como evidência.

As tarefas são só cognitivas: o orquestrador não executa ações no sistema. Só pesquisa na internet numa tarefa em que você pediu `estude`/`pesquise`.

**Skill Learning Engine** (`habilidades`; `GET /api/skills`)

- **Procedimentos**: placar de cada estratégia por tipo de tarefa. A cada tentativa a confiança sobe ou cai (média Beta, a mesma da memória).
- **Soluções**: receita de cada problema (estratégia que funcionou, o que evitar, evidências). Entram no índice de `recupere` e são achadas por significado em problemas parecidos.
- **Falhas** também ensinam: estratégias que falharam passam para o fim da fila daquele problema e da área.
- **Compartilhamento**: a biblioteca é única; a lição vai para a memória dos cinco agentes e o placar por agente (líder/validador/apoio) define quem lidera.
- **Feedback real**: `orquestracao <n> boa|ruim` (ou `POST /api/orchestrator/feedback`) reforça ou enfraquece as habilidades, e trocar o voto desfaz o anterior.

| Comando | O que faz |
|---|---|
| `orquestre <pedido>` | executa a orquestração |
| `orquestracoes` / `orquestracao <n> [detalhes]` | histórico / resultado com evidências e rastro |
| `orquestracao <n> boa\|ruim` | avalia o resultado |
| `habilidades [de <agente>]` / `habilidade <n>` | biblioteca aprendida / detalhes e histórico da confiança |
| `arquive habilidade <n>` / `restaure habilidade <n>` | tira / devolve a habilidade de uso |

### Conversa entre agentes (aba **Conversa**)

Digite um tema (ex.: `energia solar`) e acompanhe os cinco agentes conversando **ao vivo**, sem resposta instantânea: cada fala aparece depois de um indicador de "pesquisando…" e "digitando…", com tempo proporcional ao tamanho do texto.

| Etapa | O que acontece |
|---|---|
| **Rodada 1 · Pesquisa** | Cada agente consulta fontes diferentes, em paralelo: **Nexo** (Wikipedia, DuckDuckGo e grafo local), **Dúvida** (críticas, limitações e polêmicas), **Faísca** (conceitos relacionados e notícias), **Forja** (guias e usos práticos) e **Eco** (panorama e manchetes). |
| **Rodada 2 · Discussão** | A Dúvida confere se cada afirmação tem uma segunda fonte independente e contesta a que não tem; quem foi contestado faz uma **nova busca dirigida** e responde com o que achou (ou admite que não achou, e a afirmação vira hipótese); o Nexo pesa a crítica com dados. |
| **Rodada 3 · Aplicação** | Forja pergunta se dá para aplicar, Faísca liga o tema a conceitos vizinhos, Forja propõe um experimento pequeno e a Dúvida registra a ressalva final. |
| **Fechamento** | Eco sintetiza: o consenso (pontos confirmados por 2+ fontes independentes), o que ficou em aberto e a confiança geral. O que foi lido entra no grafo (aba **Conhecimento**). |

- **Ritmo:** Lento, Normal ou Rápido (a conversa completa leva cerca de 1 min 40 s, 1 min e 20 s, respectivamente, mais o tempo das buscas).
- **Profundidade:** só pesquisa, com debate ou completa.
- **Acompanhamento:** depois da síntese, a caixa de texto passa a aceitar perguntas sobre o mesmo assunto (`＋ Novo tema` volta ao modo normal).
- **Histórico:** as conversas ficam salvas (inclusive as interrompidas pelo botão **Parar**) e podem ser reabertas pelos chips "Anteriores".
- **Sem LLM:** afirmações, fontes e links vêm das buscas; só a redação das falas varia, por personalidade. As afirmações são comparadas por sobreposição de termos, e é assim que se decide o que foi corroborado, o que é hipótese e o que diverge.
- **API:** `POST /api/roundtable/stream` (NDJSON: `start`, `phase`, `status`, `typing`, `message`, `end`, `error`), `GET /api/roundtable/history` e `GET /api/roundtable/{id}`.
- **Rede:** a aba usa os mesmos serviços de pesquisa de `estude sobre` (Wikipedia, DuckDuckGo e Google Notícias).

## Topy Autonomous

Os cinco agentes trabalham em segundo plano, **só depois que você ligar** (`ativar autonomia` ou aba **Autonomia**). Um ciclo roda a cada 15 min e executa apenas as tarefas vencidas.

| Agente | Papel autônomo |
| --- | --- |
| Nexo | consolida o perfil, esquece o que esfriou, detecta hábitos de uso |
| Faísca | pesquisa novidades e estuda seus interesses; pergunta por curiosidade |
| Forja | acha locais e eventos perto de você (localização autorizada), dica de clima, transforma objetivos em fila de estudo |
| Dúvida | valida fontes, derruba caça-cliques e conta fontes independentes; confirma interesses antigos |
| Eco | pontua pelo perfil e pela confiança do agente, agrupa e entrega respeitando limites |

**Memória evolutiva:** cada sinal (interesse, hobby, objetivo, hábito, aversão) tem peso com decaimento por meia-vida, evidências e confiança por origem (observado < declarado < respondido). 👍/👎 nas descobertas ajustam o perfil e a confiança do agente no conselho.

**Privacidade e permissões:** desligado por padrão; permissões separadas (`pesquisar`, `aprender`, `perguntar`, `notificar`, `localizacao`); pausa, horário de silêncio e limites diários; não guarda o texto das conversas nem infere assuntos sensíveis ou segredos; localização arredondada (~1 km), nunca a cidade padrão; log de tudo o que cada agente fez e o "por quê" de cada recomendação; exportar e `esqueça tudo`.

Comandos: `ativar autonomia`, `desativar autonomia`, `pausar autonomia 2h`, `autonomia`, `permitir|revogar <permissão>`, `meu perfil`, `esqueça <algo>`, `responder <texto>`, `descobertas`, `rodar autonomia`, `silencio das 22h as 8h`. API em `/api/autonomy/*`.

## Estrutura do projeto

```text
topy/
├── topy/
│   ├── static/
│   │   ├── index.html       # Interface web (HTML, CSS e JavaScript)
│   │   ├── logo.png         # Marca e ícone
│   │   └── agente*.jpeg     # Avatares dos agentes
│   ├── main.py              # Aplicação FastAPI e endpoints HTTP
│   ├── engine.py            # Roteamento de intenções e orquestração
│   ├── db.py                # Persistência SQLite
│   ├── brain.py             # Grafo de conhecimento e memória
│   ├── classifier.py        # Classificação de intenções
│   ├── text.py              # Normalização e utilitários de texto
│   ├── context.py            # Contexto conversacional
│   ├── understanding.py     # Conhecimento/definições estruturadas
│   ├── research.py          # Pesquisa e recuperação de fontes
│   ├── study.py             # Rotinas de estudo e debates
│   ├── agents.py            # Perfis e lógica dos cinco agentes
│   ├── roundtable.py        # Aba Conversa: pesquisa multi-fonte, debate ao vivo e síntese dos agentes
│   ├── memory.py            # Memória associativa (confiabilidade, recuperação, contradições)
│   ├── reasoning.py         # Motor de raciocínio (quadro-negro com TBlue/TYellow/TGray/TGreen/TPink)
│   ├── lab.py               # Laboratório: criação, testes, correção e aprendizado
│   ├── sandbox.py           # Execução isolada de código
│   ├── synth.py             # Síntese de programas por exemplos
│   ├── orchestrator.py      # Agent Orchestrator: plano, delegação, validação, retentativas e evidências
│   ├── skills.py            # Skill Learning Engine: habilidades, confiança por resultados reais e recuperação
│   ├── cognition.py         # Ciclo recuperar → raciocinar → experimentar → validar → aprender
│   ├── oplog.py             # Histórico e indicadores das operações cognitivas
│   ├── replies.py            # Ajuda e catálogo de comandos
│   ├── system_tools.py       # Ferramentas locais do sistema
│   ├── actions.py            # Ações e operações com confirmação
│   ├── pending.py            # Ações pendentes de confirmação
│   ├── history.py            # Histórico de conversas
│   ├── routines.py           # Rotinas e agendamentos
│   ├── autonomy.py          # Topy Autonomous: permissões, limites, horário de silêncio, auditoria e localização autorizada
│   ├── userprofile.py       # Memória evolutiva do perfil (interesses, hobbies, objetivos, hábitos) com decaimento e confiança
│   ├── curiosity.py         # Perguntas espontâneas dos agentes para conhecer o usuário
│   ├── discovery.py         # Novidades, eventos e locais próximos (Google Notícias, OpenStreetMap, Open-Meteo)
│   ├── autonomous.py        # Orquestração dos cinco agentes em segundo plano (Nexo, Faísca, Forja, Dúvida, Eco)
│   ├── autocmd.py           # Comandos de chat da autonomia
│   ├── timeparse.py          # Interpretação de datas/horários
│   ├── clipboard.py          # Integração com clipboard
│   ├── gittool.py            # Integração com Git
│   ├── ziptool.py            # Compactação de projetos
│   ├── paths.py              # Caminhos e aliases
│   └── config.py             # Configurações
├── tests/                    # Testes automatizados com pytest
├── pyproject.toml            # Metadados e dependências
├── uv.lock                   # Versões travadas das dependências
└── README.md
```

Os módulos podem evoluir; use a árvore real do repositório como referência caso algum arquivo seja adicionado ou renomeado.

## Pré-requisitos

- Python **3.11 ou superior**.
- [`uv`](https://docs.astral.sh/uv/) instalado e disponível no terminal.
- Windows, macOS ou Linux. Algumas ferramentas de sistema e clipboard dependem dos recursos/permissões disponíveis no sistema operacional.

## Instalação e configuração

Abra o terminal na raiz do repositório (a pasta que contém `pyproject.toml`).

1. Instale o `uv`, caso ainda não esteja instalado. No Windows, pode-se usar o instalador oficial do projeto `uv`; em macOS/Linux, siga a documentação oficial.
2. Sincronize as dependências e crie o ambiente virtual:

   ```powershell
   uv sync
   ```

3. (Opcional) Configure `TOPY_DATA` para escolher o diretório dos dados locais. Sem essa variável, o Topy utiliza `~/.topy/` e cria/usa o banco `topy.db` nesse diretório.
4. Não compartilhe o banco de dados, tokens, arquivos `.env` ou outros dados pessoais ao publicar o projeto.

O arquivo `uv.lock` registra as versões resolvidas para tornar a instalação reproduzível. Para instalar também as dependências de desenvolvimento, use `uv sync --dev`.

## Executar o servidor web

Na raiz do projeto:

```powershell
uv run uvicorn topy.main:app --host 127.0.0.1 --port 8000 --reload
```

Abra [http://127.0.0.1:8000](http://127.0.0.1:8000) no navegador. Para interromper o servidor, pressione `Ctrl+C` no terminal.

O padrão acima mantém o servidor acessível apenas na própria máquina. Não troque `127.0.0.1` por `0.0.0.0` sem revisar autenticação, CORS, validação de origem/Host e as demais proteções da aplicação.

## Testes

Execute toda a suíte na raiz do projeto:

```powershell
uv run pytest -q
```

Para executar um arquivo específico:

```powershell
uv run pytest tests/test_tools.py -q
```

Para executar um teste pelo nome:

```powershell
uv run pytest -k nome_do_teste -q
```

### Nota sobre `audite` e `tests/test_tools.py`

Alguns testes de `tests/test_tools.py` incluem deliberadamente strings e padrões que simulam credenciais/segredos para verificar se o comando `audite` consegue detectá-los. Alertas do scanner apontando para essas fixtures ou strings de teste são **falsos positivos intencionais do próprio conjunto de testes**, não credenciais reais do projeto. Ainda assim, revise qualquer alerta que aponte para arquivos fora dessas fixtures antes de descartá-lo.

## Dados, privacidade e segurança

- O grafo, as conversas, notas e demais registros são armazenados localmente em SQLite.
- Consultas externas acontecem quando um comando depende explicitamente de serviços externos, como pesquisa, clima ou localização aproximada.
- A localização por IP é aproximada; GPS depende da permissão concedida ao navegador.
- Recursos de sistema podem mostrar informações sensíveis (processos, portas, nomes de arquivos). Use-os localmente e com permissões mínimas.
- A confirmação exibida pelo Topy é uma proteção adicional, não substitui a revisão humana do alvo e do efeito da ação.

## Desenvolvimento

- Código de interface: `topy/static/index.html` (sem framework JavaScript obrigatório).
- Backend HTTP: FastAPI.
- Persistência: SQLite.
- Dependências e comandos: `pyproject.toml` e `uv.lock`.
- Testes: `tests/` com pytest.

Contribuições devem preservar o funcionamento existente, adicionar testes para novos comportamentos e executar `uv run pytest -q` antes de abrir um pull request.
