# -*- coding: utf-8 -*-
"""PRD 069: data sem ano na trava de horários e o valor junto das datas.

Reproduz, com dados fictícios, as duas conversas da Nobre de 26 e 28/11/2026:
- "15 de janeiro" lido como 2026-01-15 barrava os horários de 2027-01-15 e a
  conversa ia para uma especialista;
- o resumo do valor com desconto era escrito e não chegava à pessoa.
"""
import unittest
from datetime import date

from tests.unit.dublagem_agente import (
    CLINIC,
    AnthropicRoteiro,
    mensagem,
    monta_agente,
    texto_do_modelo,
    usa_tool,
)
from src.services import atendimento
from src.services.calendario import referencias
from src.services.proveniencia import fatos_de_agenda, fatos_sem_origem

AREAS = {"service_area_pairs": [{"service_id": "s1", "area_id": "a1"},
                                {"service_id": "s1", "area_id": "a2"}]}
DESCONTO = {"discount_pct": 15, "discount_reason": "tier_2",
            "original_price_cents": 33500, "discounted_price_cents": 28475,
            "original_price_display": "R$ 335,00", "discounted_price_display": "R$ 284,75",
            "is_first_session": True,
            "discount_message": "Desconto de 15% aplicado! De R$ 335,00 por R$ 284,75"}
DATAS = {"available_dates": [{"date": "2026-12-03", "label": "Quinta, 3 de dezembro"},
                             {"date": "2027-01-15", "label": "Sexta, 15 de janeiro"}]}
SLOTS = {"date": "2027-01-15", "date_label": "Sexta, 15 de janeiro",
         "available_slots": ["08:10", "08:30", "19:30"]}
OPCOES = [{"id": "2026-12-03", "label": "Quinta, 3 de dez"},
          {"id": "2027-01-15", "label": "Sexta, 15 de jan"}]


class ExecutorPorTool:
    """Cada tool devolve o seu resultado, como no banco."""

    def __init__(self, resultados):
        self.resultados = resultados
        self.chamadas = []

    def execute(self, nome, args, context=None):
        self.chamadas.append(nome)
        if nome == "present_options":
            return {"presented": True, "message": args.get("message", ""),
                    "options": args.get("options", [])}
        return self.resultados.get(nome, {"ok": True})


def roda(roteiro, paciente=None, resultados=None, texto="Virilha completa"):
    executor = ExecutorPorTool(resultados or {
        "calculate_discount": DESCONTO, "check_availability": DATAS,
        "get_time_slots": SLOTS,
    })
    agente = monta_agente(anthropic=AnthropicRoteiro(roteiro), tool_executor=executor,
                          paciente=paciente)
    saida = agente.process_message(CLINIC, mensagem(texto))
    return agente, " ".join(m.content or "" for m in saida)


class TestTravaComDataSemAno(unittest.TestCase):
    def test_15_de_janeiro_bate_com_a_agenda_de_2027(self):
        texto = "Dia 15 de janeiro temos horários das 8h10 às 19h30."
        self.assertEqual(fatos_de_agenda(fatos_sem_origem(texto, [DATAS, SLOTS], ano=2026)), set())

    def test_data_numerica_sem_ano_tambem(self):
        self.assertEqual(fatos_sem_origem("Fica 15/01 às 08:10.", [SLOTS], ano=2026), set())

    def test_dia_que_a_agenda_nao_devolveu_continua_barrado(self):
        self.assertEqual(fatos_de_agenda(fatos_sem_origem("Fica 16/01 às 08:10.", [SLOTS], ano=2026)),
                         {"2026-01-16"})

    def test_ano_escrito_continua_conferido_por_inteiro(self):
        self.assertEqual(fatos_sem_origem("Fica 15/01/2028 às 08:10.", [SLOTS], ano=2026),
                         {"2028-01-15"})

    def test_conversa_de_horarios_em_janeiro_nao_vai_para_especialista(self):
        agente, enviado = roda([
            usa_tool("get_time_slots", {"date": "2027-01-15", **AREAS}),
            texto_do_modelo("Nessa sexta, dia *15 de janeiro*, temos horários das "
                            "*8h10* às *19h30*. Prefere manhã ou tarde?"),
        ], texto="Pode ser dia 15 de janeiro. Qual horário?")
        self.assertIn("8h10", enviado)
        self.assertNotIn("especialista", enviado)
        self.assertEqual(agente.anthropic.correcoes, [])
        self.assertFalse(atendimento.esta_com_pessoa(agente.sessao_salva))


