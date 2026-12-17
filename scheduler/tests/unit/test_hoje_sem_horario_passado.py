# -*- coding: utf-8 -*-
"""Hoje, o que já passou não é horário.

Caso real, 16/12/2026 às 13:20: uma paciente com sessão às 19:30 perguntou
"abriu algum horário?". O bot chamou `get_time_slots` para o próprio dia, o
motor devolveu a grade inteira desde a abertura e o bot ofereceu *07:55*, cinco
horas e meia atrás. "Mas é hoje!" A recepção teve de assumir e encaixar.

O corte de horário passado existia só no caminho do site (`get_days_status`
com `a_partir_de`). O bot usa `get_available_slots_multi` e `cabe_no_horario`.
Agora o motor corta nos três, com antecedência mínima de 30 min, e qualquer
chamador novo herda a regra.
"""
import os
import unittest
from datetime import datetime, time, timezone
from unittest import mock

import pytz

os.environ.setdefault("CONVERSATION_SESSIONS_TABLE", "test-sessions")

from src.services.ai_tools import ToolExecutor
from src.services.availability_engine import ANTECEDENCIA_MINIMA_MIN, AvailabilityEngine

CLINIC = "clinicaessenciaestetica-9668a4"
HOJE = "2026-12-16"
AMANHA = "2026-12-17"
DURACAO = 25
SP = pytz.timezone("America/Sao_Paulo")
# 13:20 BRT de 16/12/2026, em UTC: o relogio do caso real.
AGORA_UTC = SP.localize(datetime(2026, 12, 16, 13, 20, 0)).astimezone(timezone.utc)


def motor(agendamentos=None, buffer=0, fuso="America/Sao_Paulo"):
    """Clinica aberta 07:30-20:30 todo dia, com ou sem sessoes marcadas."""
    db = mock.MagicMock()

    def query(sql, params=None):
        if "buffer_minutes" in sql:
            return [{"buffer_minutes": buffer, "timezone": fuso}]
        if "availability_rules" in sql:
            return [{"start_time": time(7, 30), "end_time": time(20, 30), "rule_date": None}]
        if "availability_exceptions" in sql:
            return []
        if "FROM scheduler.appointments" in sql:
            return list(agendamentos or [])
        if "duration_minutes" in sql:
            return [{"duration_minutes": DURACAO}]
        return []

    db.execute_query.side_effect = query
    return AvailabilityEngine(db)


def relogio_parado(agora_utc=AGORA_UTC):
    """Fixa `relogio.agora_na_clinica` como o motor o ve, respeitando o fuso pedido."""
    from src.services import relogio

    original = relogio.agora_na_clinica  # o patch troca o atributo do modulo; guardar antes

    def agora(fuso, _agora_utc=None):
        return original(fuso, agora_utc)

    return mock.patch("src.services.availability_engine.relogio.agora_na_clinica", side_effect=agora)


