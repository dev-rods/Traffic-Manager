# -*- coding: utf-8 -*-
"""Disparo da agenda pelo sistema (PRD 071).

O banco aqui é falso mas GUARDA estado e honra as condições que importam:
`status = 'PENDENTE'` na reivindicação (duas rodadas não tomam a mesma
pessoa) e os UPDATEs por id. Os testes leem o que ficou gravado.

Nenhum nome ou telefone real.
"""
import json
import os
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("MESSAGE_EVENTS_TABLE", "test-events")
os.environ.setdefault("CONVERSATION_SESSIONS_TABLE", "test-sessions")

from src.services import disparo_da_agenda as da
from src.services.disparo_da_agenda import Criterios, DisparoInvalido

CLINIC = {"clinic_id": "clinica-teste", "name": "Teste", "timezone": "America/Sao_Paulo"}
HOJE = date(2026, 11, 28)
AGORA = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)


def pessoa(i, nome, fone="5511999990000", proxima=None, ultima=None, silenciada=False, recente=False):
    return {"id": f"p{i}", "name": nome, "phone": fone, "last_message_at": None,
            "proxima": proxima, "ultima": ultima, "silenciada": silenciada, "mensagem_recente": recente}


# Oito pacientes, um por situação.
PACIENTES = [
    pessoa(1, "Ana Apta", ultima=date(2026, 9, 1)),
    pessoa(2, "Bia Sem Sessao"),
    pessoa(3, "Cris Com Futura", proxima=date(2026, 12, 8), ultima=date(2026, 10, 1)),
    pessoa(4, "Dani Recente", recente=True, ultima=date(2026, 8, 1)),
    pessoa(5, "Eva Silenciada", silenciada=True),
    pessoa(6, "Fabi Fone Ruim", fone="55119999900001"),
    pessoa(7, "Gi Visita Recente", ultima=date(2026, 11, 20)),
    pessoa(8, "Hel Estrangeira", fone="12025550147", ultima=date(2026, 6, 1)),
]


class TestMotivoDeExclusao(unittest.TestCase):
    def test_padrao(self):
        esperado = {"p1": None, "p2": None, "p3": "com_sessao_futura", "p4": "mensagem_recente",
                    "p5": "silenciado", "p6": "telefone_invalido", "p7": None, "p8": None}
        for p in PACIENTES:
            with self.subTest(p["name"]):
                self.assertEqual(da.motivo_de_exclusao(p, Criterios()), esperado[p["id"]])

    def test_filtros_mudam_a_lista(self):
        c = Criterios(incluir_com_sessao_futura=True)
        self.assertIsNone(da.motivo_de_exclusao(PACIENTES[2], c))
        c = Criterios(so_quem_ja_fez_sessao=True)
        self.assertEqual(da.motivo_de_exclusao(PACIENTES[1], c), "sem_sessao")
        c = Criterios(ultima_visita_ate="2026-10-31")
        self.assertEqual(da.motivo_de_exclusao(PACIENTES[6], c), "visita_recente")
        self.assertIsNone(da.motivo_de_exclusao(PACIENTES[0], c))
        self.assertIsNone(da.motivo_de_exclusao(PACIENTES[1], c), "sem sessão passa no 'até'")

    def test_o_que_nunca_entra_vence_os_filtros(self):
        c = Criterios(incluir_com_sessao_futura=True)
        self.assertEqual(da.motivo_de_exclusao(PACIENTES[4], c), "silenciado")
        self.assertEqual(da.motivo_de_exclusao(PACIENTES[5], c), "telefone_invalido")

    def test_telefone(self):
        self.assertTrue(da.telefone_valido("5511999990000"))
        self.assertTrue(da.telefone_valido("551199990000"))
        self.assertTrue(da.telefone_valido("11999990000"))
        self.assertTrue(da.telefone_valido("12025550147"))
        self.assertTrue(da.telefone_valido("+351912345678"))
        self.assertFalse(da.telefone_valido("55119999900001"))  # 14 dígitos
        self.assertFalse(da.telefone_valido(""))
        self.assertFalse(da.telefone_valido(None))


