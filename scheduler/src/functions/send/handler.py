import json
import os
import uuid
import logging
from datetime import datetime, date

import boto3

from src.utils.http import parse_body, http_response, require_api_key
from src.services.db.postgres import PostgresService
from src.services.message_tracker import MessageTracker
from src.providers.whatsapp_provider import get_provider
from src.services import silencio
from src.services.envio_com_campanha import depois_do_envio, marca_last_message_at
from src.services.porta_do_disparo import MOTIVOS_QUE_O_DISPARO_DESTRAVA, motivo_para_nao_iniciar

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _tabela_de_sessoes():
    return boto3.resource("dynamodb").Table(
        os.environ.get("CONVERSATION_SESSIONS_TABLE", "")
    )


def _sessao(clinic_id, phone):
    """A sessao como esta, ou vazia. Nunca levanta."""
    try:
        item = _tabela_de_sessoes().get_item(
            Key={"pk": f"CLINIC#{clinic_id}", "sk": f"PHONE#{phone}"}
        ).get("Item") or {}
        return dict(item.get("session") or {})
    except Exception as e:
        logger.error(f"[Send] Falha ao ler sessao de {phone}: {e}")
        return {}


def _agora():
    """Epoch UTC. Funcao para o teste fixar o relogio."""
    import time
    return int(time.time())


# A porta (motivos que recusam e os que destravam) mora em porta_do_disparo,
# compartilhada com o lembrete de sessao (PRD 027). O alias privado fica para
# os testes que fazem patch pelo nome antigo.
_motivo_para_nao_iniciar = motivo_para_nao_iniciar


