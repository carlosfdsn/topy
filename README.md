# Topy

**Topy** é um assistente pessoal local construído em Python, SQLite, FastAPI e HTML/CSS/JavaScript puros. Ele usa técnicas de IA clássica — grafo de conhecimento, TF-IDF, classificação de intenções, regras determinísticas, recuperação de informações e cinco agentes especializados — sem depender de um modelo de linguagem (LLM).

A interface funciona no navegador e oferece chat, histórico persistente, conhecimento, debates entre agentes, notas e temas claro/escuro. O processamento e os dados pessoais permanecem no ambiente local, salvo quando um comando solicitado pelo usuário consulta serviços externos (por exemplo, clima, localização aproximada ou pesquisa na web).

## Funcionalidades

- **Chat contextual:** classificação de intenções, contexto de conversa, respostas determinísticas e sugestões de comandos.
- **Memória e conhecimento:** grafo de conceitos e relações armazenado em SQLite, fatos ensinados pelo usuário, conceitos pesquisados, flashcards e resumos.
- **TF-IDF:** apoio à identificação de termos, relevância, recuperação e comparação de conteúdo.
- **Cinco agentes:** Nexo, Dúvida, Faísca, Forja e Eco; podem debater temas usando o conhecimento disponível.
- **Estudo:** pesquisa sob demanda, resumos, flashcards e agendamento de ciclos de estudo.
- **Histórico:** conversas persistidas em banco local e opção de iniciar uma nova conversa sem apagar as anteriores.
- **Rotina:** clima, localização, lembretes, notas e briefing.
- **Desenvolvimento:** aliases de projetos, auditoria, compactação e operações Git com confirmação quando necessário.
- **Sistema:** informações de CPU/RAM, portas locais, arquivos, organização de Downloads, geração de senhas e utilitários locais. Ações potencialmente destrutivas solicitam confirmação.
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
│   ├── replies.py            # Ajuda e catálogo de comandos
│   ├── system_tools.py       # Ferramentas locais do sistema
│   ├── actions.py            # Ações e operações com confirmação
│   ├── pending.py            # Ações pendentes de confirmação
│   ├── history.py            # Histórico de conversas
│   ├── routines.py           # Rotinas e agendamentos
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
