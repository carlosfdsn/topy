"""Histórico e indicadores das operações cognitivas (memória, raciocínio, laboratório, ciclo).

Cada operação relevante grava uma linha em `cognitive_ops` com módulo, ação, resumo,
status e duração. A interface usa isso para o histórico e para os indicadores.
"""

import json
import time
from contextlib import contextmanager

from . import db, text

MODULES = ("memoria", "raciocinio", "laboratorio", "ciclo", "orquestrador", "habilidades")


def record(module, action, summary, status="ok", duration_ms=0, ref_id=None, data=None):
    cur = db.run(
        "INSERT INTO cognitive_ops(module,action,summary,status,duration_ms,ref_id,data,created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            module,
            action,
            text.clip(summary or action, 300),
            status,
            int(duration_ms or 0),
            ref_id,
            json.dumps(data, ensure_ascii=False, default=str) if data is not None else None,
            db.stamp(),
        ),
    )
    return cur.lastrowid


class _Op:
    def __init__(self, module, action):
        self.module, self.action = module, action
        self.summary, self.status, self.ref_id, self.data = action, "ok", None, None
        self.ms = 0


@contextmanager
def timed(module, action):
    """Mede a duração e grava a operação ao sair (status 'erro' se houver exceção)."""
    op = _Op(module, action)
    start = time.perf_counter()
    try:
        yield op
    except Exception as e:
        op.status, op.summary = "erro", f"{action}: {type(e).__name__}: {e}"
        raise
    finally:
        op.ms = int((time.perf_counter() - start) * 1000)
        record(op.module, op.action, op.summary, op.status, op.ms, op.ref_id, op.data)


def history(module=None, limit=50):
    limit = max(1, min(int(limit or 50), 500))
    if module:
        found = db.rows("SELECT * FROM cognitive_ops WHERE module=? ORDER BY id DESC LIMIT ?", (module, limit))
    else:
        found = db.rows("SELECT * FROM cognitive_ops ORDER BY id DESC LIMIT ?", (limit,))
    for r in found:
        r["data"] = json.loads(r["data"]) if r.get("data") else None
    return found


def _count(sql, params=()):
    return (db.row(sql, params) or {}).get("c") or 0


def indicators():
    """Números reais tirados do banco; nada é estimado."""
    exp = db.row(
        "SELECT COUNT(*) AS c, AVG(reliability) AS r FROM experiences"
    ) or {}
    lab = db.row(
        "SELECT COUNT(*) AS c, SUM(CASE WHEN status='sucesso' THEN 1 ELSE 0 END) AS ok, "
        "SUM(CASE WHEN status='corrigido' THEN 1 ELSE 0 END) AS fixed FROM experiments"
    ) or {}
    rs = db.row("SELECT COUNT(*) AS c, AVG(confidence) AS conf FROM reasoning_sessions") or {}
    cyc = db.row("SELECT COUNT(*) AS c, AVG(confidence) AS conf FROM cycles") or {}
    last = db.row("SELECT problem, confidence, created_at FROM cycles ORDER BY id DESC LIMIT 1")
    total_lab = lab.get("c") or 0
    good = (lab.get("ok") or 0) + (lab.get("fixed") or 0)
    by_module = {m: _count("SELECT COUNT(*) AS c FROM cognitive_ops WHERE module=?", (m,)) for m in MODULES}
    errors = _count("SELECT COUNT(*) AS c FROM cognitive_ops WHERE status='erro'")
    orch = db.row(
        "SELECT COUNT(*) AS c, SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ok, AVG(confidence) AS conf, "
        "AVG(attempts) AS att FROM orch_runs"
    ) or {}
    sk = db.row(
        "SELECT COUNT(*) AS c, SUM(CASE WHEN status='ativa' THEN 1 ELSE 0 END) AS ativas, "
        "AVG(CASE WHEN status='ativa' THEN confidence END) AS conf, SUM(uses) AS uses FROM skills"
    ) or {}
    total_orch = orch.get("c") or 0
    return {
        "memoria": {
            "conceitos": _count("SELECT COUNT(*) AS c FROM nodes"),
            "relacoes": _count("SELECT COUNT(*) AS c FROM edges"),
            "experiencias": exp.get("c") or 0,
            "associacoes": _count("SELECT COUNT(*) AS c FROM experience_links"),
            "confiabilidade_media": round(exp.get("r") or 0, 3),
            "contradicoes_abertas": _count("SELECT COUNT(*) AS c FROM contradictions WHERE status='aberta'"),
            "contradicoes_resolvidas": _count("SELECT COUNT(*) AS c FROM contradictions WHERE status!='aberta'"),
        },
        "raciocinio": {
            "sessoes": rs.get("c") or 0,
            "confianca_media": round(rs.get("conf") or 0, 3),
        },
        "laboratorio": {
            "experimentos": total_lab,
            "sucesso": lab.get("ok") or 0,
            "corrigidos": lab.get("fixed") or 0,
            "taxa_sucesso": round(good / total_lab, 3) if total_lab else 0,
            "estrategias_aprendidas": _count("SELECT COUNT(*) AS c FROM lab_strategies WHERE successes>0"),
        },
        "ciclo": {
            "execucoes": cyc.get("c") or 0,
            "confianca_media": round(cyc.get("conf") or 0, 3),
            "ultimo": last,
        },
        "orquestrador": {
            "execucoes": total_orch,
            "taxa_sucesso": round((orch.get("ok") or 0) / total_orch, 3) if total_orch else 0,
            "confianca_media": round(orch.get("conf") or 0, 3),
            "tentativas_media": round(orch.get("att") or 0, 2),
        },
        "habilidades": {
            "total": sk.get("c") or 0,
            "ativas": sk.get("ativas") or 0,
            "confianca_media": round(sk.get("conf") or 0, 3),
            "aplicacoes": sk.get("uses") or 0,
        },
        "operacoes": {"por_modulo": by_module, "erros": errors},
    }
