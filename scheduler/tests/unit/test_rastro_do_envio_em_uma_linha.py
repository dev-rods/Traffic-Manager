# -*- coding: utf-8 -*-
"""Uma mensagem enviada deixa UMA linha no MessageEvents, com o metadata inteiro.

O `/send` gravava QUEUED com `metadata` (patient_id, template) e depois SENT
sem metadata. A chave levava o instante de cada gravacao: no mesmo segundo o
SENT apagava o QUEUED e o metadata ia junto; em segundos diferentes ficavam
duas linhas. Foi assim que a contagem do disparo da Essencia de 27/11/2026
pareceu 174 quando eram 297.

A tabela aqui e falsa mas tem a forma do DynamoDB: `put_item` substitui o item
de mesma chave. O teste le o que FICOU gravado.
"""
import json
import os
import unittest
from unittest import mock

os.environ.setdefault("MESSAGE_EVENTS_TABLE", "test-events")
os.environ.setdefault("CONVERSATION_SESSIONS_TABLE", "test-sessions")

from src.services import message_tracker as mt
from src.services.message_tracker import MessageTracker

CLINIC = "clinica-teste"
FONE = "5511999990000"
T0 = 1_795_000_000  # 2026-11-18 11:06:40 UTC


class TabelaFalsa:
    def __init__(self):
        self.itens = {}

    def put_item(self, Item):
        self.itens[(Item["pk"], Item["sk"])] = Item

    def unica(self):
        (item,) = self.itens.values()
        return item


def tracker(tabela):
    t = MessageTracker.__new__(MessageTracker)
    t.table = tabela
    return t


def grava(t, status, msg_id="m1", **extras):
    return t.track_outbound(
        clinic_id=CLINIC, phone=FONE, message_id=msg_id, conversation_id="c",
        message_type="TEXT", content="Oi", status=status, **extras,
    )


class TestUmaLinhaPorMensagem(unittest.TestCase):
    def setUp(self):
        self.tabela = TabelaFalsa()
        self.t = tracker(self.tabela)

    def test_sent_no_mesmo_segundo_preserva_o_metadata_do_queued(self):
        with mock.patch.object(mt.time, "time", return_value=T0):
            grava(self.t, "QUEUED", metadata={"patient_id": "p1", "template": "livre"})
            grava(self.t, "SENT", provider_message_id="3EB0")

        item = self.tabela.unica()
        self.assertEqual(item["status"], "SENT")
        self.assertEqual(item["providerMessageId"], "3EB0")
        self.assertEqual(item["metadata"], {"patient_id": "p1", "template": "livre"})

    def test_sent_em_outro_segundo_fica_na_linha_do_queued(self):
        with mock.patch.object(mt.time, "time", return_value=T0):
            grava(self.t, "QUEUED", metadata={"patient_id": "p1"})
        with mock.patch.object(mt.time, "time", return_value=T0 + 3):
            grava(self.t, "SENT", provider_message_id="3EB0")

        item = self.tabela.unica()
        self.assertTrue(item["sk"].startswith("MSG#2026-11-18T11:06:40Z#"), item["sk"])
        self.assertEqual(item["createdAt"], "2026-11-18T11:06:40Z")
        self.assertEqual(item["updatedAt"], "2026-11-18T11:06:43Z")
        # O GSI por status continua achando o envio pelo instante em que SAIU.
        self.assertEqual(item["statusTimestamp"], "SENT#2026-11-18T11:06:43Z")
        self.assertEqual(item["metadata"], {"patient_id": "p1"})

    def test_failed_soma_o_erro_ao_metadata_que_ja_havia(self):
        grava(self.t, "QUEUED", metadata={"patient_id": "p1", "template": "livre"})
        grava(self.t, "FAILED", metadata={"error": "z-api 500"})

        item = self.tabela.unica()
        self.assertEqual(item["status"], "FAILED")
        self.assertEqual(item["metadata"],
                         {"patient_id": "p1", "template": "livre", "error": "z-api 500"})

    def test_metadata_novo_vence_o_antigo_na_mesma_chave(self):
        grava(self.t, "QUEUED", metadata={"origem": "SITE_OTP"})
        grava(self.t, "SENT", metadata={"origem": "SITE_OTP", "kind": "x"})
        self.assertEqual(self.tabela.unica()["metadata"], {"origem": "SITE_OTP", "kind": "x"})

    def test_duas_mensagens_nao_se_misturam(self):
        grava(self.t, "QUEUED", msg_id="a", metadata={"patient_id": "pa"})
        grava(self.t, "QUEUED", msg_id="b", metadata={"patient_id": "pb"})
        grava(self.t, "SENT", msg_id="b")
        grava(self.t, "SENT", msg_id="a")

        por_id = {i["messageId"]: i for i in self.tabela.itens.values()}
        self.assertEqual(set(por_id), {"a", "b"})
        self.assertEqual(por_id["a"]["metadata"], {"patient_id": "pa"})
        self.assertEqual(por_id["b"]["metadata"], {"patient_id": "pb"})

    def test_depois_do_sent_a_memoria_esvazia(self):
        grava(self.t, "QUEUED", metadata={"patient_id": "p1"})
        grava(self.t, "SENT")
        self.assertEqual(self.t._em_curso, {})

    def test_tracker_sem_memoria_grava_como_antes(self):
        """Outro tracker (ou um SENT sem QUEUED) nao conhece a linha anterior
        e grava a sua: o comportamento de sempre, sem levantar."""
        with mock.patch.object(mt.time, "time", return_value=T0):
            grava(self.t, "QUEUED", metadata={"patient_id": "p1"})
            outro = tracker(self.tabela)
            grava(outro, "SENT", provider_message_id="3EB0")
        self.assertEqual(len(self.tabela.itens), 1)  # mesmo segundo: a chave coincide
        item = self.tabela.unica()
        self.assertEqual(item["status"], "SENT")
        self.assertNotIn("metadata", item)


class TestPeloSend(unittest.TestCase):
    """O handler de verdade, com o tracker de verdade sobre a tabela falsa."""

    def test_disparo_do_painel_fica_com_patient_id_e_template(self):
        from src.functions.send import handler as modulo

        tabela = TabelaFalsa()
        envio = mock.MagicMock(success=True, provider_message_id="3EB0", raw_response={})
        provider = mock.MagicMock()
        provider.send_text.return_value = envio
        db = mock.MagicMock()
        db.execute_query.return_value = [{"clinic_id": CLINIC, "name": "Teste"}]
        evento = {"headers": {"x-api-key": "k"}, "body": json.dumps({
            "clinicId": CLINIC, "phone": FONE, "type": "text", "content": "Datas abertas!",
            "metadata": {"patient_id": "p1", "template": "livre"},
        })}

        with mock.patch.object(modulo, "require_api_key", return_value=("k", None)), \
             mock.patch.object(modulo, "PostgresService", return_value=db), \
             mock.patch.object(modulo, "get_provider", return_value=provider), \
             mock.patch.object(modulo, "MessageTracker", side_effect=lambda: tracker(tabela)), \
             mock.patch.object(mt.time, "time", return_value=T0):
            resposta = modulo.handler(evento, None)

        self.assertEqual(resposta["statusCode"], 200)
        item = tabela.unica()
        self.assertEqual(item["status"], "SENT")
        self.assertEqual(item["providerMessageId"], "3EB0")
        self.assertEqual(item["metadata"], {"patient_id": "p1", "template": "livre"})


if __name__ == "__main__":
    unittest.main()
