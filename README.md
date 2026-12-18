# Topy

Assistente local feito com **IA clássica** (grafo de conhecimento, TF-IDF e regras em Python puro). Tudo roda na sua máquina — nada sai do seu computador, exceto pesquisas na web quando você pede explicitamente.

---

## Principais Recursos

### Estudo & Memória
- **Pesquisa e resumo estruturado** (`estude sobre <tema>`): busca informações, extrai conceitos, salva fatos no grafo de conhecimento e gera flashcards.
- **Agendamento diário** (`agende estudo de <tema>` / `estudos agendados`): programa estudos recorrentes às 03:00.
- **Consulta e ensino** (`o que é <X>`, `aprenda que <X é Y>`): recupera definições e relações do grafo ou ensina novos fatos diretamente.
- **Busca sob demanda** (`pesquise <termo>`): consulta notícias apenas quando solicitado.
- **Debate multiagente** (`treine os agentes`): 5 agentes com personas distintas (**Nexo**, **Dúvida**, **Faísca**, **Forja** e **Eco**) debatem temas usando o grafo local.
- **Higienização** (`limpar ruido`): remove gírias, números soltos e termos genéricos da base.

### Clima & Rotina
- `clima` — tempo atual no seu local.
- `minha cidade é <cidade>` — define a cidade manualmente.
- `onde estou?` — mostra a localização atual.
- `usar localizacao automatica` — volta a usar GPS/IP.
- `briefing` — resumo com clima, notícias locais, repositórios e lembretes.
- `anote que <texto>` / `minhas notas` — cria e lista notas.
- `lembre-me de <algo> amanhã às 9h` / `meus lembretes` — cria e lista lembretes.

### Dev & Git
- `alias <nome> = <caminho>` / `meus aliases` — gerencia atalhos para pastas de projetos.
- `audite <projeto>` — verifica possíveis segredos expostos e problemas no código.
- `zip <projeto>` — compacta o projeto ignorando `node_modules` e `.env` (roda auditoria antes de empacotar).
- `git status <projeto>`, `git diff <projeto>`, `commit <projeto>`, `push <projeto>` — integração com Git com confirmação nas ações críticas.

### Sistema
- `disco` — mostra espaço livre em disco.
- `clipboard` — lê o conteúdo atual da área de transferência (`Ctrl+C`).
- `limpe pycache <projeto>` — remove `__pycache__` com confirmação.
- `abra pasta <projeto>` — abre o diretório no explorador.
- `abra vscode <projeto>` — abre o projeto no VS Code.

---

## Arquitetura do Projeto

```text
topy/
├── pyproject.toml
├── uv.lock
├── tests/
│   ├── conftest.py
│   ├── test_agent_avatars.py
│   ├── test_api.py
│   ├── test_batch3.py
│   ├── test_batch4.py
│   ├── test_batch5_understanding.py
│   ├── test_batch6_understanding.py
│   ├── test_core.py
│   └── test_tools.py
└── topy/
    ├── main.py          # Entrada da aplicação e API web
    ├── engine.py        # Roteamento e orquestração dos comandos
    ├── brain.py         # Grafo de conhecimento e memória
    ├── agents.py        # Os 5 agentes de debate
    ├── classifier.py    # Classificação de intenções
    ├── understanding.py # Interpretação de linguagem natural
    ├── context.py       # Contexto de conversa e usuário
    ├── history.py       # Histórico de mensagens
    ├── db.py            # Persistência em SQLite
    ├── study.py         # Fluxo de estudo e flashcards
    ├── research.py      # Pesquisa web e notícias
    ├── routines.py      # Tarefas e estudos agendados
    ├── replies.py       # Formatação de respostas
    ├── text.py          # Normalização e processamento de texto
    ├── timeparse.py     # Extração de datas e horários
    ├── pending.py       # Ações pendentes que exigem confirmação
    ├── actions.py       # Execução de ações do sistema
    ├── clipboard.py     # Leitura do clipboard
    ├── gittool.py       # Comandos Git
    ├── ziptool.py       # Auditoria e compactação de projetos
    ├── paths.py         # Resolução de aliases e caminhos
    ├── config.py        # Configurações gerais
    └── static/          # Interface web (index.html, logo e avatares dos agentes)
```

---

## Como Executar

### 1. Instalar dependências
Com [`uv`](https://github.com/astral-sh/uv):
```bash
uv sync
```

Ou com `pip`:
```bash
pip install -e .
```

### 2. Rodar a aplicação
```bash
uv run python -m topy.main
```
*(ou o comando configurado em `pyproject.toml`, se houver script de entrada)*

---

## Testes

O projeto utiliza `pytest`:
```bash
uv run pytest
```

> **Nota sobre o comando `audite`:** ao auditar o próprio repositório `topy`, o detector sinaliza chaves fictícias (`sk-...` e `AKIA...`) dentro de `tests/test_tools.py`. Esses alertas são esperados — são fixtures de teste usadas para validar o scanner de segredos.

---

## Privacidade

O Topy é **local-first**:
- Sem dependência de LLMs em nuvem.
- Grafo de conhecimento, notas, lembretes e histórico ficam salvos localmente em SQLite.
- Chamadas externas ocorrem apenas em comandos de busca, estudo, clima ou briefing.
