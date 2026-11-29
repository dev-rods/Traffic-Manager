# -*- coding: utf-8 -*-
"""Métricas do CloudWatch em formato EMF (Embedded Metric Format).

A linha JSON no stdout vira métrica sozinha, sem filtro de métrica por log
group e sem permissão de IAM. Os alarmes do PRD 068 (contas da Anthropic) e do
PRD 071 (disparo pausado) olham estas métricas. Nunca levanta: perder a
métrica não pode custar a resposta da paciente nem o envio.
"""
import json
import logging
import os
import time

logger = logging.getLogger(__name__)


def conta(namespace: str, nome: str) -> None:
    """Uma unidade da métrica `nome`, dimensão `Stage`."""
    try:
        print(json.dumps({
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [{
                    "Namespace": namespace,
                    "Dimensions": [["Stage"]],
                    "Metrics": [{"Name": nome, "Unit": "Count"}],
                }],
            },
            "Stage": os.environ.get("STAGE", "dev"),
            nome: 1,
        }), flush=True)
    except Exception as e:
        logger.error(f"[Metrica] Falha ao gravar {namespace}/{nome}: {e}")