class TestAGradeDeHoje(unittest.TestCase):
    def test_hoje_as_13h20_a_grade_comeca_depois_das_13h50(self):
        with relogio_parado():
            grade = motor().get_available_slots_multi(CLINIC, HOJE, DURACAO)
        self.assertTrue(grade, "a tarde ainda tem horario")
        self.assertNotIn("07:55", grade)
        self.assertTrue(all(h >= "13:50" for h in grade), grade)
        self.assertEqual(ANTECEDENCIA_MINIMA_MIN, 30)

    def test_o_corte_arredonda_para_cima(self):
        """13:20:30 -> 13:21 + 30 = 13:51: 13:50 ja nao vale."""
        agora = SP.localize(datetime(2026, 12, 16, 13, 20, 30)).astimezone(timezone.utc)
        with relogio_parado(agora):
            grade = motor().get_available_slots_multi(CLINIC, HOJE, DURACAO)
        self.assertNotIn("13:50", grade)
        self.assertTrue(all(h >= "13:51" for h in grade), grade)

    def test_amanha_vem_inteiro(self):
        with relogio_parado():
            grade = motor().get_available_slots_multi(CLINIC, AMANHA, DURACAO)
        self.assertEqual(grade[0], "07:30")

    def test_hoje_depois_do_expediente_fica_vazio(self):
        noite = SP.localize(datetime(2026, 12, 16, 20, 15)).astimezone(timezone.utc)
        with relogio_parado(noite):
            self.assertEqual(motor().get_available_slots_multi(CLINIC, HOJE, DURACAO), [])

    def test_o_caminho_antigo_por_servico_tambem_corta(self):
        with relogio_parado():
            grade = motor().get_available_slots(CLINIC, HOJE, "s1")
        self.assertNotIn("07:55", grade)
        self.assertTrue(all(h >= "13:50" for h in grade), grade)

    def test_hoje_e_hoje_no_fuso_da_clinica(self):
        """23:30 em Brasilia ja e amanha em UTC. Para a clinica, 16/12 e hoje
        e 17/12 vem inteiro; nenhum dos dois pode ser tratado como o outro."""
        noite = SP.localize(datetime(2026, 12, 16, 23, 30)).astimezone(timezone.utc)
        with relogio_parado(noite):
            self.assertEqual(motor().get_available_slots_multi(CLINIC, HOJE, DURACAO), [])
            self.assertEqual(motor().get_available_slots_multi(CLINIC, AMANHA, DURACAO)[0], "07:30")


class TestCabeNoHorarioDeHoje(unittest.TestCase):
    def test_09h00_de_hoje_nao_cabe_mesmo_livre(self):
        with relogio_parado():
            self.assertFalse(motor().cabe_no_horario(CLINIC, HOJE, DURACAO, "09:00"))

    def test_13h45_nao_cabe_e_13h50_cabe(self):
        with relogio_parado():
            self.assertFalse(motor().cabe_no_horario(CLINIC, HOJE, DURACAO, "13:45"))
            self.assertTrue(motor().cabe_no_horario(CLINIC, HOJE, DURACAO, "13:50"))

    def test_amanha_as_09h00_cabe(self):
        with relogio_parado():
            self.assertTrue(motor().cabe_no_horario(CLINIC, AMANHA, DURACAO, "09:00"))

    def test_agenda_ocupada_continua_mandando(self):
        """O corte de hoje soma-se a agenda, nao a substitui."""
        ocupado = [{"start_time": time(14, 0), "end_time": time(14, 25)}]
        with relogio_parado():
            self.assertFalse(motor(ocupado).cabe_no_horario(CLINIC, HOJE, DURACAO, "14:10"))
            self.assertTrue(motor(ocupado).cabe_no_horario(CLINIC, HOJE, DURACAO, "14:25"))


class TestATool(unittest.TestCase):
    """`get_time_slots` para hoje entrega so o que ainda da para marcar."""

    def _executor(self):
        ex = object.__new__(ToolExecutor)
        ex.db = mock.MagicMock()
        ex.db.execute_query.side_effect = lambda sql, params=None: (
            [{"id": "a1", "name": "Axilas"}] if "FROM scheduler.areas" in sql else mock.MagicMock())
        ex.availability_engine = motor()
        ex.appointment_service = mock.MagicMock()
        return ex

    def test_get_time_slots_de_hoje_nao_traz_as_07h55(self):
        ex = self._executor()
        args = {"date": HOJE, "service_area_pairs": [{"service_id": "s1", "area_id": "a1"}]}
        with relogio_parado(), \
             mock.patch("src.services.ai_tools.calcula_duracao", return_value=DURACAO), \
             mock.patch("src.services.ai_tools.hoje_brt", return_value=AGORA_UTC.astimezone(SP).date()), \
             mock.patch.object(ToolExecutor, "_engine_de", return_value=ex.availability_engine, create=True):
            r = ex._horarios(args, CLINIC, "5511999990000", {"session": {}})
        self.assertNotIn("07:55", r["available_slots"])
        self.assertTrue(r["available_slots"] and all(h >= "13:50" for h in r["available_slots"]), r)
        self.assertNotIn("no_room_for_these_areas", r)


if __name__ == "__main__":
    unittest.main()
