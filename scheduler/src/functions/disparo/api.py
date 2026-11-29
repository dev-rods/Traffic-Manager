# -*- coding: utf-8 -*-
"""As rotas do disparo da agenda (PRD 071), numa Lambda só.

GET   clinics/{clinicId}/disparos/elegiveis?dias_sem_mensagem=7&incluir_com_sessao_futura=0&so_quem_ja_fez_sessao=0&ultima_visita_ate=
GET   clinics/{clinicId}/disparos/buscar?q=...&dias_sem_mensagem=7...
POST  clinics/{clinicId}/disparos
GET   clinics/{clinicId}/disparos
GET   clinics/{clinicId}/disparos/{disparoId}[?formato=csv]
PATCH clinics/{clinicId}/disparos/{disparoId}   {"acao": "pausar" | "retomar" | "cancelar"}

Ver é `pacientes.ler`; criar e mudar é `pacientes.escrever`.
"""
import json
import logging
import os
from datetime import datetime, timezone

from src.services import disparo_da_agenda as disparo
from src.services.business_hours import em_silencio, fim_do_silencio
from src.services.db.postgres import PostgresService
from src.utils.acesso import require_acesso
from src.utils.http import extract_path_param, extract_query_param, http_response, parse_body

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _acorda_processador() -> None:
    import boto3

    nome = os.environ.get("DISPARO_PROCESSOR_FUNCTION_NAME")
    if not nome:
        logger.warning("[Disparos] DISPARO_PROCESSOR_FUNCTION_NAME ausente; o cron de 2 minutos entrega")
        return
    try:
        boto3.client("lambda").invoke(FunctionName=nome, InvocationType="Event", Payload=json.dumps({}).encode())
    except Exception as e:
        logger.error(f"[Disparos] nao acordou o processador: {e}")


def _criterios_da_query(event) -> disparo.Criterios:
    return disparo.Criterios.de({
        chave: extract_query_param(event, chave)
        for chave in ("dias_sem_mensagem", "incluir_com_sessao_futura", "so_quem_ja_fez_sessao", "ultima_visita_ate")
        if extract_query_param(event, chave) is not None
    })


def _clinica(db, clinic_id):
    linhas = db.execute_query("SELECT * FROM scheduler.clinics WHERE clinic_id = %s AND active = TRUE", (clinic_id,))
    return linhas[0] if linhas else None


def _com_retomada(clinic, disparos, agora):
    """`retoma_em` em cada disparo ENVIANDO quando a clínica está em silêncio."""
    if not clinic or not em_silencio(clinic, agora):
        return disparos
    retoma = fim_do_silencio(clinic, agora).astimezone(timezone.utc).isoformat()
    for d in disparos:
        if d.get("status") == "ENVIANDO":
            d["retoma_em"] = retoma
    return disparos


def handler(event, context):
    try:
        metodo = (event.get("httpMethod") or "").upper()
        recurso = event.get("resource") or event.get("path") or ""
        # Duas chamadas com a permissão literal: o teste de guarda das rotas
        # abertas ao STAFF lê o texto, não o valor.
        if metodo in ("POST", "PATCH"):
            identidade, erro = require_acesso(event, "pacientes.escrever")
        else:
            identidade, erro = require_acesso(event, "pacientes.ler")
        if erro:
            return erro

        clinic_id = extract_path_param(event, "clinicId")
        disparo_id = extract_path_param(event, "disparoId")
        if not clinic_id:
            return http_response(400, {"status": "ERROR", "message": "clinicId obrigatório"})
        db = PostgresService()
        clinic = _clinica(db, clinic_id)
        if not clinic:
            return http_response(404, {"status": "ERROR", "message": "Clínica não encontrada"})
        agora = datetime.now(timezone.utc)

        try:
            if metodo == "GET" and recurso.endswith("/elegiveis"):
                return http_response(200, {"status": "SUCCESS", **disparo.previa(db, clinic_id, _criterios_da_query(event))})

            if metodo == "GET" and recurso.endswith("/buscar"):
                achadas = disparo.buscar(db, clinic_id, extract_query_param(event, "q") or "", _criterios_da_query(event))
                return http_response(200, {"status": "SUCCESS", "pacientes": achadas})

            if metodo == "POST" and not disparo_id:
                corpo = parse_body(event) or {}
                criado = disparo.cria(
                    db, clinic_id,
                    identidade.nome or ("chave mestra" if identidade.chave_mestra else identidade.user_id),
                    corpo.get("texto") or "", list(corpo.get("datas") or []),
                    corpo.get("botConduz", True) is not False,
                    disparo.Criterios.de(corpo.get("criterios")),
                    corpo.get("destinatarios") or [],
                )
                _acorda_processador()
                logger.info(f"[Disparos] {clinic_id} criado {criado['id']} por {identidade.user_id or 'admin'}")
                return http_response(201, {"status": "SUCCESS", "disparo": criado})

            if metodo == "GET" and not disparo_id:
                return http_response(200, {"status": "SUCCESS",
                                           "disparos": _com_retomada(clinic, disparo.lista(db, clinic_id), agora)})

            if metodo == "GET" and disparo_id:
                detalhe = disparo.detalhe(db, clinic_id, disparo_id)
                if detalhe is None:
                    return http_response(404, {"status": "ERROR", "message": "Disparo não encontrado"})
                if (extract_query_param(event, "formato") or "").lower() == "csv":
                    return {
                        "statusCode": 200,
                        "headers": {"Content-Type": "text/csv; charset=utf-8",
                                    "Content-Disposition": f'attachment; filename="disparo-{disparo_id[:8]}.csv"'},
                        "body": "﻿" + disparo.como_csv(detalhe),
                    }
                _com_retomada(clinic, [detalhe], agora)
                return http_response(200, {"status": "SUCCESS", "disparo": detalhe})

            if metodo == "PATCH" and disparo_id:
                corpo = parse_body(event) or {}
                nome = corpo.get("acao")
                if nome not in disparo.ACOES:
                    return http_response(400, {"status": "ERROR", "message": f"acao deve ser uma de {', '.join(disparo.ACOES)}"})
                detalhe = disparo.acao(db, clinic_id, disparo_id, nome)
                if detalhe is None:
                    return http_response(404, {"status": "ERROR", "message": "Disparo não encontrado"})
                if nome == "retomar":
                    _acorda_processador()
                logger.info(f"[Disparos] {clinic_id} {nome} {disparo_id} por {identidade.user_id or 'admin'}")
                return http_response(200, {"status": "SUCCESS", "disparo": detalhe})
        except disparo.DisparoInvalido as e:
            return http_response(400, {"status": "ERROR", "message": str(e)})

        return http_response(405, {"status": "ERROR", "message": "Rota não reconhecida"})
    except Exception as e:
        logger.error(f"[Disparos] erro: {e}", exc_info=True)
        return http_response(500, {"status": "ERROR", "message": "Erro interno no servidor"})