class TestCriterios(unittest.TestCase):
    def test_de_query_e_de_body(self):
        c = Criterios.de({"dias_sem_mensagem": "14", "incluir_com_sessao_futura": "1", "ultima_visita_ate": "2026-10-01"})
        self.assertEqual((c.dias_sem_mensagem, c.incluir_com_sessao_futura, c.so_quem_ja_fez_sessao, c.ultima_visita_ate),
                         (14, True, False, "2026-10-01"))
        self.assertEqual(Criterios.de(None), Criterios())

    def test_invalidos(self):
        for ruim in ({"dias_sem_mensagem": "x"}, {"dias_sem_mensagem": -1}, {"ultima_visita_ate": "01/10/2026"}):
            with self.subTest(ruim=ruim), self.assertRaises(DisparoInvalido):
                Criterios.de(ruim)


class BancoFalso:
    """Guarda disparos e destinatários; responde às consultas que o módulo faz
    pelo texto do SQL. Honra `status = 'PENDENTE'` na reivindicação."""

    def __init__(self, pacientes=None):
        self.pacientes = {p["id"]: dict(p) for p in (pacientes or PACIENTES)}
        self.disparos = {}
        self.dest = {}
        self.writes = []
        self._n = 0

    def _id(self):
        self._n += 1
        return f"00000000-0000-0000-0000-{self._n:012d}"

    # -- leitura
    def execute_query(self, sql, params=None):
        params = params or ()
        if "FROM scheduler.patients p" in sql:
            linhas = list(self.pacientes.values())
            if "p.id = ANY" in sql:
                linhas = [l for l in linhas if l["id"] in params[2]]
            elif "p.id = %s::uuid" in sql:
                linhas = [l for l in linhas if l["id"] == params[1]]
            elif "ILIKE" in sql:
                termo = params[2].strip("%").lower()
                linhas = [l for l in linhas if termo in (l["name"] or "").lower() or params[3].strip("%") in l["phone"]]
            return [dict(l) for l in linhas]
        if "FROM scheduler.disparos d" in sql and "COUNT(x.id)" in sql:
            ds = [d for d in self.disparos.values() if d["clinic_id"] == params[0]]
            if "d.id = %s::uuid" in sql:
                ds = [d for d in ds if d["id"] == params[1]]
            return [self._com_contadores(d) for d in sorted(ds, key=lambda d: d["criado_em"], reverse=True)]
        if "FROM scheduler.disparos WHERE id" in sql:
            d = self.disparos.get(params[0])
            return [dict(d)] if d else []
        if "FROM scheduler.disparo_destinatarios WHERE disparo_id" in sql:
            return [dict(x) for x in self.dest.values() if x["disparo_id"] == params[0]]
        if "DISTINCT c.*" in sql:
            ids = {d["clinic_id"] for d in self.disparos.values() if d["status"] == "ENVIANDO"}
            return [dict(CLINIC) for c in ids]
        if "DISTINCT d.clinic_id" in sql:
            return [{"clinic_id": self.disparos[x["disparo_id"]]["clinic_id"]}
                    for x in self.dest.values() if x["status"] == "ENVIADO" and x["entrega"] is None][:1]
        if "x.status = 'ENVIADO' AND x.entrega IS NULL" in sql:
            return [dict(x) for x in self.dest.values()
                    if x["status"] == "ENVIADO" and x["entrega"] is None
                    and self.disparos[x["disparo_id"]]["clinic_id"] == params[0]]
        raise AssertionError(f"consulta não prevista: {sql[:80]}")

    def _com_contadores(self, d):
        xs = [x for x in self.dest.values() if x["disparo_id"] == d["id"]]
        return {**d,
                "enviados": sum(x["status"] == "ENVIADO" for x in xs),
                "falhas": sum(x["status"] == "FALHOU" for x in xs),
                "pulados": sum(x["status"] == "PULADO" for x in xs),
                "pendentes": sum(x["status"] in ("PENDENTE", "ENVIANDO") for x in xs),
                "entregues": sum(x["entrega"] in ("ENTREGUE", "LIDA") for x in xs),
                "sem_confirmacao": sum(x["entrega"] == "SEM_CONFIRMACAO" for x in xs)}

    # -- escrita
    def execute_write_returning(self, sql, params=None):
        assert "INSERT INTO scheduler.disparos" in sql
        d = {"id": self._id(), "clinic_id": params[0], "criado_por": params[1], "texto": params[2],
             "datas": list(params[3]), "bot_conduz": params[4], "criterios": json.loads(params[5]),
             "status": "ENVIANDO", "motivo_da_pausa": None, "total": params[6],
             "criado_em": AGORA + timedelta(seconds=self._n), "concluido_em": None}
        self.disparos[d["id"]] = d
        return dict(d)

    def execute_many(self, sql, lista):
        assert "INSERT INTO scheduler.disparo_destinatarios" in sql
        for (did, pid, phone, nome, origem) in lista:
            if any(x["disparo_id"] == did and x["patient_id"] == pid for x in self.dest.values()):
                continue
            xid = self._id()
            self.dest[xid] = {"id": xid, "disparo_id": did, "patient_id": pid, "phone": phone, "nome": nome,
                              "origem": origem, "status": "PENDENTE", "motivo": None, "message_id": None,
                              "provider_message_id": None, "reivindicado_em": None, "enviado_em": None,
                              "entrega": None, "entrega_em": None}
        return len(lista)

    def execute_write_returning_all(self, sql, params=None):
        assert "FOR UPDATE SKIP LOCKED" in sql
        clinic_id, n = params
        cands = [x for x in self.dest.values()
                 if x["status"] == "PENDENTE" and self.disparos[x["disparo_id"]]["clinic_id"] == clinic_id
                 and self.disparos[x["disparo_id"]]["status"] == "ENVIANDO"]
        cands.sort(key=lambda x: (self.disparos[x["disparo_id"]]["criado_em"], x["nome"] or "~", x["id"]))
        tomados = cands[:n]
        for x in tomados:
            x["status"], x["reivindicado_em"] = "ENVIANDO", AGORA
        return [dict(x) for x in tomados]

    def execute_write(self, sql, params=None):
        self.writes.append((sql, params))
        params = params or ()
        if "UPDATE scheduler.disparo_destinatarios SET" in sql:
            if "status = 'ENVIADO'" in sql:
                x = self.dest[params[2]]
                x.update(status="ENVIADO", motivo=None, message_id=params[0], provider_message_id=params[1],
                         enviado_em=AGORA)
                return 1
            if "SET status = 'PENDENTE', reivindicado_em = NULL" in sql and "WHERE id" in sql:
                self.dest[params[0]].update(status="PENDENTE", reivindicado_em=None)
                return 1
            if "WHERE status = 'ENVIANDO' AND reivindicado_em <" in sql:
                n = 0
                for x in self.dest.values():
                    if x["status"] == "ENVIANDO" and x["reivindicado_em"] and x["reivindicado_em"] < AGORA - timedelta(minutes=10):
                        x.update(status="PENDENTE", reivindicado_em=None)
                        n += 1
                return n
            if "SET entrega = %s" in sql:
                self.dest[params[1]].update(entrega=params[0], entrega_em=AGORA)
                return 1
            if "status = 'PULADO', motivo = 'cancelado'" in sql:
                for x in self.dest.values():
                    if x["disparo_id"] == params[0] and x["status"] == "PENDENTE":
                        x.update(status="PULADO", motivo="cancelado")
                return 1
            # _marca genérico: SET status = %s, motivo = %s[, k = %s]... WHERE id = %s::uuid
            campos = re.findall(r"(\w+) = %s", sql.split("WHERE")[0])
            x = self.dest[params[-1]]
            x.update(dict(zip(campos, params[:-1])))
            return 1
        if "UPDATE scheduler.disparos" in sql:
            if "status = 'CONCLUIDO'" in sql:
                n = 0
                for d in self.disparos.values():
                    if d["clinic_id"] == params[0] and d["status"] == "ENVIANDO" and not any(
                            x["disparo_id"] == d["id"] and x["status"] in ("PENDENTE", "ENVIANDO") for x in self.dest.values()):
                        d.update(status="CONCLUIDO", concluido_em=AGORA)
                        n += 1
                return n
            if "motivo_da_pausa = %s" in sql:
                d = self.disparos[params[1]]
                if d["status"] == "ENVIANDO":
                    d.update(status="PAUSADO", motivo_da_pausa=params[0])
                return 1
            if "status = 'PAUSADO'" in sql:
                self.disparos[params[0]].update(status="PAUSADO", motivo_da_pausa="pausado pela recepção")
                return 1
            if "status = 'ENVIANDO', motivo_da_pausa = NULL" in sql:
                self.disparos[params[0]].update(status="ENVIANDO", motivo_da_pausa=None)
                return 1
            if "status = 'CANCELADO'" in sql:
                self.disparos[params[0]].update(status="CANCELADO", concluido_em=AGORA)
                return 1
        if "UPDATE scheduler.patients" in sql:
            return 1
        raise AssertionError(f"escrita não prevista: {sql[:80]}")