def handler(event, context):
    """
    Handler para envio de mensagens WhatsApp.

    POST /send
    Body esperado:
    {
        "clinicId": "laser-beauty-sp-abc123",
        "phone": "5511999999999",
        "type": "text" | "buttons" | "list",
        "content": "Texto da mensagem",
        "buttons": [                         (obrigatorio se type=buttons)
            {"id": "btn_1", "label": "Opcao 1"},
            {"id": "btn_2", "label": "Opcao 2"}
        ],
        "sections": [                        (obrigatorio se type=list)
            {"title": "Secao", "rows": [{"id": "r1", "title": "Item 1"}]}
        ],
        "buttonText": "Selecione",           (opcional, para type=list)
        "conversationId": "conv-uuid",       (opcional)
        "metadata": {}                       (opcional)
    }
    """
    try:
        logger.info(f"Requisicao recebida para envio de mensagem")

        # 1. Validar API key
        api_key, error_response = require_api_key(event)
        if error_response:
            return error_response

        # 2. Parse body
        body = parse_body(event)
        if not body:
            return http_response(400, {
                "status": "ERROR",
                "message": "Corpo da requisição vazio ou inválido"
            })

        # 3. Validar campos obrigatorios
        clinic_id = body.get("clinicId")
        phone = body.get("phone")
        msg_type = body.get("type", "text")
        content = body.get("content", "")

        if not clinic_id or not phone:
            return http_response(400, {
                "status": "ERROR",
                "message": "Campos obrigatorios: clinicId, phone"
            })

        if not content and msg_type == "text":
            return http_response(400, {
                "status": "ERROR",
                "message": "Campo 'content' e obrigatorio para type=text"
            })

        if msg_type == "buttons" and not body.get("buttons"):
            return http_response(400, {
                "status": "ERROR",
                "message": "Campo 'buttons' e obrigatorio para type=buttons"
            })

        if msg_type == "list" and not body.get("sections"):
            return http_response(400, {
                "status": "ERROR",
                "message": "Campo 'sections' e obrigatorio para type=list"
            })

        # Campanha de reagendamento: campo OPCIONAL. Ausente - que e o caso de
        # toda mensagem manual da atendente - nada muda neste handler.
        campanha_pedida = body.get("campanha")
        if campanha_pedida is not None:
            if not isinstance(campanha_pedida, dict) or not campanha_pedida.get("datas"):
                return http_response(400, {
                    "status": "ERROR",
                    "message": "campanha requer 'datas' com pelo menos uma data",
                })

        # 4. Buscar clinica no RDS
        db = PostgresService()
        clinics = db.execute_query(
            "SELECT * FROM scheduler.clinics WHERE clinic_id = %s AND active = TRUE",
            (clinic_id,)
        )

        if not clinics:
            return http_response(404, {
                "status": "ERROR",
                "message": f"Clinica '{clinic_id}' não encontrada"
            })

        clinic = clinics[0]

        # Com campanha o BOT vai conduzir a conversa a partir deste disparo.
        # O operador decidiu isso na tela, entao a politica da clinica nao
        # entra; so o estado da conversa pode barrar. Sem campanha e a
        # atendente mandando mensagem a mao - nada barra.
        destrava = None
        if campanha_pedida is not None:
            # PRD 039 (depois do PRD 057 passou a valer aqui tambem): contato
            # silenciado nao recebe disparo, nem o que destrava humano/cooldown.
            # Antes so o lembrete e a fila de saida conferiam; a campanha do
            # painel passava direto.
            if silencio.esta_silenciado(clinic_id, phone, db):
                logger.info(f"[Send] Campanha para {phone} recusada: silenciado")
                return http_response(409, {
                    "status": "ERROR",
                    "message": "o contato esta silenciado (silenciado)",
                    "motivo": "silenciado",
                })
            sessao = _sessao(clinic_id, phone)
            agora = _agora()
            motivo = _motivo_para_nao_iniciar(clinic, sessao, agora)
            if motivo in MOTIVOS_QUE_O_DISPARO_DESTRAVA:
                # Libera DEPOIS de a mensagem sair, junto com a campanha: uma
                # falha de envio nao pode deixar a conversa solta do atendente.
                destrava = motivo
            elif motivo:
                logger.info(f"[Send] Campanha para {phone} recusada: {motivo}")
                return http_response(409, {
                    "status": "ERROR",
                    "message": f"o bot nao pode iniciar esta conversa agora ({motivo})",
                    "motivo": motivo,
                })

        # 5. Instanciar provider
        provider = get_provider(clinic)

        # 6. Gerar message_id e track QUEUED
        message_id = str(uuid.uuid4())
        conversation_id = body.get("conversationId", str(uuid.uuid4()))
        tracker = MessageTracker()

        tracker.track_outbound(
            clinic_id=clinic_id,
            phone=phone,
            message_id=message_id,
            conversation_id=conversation_id,
            message_type=msg_type.upper(),
            content=content,
            status="QUEUED",
            metadata=body.get("metadata"),
        )

        logger.info(f"Mensagem {message_id} enfileirada para {phone} (clinica={clinic_id})")

        # 7. Enviar via provider
        if msg_type == "buttons":
            response = provider.send_buttons(phone, content, body["buttons"])
        elif msg_type == "list":
            button_text = body.get("buttonText", "Selecione")
            response = provider.send_list(phone, content, button_text, body["sections"])
        else:
            response = provider.send_text(phone, content)

        # 8. Track resultado
        if response.success:
            tracker.track_outbound(
                clinic_id=clinic_id,
                phone=phone,
                message_id=message_id,
                conversation_id=conversation_id,
                message_type=msg_type.upper(),
                content=content,
                status="SENT",
                provider_message_id=response.provider_message_id,
                provider_response=response.raw_response,
            )

            # O que vem depois do envio (last_message_at, destrava, campanha)
            # mora em envio_com_campanha: o processador de disparos (PRD 071)
            # faz o mesmo, e duas copias divergiriam caladas.
            campanha_aberta = None
            if destrava or campanha_pedida is not None:
                aberta = depois_do_envio(
                    db, _tabela_de_sessoes(), clinic_id, phone, sessao, destrava,
                    (campanha_pedida or {}).get("datas"),
                    dias=(campanha_pedida or {}).get("dias"),
                )
                # A resposta diz se abriu (True/False), como sempre; sem
                # campanha pedida nao ganha o campo.
                if campanha_pedida is not None:
                    campanha_aberta = bool(aberta)
            else:
                marca_last_message_at(db, clinic_id, phone)

            logger.info(f"Mensagem {message_id} enviada com sucesso. Provider ID: {response.provider_message_id}")

            corpo = {
                "status": "SUCCESS",
                "message": "Mensagem enviada com sucesso",
                "messageId": message_id,
                "providerMessageId": response.provider_message_id,
                "messageStatus": "SENT",
            }
            if campanha_aberta is not None:
                corpo["campanhaAberta"] = campanha_aberta
            return http_response(200, corpo)
        else:
            tracker.track_outbound(
                clinic_id=clinic_id,
                phone=phone,
                message_id=message_id,
                conversation_id=conversation_id,
                message_type=msg_type.upper(),
                content=content,
                status="FAILED",
                provider_response=response.raw_response,
                metadata={"error": response.error},
            )

            logger.error(f"Falha ao enviar mensagem {message_id}: {response.error}")

            return http_response(502, {
                "status": "ERROR",
                "message": "Falha ao enviar mensagem via provider",
                "messageId": message_id,
                "messageStatus": "FAILED",
                "error": response.error,
            })

    except Exception as e:
        error_msg = str(e)
        logger.error(f"Erro ao enviar mensagem: {error_msg}")
        return http_response(500, {
            "status": "ERROR",
            "message": "Erro interno no servidor",
            "error": error_msg,
        })
