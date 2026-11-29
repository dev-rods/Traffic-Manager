import os
import time
import uuid
import logging
from typing import Any, Dict, List, Optional

import boto3
from boto3.dynamodb.conditions import Key

from src.providers.whatsapp_provider import IncomingMessage
from src.services import retencao

logger = logging.getLogger(__name__)


class MessageTracker:

    def __init__(self):
        dynamodb = boto3.resource("dynamodb")
        self.table = dynamodb.Table(os.environ["MESSAGE_EVENTS_TABLE"])
        self._em_curso: Dict[str, Dict[str, Any]] = {}

    def _item_em_curso(self, message_id: str) -> Optional[Dict[str, Any]]:
        """O item QUEUED desta mensagem, se foi este tracker que o gravou.

        A memoria e por instancia e dura so a execucao: QUEUED e SENT de uma
        mesma mensagem saem sempre do mesmo tracker (send, agent_runner,
        reminder, envio_do_sistema). `getattr` porque os testes constroem o
        tracker com `__new__` e so lhe dao a tabela.
        """
        return getattr(self, "_em_curso", {}).get(message_id)

    def track_outbound(
        self,
        clinic_id: str,
        phone: str,
        message_id: str,
        conversation_id: str,
        message_type: str,
        content: str,
        status: str,
        provider: str = "zapi",
        provider_message_id: str = "",
        provider_response: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = int(time.time())
        timestamp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))

        # Uma mensagem, uma linha. O SENT (ou FAILED) grava POR CIMA do QUEUED,
        # na mesma chave e com o mesmo metadata. Antes cada status ganhava a
        # chave do proprio instante: no mesmo segundo o SENT, que vinha sem
        # metadata, apagava o QUEUED e com ele o patient_id e o template do
        # disparo (o que escondeu 123 envios da Essencia em 27/11/2026); em
        # segundos diferentes sobravam duas linhas e a metrica contava dois.
        anterior = self._item_em_curso(message_id)
        if anterior:
            sk, created_at = anterior["sk"], anterior["createdAt"]
            metadata = {**anterior.get("metadata", {}), **(metadata or {})}
        else:
            sk, created_at = f"MSG#{timestamp_iso}#{message_id}", timestamp_iso

        item = {
            "pk": f"CLINIC#{clinic_id}#PHONE#{phone}",
            "sk": sk,
            "clinicId": clinic_id,
            "phone": phone,
            "messageId": message_id,
            "conversationId": conversation_id,
            "direction": "OUTBOUND",
            "messageType": message_type,
            "content": content,
            "status": status,
            "statusTimestamp": f"{status}#{timestamp_iso}",
            "provider": provider,
            "providerMessageId": provider_message_id,
            "createdAt": created_at,
            "updatedAt": timestamp_iso,
            "ttl": retencao.ttl_do_evento(now),
        }

        if provider_response:
            item["providerResponse"] = _sanitize_for_dynamo(provider_response)

        if metadata:
            item["metadata"] = _sanitize_for_dynamo(metadata)

        if status == "QUEUED":
            self.__dict__.setdefault("_em_curso", {})[message_id] = item
        elif anterior:
            self._em_curso.pop(message_id, None)

        try:
            self.table.put_item(Item=item)
            logger.info(
                f"[MessageTracker] Tracked OUTBOUND {status} | clinic={clinic_id} phone={phone} msgId={message_id}"
            )
        except Exception as e:
            logger.error(f"[MessageTracker] Erro ao rastrear outbound: {e}")

        return item

    def aplica_edicao(self, clinic_id: str, phone: str, message_id: str, content: str) -> bool:
        """A pessoa editou uma mensagem: o evento original passa a ter o texto
        novo, guardando o anterior. É o que o painel mostra - e o que uma
        investigação lê. Devolve False se o original não está na tabela.

        O sk leva o instante do recebimento, que a edição não traz, então a
        busca é pela partição filtrando por messageId."""
        pk = f"CLINIC#{clinic_id}#PHONE#{phone}"
        try:
            resposta = self.table.query(
                KeyConditionExpression=Key("pk").eq(pk),
                FilterExpression="messageId = :m AND direction = :d",
                ExpressionAttributeValues={":m": message_id, ":d": "INBOUND"},
            )
            itens = resposta.get("Items") or []
            if not itens:
                logger.warning(f"[MessageTracker] Edição de {message_id} sem original para {phone}")
                return False
            agora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            original = itens[0]
            self.table.update_item(
                Key={"pk": original["pk"], "sk": original["sk"]},
                UpdateExpression=(
                    "SET content = :c, conteudoAnterior = if_not_exists(conteudoAnterior, :a), "
                    "editadoEm = :t, updatedAt = :t"
                ),
                ExpressionAttributeValues={
                    ":c": content, ":a": original.get("content", ""), ":t": agora,
                },
            )
            logger.info(f"[MessageTracker] Edição aplicada | phone={phone} msgId={message_id}")
            return True
        except Exception as e:
            logger.error(f"[MessageTracker] Falha ao aplicar edição de {message_id}: {e}")
            return False

    def track_inbound(
        self,
        clinic_id: str,
        phone: str,
        message_id: str,
        conversation_id: str,
        incoming_message: IncomingMessage,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = int(time.time())
        timestamp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))

        item = {
            "pk": f"CLINIC#{clinic_id}#PHONE#{phone}",
            "sk": f"MSG#{timestamp_iso}#{message_id}",
            "clinicId": clinic_id,
            "phone": phone,
            "messageId": message_id,
            "conversationId": conversation_id,
            "direction": "INBOUND",
            "messageType": incoming_message.message_type,
            "content": incoming_message.content,
            "status": "RECEIVED",
            "statusTimestamp": f"RECEIVED#{timestamp_iso}",
            "senderName": incoming_message.sender_name,
            "createdAt": timestamp_iso,
            "updatedAt": timestamp_iso,
            "ttl": retencao.ttl_do_evento(now),
        }

        if incoming_message.button_id:
            item["buttonId"] = incoming_message.button_id
        if incoming_message.button_text:
            item["buttonText"] = incoming_message.button_text
        if incoming_message.reference_message_id:
            item["referenceMessageId"] = incoming_message.reference_message_id

        if metadata:
            item["metadata"] = _sanitize_for_dynamo(metadata)

        try:
            self.table.put_item(Item=item)
            logger.info(
                f"[MessageTracker] Tracked INBOUND | clinic={clinic_id} phone={phone} msgId={message_id}"
            )
        except Exception as e:
            logger.error(f"[MessageTracker] Erro ao rastrear inbound: {e}")

        return item

    def update_status(
        self,
        clinic_id: str,
        phone: str,
        message_id: str,
        new_status: str,
        timestamp: int = 0,
        raw_payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = int(time.time())
        event_time = timestamp if timestamp else now
        # z-api sends momment in milliseconds — convert to seconds if too large
        if event_time > 9999999999:
            event_time = event_time // 1000
        timestamp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(event_time))

        item = {
            "pk": f"CLINIC#{clinic_id}#PHONE#{phone}",
            "sk": f"STATUS#{timestamp_iso}#{message_id}#{new_status}",
            "clinicId": clinic_id,
            "phone": phone,
            "messageId": message_id,
            "direction": "STATUS_UPDATE",
            "status": new_status,
            "statusTimestamp": f"{new_status}#{timestamp_iso}",
            "content": "",
            "createdAt": timestamp_iso,
            "updatedAt": timestamp_iso,
            "ttl": retencao.ttl_do_evento(event_time),
        }

        if raw_payload:
            item["rawPayload"] = _sanitize_for_dynamo(raw_payload)

        try:
            self.table.put_item(Item=item)
            logger.info(
                f"[MessageTracker] Status update {new_status} | clinic={clinic_id} phone={phone} msgId={message_id}"
            )
        except Exception as e:
            logger.error(f"[MessageTracker] Erro ao atualizar status: {e}")

        return item

    def get_conversation_messages(
        self, clinic_id: str, phone: str, limit: int = 50, desde: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Os ultimos `limit` eventos da conversa, do mais antigo ao mais novo.

        `desde` (epoch): so mensagens a partir desse instante, na CHAVE e nao
        em filtro - o Limit do DynamoDB e aplicado antes do filtro, e um filtro
        devolveria menos do que `limit`. O `sk` das mensagens e `MSG#<iso>#...`,
        entao o corte por prefixo e exato; os itens STATUS# ficam de fora, e
        nao fazem falta a quem quer o texto da conversa (PRD 022).

        A chave fica em MSG# SEMPRE, com ou sem `desde`. "STATUS#" ordena
        depois de "MSG#", entao a leitura descendente dos ultimos N itens
        devolvia so status de entrega em qualquer conversa com N ou mais deles
        (658 em prod em 23/11/2026): a retomada pelo painel lia 20 itens sem
        texto e concluia "nada pendente", e o bot nao respondia a pergunta em
        aberto. Visto no teste em dev com o numero do Andre.
        """
        try:
            # Descendente e depois invertido: com Limit, ascendente devolveria o
            # COMEÇO da conversa. 39% das conversas passam de 20 eventos, então o
            # agente relia disparos de campanha antigos em vez do que a pessoa
            # acabou de perguntar. O retorno segue cronológico, do mais antigo
            # para o mais recente, que é como quem lê espera.
            inicio = f"MSG#{retencao.iso(desde)}" if desde is not None else "MSG#"
            condicao = Key("pk").eq(f"CLINIC#{clinic_id}#PHONE#{phone}") & Key("sk").between(inicio, "MSG#~")
            response = self.table.query(
                KeyConditionExpression=condicao,
                ScanIndexForward=False,
                Limit=limit,
            )
            return list(reversed(response.get("Items", [])))
        except Exception as e:
            logger.error(f"[MessageTracker] Erro ao buscar mensagens: {e}")
            return []


def _sanitize_for_dynamo(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _sanitize_for_dynamo(v) for k, v in data.items() if v is not None and v != ""}
    elif isinstance(data, list):
        return [_sanitize_for_dynamo(item) for item in data]
    elif isinstance(data, float):
        from decimal import Decimal
        return Decimal(str(data))
    return data