class Resposta:
    def __init__(self, ok=True, pmid="3EB0", error=None):
        self.success, self.provider_message_id, self.error, self.raw_response = ok, pmid, error, {}


class Provedor:
    def __init__(self, respostas=None):
        self.respostas = list(respostas or [])
        self.enviados = []

    def send_text(self, phone, content):
        self.enviados.append((phone, content))
        return self.respostas.pop(0) if self.respostas else Resposta()


class Tracker:
    def __init__(self):
        self.linhas = []

    def track_outbound(self, **kw):
        self.linhas.append(kw)


def deps_para(db, provider=None, sessao=None, pausas=None):
    pausas = pausas if pausas is not None else []
    return da.Deps(
        db=db, tracker=Tracker(), provider=provider or Provedor(), tabela_sessoes=object(), tabela_eventos=None,
        carrega_sessao=lambda c, p, t=None: dict(sessao or {}),
        dormir=pausas.append, sorteia=lambda a, b: (a + b) / 2,
    )


def cria_padrao(db, ids=("p1", "p2"), **kw):
    args = dict(texto="Oi {nome}! Temos {datas}.", datas=["2026-12-08"], bot_conduz=True, criterios=Criterios())
    args.update(kw)
    return da.cria(db, CLINIC["clinic_id"], "Recepção", args["texto"], args["datas"], args["bot_conduz"],
                   args["criterios"], [{"patientId": i, "origem": "filtro"} for i in ids])


