import logging
from datetime import datetime, date, time, timedelta
from typing import Dict, List, Optional

from src.services import relogio
from src.services.db.postgres import PostgresService

logger = logging.getLogger(__name__)

# Horizonte de busca por dias disponíveis, em dias corridos a partir de hoje.
MAX_SEARCH_DAYS = 90
# Quantos dias com horário o bot e o site oferecem quando a clínica não configurou.
PADRAO_DATAS_FUTURAS = 5
# Hoje, um horário só vale se começa pelo menos isto depois de agora: a pessoa
# precisa conseguir chegar. Em 16/12/2026 às 13:20 o bot ofereceu 07:55 de
# hoje a uma paciente (a grade do dia vinha inteira, desde a abertura); ela
# respondeu "mas é hoje!" e a recepção teve de assumir.
ANTECEDENCIA_MINIMA_MIN = 30


class AvailabilityEngine:

    def __init__(self, db: PostgresService, ignorar_agendamento: Optional[str] = None):
        self.db = db
        # Remarcacao pelo site (PRD 035): o proprio agendamento nao ocupa a
        # agenda que esta sendo oferecida a ele, senao mover 10:00 para 10:30
        # no mesmo dia colide consigo mesmo. `reschedule_appointment` ja
        # exclui o proprio id ao conferir conflito; aqui e a grade que a
        # pessoa ve. Atributo da instancia, e nao parametro de cada metodo,
        # porque a instancia vive uma requisicao e a grade passa por
        # `janela_do_site` -> `get_days_status` -> `_janelas_das_regras`.
        self.ignorar_agendamento = ignorar_agendamento
        # Duração do serviço e buffer da clínica não mudam entre as datas de uma
        # mesma busca, mas eram relidos a cada dia verificado. Memorizar por
        # instância corta 2 das 5 queries por data. A instância vive o tempo de
        # uma requisição, então não há risco de servir valor obsoleto.
        self._duracao_servico = {}
        self._buffer_clinica = {}

    def _get_service_duration(self, service_id: str) -> Optional[int]:
        if service_id not in self._duracao_servico:
            rows = self.db.execute_query(
                "SELECT duration_minutes FROM scheduler.services WHERE id = %s::uuid AND active = TRUE",
                (service_id,),
            )
            self._duracao_servico[service_id] = rows[0]["duration_minutes"] if rows else None
        return self._duracao_servico[service_id]

    def _clinica(self, clinic_id: str) -> dict:
        """Buffer e fuso da clínica, lidos uma vez por instância."""
        if clinic_id not in self._buffer_clinica:
            rows = self.db.execute_query(
                "SELECT buffer_minutes, timezone FROM scheduler.clinics WHERE clinic_id = %s AND active = TRUE",
                (clinic_id,),
            )
            linha = rows[0] if rows else {}
            self._buffer_clinica[clinic_id] = {
                "buffer_minutes": linha.get("buffer_minutes", 10) if linha else 10,
                "timezone": linha.get("timezone") if linha else None,
            }
        return self._buffer_clinica[clinic_id]

    def _get_buffer_minutes(self, clinic_id: str) -> int:
        return self._clinica(clinic_id)["buffer_minutes"]

    def _minimo_de_hoje(self, clinic_id: str, target_date: str) -> Optional[int]:
        """O primeiro minuto do dia que ainda vale, quando `target_date` é hoje
        no fuso da clínica; None para qualquer outro dia.

        A regra "o que já passou não é horário" vivia só no caminho do site
        (`get_days_status` com `a_partir_de`). O bot usa `get_available_slots_multi`
        e `cabe_no_horario`, que devolviam o dia inteiro. Agora os três cortam
        aqui, e um chamador novo herda a regra sem saber dela.
        """
        fuso = self._clinica(clinic_id)["timezone"]
        agora = relogio.agora_na_clinica(fuso)
        if target_date != agora.date().isoformat():
            return None
        return relogio.minutos_de_agora(agora) + ANTECEDENCIA_MINIMA_MIN

    def datas_com_regra(self, clinic_id: str, inicio: date, horizonte_dias: int) -> List[str]:
        """Como `_candidate_dates`, mas `inicio` (hoje) entra: o site oferece
        hoje com os horários que ainda não passaram; o bot começa em amanhã."""
        return self._candidate_dates(clinic_id, inicio, horizonte_dias, inclui_inicio=True)

    def _candidate_dates(self, clinic_id: str, start: date, horizon_days: int,
                         inclui_inicio: bool = False) -> List[str]:
        """Datas do horizonte que têm alguma regra de disponibilidade.

        Resolve numa única query quais dias sequer podem ter horário, em vez de
        perguntar dia a dia. Cada verificação de dia custa 5 queries, então varrer
        90 dias custava ~450 idas ao banco — mais de 80s numa clínica que atende
        em poucas datas fixas por mês. Filtrando antes, só os dias com regra são
        calculados.
        """
        end = start + timedelta(days=horizon_days)
        rows = self.db.execute_query(
            """
            SELECT day_of_week, rule_date FROM scheduler.availability_rules
            WHERE clinic_id = %s AND active = TRUE
              AND (rule_date IS NULL OR rule_date BETWEEN %s AND %s)
            """,
            (clinic_id, start, end),
        )
        if not rows:
            return []

        datas_fixas = {r["rule_date"] for r in rows if r.get("rule_date")}
        dias_semana = {r["day_of_week"] for r in rows if r.get("day_of_week") is not None}

        candidatas = []
        for i in range(0 if inclui_inicio else 1, horizon_days + 1):
            alvo = start + timedelta(days=i)
            # day_of_week no banco: 0=domingo ... 6=sábado
            if alvo in datas_fixas or (alvo.isoweekday() % 7) in dias_semana:
                candidatas.append(alvo.strftime("%Y-%m-%d"))
        return candidatas

    def excluindo(self, appointment_id):
        """O mesmo engine, sem contar `appointment_id` como ocupado.

        Para a agenda vista por quem JA TEM sessao: ate 09/11/2026 o bot
        respondia "14:50 nao cabe" a paciente que estava nas 14:50 - a vaga
        era dela. Nova instancia, nao mutacao: o engine do bot e compartilhado
        entre turnos (agent_runner.montar_agente), e dois turnos nao podem
        disputar o mesmo atributo. O site passa o id no construtor (PRD 035);
        este e o mesmo mecanismo visto do lado da conversa.
        """
        return AvailabilityEngine(self.db, ignorar_agendamento=appointment_id)

    def get_available_slots(self, clinic_id: str, target_date: str, service_id: str) -> List[str]:
        try:
            # 1. Fetch service duration
            duration_minutes = self._get_service_duration(service_id)
            if duration_minutes is None:
                logger.warning(f"[AvailabilityEngine] Servico {service_id} nao encontrado")
                return []

            # 2. Fetch clinic buffer
            buffer_minutes = self._get_buffer_minutes(clinic_id)

            # 3. Parse date and get day_of_week (DB stores 0=Sunday, 1=Monday, ..., 6=Saturday)
            dt = datetime.strptime(target_date, "%Y-%m-%d").date()
            day_of_week = dt.isoweekday() % 7  # 0=Sunday, 1=Monday, ..., 6=Saturday

            # 4. Fetch availability rules for this day (recurring + fixed-date)
            rules = self.db.execute_query(
                """
                SELECT start_time, end_time, rule_date FROM scheduler.availability_rules
                WHERE clinic_id = %s AND active = TRUE
                  AND (day_of_week = %s OR rule_date = %s)
                """,
                (clinic_id, day_of_week, target_date),
            )
            if not rules:
                return []

            # Fixed-date rules take priority over recurring day_of_week rules
            fixed_rules = [r for r in rules if r.get("rule_date")]
            if fixed_rules:
                rules = fixed_rules

            # 5. Check availability exceptions
            exceptions = self.db.execute_query(
                """
                SELECT exception_type, start_time, end_time FROM scheduler.availability_exceptions
                WHERE clinic_id = %s AND exception_date = %s
                """,
                (clinic_id, target_date),
            )

            for exc in exceptions:
                if exc["exception_type"] == "BLOCKED":
                    return []
                elif exc["exception_type"] == "SPECIAL_HOURS":
                    rules = [{"start_time": exc["start_time"], "end_time": exc["end_time"]}]

            # 6. Fetch existing confirmed appointments for this date
            appointments = self.db.execute_query(
                """
                SELECT start_time, end_time FROM scheduler.appointments
                WHERE clinic_id = %s AND appointment_date = %s AND status = 'CONFIRMED'
                """,
                (clinic_id, target_date),
            )

            # 7. Calculate free windows and generate slots in gaps
            free_windows = self._calculate_free_windows(rules, appointments, buffer_minutes)
            slot_minutes = self._generate_slots_in_windows(free_windows, duration_minutes, buffer_minutes)

            return [_minutes_to_time_str(s) for s in self._so_o_que_ainda_vale(clinic_id, target_date, slot_minutes)]

        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao calcular slots: {e}")
            return []

    def get_available_days(self, clinic_id: str, service_id: str, max_dates: Optional[int] = None) -> List[str]:
        try:
            if max_dates is None:
                max_dates = self._get_max_future_dates(clinic_id)

            today = relogio.hoje_na_clinica()
            available_days = []

            for target_str in self._candidate_dates(clinic_id, today, MAX_SEARCH_DAYS):
                if len(available_days) >= max_dates:
                    break
                if self.get_available_slots(clinic_id, target_str, service_id):
                    available_days.append(target_str)

            return available_days

        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao buscar dias disponiveis: {e}")
            return []

    def get_available_slots_multi(self, clinic_id: str, target_date: str, total_duration: int) -> List[str]:
        """Calculate available slots using a direct duration value (sum of selected services).

        A lista anda de `duracao + buffer` em `duracao + buffer` a partir do
        inicio de cada janela livre. E uma GRADE, nao a lista de todo horario
        que cabe: numa janela 16:25-18:25 com sessao de 35 min ela devolve
        16:25, 17:00 e 17:35, e 17:45 nao aparece embora caiba. Quem pergunta
        por um horario exato usa `cabe_no_horario`. Ver PR do dia 06/10/2026
        (Olivia, dia 21/10 as 17:45).
        """
        try:
            free_windows, buffer_minutes = self.janelas_livres(clinic_id, target_date)
            slot_minutes = self._generate_slots_in_windows(free_windows, total_duration, buffer_minutes)
            return [_minutes_to_time_str(s) for s in self._so_o_que_ainda_vale(clinic_id, target_date, slot_minutes)]
        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao calcular slots multi: {e}")
            return []

    def _so_o_que_ainda_vale(self, clinic_id: str, target_date: str, slot_minutes: List[int]) -> List[int]:
        minimo = self._minimo_de_hoje(clinic_id, target_date)
        if minimo is None:
            return slot_minutes
        return [m for m in slot_minutes if m >= minimo]

    def cabe_no_horario(self, clinic_id: str, target_date: str, total_duration: int, hora: str) -> bool:
        """A sessao de `total_duration` minutos cabe comecando exatamente em `hora`?

        Confere contra as janelas livres, nao contra a grade: a grade e um
        conjunto de sugestoes, e a pergunta "tem 17:45?" tem resposta
        independente de 17:45 estar entre as sugestoes. Falha fechada: erro
        ou hora ilegivel e "nao cabe".
        """
        try:
            inicio = _time_to_minutes(hora)
            minimo = self._minimo_de_hoje(clinic_id, target_date)
            if minimo is not None and inicio < minimo:
                return False
            free_windows, _ = self.janelas_livres(clinic_id, target_date)
            return any(
                w_inicio <= inicio and inicio + total_duration <= w_fim
                for w_inicio, w_fim in free_windows
            )
        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao conferir {hora} em {target_date}: {e}")
            return False

    def _regras_do_dia(self, clinic_id: str, target_date: str) -> Optional[list]:
        """Os intervalos de atendimento do dia, ou None quando a clinica nao abre.

        Regras recorrentes e de data fixa (a fixa vence), depois as excecoes:
        BLOCKED fecha o dia, SPECIAL_HOURS troca o horario. E a parte da agenda
        que distingue "fechado" de "lotado" - por isso separada das janelas.
        """
        dt = datetime.strptime(target_date, "%Y-%m-%d").date()
        day_of_week = dt.isoweekday() % 7

        rules = self.db.execute_query(
            """
            SELECT start_time, end_time, rule_date FROM scheduler.availability_rules
            WHERE clinic_id = %s AND active = TRUE
              AND (day_of_week = %s OR rule_date = %s)
            """,
            (clinic_id, day_of_week, target_date),
        )
        if not rules:
            return None

        # Fixed-date rules take priority over recurring day_of_week rules
        fixed_rules = [r for r in rules if r.get("rule_date")]
        if fixed_rules:
            rules = fixed_rules

        exceptions = self.db.execute_query(
            """
            SELECT exception_type, start_time, end_time FROM scheduler.availability_exceptions
            WHERE clinic_id = %s AND exception_date = %s
            """,
            (clinic_id, target_date),
        )

        for exc in exceptions:
            if exc["exception_type"] == "BLOCKED":
                return None
            elif exc["exception_type"] == "SPECIAL_HOURS":
                rules = [{"start_time": exc["start_time"], "end_time": exc["end_time"]}]

        return rules

    def _janelas_das_regras(self, clinic_id: str, target_date: str, rules: list, buffer_minutes: int) -> List[tuple]:
        """Os intervalos do dia menos os agendamentos confirmados."""
        sql = """
            SELECT start_time, end_time FROM scheduler.appointments
            WHERE clinic_id = %s AND appointment_date = %s AND status = 'CONFIRMED'
            """
        params = (clinic_id, target_date)
        if self.ignorar_agendamento:
            sql += " AND id <> %s::uuid"
            params += (self.ignorar_agendamento,)
        appointments = self.db.execute_query(sql, params)
        return self._calculate_free_windows(rules, appointments, buffer_minutes)

    def janelas_livres(self, clinic_id: str, target_date: str):
        """(janelas livres em minutos, buffer) do dia: regras menos excecoes
        menos agendamentos confirmados. Lista vazia quando o dia esta fechado."""
        try:
            buffer_minutes = self._get_buffer_minutes(clinic_id)
            rules = self._regras_do_dia(clinic_id, target_date)
            if rules is None:
                return [], buffer_minutes
            return self._janelas_das_regras(clinic_id, target_date, rules, buffer_minutes), buffer_minutes

        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao calcular janelas livres: {e}")
            return [], 0

    def get_available_days_multi(self, clinic_id: str, total_duration: int, max_dates: Optional[int] = None) -> List[str]:
        """Find available days using a direct duration value (sum of selected services)."""
        return self.dias_com_e_sem_espaco(clinic_id, total_duration, max_dates)[0]

    def dias_com_e_sem_espaco(self, clinic_id: str, total_duration: int,
                              max_dates: Optional[int] = None):
        """(dias com espaço, dias abertos sem espaço) para uma sessão desta duração.

        "Sem espaço" é dia que a clínica abre, mas cujas janelas livres não
        comportam a sessão. Não é dia fechado nem dia lotado: com outra
        combinação de áreas (sessão mais curta) ele pode caber. Em 26/11/2026,
        sem essa distinção, o bot disse a uma paciente que o dia 8 "não entrou
        na agenda" quando ele só não tinha 50 min seguidos (PRD 070).

        Só entram os dias varridos até completar `max_dates` dias com espaço,
        isto é, os que a oferta pulou. Falha num dia pula o dia, como antes.
        """
        try:
            if max_dates is None:
                max_dates = self._get_max_future_dates(clinic_id)
            today = relogio.hoje_na_clinica()
            com, sem = [], []
            for target_str in self._candidate_dates(clinic_id, today, MAX_SEARCH_DAYS):
                if len(com) >= max_dates:
                    break
                try:
                    status = self.get_days_status(clinic_id, [target_str], total_duration)[target_str]["status"]
                except Exception as e:
                    logger.error(f"[AvailabilityEngine] Erro no dia {target_str}: {e}")
                    continue
                if status == "AVAILABLE":
                    com.append(target_str)
                elif status == "FULL" and len(sem) < max_dates:
                    sem.append(target_str)
            return com, sem

        except Exception as e:
            logger.error(f"[AvailabilityEngine] Erro ao buscar dias disponiveis multi: {e}")
            return [], []

    def get_days_status(self, clinic_id: str, dates: List[str], duration_minutes: int,
                        a_partir_de: Optional[Dict[str, int]] = None) -> Dict[str, dict]:
        """Status por dia (CLOSED | FULL | AVAILABLE) + horários livres, para uma lista de datas.

        A mesma agenda de `janelas_livres` (e portanto de `get_available_slots_multi`,
        que o bot usa), sem descartar o motivo de "sem horário": distingue clínica
        fechada nesse dia (sem regra / bloqueada) de clínica aberta com a agenda
        cheia - usado pelo site público. Era uma cópia das mesmas queries; agora
        chama as mesmas funções, e uma mudança na regra de agenda vale para os dois.

        `a_partir_de` ({data: minutos do dia}) corta os horários que já passaram:
        hoje às 14h, 9h não é horário disponível.
        """
        buffer_minutes = self._get_buffer_minutes(clinic_id)
        corte = a_partir_de or {}

        result: Dict[str, dict] = {}
        for target_date in dates:
            rules = self._regras_do_dia(clinic_id, target_date)
            if rules is None:
                result[target_date] = {"status": "CLOSED", "slots": []}
                continue

            free_windows = self._janelas_das_regras(clinic_id, target_date, rules, buffer_minutes)
            slot_minutes = self._generate_slots_in_windows(free_windows, duration_minutes, buffer_minutes)
            minimo = corte.get(target_date)
            if minimo is not None:
                slot_minutes = [m for m in slot_minutes if m >= minimo]
            slots = [_minutes_to_time_str(m) for m in slot_minutes]

            result[target_date] = {
                "status": "AVAILABLE" if slots else "FULL",
                "slots": slots,
            }

        return result

    @staticmethod
    def _calculate_free_windows(rules: list, appointments: list, buffer_minutes: int) -> List[tuple]:
        """Calculate free time windows by subtracting appointments (with buffer) from rules."""
        # Build sorted list of blocked intervals from appointments
        blocked = []
        for appt in appointments:
            appt_start = _time_to_minutes(appt["start_time"])
            appt_end = _time_to_minutes(appt["end_time"])
            blocked.append((max(0, appt_start - buffer_minutes), appt_end + buffer_minutes))
        blocked.sort()

        free_windows = []
        for rule in rules:
            rule_start = _time_to_minutes(rule["start_time"])
            rule_end = _time_to_minutes(rule["end_time"])

            # Subtract each blocked interval from the rule window
            current_start = rule_start
            for block_start, block_end in blocked:
                if block_end <= current_start:
                    continue
                if block_start >= rule_end:
                    break
                # There's a free gap before this blocked interval
                if block_start > current_start:
                    free_windows.append((current_start, min(block_start, rule_end)))
                current_start = max(current_start, block_end)

            # Remaining window after last blocked interval
            if current_start < rule_end:
                free_windows.append((current_start, rule_end))

        return free_windows

    @staticmethod
    def _generate_slots_in_windows(free_windows: list, duration: int, buffer: int) -> List[int]:
        """Generate slot start times within each free window."""
        slots = []
        for window_start, window_end in free_windows:
            current = window_start
            while current + duration <= window_end:
                slots.append(current)
                current += duration + buffer
        return slots

    def _get_max_future_dates(self, clinic_id: str) -> int:
        clinic = self.db.execute_query(
            "SELECT max_future_dates FROM scheduler.clinics WHERE clinic_id = %s",
            (clinic_id,),
        )
        return (clinic[0].get("max_future_dates") or PADRAO_DATAS_FUTURAS) if clinic else PADRAO_DATAS_FUTURAS


def _time_to_minutes(t) -> int:
    if isinstance(t, time):
        return t.hour * 60 + t.minute
    elif isinstance(t, timedelta):
        total_seconds = int(t.total_seconds())
        return total_seconds // 60
    elif isinstance(t, str):
        parts = t.split(":")
        return int(parts[0]) * 60 + int(parts[1])
    return 0


def _minutes_to_time_str(minutes: int) -> str:
    minutes = int(minutes)
    h = minutes // 60
    m = minutes % 60
    return f"{h:02d}:{m:02d}"
