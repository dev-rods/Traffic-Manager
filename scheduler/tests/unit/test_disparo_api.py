# -*- coding: utf-8 -*-
"""As rotas do disparo (PRD 071): roteamento, permissão, 400 e CSV.

O serviço é dublado; o que se prova aqui é a casca: cada rota chama o que
deve, leitura pede `pacientes.ler` e escrita `pacientes.escrever`, erro do
serviço vira 400, criar e retomar acordam o processador.
"""
import json
import os
import unittest
from unittest import mock

os.environ.setdefault("MESSAGE_EVENTS_TABLE", "test-events")
os.environ.setdefault("CONVERSATION_SESSIONS_TABLE", "test-sessions")

from src.functions.disparo import api
from src.services.disparo_da_agenda import DisparoInvalido

CLINIC = {"clinic_id": "c1", "name": "X", "active": True}
DISPARO = {"id": "d1", "status": "ENVIANDO", "destinatarios": [
    {"nome": "Ana", "phone": "5511999990000", "status": "ENVIADO", "motivo": None, "entrega": "LIDA", "enviado_em": "t"}]}


class Identidade:
    def __init__(self, permissoes=("pacientes.ler", "pacientes.escrever")):
        self.permissoes = set(permissoes)
        self.nome, self.user_id, self.chave_mestra = "Recepção", "u1", False


def chama(metodo, recurso, corpo=None, query=None, path=None, permissoes=None, servico=None):
    evento = {"httpMethod": metodo, "resource": recurso, "path": recurso,
              "pathParameters": {"clinicId": "c1", **(path or {})},
              "queryStringParameters": query or {}, "body": json.dumps(corpo) if corpo is not None else None,
              "headers": {}}
    ident = Identidade(permissoes) if permissoes is not None else Identidade()

    def acesso(event, permissao):
        from src.utils.http import http_response
        if permissao in ident.permissoes:
            return ident, None
        return None, http_response(403, {"status": "ERROR"})

    db = mock.MagicMock()
    db.execute_query.return_value = [CLINIC]
    with mock.patch.object(api, "require_acesso", side_effect=acesso), \
         mock.patch.object(api, "PostgresService", return_value=db), \
         mock.patch.object(api, "_acorda_processador") as acorda, \
         mock.patch.object(api, "disparo", servico or mock.MagicMock(DisparoInvalido=DisparoInvalido, ACOES=("pausar", "retomar", "cancelar"))) as s:
        resposta = api.handler(evento, None)
    return resposta, s, acorda


class TestRotas(unittest.TestCase):
    def test_elegiveis_passa_os_criterios(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.previa.return_value = {"aptas": [], "excluidas": {}, "totais": {}}
        resposta, s, _ = chama("GET", "/clinics/{clinicId}/disparos/elegiveis",
                               query={"dias_sem_mensagem": "14", "incluir_com_sessao_futura": "1"}, servico=s)
        self.assertEqual(resposta["statusCode"], 200)
        s.Criterios.de.assert_called_once_with({"dias_sem_mensagem": "14", "incluir_com_sessao_futura": "1"})
        s.previa.assert_called_once()

    def test_buscar(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.buscar.return_value = []
        resposta, s, _ = chama("GET", "/clinics/{clinicId}/disparos/buscar", query={"q": "Ana"}, servico=s)
        self.assertEqual(resposta["statusCode"], 200)
        self.assertEqual(s.buscar.call_args[0][2], "Ana")

    def test_criar_acorda_o_processador_e_devolve_201(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.cria.return_value = {"id": "d1"}
        corpo = {"texto": "Oi {nome}", "datas": ["2026-12-08"], "botConduz": True,
                 "criterios": {"dias_sem_mensagem": 7}, "destinatarios": [{"patientId": "p1", "origem": "filtro"}]}
        resposta, s, acorda = chama("POST", "/clinics/{clinicId}/disparos", corpo=corpo, servico=s)
        self.assertEqual(resposta["statusCode"], 201)
        self.assertEqual(s.cria.call_args[0][2], "Recepção")  # criado_por
        self.assertEqual(s.cria.call_args[0][3], "Oi {nome}")
        acorda.assert_called_once()

    def test_erro_do_servico_e_400(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.cria.side_effect = DisparoInvalido("nenhum destinatário")
        resposta, _, acorda = chama("POST", "/clinics/{clinicId}/disparos", corpo={"texto": "x", "destinatarios": []}, servico=s)
        self.assertEqual(resposta["statusCode"], 400)
        self.assertIn("nenhum destinatário", json.loads(resposta["body"])["message"])
        acorda.assert_not_called()

    def test_lista_e_detalhe(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.lista.return_value = [dict(DISPARO)]
        s.detalhe.return_value = dict(DISPARO)
        resposta, _, _ = chama("GET", "/clinics/{clinicId}/disparos", servico=s)
        self.assertEqual(len(json.loads(resposta["body"])["disparos"]), 1)
        resposta, _, _ = chama("GET", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"}, servico=s)
        self.assertEqual(json.loads(resposta["body"])["disparo"]["id"], "d1")
        s.detalhe.return_value = None
        resposta, _, _ = chama("GET", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d9"}, servico=s)
        self.assertEqual(resposta["statusCode"], 404)

    def test_csv(self):
        from src.services import disparo_da_agenda as real
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido, como_csv=real.como_csv)
        s.detalhe.return_value = dict(DISPARO)
        resposta, _, _ = chama("GET", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"},
                               query={"formato": "csv"}, servico=s)
        self.assertEqual(resposta["statusCode"], 200)
        self.assertTrue(resposta["headers"]["Content-Type"].startswith("text/csv"))
        self.assertIn("Ana;5511999990000;ENVIADO;;LIDA;t", resposta["body"])

    def test_acoes(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido, ACOES=("pausar", "retomar", "cancelar"))
        s.acao.return_value = dict(DISPARO)
        resposta, s, acorda = chama("PATCH", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"},
                                    corpo={"acao": "retomar"}, servico=s)
        self.assertEqual(resposta["statusCode"], 200)
        acorda.assert_called_once()
        resposta, _, acorda = chama("PATCH", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"},
                                    corpo={"acao": "pausar"}, servico=s)
        acorda.assert_not_called()
        resposta, _, _ = chama("PATCH", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"},
                               corpo={"acao": "explodir"}, servico=s)
        self.assertEqual(resposta["statusCode"], 400)


class TestPermissao(unittest.TestCase):
    def test_leitura_so_pede_ler_e_escrita_pede_escrever(self):
        s = mock.MagicMock(DisparoInvalido=DisparoInvalido)
        s.lista.return_value = []
        resposta, _, _ = chama("GET", "/clinics/{clinicId}/disparos", permissoes=("pacientes.ler",), servico=s)
        self.assertEqual(resposta["statusCode"], 200)
        resposta, _, _ = chama("POST", "/clinics/{clinicId}/disparos", corpo={}, permissoes=("pacientes.ler",))
        self.assertEqual(resposta["statusCode"], 403)
        resposta, _, _ = chama("PATCH", "/clinics/{clinicId}/disparos/{disparoId}", path={"disparoId": "d1"},
                               corpo={"acao": "pausar"}, permissoes=("pacientes.ler",))
        self.assertEqual(resposta["statusCode"], 403)


if __name__ == "__main__":
    unittest.main()