class TestPrevia(unittest.TestCase):
    def test_soma_fecha_e_motivos_batem(self):
        r = da.previa(BancoFalso(), CLINIC["clinic_id"], Criterios())
        self.assertEqual([p["name"] for p in r["aptas"]], ["Ana Apta", "Bia Sem Sessao", "Gi Visita Recente", "Hel Estrangeira"])
        self.assertEqual(set(r["excluidas"]), {"com_sessao_futura", "mensagem_recente", "silenciado", "telefone_invalido"})
        total = r["totais"]["aptas"] + sum(len(v) for v in r["excluidas"].values())
        self.assertEqual(total, r["totais"]["ativas"])
        self.assertEqual(r["totais"]["silenciado"], 1)

    def test_buscar_diz_quem_pode_entrar(self):
        achadas = da.buscar(BancoFalso(), CLINIC["clinic_id"], "Eva", Criterios())
        self.assertEqual(len(achadas), 1)
        self.assertEqual(achadas[0]["motivo"], "silenciado")
        self.assertFalse(achadas[0]["pode_entrar"])
        achadas = da.buscar(BancoFalso(), CLINIC["clinic_id"], "Cris", Criterios())
        self.assertTrue(achadas[0]["pode_entrar"], "sessão futura pode ser incluída à mão")
        self.assertEqual(da.buscar(BancoFalso(), CLINIC["clinic_id"], "E", Criterios()), [])


class TestCria(unittest.TestCase):
    def test_grava_disparo_e_destinatarios(self):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1", "p3"), criterios=Criterios(incluir_com_sessao_futura=True))
        self.assertEqual(d["status"], "ENVIANDO")
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["pendentes"], 2)
        self.assertEqual({x["patient_id"] for x in d["destinatarios"]}, {"p1", "p3"})
        self.assertEqual(d["criterios"]["incluir_com_sessao_futura"], True)

    def test_recusa_silenciada_e_telefone_invalido_mesmo_que_a_tela_mande(self):
        for pid in ("p5", "p6"):
            with self.subTest(pid=pid), self.assertRaises(DisparoInvalido) as cm:
                cria_padrao(BancoFalso(), ids=("p1", pid))
            self.assertIn("não podem receber", str(cm.exception))

    def test_validacoes(self):
        db = BancoFalso()
        with self.assertRaises(DisparoInvalido):
            cria_padrao(db, texto="  ")
        with self.assertRaises(DisparoInvalido):
            cria_padrao(db, ids=())
        with self.assertRaises(DisparoInvalido):
            cria_padrao(db, datas=[], bot_conduz=True)
        with self.assertRaises(DisparoInvalido):
            cria_padrao(db, ids=("p1", "nao-existe"))
        d = cria_padrao(db, datas=[], bot_conduz=False)
        self.assertFalse(d["bot_conduz"])

    def test_texto_para(self):
        self.assertEqual(da.texto_para("Oi {nome}!", "Ana Clara Souza"), "Oi Ana!")
        self.assertEqual(da.texto_para("Oi {nome}!", None), "Oi Ola!")


