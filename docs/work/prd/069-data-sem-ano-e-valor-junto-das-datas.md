# PRD - 069 Data sem ano na trava de horários e valor junto das datas

> Gerado na fase **Research**. Use como input para a fase Spec.

---

## 1. Objetivo

Corrigir três defeitos do bot achados em conversas reais da Nobre (26 e
28/11/2026):

1. **Data sem ano barra horário certo.** Uma pergunta de horário em janeiro
   ia para uma especialista, embora o bot tivesse os horários.
2. **O valor com desconto não chega antes das datas.** O bot escrevia o resumo
   do preço e a paciente recebia só as datas.
3. **O calendário lê "dia 15 de janeiro" como "próximo dia 15".**

---

## 2. Contexto (diagnóstico de 28/11, só leitura)

### 2.1 Trava de horários

`proveniencia` confere cada data e horário da resposta contra o que as tools
devolveram. Quando a data vem sem ano ("15 de janeiro", "15/01"), ela recebe o
ano corrente. Com isso, "15 de janeiro" escrito em novembro vira `2026-01-15` e
nunca bate com o `2027-01-15` da agenda.

O bot é mandado refazer a resposta. Na segunda vez o bloqueio é definitivo e a
conversa vai para uma pessoa (`agenda_sem_respaldo`).

O defeito sempre existiu, mas só aparece quando a agenda tem datas do ano
seguinte. Desde 24/11 houve 4 conversas entregues a uma pessoa e 3 refeitas.

As datas no banco já têm o ano (`rule_date = 2027-01-15`). O ano falta no texto
do bot, e é assim que se fala no WhatsApp.

### 2.2 Valor antes das datas

Nos dois casos, o modelo escreveu "De R$ X por R$ Y" e o texto se perdeu:

- **26/11:** o preço foi escrito junto da chamada a `check_availability`. Esse
  texto é tratado como narração de intenção, e só a fala final sai ("Qual
  dessas datas...").
- **28/11:** o preço terminava em "Quer que eu veja as datas disponíveis?". A
  trava de data sem consulta (PRD 064) apagou a fala inteira, preço junto, e
  mandou consultar. A fala refeita trouxe só as datas.

### 2.3 Calendário

O padrão `dia N` não olha o que vem depois. Em "Pode ser dia 15 de janeiro",
o bloco de contexto disse ao modelo que "dia 15" era 15/12.

### 2.4 Fora do defeito

A pessoa de 26/11 recebeu só 1 horário em 03/12 e 2 em 04/12, e esses números
estão certos:

- **Dias abertos:** a Nobre só abre 03/12, 04/12, 15/01 e 29/01.
- **Ocupação:** 03/12 e 04/12 têm 33 sessões marcadas.
- **Duração:** as 5 áreas dela somam 65 min.

---

## 3. Escopo

### Dentro

- **Proveniência:** data sem ano vale pelo dia e mês. Ela tem origem se alguma
  tool devolveu o mesmo dia e mês, de qualquer ano. Data com ano escrito
  continua conferida por inteiro.
- **Resumo do valor:** se o turno chamou `calculate_discount` com sucesso e a
  mensagem que sai não traz o valor final, o código acrescenta no começo a
  linha `Total: De ~R$ X~ por *R$ Y* (N% de desconto)`, montada do resultado
  da tool. A linha não entra nestes casos:
  - handoff;
  - pergunta de esclarecimento;
  - paciente recorrente que não perguntou o valor (mesma regra da trava
    `[Valor]`).
- **Calendário:** `dia N de <mês>` não vira referência relativa.

### Fora

- Mudar as travas de data sem consulta e de narração de intenção. Estão certas
  para o que vigiam.
- A grade de horários (anda de duração em duração) e a agenda da Nobre.

---

## 4. Arquivos

| Caminho | Tipo |
|---|---|
| `scheduler/src/services/proveniencia.py` | modificar |
| `scheduler/src/services/resumo_do_valor.py` | criar |
| `scheduler/src/services/conversation_agent.py` | modificar |
| `scheduler/src/services/calendario.py` | modificar |
| `scheduler/tests/unit/test_data_sem_ano_e_resumo_do_valor.py` | criar |

---

## 5. Decisões (André, 28/11)

- **D1:** comparar só dia e mês, em vez de adivinhar o ano. Com a agenda
  limitada a poucos meses à frente, não há dois "15/01" em jogo.
- **D2:** o valor é garantido pelo código, sem afrouxar as travas.

---

## 6. Critérios de aceite

- [x] "15 de janeiro" / "15/01" com a tool devolvendo `2027-01-15` não bloqueia
      nem refaz a resposta.
- [x] Dia que a tool não devolveu continua bloqueado.
- [x] Os dois roteiros reais (preço junto da tool; preço apagado pela trava)
      entregam o valor antes das datas, uma vez só.
- [x] Recorrente que não perguntou não ouve valor; recusa da tool não vira
      valor.
- [x] Testes do scheduler verdes; deploy em dev.

---

## Status

- [x] Spec gerada: `spec/069-data-sem-ano-e-valor-junto-das-datas.md`
- [x] Implementado em: 2026-11-28, em DEV (layer 232). Em PROD no mesmo dia: PR #287 mergeado (`197fa0e`), scheduler prod layer 185, código conferido no pacote das Lambdas.
- [x] Registrado em `TASKS_LOG.md`
