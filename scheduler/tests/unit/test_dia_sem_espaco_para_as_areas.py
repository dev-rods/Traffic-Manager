# -*- coding: utf-8 -*-
"""Dia aberto sem espaço para a combinação de áreas (PRD 070).

Reproduz, com dados fictícios, a conversa da Essência de 26/11/2026: o dia 8
estava aberto, mas o maior intervalo livre era de 45 min e a sessão dela tinha
50. A consulta só devolvia os dias com vaga, e o bot disse que o dia 8 "não
entrou na agenda". Agora o dia volta nomeado como "sem espaço para estas
áreas", e um dia fechado continua fora.
"""
import unittest
from datetime import date, time
from unittest import mock

from src.services.ai_tools import SOBRE_DIA_SEM_ESPACO, ToolExecutor
from src.services.availability_engine import AvailabilityEngine
from src.services.proveniencia import fatos_de_agenda, fatos_sem_origem

CLINIC = "clinica-teste-0001"
PHONE = "5511999990000"
HOJE = date(2026, 11, 26)
ABERTO = [{"start_time": time(9, 0), "end_time": time(12, 0), "rule_date": "x"}]
DIAS_ABERTOS = {"2026-12-08", "2026-12-09", "2026-12-16", "2026-12-18"}
EXCECOES = {"2026-12-18": [{"exception_type": "BLOCKED", "start_time": None, "end_time": None}]}
AGENDAMENTOS = {
    # 9h-12h com buracos de 45, 30 e 15 min: cabe 30, não cabe 50.
    "2026-12-08": [{"start_time": time(9, 45), "end_time": time(10, 30)},
                   {"start_time": time(11, 0), "end_time": time(11, 45)}],
}


class Db:
    def execute_query(self, sql, params=None):
        if "buffer_minutes" in sql:
            return [{"buffer_minutes": 0}]
        if "availability_rules" in sql and "BETWEEN" in sql:
            return [{"day_of_week": None, "rule_date": date.fromisoformat(d)} for d in sorted(DIAS_ABERTOS)]
        if "availability_rules" in sql:
            return ABERTO if params[2] in DIAS_ABERTOS else []
        if "availability_exceptions" in sql:
            return EXCECOES.get(params[1], [])
        if "FROM scheduler.appointments" in sql:
            return AGENDAMENTOS.get(params[1], [])
        return []


def engine():
    return AvailabilityEngine(Db())


def executor():
    ex = object.__new__(ToolExecutor)
    ex.db = Db()
    ex.availability_engine = engine()
    ex._recusa_sem_o_link = lambda *a, **k: None
    ex._barra_areas_nao_conversadas = lambda *a, **k: None
    ex._troca_por_combos = lambda *a, **k: []
    return ex


AREAS = {"service_area_pairs": [{"service_id": "s1", "area_id": "a1"}]}


class Base(unittest.TestCase):
    def setUp(self):
        relogio = mock.patch("src.services.availability_engine.relogio.hoje_na_clinica", return_value=HOJE)
        relogio.start()
        self.addCleanup(relogio.stop)
        # `get_time_slots` recusa data passada pelo relógio de verdade: sem
        # fixar o hoje aqui, o teste passou a quebrar quando 08/12/2026 ficou
        # para trás (15/12/2026).
        hoje_das_tools = mock.patch("src.services.ai_tools.hoje_brt", return_value=HOJE)
        hoje_das_tools.start()
        self.addCleanup(hoje_das_tools.stop)


class TestEngine(Base):
    def test_dia_aberto_sem_espaco_para_a_sessao_longa(self):
        com, sem = engine().dias_com_e_sem_espaco(CLINIC, 50, max_dates=5)
        self.assertEqual(com, ["2026-12-09", "2026-12-16"])
        self.assertEqual(sem, ["2026-12-08"])

    def test_com_sessao_mais_curta_o_mesmo_dia_cabe(self):
        com, sem = engine().dias_com_e_sem_espaco(CLINIC, 30, max_dates=5)
        self.assertIn("2026-12-08", com)
        self.assertEqual(sem, [])

    def test_dia_fechado_nao_e_dia_sem_espaco(self):
        _, sem = engine().dias_com_e_sem_espaco(CLINIC, 50, max_dates=5)
        self.assertNotIn("2026-12-18", sem)

    def test_a_oferta_de_dias_nao_mudou(self):
        self.assertEqual(engine().get_available_days_multi(CLINIC, 50, max_dates=5),
                         ["2026-12-09", "2026-12-16"])


class TestConsultas(Base):
    def roda(self, tool, args, duracao=50):
        with mock.patch("src.services.ai_tools.calcula_duracao", return_value=duracao):
            return getattr(executor(), tool)(args, CLINIC, PHONE, {"session": {}})

    def test_check_availability_nomeia_o_dia_sem_espaco(self):
        r = self.roda("_tool_check_availability", dict(AREAS))
        self.assertEqual([d["date"] for d in r["available_dates"]], ["2026-12-09", "2026-12-16"])
        self.assertEqual(r["dates_without_room_for_these_areas"],
                         [{"date": "2026-12-08", "label": "Terça, 8 de dezembro"}])
        self.assertEqual(r["about_dates_without_room"], SOBRE_DIA_SEM_ESPACO)

    def test_sem_dia_pulado_nada_a_mais(self):
        r = self.roda("_tool_check_availability", dict(AREAS), duracao=30)
        self.assertNotIn("dates_without_room_for_these_areas", r)

    def test_horarios_do_dia_sem_espaco_dizem_o_motivo(self):
        r = self.roda("_tool_get_time_slots", {"date": "2026-12-08", **AREAS})
        self.assertEqual(r["available_slots"], [])
        self.assertTrue(r["no_room_for_these_areas"])

    def test_horarios_do_dia_fechado_dizem_fechado(self):
        r = self.roda("_tool_get_time_slots", {"date": "2026-12-18", **AREAS})
        self.assertTrue(r["clinic_closed_on_this_date"])
        self.assertNotIn("no_room_for_these_areas", r)

    def test_dia_com_horario_nao_ganha_motivo(self):
        r = self.roda("_tool_get_time_slots", {"date": "2026-12-09", **AREAS})
        self.assertTrue(r["available_slots"])
        self.assertNotIn("no_room_for_these_areas", r)

    def test_falar_do_dia_sem_espaco_nao_e_barrado_pela_trava(self):
        r = self.roda("_tool_check_availability", dict(AREAS))
        texto = ("Dia 8 (08/12) não tem espaço na agenda para essa combinação de áreas. "
                 "Tenho quarta, 9 de dezembro e quarta, 16 de dezembro.")
        self.assertEqual(fatos_de_agenda(fatos_sem_origem(texto, [r], ano=2026)), set())


if __name__ == "__main__":
    unittest.main()
