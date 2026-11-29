# -*- coding: utf-8 -*-
"""O que acontece DEPOIS de uma mensagem de disparo sair (PRD 071).

Era um bloco dentro do handler do `/send`: marca `last_message_at`, destrava
a conversa que estava com pessoa ou em cooldown e abre a campanha de
reagendamento na sessão. O processador de disparos faz exatamente o mesmo, e
duas cópias divergiriam caladas - então o bloco virou este módulo e os dois
chamam a mesma função.

A ordem continua regra: isto só roda com a mensagem já aceita pelo provedor.
Invertida, uma falha de entrega deixaria o bot esperando resposta de algo que
ninguém recebeu. Nada aqui levanta: a mensagem já saiu, e o que falhar é
logado e devolvido para quem chama reportar.
"""
import logging
from typing import Dict, List, Optional

from src.services import atendimento
from src.services.campanha import DURACAO_PADRAO_DIAS, abre
from src.services.session_store import abre_campanha, grava_atendimento

logger = logging.getLogger(__name__)


def marca_last_message_at(db, clinic_id: str, phone: str) -> None:
    """`patients.last_message_at = NOW()` em todas as formas do numero.

    execute_write, nao execute_query: query chama fetchall e nunca commita, e
    foi assim que a coluna ficou NULL para todo mundo durante meses.
    """
    try:
        from src.utils.phone import formas_do_numero
        db.execute_write(
            """UPDATE scheduler.patients
               SET last_message_at = NOW(), updated_at = NOW()
               WHERE clinic_id = %s AND phone = ANY(%s) AND deleted_at IS NULL""",
            (clinic_id, formas_do_numero(phone)),
        )
    except Exception as e:
        logger.warning(f"[EnvioComCampanha] Falha ao atualizar last_message_at para {phone}: {e}")


def depois_do_envio(db, tabela_sessoes, clinic_id: str, phone: str, sessao: Dict,
                    destrava: Optional[str], datas: Optional[List[str]],
                    dias: Optional[int] = None, origem: str = "Send") -> Optional[Dict]:
    """last_message_at, destrava e abre a campanha. Devolve a campanha aberta,
    None se nao havia campanha a abrir, e False se havia e nao abriu.

    `destrava` e o motivo da porta que o disparo destrava (atendimento_humano
    ou cooldown), ou None. `datas` vazio ou None = disparo sem bot.
    """
    marca_last_message_at(db, clinic_id, phone)

    if destrava:
        # A mesma rotina do "Retomar bot" do painel: limpa o bloco de
        # atendimento e marca a conversa como elegivel, para valer em
        # qualquer politica.
        atendimento.retoma_pelo_painel(sessao)
        sessao["bot_enabled"] = True
        if grava_atendimento(tabela_sessoes, clinic_id, phone, sessao, extras={"bot_enabled": True}):
            logger.info(f"[{origem}] Conversa de {phone} destravada ({destrava}) pelo disparo com bot")
        else:
            logger.error(f"[{origem}] Mensagem enviada para {phone} mas NAO destravou ({destrava}); "
                         f"o bot nao respondera ate a pausa vencer")

    if not datas:
        return None
    campanha = abre(list(datas), dias=int(dias or DURACAO_PADRAO_DIAS))
    if abre_campanha(tabela_sessoes, clinic_id, phone, campanha):
        return campanha
    # Nao derruba o envio - a mensagem ja saiu. Mas quem chama precisa saber:
    # a paciente recebeu as datas e o bot NAO vai responder.
    logger.error(f"[{origem}] Mensagem enviada para {phone} mas a campanha nao abriu; "
                 f"o bot nao respondera esta conversa")
    return False
