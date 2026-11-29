# -*- coding: utf-8 -*-
"""Entrega os disparos da agenda em lotes (PRD 071).

Acordado por cron a cada 2 minutos e pela criação de um disparo (invocação
assíncrona, para o primeiro lote não esperar o cron). Por rodada e por
clínica: fora da janela de silêncio, reivindica até LOTE_POR_RODADA
destinatários pendentes, envia com pausa entre mensagens, pausa o disparo em
falhas seguidas ou bot pausado, confere entregas e fecha o que acabou.

O limite é da LINHA do WhatsApp, não do disparo: dois disparos da mesma
clínica dividem o lote. O z-api é não oficial e a linha é a mesma da
recepção; um bloqueio derruba a operação inteira.
"""
import logging
import os
import time
import uuid
from datetime import datetime, timezone

from src.providers.whatsapp_provider import get_provider
from src.services import disparo_da_agenda as disparo
from src.services.business_hours import em_silencio
from src.services.db.postgres import PostgresService
from src.services.message_tracker import MessageTracker

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _tabela(nome_env: str):
    import boto3
    return boto3.resource("dynamodb").Table(os.environ[nome_env])


def handler(event, context):
    trace_id = str(uuid.uuid4())[:8]
    prefixo = f"[DisparoProcessor][trace:{trace_id}]"
    db = PostgresService()
    agora = datetime.now(timezone.utc)
    tabela_sessoes = _tabela("CONVERSATION_SESSIONS_TABLE")
    tabela_eventos = _tabela("MESSAGE_EVENTS_TABLE")

    devolvidos = disparo.devolve_reivindicacoes_velhas(db)
    if devolvidos:
        logger.warning(f"{prefixo} {devolvidos} destinatario(s) de rodada morta devolvidos a PENDENTE")

    resumo = {}
    for clinic in disparo.clinicas_com_disparo_aberto(db):
        cid = clinic["clinic_id"]
        if em_silencio(clinic, agora):
            logger.info(f"{prefixo} {cid} em janela de silencio; nada sai")
            continue
        deps = disparo.Deps(
            db=db, tracker=MessageTracker(), provider=get_provider(clinic),
            tabela_sessoes=tabela_sessoes, tabela_eventos=tabela_eventos, dormir=time.sleep,
        )
        try:
            resumo[cid] = disparo.rodada(clinic, deps, agora)
        except Exception as e:
            logger.error(f"{prefixo} {cid} rodada levantou: {e}", exc_info=True)
            resumo[cid] = {"erro": str(e)[:200]}

    for cid in disparo.clinicas_com_entrega_pendente(db):
        try:
            entregas = disparo.confere_entregas(db, tabela_eventos, cid, datetime.now(timezone.utc))
            resumo.setdefault(cid, {})["entregas"] = entregas
        except Exception as e:
            logger.error(f"{prefixo} {cid} conferencia de entregas levantou: {e}")
        disparo.fecha_se_acabou(db, cid)
    for cid in list(resumo):
        disparo.fecha_se_acabou(db, cid)

    logger.info(f"{prefixo} {resumo}")
    return {"clinicas": resumo}
