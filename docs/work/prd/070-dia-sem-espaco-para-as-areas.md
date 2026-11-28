# PRD - 070 Dia sem espaço na agenda para a combinação de áreas

> Gerado na fase **Research**. Use como input para a fase Spec.

---

## 1. Objetivo

Quando a pessoa pede um dia que está aberto, mas cujos intervalos livres não
comportam a sessão das áreas dela, o bot passa a dizer: "não tem espaço na
agenda para essa combinação de áreas". Hoje ele diz que o dia "não está na
agenda".

---

## 2. Contexto (diagnóstico de 28/11, só leitura)

Conversa da Essência de 26 e 27/11:

- **Pedido:** a pessoa pediu o dia 8/12 duas vezes.
- **Sessão:** as áreas dela somam 50 min.
- **Agenda:** o dia 8 abre das 7h30 às 21h. Na hora da primeira oferta já tinha
  28 sessões, e o maior intervalo livre era de 45 min.

A agenda acertou ao não oferecer o dia, mas `check_availability` devolve só
os dias com vaga. Sem saber que o dia existe e está sem espaço, o modelo
deduziu que ele "não entrou na agenda" e reforçou "não é que lotou".

A regra 3 do bloco DATAS do prompt fixo mandava dizer "naquele dia não há
agenda" para toda data fora da lista.

A recepção depois ofereceu 8h50 e 15h15. Esses horários usam a tolerância de
sobreposição do painel (PRD 049), que o bot não tem, e a mensagem dela disse
que o bot "se confundiu".

---

## 3. Escopo

### Dentro

- **Engine:** `dias_com_e_sem_espaco(clinic, duração, max)` devolve os dias
  com espaço e os dias abertos que a oferta pulou por falta de espaço. Dia
  fechado (sem regra ou BLOCKED) não entra entre os sem espaço.
  `get_available_days_multi` passa a usar essa função, com a mesma oferta de
  antes.
- **`check_availability`:** ganha `dates_without_room_for_these_areas` (data e
  rótulo) e a instrução `about_dates_without_room`, mas só quando há dia
  pulado.
- **`get_time_slots`:** sem horário, diz o motivo:
  - `no_room_for_these_areas` para dia aberto sem espaço;
  - `clinic_closed_on_this_date` para dia fechado.
- **Prompt fixo (regra 3 de DATAS):** dia sem espaço é "não tem espaço na
  agenda para essa combinação de áreas", nunca "lotado" nem "não está na
  agenda". Os outros dias continuam "naquele dia não há agenda".

### Fora

- Tolerância de sobreposição no bot (PRD 049 é só do painel).
- Sugerir tirar uma área para caber no dia pedido.
- Grade de horários.

---

## 4. Decisões (André, 28/11)

- **D1:** a frase é "não tem espaço na agenda para essa combinação de áreas",
  não "lotado". Se a pessoa trocar as áreas e o dia aparecer, ela não estranha.

---

## 5. Critérios de aceite

- [x] Dia aberto com intervalos menores que a sessão volta em
      `dates_without_room_for_these_areas`; com sessão mais curta, o mesmo dia
      volta disponível.
- [x] Dia fechado não volta como sem espaço; `get_time_slots` diz fechado.
- [x] A oferta de dias disponíveis não muda.
- [x] A trava de proveniência não barra a frase sobre o dia sem espaço.
- [x] Testes do scheduler verdes; deploy em dev.

---

## Status

- [x] Spec gerada: `spec/070-dia-sem-espaco-para-as-areas.md`
- [x] Implementado em: 2026-11-28, em DEV (layer 233). Em PROD no mesmo dia: PR #289 mergeado (`355dc6f`), scheduler prod layer 186, código conferido no pacote das Lambdas.
- [x] Registrado em `TASKS_LOG.md`