class TestReivindicacao(unittest.TestCase):
    def test_duas_rodadas_nao_tomam_a_mesma_pessoa(self):
        db = BancoFalso()
        cria_padrao(db, ids=("p1", "p2", "p7", "p8"))
        a = da.reivindica_lote(db, CLINIC["clinic_id"], 3)
        b = da.reivindica_lote(db, CLINIC["clinic_id"], 3)
        self.assertEqual(len(a), 3)
        self.assertEqual(len(b), 1)
        self.assertFalse({x["id"] for x in a} & {x["id"] for x in b})

    def test_disparo_pausado_nao_entra_no_lote(self):
        db = BancoFalso()
        d = cria_padrao(db)
        da.acao(db, CLINIC["clinic_id"], d["id"], "pausar")
        self.assertEqual(da.reivindica_lote(db, CLINIC["clinic_id"], 10), [])

    def test_reivindicacao_velha_volta_a_pendente(self):
        db = BancoFalso()
        cria_padrao(db)
        lote = da.reivindica_lote(db, CLINIC["clinic_id"], 1)
        db.dest[lote[0]["id"]]["reivindicado_em"] = AGORA - timedelta(minutes=11)
        self.assertEqual(da.devolve_reivindicacoes_velhas(db), 1)
        self.assertEqual(db.dest[lote[0]["id"]]["status"], "PENDENTE")


@mock.patch("src.services.disparo_da_agenda.depois_do_envio")
class TestEnviaUm(unittest.TestCase):
    def _um(self, db, pid="p1"):
        d = cria_padrao(db, ids=(pid,))
        (dest,) = da.reivindica_lote(db, CLINIC["clinic_id"], 1)
        return db.disparos[d["id"]], dest

    def test_enviado_com_rastro_e_campanha(self, depois):
        db = BancoFalso()
        disparo, dest = self._um(db)
        deps = deps_para(db)
        self.assertEqual(da.envia_um(dest, disparo, CLINIC, deps, AGORA), "enviado")
        x = db.dest[dest["id"]]
        self.assertEqual((x["status"], x["provider_message_id"]), ("ENVIADO", "3EB0"))
        self.assertEqual(deps.provider.enviados, [("5511999990000", "Oi Ana! Temos {datas}.")])
        self.assertEqual([l["status"] for l in deps.tracker.linhas], ["QUEUED", "SENT"])
        self.assertEqual(deps.tracker.linhas[0]["metadata"],
                         {"disparo_id": disparo["id"], "patient_id": "p1", "template": "disparo"})
        depois.assert_called_once()
        self.assertEqual(depois.call_args[0][5], None)  # destrava
        self.assertEqual(depois.call_args[0][6], ["2026-12-08"])  # datas da campanha

    def test_sem_bot_nao_abre_campanha_nem_consulta_a_porta(self, depois):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1",), datas=[], bot_conduz=False)
        (dest,) = da.reivindica_lote(db, CLINIC["clinic_id"], 1)
        deps = deps_para(db, sessao={"bot_pausado_por": "x"})
        self.assertEqual(da.envia_um(dest, db.disparos[d["id"]], {**CLINIC, "bot_paused": True}, deps, AGORA), "enviado")
        self.assertIsNone(depois.call_args[0][6])

    def test_pulado_por_agendou_e_por_silenciado(self, depois):
        db = BancoFalso()
        disparo, dest = self._um(db)
        db.pacientes["p1"]["proxima"] = date(2026, 12, 8)
        self.assertEqual(da.envia_um(dest, disparo, CLINIC, deps_para(db), AGORA), "pulado")
        self.assertEqual(db.dest[dest["id"]]["motivo"], "agendou")

        db = BancoFalso()
        disparo, dest = self._um(db)
        db.pacientes["p1"]["silenciada"] = True
        self.assertEqual(da.envia_um(dest, disparo, CLINIC, deps_para(db), AGORA), "pulado")
        self.assertEqual(db.dest[dest["id"]]["motivo"], "silenciado")
        depois.assert_not_called()

    def test_falhou_guarda_o_erro(self, depois):
        db = BancoFalso()
        disparo, dest = self._um(db)
        deps = deps_para(db, provider=Provedor([Resposta(ok=False, error="z-api 500")]))
        self.assertEqual(da.envia_um(dest, disparo, CLINIC, deps, AGORA), "falhou")
        self.assertEqual((db.dest[dest["id"]]["status"], db.dest[dest["id"]]["motivo"]), ("FALHOU", "z-api 500"))
        self.assertEqual(deps.tracker.linhas[1]["status"], "FAILED")
        depois.assert_not_called()

    def test_bot_da_clinica_pausado_devolve_a_pendente(self, depois):
        db = BancoFalso()
        disparo, dest = self._um(db)
        deps = deps_para(db)
        self.assertEqual(da.envia_um(dest, disparo, {**CLINIC, "bot_paused": True}, deps, AGORA), "bot_pausado")
        self.assertEqual(db.dest[dest["id"]]["status"], "PENDENTE")
        self.assertEqual(deps.provider.enviados, [])

    def test_atendimento_humano_destrava_depois_do_envio(self, depois):
        db = BancoFalso()
        disparo, dest = self._um(db)
        with mock.patch("src.services.disparo_da_agenda.motivo_para_nao_iniciar", return_value="atendimento_humano"):
            self.assertEqual(da.envia_um(dest, disparo, CLINIC, deps_para(db), AGORA), "enviado")
        self.assertEqual(depois.call_args[0][5], "atendimento_humano")


