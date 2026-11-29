# -*- coding: utf-8 -*-
"""Quais mensagens o WhatsApp confirmou que chegaram.

Os STATUS_UPDATE do z-api (RECEIVED, READ, PLAYED) ficam no MessageEvents sob
uma partição que não é a do telefone da paciente (o @lid do WhatsApp), então a
pergunta "esta mensagem chegou?" se responde pelo GSI da clínica por status e
instante, casando o `messageId` do status com o `providerMessageId` do envio.

Era código do `/messages/delivery-status` (o modal do painel). O processador
de disparos (PRD 071) faz a mesma pergunta, então a consulta mora aqui.
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, Set

from boto3.dynamodb.conditions import Key

# Do menor para o maior: um READ vence um RECEIVED da mesma mensagem.
STATUS_DE_ENTREGA = ("RECEIVED", "READ_BY_ME", "READ", "PLAYED")
LIDOS = {"READ", "READ_BY_ME", "PLAYED"}
# Quanto depois do envio ainda procurar confirmação. O WhatsApp confirma em
# segundos; a janela larga cobre entregas lentas e não custa nada nas rápidas.
JANELA_MIN = 30


def status_por_mensagem(tabela, clinic_id: str, provider_ids: Iterable[str],
                        desde_iso: str, ate_iso: str) -> Dict[str, str]:
    """{providerMessageId: melhor status visto} para os ids pedidos, olhando os
    STATUS_UPDATE da clínica entre `desde_iso` e `ate_iso` (segundos, UTC)."""
    alvos: Set[str] = set(provider_ids)
    achados: Dict[str, str] = {}
    if not alvos:
        return achados
    for status in STATUS_DE_ENTREGA:
        resp = tabela.query(
            IndexName="clinicId-statusTimestamp-index",
            KeyConditionExpression=Key("clinicId").eq(clinic_id)
            & Key("statusTimestamp").between(f"{status}#{desde_iso}", f"{status}#{ate_iso}"),
            ProjectionExpression="messageId, direction",
        )
        for item in resp.get("Items", []):
            if item.get("direction") != "STATUS_UPDATE":
                continue
            mid = item.get("messageId")
            if mid in alvos:
                achados[mid] = status
    return achados


def trunca_ms(iso: str) -> str:
    """2026-07-24T12:23:19.731Z vira 2026-07-24T12:23:19Z: o GSI guarda segundos."""
    if "." in iso:
        cabeca, _, cauda = iso.partition(".")
        return cabeca + ("Z" if cauda.endswith("Z") else "")
    return iso


def mais_minutos(iso: str, minutos: int) -> str:
    dt = datetime.strptime(trunca_ms(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (dt + timedelta(minutes=minutos)).strftime("%Y-%m-%dT%H:%M:%SZ")
