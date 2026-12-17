# -*- coding: utf-8 -*-
"""O processador entrega o lembrete, grava o rastro no agendamento e abre a
sobreposicao. Cancelado e pulado; bot pausado falha; silencio adia; humano e
cooldown destravam (como o disparo em lote)."""
import os
import unittest
from datetime import date, datetime, time, timezone
from unittest import mock

os.environ.setdefault("CONVERSATION_SESSIONS_TABLE", "t")
os.environ.setdefault("SCHEDULED_REMINDERS_TABLE", "t")
os.environ.setdefault("MESSAGE_EVENTS_TABLE", "t")

from src.functions.reminder import processor as P
from src.services import atendimento

CLINIC = {"clinic_id": "c1", "name": "Essencia", "display_name": "Essência", "timezone": "America/Sao_Paulo",
          "bot_paused": False, "custom_domain": "agendar.x.com.br", "janela_de_silencio": None, "active": True}
REM = {"reminderId": "r1", "appointmentId": "a1", "clinicId": "c1", "phoneNumber": "5511999990001",
       "patientName": "Maria", "pk": "REMINDER#r1", "sk": "SEND_AT#x", "reminderType": "LEMBRETE_SESSAO"}
APPT = {"id": "a1", "clinic_id": "c1", "status": "CONFIRMED", "appointment_date": date(2026, 11, 6),
        "start_time": time(9, 0), "full_name": "Maria Silva", "patient_phone": "5511999990001", "areas": "Axilas"}
MEIO_DIA = datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)  # 12:00 BRT
MADRUGADA = datetime(2026, 11, 6, 4, 0, tzinfo=timezone.utc)  # 01:00 BRT


def deps(appt=APPT, clinic=CLINIC, sessao=None, envio_ok=True):
    db = mock.MagicMock()
    db.execute_query.side_effect = lambda sql, p=None: (
        [clinic] if "FROM scheduler.clinics" in sql else ([appt] if appt else []))
    template = mock.MagicMock(); template.get_and_render.return_value = "Oi Maria!"
    provider = mock.MagicMock()
    provider.send_text.return_value = mock.MagicMock(
        success=envio_ok, provider_message_id="pm", raw_response={}, error=None if envio_ok else "boom")
    return P.Deps(db=db, reminder_service=mock.MagicMock(), template_service=template,
                  tracker=mock.MagicMock(), provider=provider, tabela_sessoes=mock.MagicMock(),
                  abre_lembrete=mock.MagicMock(return_value=True),
                  grava_atendimento=mock.MagicMock(return_value=True),
                  carrega_sessao=lambda c, p: dict(sessao or {}))


def escritas(d):
    return [(" ".join(c.args[0].split()), c.args[1]) for c in d.db.execute_write.call_args_list]


