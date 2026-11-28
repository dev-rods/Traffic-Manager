# Spec - 070 Dia sem espaço na agenda para a combinação de áreas

- **PRD de origem:** `prd/070-dia-sem-espaco-para-as-areas.md`

| Arquivo | Alteração |
|---|---|
| `scheduler/src/services/availability_engine.py` | `dias_com_e_sem_espaco`, que usa `get_days_status` (CLOSED, FULL ou AVAILABLE) dia a dia nos dias candidatos e para quando completa `max_dates` dias com espaço. Uma falha num dia pula o dia. `get_available_days_multi` delega para essa função. |
| `scheduler/src/services/ai_tools.py` | Constante `SOBRE_DIA_SEM_ESPACO`. Em `check_availability`, as chaves `dates_without_room_for_these_areas` e `about_dates_without_room` (só com dia pulado). Em `get_time_slots`, quando não há horário, `no_room_for_these_areas` ou `clinic_closed_on_this_date`. |
| `scheduler/src/services/conversation_agent.py` | Regra 3 do bloco DATAS do prompt fixo. |
| `scheduler/tests/unit/test_dia_sem_espaco_para_as_areas.py` | Engine com banco falso (o caso de 26/11 com dados fictícios), as duas tools e a proveniência. |
| `scheduler/tests/unit/test_link_primeiro.py` | O mock passa a ser de `dias_com_e_sem_espaco`. |
