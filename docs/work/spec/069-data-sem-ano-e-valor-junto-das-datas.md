# Spec - 069 Data sem ano na trava de horários e valor junto das datas

- **PRD de origem:** `prd/069-data-sem-ano-e-valor-junto-das-datas.md`

## 1. `proveniencia.py`

- `fatos_sensiveis(texto, ano)` passa a chamar `_extrai`, que devolve
  `(achados, sem_ano)`. `sem_ano` contém as datas mencionadas só sem ano
  (numéricas ou por extenso). Se a mesma data também aparece com ano, ela não
  entra em `sem_ano`.
- `fatos_sem_origem` monta `dias_respaldados` com o `MM-DD` de toda data
  devolvida pelas tools. Uma data afirmada que está em `sem_ano` e cujo `MM-DD`
  está em `dias_respaldados` tem origem.
- O contrato de `fatos_sensiveis` não muda (`pergunta_de_data` o usa).

## 2. `resumo_do_valor.py`

- `do_resultado(r)`: devolve o resultado de `calculate_discount` quando é
  válido. Se houver `error` ou faltar `discounted_price_display`, devolve None.
- `falta_no_texto(r, *textos)`: compara o valor final com o dinheiro dos
  textos, usando `dinheiro_no_texto`, o mesmo normalizador da proveniência.
- `linha(r)`: com desconto, devolve `Total: De ~orig~ por *final* (N% de
  desconto)`. Sem desconto, devolve `Total: *final*`.

## 3. `conversation_agent.py`

- `desconto_do_turno` guarda o último `calculate_discount` do turno.
- Antes de `_build_outgoing`: calcula `abertura` com as exclusões do PRD §3 e
  loga `[ResumoDoValor]`.
- `_build_outgoing(..., abertura=None)` põe a abertura antes do texto: acima
  dos botões, antes da lista numerada ou como texto puro (`_com_abertura`).

## 4. `calendario.py`

- `_DIA_DO_MES` ganha a guarda negativa `(?!\s+de\s+<mês por extenso>)`.

## 5. Testes

Ficam em `test_data_sem_ano_e_resumo_do_valor.py`, com os dois roteiros reais
e dados fictícios:
- trava de horários em janeiro;
- dia não devolvido continua barrado;
- data com ano escrito;
- preço junto da tool;
- preço apagado pela trava do PRD 064;
- valor já dito não repete;
- recusa da tool;
- paciente recorrente;
- calendário com e sem mês.