class TestCalendarioComMes(unittest.TestCase):
    def test_dia_com_mes_por_extenso_nao_vira_o_proximo_dia(self):
        self.assertEqual(referencias("Pode ser dia 15 de janeiro", hoje=date(2026, 11, 28)), [])

    def test_dia_sozinho_continua_resolvido(self):
        self.assertEqual(referencias("Pode ser dia 15", hoje=date(2026, 11, 28)),
                         [("dia 15", [date(2026, 12, 15)])])


class TestValorJuntoDasDatas(unittest.TestCase):
    def test_fala_do_preco_junto_da_consulta_nao_se_perde(self):
        """Conversa de 26/11: preço escrito junto do check_availability."""
        agente, enviado = roda([
            usa_tool("calculate_discount", AREAS),
            {"content": [{"type": "text", "text": "Total: De R$ 335,00 por R$ 284,75. Vou ver as datas."},
                         {"type": "tool_use", "id": "t2", "name": "check_availability", "input": AREAS}],
             "stop_reason": "tool_use"},
            usa_tool("present_options", {"message": "Temos estas datas:", "options": OPCOES}),
            texto_do_modelo("Qual dessas datas fica melhor para você?"),
        ])
        self.assertIn("Total: De ~R$ 335,00~ por *R$ 284,75* (15% de desconto)", enviado)
        # Duas datas viram botões: o total abre o texto que vai acima deles.
        self.assertTrue(enviado.startswith("Total:"))

    def test_trava_de_data_apaga_a_fala_mas_o_valor_volta(self):
        """Conversa de 28/11: 'quer que eu veja as datas?' zerava o preço."""
        agente, enviado = roda([
            usa_tool("calculate_discount", AREAS),
            texto_do_modelo("Total: De R$ 335,00 por R$ 284,75. Quer que eu veja as datas disponíveis?"),
            usa_tool("check_availability", AREAS),
            usa_tool("present_options", {"message": "Datas:", "options": OPCOES}),
            texto_do_modelo("Alguma dessas datas fica boa pra você?"),
        ])
        self.assertTrue(agente.anthropic.correcoes)
        self.assertIn("R$ 284,75", enviado)
        self.assertEqual(enviado.count("R$ 284,75"), 1)

    def test_valor_ja_dito_nao_repete(self):
        _, enviado = roda([
            usa_tool("calculate_discount", AREAS),
            texto_do_modelo("Fica R$ 284,75 com 15% de desconto. Confirma essas áreas?"),
        ])
        self.assertEqual(enviado.count("284,75"), 1)
        self.assertNotIn("Total:", enviado)

    def test_recusa_da_tool_nao_vira_valor(self):
        _, enviado = roda([
            usa_tool("calculate_discount", AREAS),
            texto_do_modelo("Confirma essas duas áreas?"),
        ], resultados={"calculate_discount": {"error": "areas_nao_confirmadas"}})
        self.assertNotIn("Total", enviado)

    def test_recorrente_que_nao_perguntou_nao_ouve_valor(self):
        recorrente = {"encontrado": True, "sessoes_feitas": 3, "cadastro_completo": True}
        _, enviado = roda([
            usa_tool("calculate_discount", AREAS),
            texto_do_modelo("Combinado, virilha completa e axilas."),
        ], paciente=recorrente)
        self.assertNotIn("R$", enviado)


if __name__ == "__main__":
    unittest.main()