class TestEntrega(unittest.TestCase):
    def test_sucesso_grava_enviado_e_abre_sobreposicao(self):
        d = deps()
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "enviado")
        sql, params = escritas(d)[-1]
        self.assertIn("lembrete_enviado_em = NOW()", sql)
        self.assertEqual(params[0], "ENVIADO")
        d.abre_lembrete.assert_called_once()
        aberto = d.abre_lembrete.call_args[0][3]
        self.assertEqual(aberto["appointment_id"], "a1")
        d.reminder_service.mark_sent.assert_called_once()
        d.grava_atendimento.assert_not_called()
        d.template_service.get_and_render.assert_called_once()
        self.assertEqual(d.template_service.get_and_render.call_args[0][1], "LEMBRETE_SESSAO")

    def test_cancelado_e_descartado_e_limpa_status(self):
        d = deps(appt=dict(APPT, status="CANCELLED"))
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "descartado")
        self.assertIn("lembrete_status = NULL", escritas(d)[0][0])
        d.provider.send_text.assert_not_called()
        d.reminder_service.mark_failed.assert_called_once()

    def test_sessao_apagada_e_descartado(self):
        d = deps(appt=None)
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "descartado")
        d.provider.send_text.assert_not_called()

    def test_bot_pausado_falha_com_motivo(self):
        d = deps(clinic=dict(CLINIC, bot_paused=True))
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "falhou")
        sql, params = escritas(d)[-1]
        self.assertEqual((params[0], params[1]), ("FALHOU", "bot pausado"))
        d.provider.send_text.assert_not_called()

    def test_silencio_adia_e_marca_adiado(self):
        d = deps()
        self.assertEqual(P.entrega(REM, d, MADRUGADA), "adiado")
        d.reminder_service.adia.assert_called_once()
        self.assertEqual(d.reminder_service.adia.call_args[0][2], "2026-11-06T07:59:00Z")  # 04:59 BRT
        self.assertEqual(escritas(d)[-1][1][0], "ADIADO")
        d.provider.send_text.assert_not_called()

    def test_cancelado_de_madrugada_e_descartado_nao_adiado(self):
        d = deps(appt=dict(APPT, status="CANCELLED"))
        self.assertEqual(P.entrega(REM, d, MADRUGADA), "descartado")
        d.reminder_service.adia.assert_not_called()

    def test_humano_destrava_e_envia(self):
        sessao = atendimento.entrega_a_humano({}, por=atendimento.POR_ATENDENTE, agora=int(MEIO_DIA.timestamp()) - 3600)
        d = deps(sessao=sessao)
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "enviado")
        d.grava_atendimento.assert_called_once()
        gravada = d.grava_atendimento.call_args[0][3]
        self.assertEqual(atendimento.estado(gravada, int(MEIO_DIA.timestamp())), atendimento.BOT_ACTIVE)

    def test_cooldown_destrava_e_envia(self):
        sessao = atendimento.entrega_a_humano({}, por=atendimento.POR_ATENDENTE, agora=int(MEIO_DIA.timestamp()) - 25 * 3600)
        d = deps(sessao=sessao)
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "enviado")
        d.grava_atendimento.assert_called_once()

    def test_falha_do_provider(self):
        d = deps(envio_ok=False)
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "falhou")
        d.reminder_service.mark_failed.assert_called_once()
        self.assertEqual(escritas(d)[-1][1][:2], ("FALHOU", "boom"))
        d.abre_lembrete.assert_not_called()


class TestReserva(unittest.TestCase):
    """Duas execucoes ao mesmo tempo leem a mesma fila (10/12/2026: dois
    cliques em 'Lembretes do dia' com 6 s de intervalo, 30 lembretes em
    dobro). So envia quem reservou o item."""

    def test_reserva_antes_de_qualquer_coisa(self):
        d = deps()
        P.entrega(REM, d, MEIO_DIA)
        d.reminder_service.reserva.assert_called_once_with("r1", "REMINDER#r1", "SEND_AT#x")
        # A reserva vem antes de ler o agendamento, de renderizar e de enviar.
        ordem = [c[0] for c in d.reminder_service.mock_calls]
        self.assertEqual(ordem[0], "reserva")

    def test_quem_perde_a_reserva_pula_sem_tocar_em_nada(self):
        d = deps()
        d.reminder_service.reserva.return_value = False
        self.assertEqual(P.entrega(REM, d, MEIO_DIA), "pulado")
        d.provider.send_text.assert_not_called()
        d.template_service.get_and_render.assert_not_called()
        d.reminder_service.mark_sent.assert_not_called()
        d.reminder_service.mark_failed.assert_not_called()
        d.db.execute_write.assert_not_called()
        d.abre_lembrete.assert_not_called()