@mock.patch("src.services.disparo_da_agenda.depois_do_envio")
class TestRodada(unittest.TestCase):
    def test_pausa_entre_mensagens_e_contagem(self, _):
        db = BancoFalso()
        cria_padrao(db, ids=("p1", "p2", "p7"))
        pausas = []
        contagem = da.rodada(CLINIC, deps_para(db, pausas=pausas), AGORA)
        self.assertEqual(contagem["enviado"], 3)
        self.assertEqual(pausas, [3.0, 3.0], "pausa entre mensagens, não antes da primeira")
        self.assertTrue(all(da.PAUSA_ENTRE_MENSAGENS[0] <= p <= da.PAUSA_ENTRE_MENSAGENS[1] for p in pausas))

    def test_tres_falhas_seguidas_pausam_e_emitem_a_metrica(self, _):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1", "p2", "p7", "p8"))
        prov = Provedor([Resposta(ok=False, error="x")] * 3)
        with mock.patch("src.services.disparo_da_agenda.metrica.conta") as conta:
            contagem = da.rodada(CLINIC, deps_para(db, provider=prov), AGORA)
        self.assertEqual(contagem["falhou"], 3)
        self.assertEqual(contagem["devolvido"], 1, "a quarta volta a PENDENTE")
        self.assertEqual(db.disparos[d["id"]]["status"], "PAUSADO")
        self.assertIn("3 falhas seguidas", db.disparos[d["id"]]["motivo_da_pausa"])
        conta.assert_called_once_with(da.METRICA_NAMESPACE, da.METRICA_PAUSADO)
        self.assertEqual(sum(x["status"] == "PENDENTE" for x in db.dest.values()), 1)

    def test_falha_isolada_nao_pausa(self, _):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1", "p2", "p7"))
        prov = Provedor([Resposta(ok=False, error="x"), Resposta(), Resposta(ok=False, error="x")])
        da.rodada(CLINIC, deps_para(db, provider=prov), AGORA)
        self.assertEqual(db.disparos[d["id"]]["status"], "ENVIANDO")

    def test_bot_pausado_pausa_o_disparo_e_devolve_o_resto(self, _):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1", "p2"))
        contagem = da.rodada({**CLINIC, "bot_paused": True}, deps_para(db), AGORA)
        self.assertEqual(contagem["enviado"], 0)
        self.assertEqual(db.disparos[d["id"]]["status"], "PAUSADO")
        self.assertTrue(all(x["status"] == "PENDENTE" for x in db.dest.values()))

    def test_dois_disparos_dividem_o_lote_da_clinica(self, _):
        db = BancoFalso()
        cria_padrao(db, ids=("p1", "p2"))
        cria_padrao(db, ids=("p7", "p8"))
        with mock.patch.object(da, "LOTE_POR_RODADA", 3):
            contagem = da.rodada(CLINIC, deps_para(db), AGORA)
        self.assertEqual(contagem["enviado"], 3)

    def test_fecha_quando_acaba(self, _):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1",))
        self.assertEqual(da.fecha_se_acabou(db, CLINIC["clinic_id"]), 0)
        da.rodada(CLINIC, deps_para(db), AGORA)
        self.assertEqual(da.fecha_se_acabou(db, CLINIC["clinic_id"]), 1)
        self.assertEqual(db.disparos[d["id"]]["status"], "CONCLUIDO")


