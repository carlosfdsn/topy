# Topy

Assistente pessoal local em Python, sem LLM: grafo em SQLite + TF-IDF (scikit-learn) + regras. UI web escura em FastAPI.

## Rodar

    uv sync
    uv run uvicorn topy.main:app --host 127.0.0.1 --port 8000

Abra http://127.0.0.1:8000. Dados em `~/.topy/topy.db` (`TOPY_DATA` muda a pasta). Digite `ajuda` no chat.

## Testes

    uv run pytest

## Notas

- Localização padrão: Fortaleza. Troque com `minha cidade é <cidade>`.
- Zip ignora `node_modules`, `.venv`, `__pycache__`, `.git`, `.env` e `.env.*` (menos `.env.example`).
- Commit/push, limpeza de `__pycache__` e zip com segredos exigem confirmação (botão ou "sim").
- O servidor só aceita Host localhost/127.0.0.1 e requisições JSON de origem local.
- Notícias só são buscadas em `pesquise`/`notícias`, tickers e termos de finanças/tech. `o que é X` responde só da memória.