class TestReservaNoDynamo(unittest.TestCase):
    """`ReminderService.reserva` e condicional no status."""

    def _service(self, falha=None):
        from src.services.reminder_service import ReminderService
        s = ReminderService.__new__(ReminderService)
        s.table = mock.MagicMock()

        class Cond(Exception):
            pass
        s.table.meta.client.exceptions.ConditionalCheckFailedException = Cond
        if falha == "cond":
            s.table.update_item.side_effect = Cond()
        elif falha == "outro":
            s.table.update_item.side_effect = RuntimeError("dynamo fora")
        return s

    def test_pendente_vira_sending_com_condicao(self):
        s = self._service()
        self.assertTrue(s.reserva("r1", "pk", "sk"))
        kw = s.table.update_item.call_args.kwargs
        self.assertEqual(kw["ConditionExpression"], "#s = :pendente")
        self.assertEqual(kw["ExpressionAttributeValues"][":novo"], "SENDING")
        self.assertEqual(kw["ExpressionAttributeValues"][":pendente"], "PENDING")

    def test_ja_tomado_devolve_false(self):
        self.assertFalse(self._service("cond").reserva("r1", "pk", "sk"))

    def test_erro_do_dynamo_nao_libera_o_envio(self):
        self.assertFalse(self._service("outro").reserva("r1", "pk", "sk"))

    def test_adiar_devolve_a_pending(self):
        """O item chega em SENDING; adiado sem voltar a PENDING nunca mais
        entraria na fila (apontado na revisão do PR #296)."""
        s = self._service()
        s.adia("pk", "sk", "2026-11-06T07:59:00Z", "janela_de_silencio")
        kw = s.table.update_item.call_args.kwargs
        self.assertIn("#s = :pendente", kw["UpdateExpression"])
        self.assertIn("REMOVE claimedAt", kw["UpdateExpression"])
        self.assertEqual(kw["ExpressionAttributeValues"][":pendente"], "PENDING")
        self.assertEqual(kw["ExpressionAttributeValues"][":s"], "2026-11-06T07:59:00Z")

    def test_preso_em_sending_ha_mais_de_10_min_volta_a_fila(self):
        s = self._service()
        s.table.query.return_value = {"Items": [
            {"pk": "p1", "sk": "s1", "reminderId": "velho", "claimedAt": "2026-12-10T15:00:00Z"},
            {"pk": "p2", "sk": "s2", "reminderId": "recente", "claimedAt": "2026-12-10T15:25:00Z"},
            {"pk": "p3", "sk": "s3", "reminderId": "sem_data"},
        ]}
        self.assertEqual(s.devolve_presos("2026-12-10T15:29:00Z"), 2)
        self.assertEqual(s.table.query.call_args.kwargs["IndexName"], "status-sendAt-index")
        devolvidos = [c.kwargs["Key"]["pk"] for c in s.table.update_item.call_args_list]
        self.assertEqual(devolvidos, ["p1", "p3"])
        kw = s.table.update_item.call_args_list[0].kwargs
        self.assertEqual(kw["ConditionExpression"], "#s = :sending")
        self.assertEqual(kw["ExpressionAttributeValues"][":pendente"], "PENDING")

    def test_devolver_presos_nao_derruba_o_processamento(self):
        s = self._service()
        s.table.query.side_effect = RuntimeError("dynamo fora")
        self.assertEqual(s.devolve_presos("2026-12-10T15:29:00Z"), 0)


class TestHandler(unittest.TestCase):
    def test_conta_por_resultado_e_erro_vira_falhou(self):
        rs = mock.MagicMock()
        rs.get_pending_reminders.return_value = [dict(REM), dict(REM, reminderId="r2"), dict(REM, reminderId="r3")]
        resultados = iter(["enviado", RuntimeError("boom"), "pulado"])

        def entrega(r, d, agora):
            x = next(resultados)
            if isinstance(x, Exception):
                raise x
            return x

        with mock.patch.object(P, "ReminderService", return_value=rs), \
             mock.patch.object(P, "PostgresService"), mock.patch.object(P, "TemplateService"), \
             mock.patch.object(P, "MessageTracker"), mock.patch.object(P, "get_provider"), \
             mock.patch("boto3.resource"), mock.patch.object(P, "entrega", side_effect=entrega):
            r = P.handler({}, None)
        self.assertEqual((r["processed"], r["enviado"], r["falhou"], r["pulado"]), (3, 1, 1, 1))
        rs.mark_failed.assert_called_once()
        # Antes de ler a fila, devolve os presos em SENDING.
        self.assertEqual(rs.mock_calls[0][0], "devolve_presos")


if __name__ == "__main__":
    unittest.main()