class TestEntregas(unittest.TestCase):
    def _enviado(self, db, pmid, ha_minutos):
        d = cria_padrao(db, ids=("p1",))
        (x,) = [v for v in db.dest.values() if v["disparo_id"] == d["id"]]
        x.update(status="ENVIADO", provider_message_id=pmid, enviado_em=AGORA - timedelta(minutes=ha_minutos))
        return x

    def test_recebido_lido_e_sem_confirmacao(self):
        db = BancoFalso()
        a = self._enviado(db, "A", 2)
        b = self._enviado(db, "B", 2)
        c = self._enviado(db, "C", 31)
        d = self._enviado(db, "D", 2)
        with mock.patch("src.services.disparo_da_agenda.entregas.status_por_mensagem",
                        return_value={"A": "RECEIVED", "B": "READ"}):
            contagem = da.confere_entregas(db, object(), CLINIC["clinic_id"], AGORA)
        self.assertEqual(contagem, {"entregue": 1, "lida": 1, "sem_confirmacao": 1})
        self.assertEqual((a["entrega"], b["entrega"], c["entrega"], d["entrega"]),
                         ("ENTREGUE", "LIDA", "SEM_CONFIRMACAO", None))

    def test_gsi_fora_do_ar_nao_derruba(self):
        db = BancoFalso()
        self._enviado(db, "A", 2)
        with mock.patch("src.services.disparo_da_agenda.entregas.status_por_mensagem", side_effect=RuntimeError("x")):
            contagem = da.confere_entregas(db, object(), CLINIC["clinic_id"], AGORA)
        self.assertEqual(contagem["entregue"], 0)


class TestAcoes(unittest.TestCase):
    def test_pausar_retomar_cancelar(self):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1", "p2"))
        cid = CLINIC["clinic_id"]
        self.assertEqual(da.acao(db, cid, d["id"], "pausar")["status"], "PAUSADO")
        with self.assertRaises(DisparoInvalido):
            da.acao(db, cid, d["id"], "pausar")
        self.assertEqual(da.acao(db, cid, d["id"], "retomar")["status"], "ENVIANDO")
        fim = da.acao(db, cid, d["id"], "cancelar")
        self.assertEqual(fim["status"], "CANCELADO")
        self.assertEqual(fim["pulados"], 2)
        self.assertTrue(all(x["motivo"] == "cancelado" for x in fim["destinatarios"]))
        with self.assertRaises(DisparoInvalido):
            da.acao(db, cid, d["id"], "retomar")
        self.assertIsNone(da.acao(db, cid, "nao-existe", "pausar"))

    def test_csv(self):
        db = BancoFalso()
        d = cria_padrao(db, ids=("p1",))
        texto = da.como_csv(da.detalhe(db, CLINIC["clinic_id"], d["id"]))
        linhas = texto.splitlines()
        self.assertEqual(linhas[0], "nome;telefone;status;motivo;entrega;enviado_em")
        self.assertTrue(linhas[1].startswith("Ana Apta;5511999990000;PENDENTE;"))


if __name__ == "__main__":
    unittest.main()
