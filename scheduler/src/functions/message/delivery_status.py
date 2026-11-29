import os
import logging
from typing import Any, Dict, List, Optional, Set

import boto3

from src.services import entregas
from src.utils.http import parse_body, http_response, require_api_key

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# How far past the batch's earliest send we bother to look for confirmations.
# WhatsApp typically confirms delivery within seconds; a wide window costs us
# nothing on hot batches and covers slow deliveries on cold ones.
LOOKAHEAD_MINUTES = 30


def handler(event, context):
    """
    POST /messages/delivery-status

    Body:
    {
      "clinicId": "...",
      "sends": [
        { "providerMessageId": "<whatsapp id>", "sentAtIso": "2026-07-24T01:14:36Z" },
        ...
      ]
    }

    Consulta o GSI clinicId-statusTimestamp-index de forma direcionada: para cada
    status "entregue" (RECEIVED/READ/PLAYED/READ_BY_ME) faz uma Query com
    BETWEEN no range key statusTimestamp = "<STATUS>#<ISO_TS>", limitando o
    escaneamento à janela entre o menor sentAt e sentAt + 30 min. Assim escapamos
    de escanear a clínica inteira.
    """
    try:
        api_key, error_response = require_api_key(event)
        if error_response:
            return error_response

        body = parse_body(event)
        if not body:
            return http_response(400, {"status": "ERROR", "message": "Body vazio"})

        clinic_id = body.get("clinicId")
        sends = body.get("sends") or []

        if not clinic_id or not isinstance(sends, list) or not sends:
            return http_response(400, {
                "status": "ERROR",
                "message": "Campos obrigatórios: clinicId, sends (array não vazio)",
            })

        normalized: List[Dict[str, str]] = []
        for s in sends:
            pmid = (s or {}).get("providerMessageId") or ""
            sent_at = (s or {}).get("sentAtIso") or ""
            if pmid and sent_at:
                normalized.append({"providerMessageId": pmid, "sentAtIso": sent_at})

        if not normalized:
            return http_response(200, {"status": "SUCCESS", "results": []})

        target_pmids: Set[str] = {s["providerMessageId"] for s in normalized}
        # The frontend sends ISO with milliseconds (Date.toISOString), but STATUS_UPDATE
        # rows store second-precision (e.g. "RECEIVED#2026-07-24T12:23:25Z"). Truncate
        # to seconds so the lexicographic range on statusTimestamp matches cleanly.
        min_sent_at = entregas.trunca_ms(min(s["sentAtIso"] for s in normalized))
        upper_bound = entregas.mais_minutos(min_sent_at, LOOKAHEAD_MINUTES)

        # A consulta ao GSI mora em `entregas` (PRD 071): o processador de
        # disparos faz a mesma pergunta.
        delivered_pmids: Set[str] = set(
            entregas.status_por_mensagem(_get_table(), clinic_id, target_pmids, min_sent_at, upper_bound)
        )

        results = []
        for s in normalized:
            pmid = s["providerMessageId"]
            results.append({
                "providerMessageId": pmid,
                "delivery": "delivered" if pmid in delivered_pmids else "pending",
            })

        return http_response(200, {"status": "SUCCESS", "results": results})

    except Exception as e:
        logger.error(f"[delivery_status] erro: {e}")
        return http_response(500, {"status": "ERROR", "message": str(e)})


_table: Optional[Any] = None


def _get_table():
    global _table
    if _table is None:
        dynamodb = boto3.resource("dynamodb")
        _table = dynamodb.Table(os.environ["MESSAGE_EVENTS_TABLE"])
    return _table
