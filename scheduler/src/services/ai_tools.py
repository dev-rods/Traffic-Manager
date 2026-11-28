import json
import uuid
import logging
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from src.services.confirmacao_de_areas import (
    areas_conversadas,
    recado_de_recusa,
    separa,
)
from src.services.areas_ambiguas import pendencias as ambiguidades_pendentes
from src.services.combos import troca_no_catalogo as troca_combos_no_catalogo
from src.services.areas_ambiguas import recado_de_recusa as recado_de_ambiguidade
from src.services.bot_policy import (
    MOTIVOS_DO_MODELO,
    MOTIVOS_LEGIVEIS,
    MOTIVO_PEDIDO,
    MOTIVO_SEM_RESPOSTA,
    MOTIVO_INCOMPREENSAO,
)
from src.services import desambiguacao
from src.services import policy_do_faq
from src.services.calendario import hoje_brt
from src.services.idade import (
    dias_para_a_maioridade,
    e_menor_de_idade,
    em_anos as idade_em_anos,
    em_dias as idade_em_dias,
    para_data,
)
from src.services.desconto_personalizado import aplica as aplica_desconto
from src.services.desconto_personalizado import do_paciente as desconto_do_paciente
from src.services.primeira_visita import e_primeira_visita
from src.services.politica_de_desconto import decide as decide_desconto
from src.services.duration_rules import calcula_duracao
from src.services.identificacao_de_paciente import identificar as identificar_paciente
from src.services.autoatendimento import link_ja_foi
from src.services.appointment_service import OutraSessaoFutura, SessaoNoMesmoMes

logger = logging.getLogger(__name__)


_PT_WEEKDAY_SHORT = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
_PT_MONTH = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]


def _anota_combos(resultado, trocas):
    """O modelo precisa saber que trocou, para confirmar com a pessoa pelo
    nome certo e nao anunciar as duas separadas."""
    if trocas and isinstance(resultado, dict) and not resultado.get("error"):
        resultado["combos_aplicados"] = [
            {"de": t["de"], "para": t["para"], "economia_cents": t["economia_cents"]}
            for t in trocas
        ]
        resultado["o_que_dizer"] = (
            "As areas abaixo foram unidas num combo do cadastro, mais barato que "
            "a soma. Ao confirmar com a pessoa, use o nome do combo: "
            + "; ".join(f"{' + '.join(t['de'])} -> {t['para']}" for t in trocas)
        )
    return resultado


def _mesmo_mes(data_a, data_b) -> bool:
    """Mesmo ano-mes em datas ISO (PRD 056). Ilegivel nao e igual."""
    a, b = str(data_a or ""), str(data_b or "")
    return len(a) >= 7 and len(b) >= 7 and a[:7] == b[:7]


def _sessao_do_existente(existente):
    """A linha do servico (`SessaoNoMesmoMes.existente`) no dialeto das tools."""
    return {
        "appointment_id": str(existente.get("id")),
        "date": str(existente.get("appointment_date")),
        "time": str(existente.get("start_time"))[:5],
        "areas": existente.get("areas_display"),
    }


def _normaliza_hora(valor) -> Optional[str]:
    """'17:45', '17h45', '17:45h', '17h' -> 'HH:MM'. Lixo -> None."""
    if not valor:
        return None
    m = re.match(r"^\s*(\d{1,2})\s*[:hH]\s*(\d{2})?\s*[hH]?\s*$", str(valor))
    if not m:
        return None
    h, mm = int(m.group(1)), int(m.group(2) or 0)
    if not (0 <= h <= 23 and 0 <= mm <= 59):
        return None
    return f"{h:02d}:{mm:02d}"


# Dia aberto cuja agenda nao comporta a sessao destas areas (PRD 070). A frase
# e "sem espaco para essa combinacao de areas", nunca "lotado": se a pessoa
# tirar uma area o dia pode aparecer, e "lotado" faria isso parecer erro.
SOBRE_DIA_SEM_ESPACO = (
    "These days are open, but the agenda has no room for THIS combination of "
    "areas (the session does not fit in the free gaps). If the patient asks "
    "about one of them, say in Portuguese that there is no room in the agenda "
    "for this combination of areas (\"não tem espaço na agenda para essa "
    "combinação de áreas\"). Never say the day is not on the agenda, does not "
    "exist, is closed, or is full/sold out (lotado). Then offer the available "
    "dates."
)


def _format_pt_br_date_label(iso_date: str) -> str:
    """Format an ISO date (YYYY-MM-DD) as 'Terça, 12 de maio' (PT-BR)."""
    try:
        d = datetime.strptime(iso_date, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return iso_date
    weekday = _PT_WEEKDAY_SHORT[d.weekday()]
    month = _PT_MONTH[d.month - 1]
    return f"{weekday}, {d.day} de {month}"


# ──────────────────────────────────────────────
# Tool definitions (OpenAI function calling format)
# ──────────────────────────────────────────────

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "list_services",
            "description": "List all active services offered by the clinic. Returns service name, description, and base price.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_areas",
            "description": "List available treatment areas for given services. Only call this when the patient has confirmed they want to BOOK an appointment and the service has been identified. Do NOT call for questions/doubts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "UUIDs (format: xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx) of the services, as returned by list_services. NEVER use service names or slugs.",
                    },
                },
                "required": ["service_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check which days have available slots for the selected areas. Only call AFTER the patient has selected areas and confirmed. Do NOT call for questions/doubts. Returns objects with `date` (YYYY-MM-DD, used internally) and `label` (PT-BR formatted, ALWAYS use this for display — never compute the weekday yourself).",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": "Areas the patient selected. The session duration is derived from these — never state or estimate a duration yourself.",
                    },
                },
                "required": ["service_area_pairs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_time_slots",
            "description": (
                "Get available time slots for a specific date and the selected areas. "
                "Only call AFTER the patient has chosen a date from check_availability. "
                "Returns `available_slots` (HH:MM strings, a GRID of suggestions - not "
                "every time that fits) and `date_label` (PT-BR formatted date - use for "
                "display). If the patient asked for a SPECIFIC time, pass it as "
                "`horario_pedido`: the result then says whether that exact time fits "
                "(`horario_pedido_disponivel`). Never tell the patient a time is "
                "unavailable only because it is not in the grid."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Date in YYYY-MM-DD format",
                    },
                    "horario_pedido": {
                        "type": "string",
                        "description": (
                            "The exact time the patient asked for, HH:MM, when they asked "
                            "for one (e.g. '17:45'). Omit when they did not."
                        ),
                    },
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": "Areas the patient selected. The session duration is derived from these — never state or estimate a duration yourself.",
                    },
                },
                "required": ["date", "service_area_pairs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sem_consulta_necessaria",
            "description": (
                "Declare that this message needs no data lookup — the patient is giving you "
                "registration details (name, birth date, CPF, e-mail), agreeing, thanking or "
                "chatting. Call this INSTEAD of answering directly when no other tool applies. "
                "Never call it to avoid looking something up: if the patient asked about price, "
                "schedule, duration, availability or anything about the procedure, the answer "
                "comes from a tool, not from you."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "motivo": {
                        "type": "string",
                        "description": "Why no lookup is needed, in a few words.",
                    },
                },
                "required": ["motivo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_duration",
            "description": "How long the session will take for the selected areas, in minutes. Call this before stating ANY duration to the patient — never add up area durations yourself and never answer from memory. Returns `total_duration_minutes`, already rounded and within the clinic limits.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": "Areas the patient selected.",
                    },
                },
                "required": ["service_area_pairs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            # A identidade e o que o modelo NAO tinha: 16 tools e nenhuma dizia
            # quem esta falando. Pre-carregada nas intencoes de agendamento
            # (roteador), entao chega antes de ele escrever.
            "name": "identificar_paciente",
            "description": (
                "Who this person is, from the clinic's records: whether they are "
                "a registered patient, their name, whether the registration is "
                "complete (cadastro_completo), how many sessions they have done "
                "and their next booked appointment. If cadastro_completo is true, "
                "never ask for name, birth date, CPF or email."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_appointments",
            "description": "Look up active appointments for the current patient by phone number.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_faq_answer",
            "description": "Search the clinic FAQ for an answer to the patient's question. ALWAYS call this FIRST when the patient asks a question (phrases with 'posso', 'pode', 'como funciona', 'quanto custa', 'é possível', etc.) BEFORE calling any booking tools.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The patient's question or topic to search for",
                    },
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_clinic_info",
            "description": "Get clinic information: name, address, phone, business hours.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": (
                "Book an appointment. Requires service areas, date and time. "
                "Registration data (full name, birth date, CPF, email) is only "
                "collected from people who are NOT yet registered: if "
                "identificar_paciente returned cadastro_completo=true, do not ask "
                "for any of it and do not pass it - the clinic already has it. "
                "Always call check_availability and get_time_slots before booking. "
                "Always call calculate_discount before booking to get the correct pricing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": "List of service-area pairs to book",
                    },
                    "date": {
                        "type": "string",
                        "description": "Appointment date in YYYY-MM-DD format",
                    },
                    "time": {
                        "type": "string",
                        "description": "Appointment start time in HH:MM format",
                    },
                    "full_name": {
                        "type": "string",
                        "description": (
                            "Patient's full name. Omit when identificar_paciente "
                            "found the patient: the name on file is used."
                        ),
                    },
                    "birth_date": {
                        "type": "string",
                        "description": "Patient's birth date in YYYY-MM-DD format",
                    },
                    "cpf": {
                        "type": "string",
                        "description": "Patient's CPF, digits only or formatted",
                    },
                    "email": {
                        "type": "string",
                        "description": "Patient's email address",
                    },
                    "discount_pct": {
                        "type": "integer",
                        "description": "Discount percentage from calculate_discount (0 if no discount)",
                    },
                    "discount_reason": {
                        "type": "string",
                        "description": "Discount reason from calculate_discount (e.g. 'first_session', 'tier_2')",
                    },
                    "original_price_cents": {
                        "type": "integer",
                        "description": "Original total price in cents before discount",
                    },
                    "final_price_cents": {
                        "type": "integer",
                        "description": "Final price in cents after discount",
                    },
                    "mais_uma": {
                        "type": "boolean",
                        "description": (
                            "Only after the tool asked 'remarcar ou mais uma?' and the "
                            "patient explicitly chose to KEEP the existing session AND book "
                            "this one too (different month). Never pass it on your own."
                        ),
                    },
                },
                "required": ["service_area_pairs", "date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "alterar_agendamento",
            "description": (
                "Edit the appointment the person ALREADY HAS: its areas, its date, its "
                "time, or all of them. Use it for ANY change to a booked session. Never "
                "use book_appointment for that: it creates a second appointment and "
                "leaves the first one on the agenda. Call lookup_appointments first to "
                "get the appointment_id. Keep the current date and time unless the "
                "person asks to move or the tool answers nao_cabe."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {
                        "type": "string",
                        "description": "UUID of the appointment to edit",
                    },
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": (
                            "The COMPLETE list of areas the session will have after the "
                            "change - not only the ones that change. Omit to keep the areas."
                        ),
                    },
                    "new_date": {
                        "type": "string",
                        "description": "New date in YYYY-MM-DD format. Omit to keep the date.",
                    },
                    "new_time": {
                        "type": "string",
                        "description": "New time in HH:MM format. Omit to keep the time.",
                    },
                },
                "required": ["appointment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel an existing appointment. Call lookup_appointments first to get the appointment_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {
                        "type": "string",
                        "description": "UUID of the appointment to cancel",
                    },
                },
                "required": ["appointment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_human_handoff",
            "description": "Transfer the conversation to a human attendant. Use when the patient explicitly asks, or when you cannot help after 2 attempts.",
            "parameters": {
                "type": "object",
                "properties": {
                    # Vocabulário FECHADO: o valor vira rótulo na fila do
                    # painel, e texto livre faria a fila falar uma língua
                    # diferente a cada conversa. Fora da lista cai no genérico.
                    # A régua está em bot_policy.MOTIVOS_LEGIVEIS.
                    "reason": {
                        "type": "string",
                        "enum": list(MOTIVOS_DO_MODELO),
                        "description": (
                            "Por que a conversa vai para uma pessoa. "
                            "procedimento_fora_do_escopo: perguntou sobre procedimento "
                            "que não é depilação a laser. faq_sem_resposta: dúvida que "
                            "o FAQ não cobre. pedido_da_paciente: ela pediu para falar "
                            "com alguém. incompreensao: você não entendeu mesmo depois de "
                            "pedir_esclarecimento (prefira essa tool; ela decide quando desistir)."
                        ),
                    },
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "present_options",
            "description": (
                "Present structured options to the patient. Use it ONLY for dates (the "
                "available_dates from check_availability) and times (the available_slots from "
                "get_time_slots). NEVER use it for services, treatment areas, variants of an area "
                "(e.g. virilha simples/cavada/completa) or yes/no questions: those are plain-text "
                "conversation. Up to 3 options go out as WhatsApp buttons; a tap "
                "comes back to you as the option's label. More than 3 go out as a numbered text list "
                "(1. label, 2. label, ...); if the patient answers with the number, it reaches you "
                "already converted to that option's label. Either way, the next message is her choice - "
                "do not treat it as unclear. `message` is the whole lead-in to the options; do not "
                "repeat or rephrase it in your reply text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "The message text to display above the options",
                    },
                    "options": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string", "description": "Unique option identifier"},
                                "label": {"type": "string", "description": "Display text (max 24 chars for WhatsApp buttons)"},
                            },
                            "required": ["id", "label"],
                        },
                        "description": "List of options to present as buttons",
                    },
                },
                "required": ["message", "options"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_discount",
            "description": "Calculate applicable discount for the patient based on clinic rules. Call this BEFORE showing the booking summary so you can display the correct price. Returns discount percentage, original price, and discounted price.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_area_pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service_id": {"type": "string"},
                                "area_id": {"type": "string"},
                            },
                            "required": ["service_id", "area_id"],
                        },
                        "description": "List of service-area pairs selected by the patient",
                    },
                },
                "required": ["service_area_pairs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_patient_age",
            "description": (
                "Calculate how old the patient will be ON THE SESSION DATE: age in days, "
                "age in full years, and whether they are under 18. NEVER compute age "
                "yourself — call this. Use it whenever the patient's age matters or when "
                "they mention being a minor, a student, or give a birth date."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_date": {
                        "type": "string",
                        "description": (
                            "Session date in YYYY-MM-DD. Defaults to today when the date "
                            "is not chosen yet."
                        ),
                    },
                    "birth_date": {
                        "type": "string",
                        "description": (
                            "Patient's birth date (YYYY-MM-DD or DD/MM/YYYY). Omit to use "
                            "the one already on file."
                        ),
                    },
                },
                "required": [],
            },
        },
    },
]


# ──────────────────────────────────────────────
# Format conversion helper
# ──────────────────────────────────────────────

def get_tool_definitions(format="anthropic", faq=None):
    """
    Return tool definitions in the requested format.

    - "openai": Original OpenAI function calling format
    - "anthropic": Anthropic tool use format

    `faq`: os itens do FAQ da clinica (policy_do_faq.itens). A tool
    `get_faq_answer` e montada POR CLINICA, com `enum` fechado dos
    `question_key`: o modelo escolhe o item, nunca descreve a pergunta. Sem
    itens (lista vazia ou None), a tool nao existe - e o modelo nao tem como
    responder duvida, que e o certo quando a clinica nao escreveu nada.
    """
    definicoes = [t for t in TOOL_DEFINITIONS if t["function"]["name"] != policy_do_faq.NOME_DA_TOOL]
    definicoes.append(desambiguacao.definicao_da_tool())
    do_faq = policy_do_faq.definicao_da_tool(faq or [])
    if do_faq:
        definicoes.append(do_faq)

    if format == "openai":
        return definicoes

    # Convert OpenAI format → Anthropic format
    anthropic_tools = []
    for tool in definicoes:
        func = tool["function"]
        anthropic_tools.append({
            "name": func["name"],
            "description": func["description"],
            "input_schema": func["parameters"],
        })
    return anthropic_tools


# ──────────────────────────────────────────────
# Tool Executor
# ──────────────────────────────────────────────

def _parece_uuid(valor) -> bool:
    try:
        uuid.UUID(str(valor))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _data_passada(iso):
    """O erro para `get_time_slots` quando a data ja passou; None se vale.

    Data ilegivel nao e tratada aqui (o motor responde como antes)."""
    dia = para_data(iso)
    hoje = hoje_brt()
    if dia is None or dia >= hoje:
        return None
    return {
        "error": (
            f"{iso} is in the past. Today is {hoje.isoformat()} "
            f"({_format_pt_br_date_label(hoje.isoformat())}). Use the current year "
            "and call get_time_slots again."
        ),
        "today": hoje.isoformat(),
    }


class ToolExecutor:
    """Executes AI tool calls by delegating to existing services."""

    def __init__(self, db, availability_engine, appointment_service):
        self.db = db
        self.availability_engine = availability_engine
        self.appointment_service = appointment_service

    def execute(self, tool_name, arguments, context):
        """
        Execute a tool and return the result dict.

        context must contain: clinic_id, phone
        """
        clinic_id = context["clinic_id"]
        phone = context.get("phone", "")

        logger.info(f"[ToolExecutor] Executing {tool_name} with args={json.dumps(arguments)[:200]}")

        try:
            handler = getattr(self, f"_tool_{tool_name}", None)
            if not handler:
                return {"error": f"Unknown tool: {tool_name}"}
            return handler(arguments, clinic_id, phone, context)
        except Exception as e:
            logger.error(f"[ToolExecutor] Error executing {tool_name}: {e}")
            return {"error": str(e)}

    def _engine_de(self, ctx):
        """A agenda vista pela pessoa deste turno: sem a sessao dela.

        `agendamento_futuro` vem de identificar_paciente e esta em todo ctx.
        Ate 09/11/2026 o bot respondia "14:50 nao cabe" a quem estava nas
        14:50 - a vaga era dela (PRD 045). Pelo ctx e nao por argumento: o
        modelo nao precisa saber que isso existe; e um fato sobre quem esta
        na conversa, nao uma escolha dele. Sem sessao, o engine de sempre.
        """
        futuro = self._sessao_futura(ctx)
        if futuro and self.availability_engine:
            return self.availability_engine.excluindo(futuro["id"])
        return self.availability_engine

    def _recusa_sem_o_link(self, nome_da_tool, phone, ctx):
        """Ate 25/11/2026 esta tool RECUSAVA check_availability e book_appointment
        a quem ja e paciente ate o bot mandar o link (PRD 046). A recusa chegava
        tarde: a pessoa ja tinha dito areas, dia e hora, e ouvia "faca pelo
        site" no lugar da confirmacao (PRD 064, caso 2).

        Quem decide agora e `caminho_de_agendamento.decide`, antes do modelo,
        e o bloco do prompt conduz. Aqui fica so a assercao: se o caminho era
        LINK_PRIMEIRO e o modelo chamou a tool mesmo assim, e violacao
        registrada para o eval, nunca recusa a pessoa. Devolve sempre None.
        """
        from src.services import caminho_de_agendamento as _cam
        if (ctx or {}).get("caminho") == _cam.LINK_PRIMEIRO:
            logger.warning(f"[Caminho] {phone}: VIOLAÇÃO - {nome_da_tool} com caminho=link_primeiro")
        return None

    def _sessao_futura(self, ctx):
        futuro = ((ctx or {}).get("paciente") or {}).get("agendamento_futuro")
        return futuro if isinstance(futuro, dict) and futuro.get("id") else None

    def _barra_areas_nao_conversadas(self, args, clinic_id, ctx):
        """Devolve o recado de recusa se houver area que ninguem conversou.

        None significa "pode seguir". A trava fica AQUI, na tool, e nao no
        prompt: em 11/09/2026 o prompt ja mandava confirmar as areas e o modelo
        escolheu tres por conta propria mesmo assim. Instrucao e pedido; tool
        que recusa e garantia.
        """
        pares = args.get("service_area_pairs") or []
        if not pares:
            return None

        turnos = ctx.get("turnos") or []
        if not turnos:
            # FALHA FECHADA. Sem transcricao nao da para verificar nada, e
            # deixar passar desligaria a trava em silencio - o bot voltaria a
            # inventar area e ninguem saberia, que e o defeito original.
            #
            # Barrar aqui e seguro porque so o agente usa este executor, e ele
            # sempre manda os turnos. A consulta obrigatoria chama as tools com
            # argumentos vazios, entao nem chega nesta linha.
            logger.error(
                "[Areas] chamada com pares mas SEM transcricao no contexto - "
                "barrando. Se isso aparece em producao, a fiacao quebrou."
            )
            return recado_de_recusa([])

        areas = self.db.execute_query(
            "SELECT id, name FROM scheduler.areas WHERE clinic_id = %s AND active = true",
            (clinic_id,),
        ) or []
        _, barrados = separa(pares, areas_conversadas(turnos, areas))
        if not barrados:
            # Conversada não quer dizer sem ambiguidade: "barriga" e "virilha"
            # cobrem mais de uma área vendida. Ver areas_ambiguas.
            pendentes = ambiguidades_pendentes(pares, areas, turnos)
            if pendentes:
                logger.warning(
                    f"[Areas] barradas por ambiguidade: "
                    f"{[p['area'] for p in pendentes]}"
                )
                return recado_de_ambiguidade(pendentes)
            return None

        por_id = {str(a["id"]): a["name"] for a in areas}
        nomes = [por_id.get(i, i) for i in barrados]
        logger.warning(
            f"[Areas] barradas por nao terem sido conversadas: {nomes}"
        )
        return recado_de_recusa(nomes)

    # ── Read-only tools ──

    def _tool_list_services(self, args, clinic_id, phone, ctx):
        rows = self.db.execute_query(
            """
            SELECT id, name, description, duration_minutes, price_cents
            FROM scheduler.services
            WHERE clinic_id = %s AND active = true
            ORDER BY name
            """,
            (clinic_id,),
        )
        services = []
        for r in rows:
            services.append({
                "id": str(r["id"]),
                "name": r["name"],
                "description": r.get("description") or "",
                "duration_minutes": r["duration_minutes"],
                "price_cents": r.get("price_cents"),
            })
        single_service = len(services) == 1
        return {"services": services, "single_service": single_service}

    def _tool_list_areas(self, args, clinic_id, phone, ctx):
        # Sem service_ids (ou com placeholder como "<UNKNOWN>", visto em prod
        # em 08/10/2026), usa todos os servicos ativos da clinica. Devolver
        # erro custava duas rodadas de ferramenta (list_services e de novo
        # list_areas) e ajudava a estourar o limite do turno.
        service_ids = [s for s in (args.get("service_ids") or []) if _parece_uuid(s)]
        if not service_ids:
            servicos = self._tool_list_services({}, clinic_id, phone, ctx).get("services") or []
            service_ids = [s["id"] for s in servicos]
            if not service_ids:
                return {"error": "a clinica nao tem servicos ativos", "areas": []}

        placeholders = ",".join(["%s"] * len(service_ids))
        rows = self.db.execute_query(
            f"""
            SELECT sa.id as service_area_id, sa.service_id, s.name as service_name,
                   sa.area_id, a.name as area_name,
                   COALESCE(sa.duration_minutes, s.duration_minutes) as duration_minutes,
                   COALESCE(sa.price_cents, s.price_cents) as price_cents
            FROM scheduler.service_areas sa
            JOIN scheduler.services s ON s.id = sa.service_id
            JOIN scheduler.areas a ON a.id = sa.area_id
            WHERE sa.service_id IN ({placeholders})
              AND sa.active = true AND s.active = true AND a.active = true
            ORDER BY a.display_order, a.name
            """,
            tuple(service_ids),
        )
        areas = []
        for r in rows:
            price_cents = r.get("price_cents")
            areas.append({
                "service_id": str(r["service_id"]),
                "area_id": str(r["area_id"]),
                "service_name": r["service_name"],
                "area_name": r["area_name"],
                # A duração por área não é exposta ao modelo de propósito. Ela é
                # insumo do cálculo, não resposta: vendo 10 min por área, ele
                # soma seis e diz 60, ou repete o 10 de uma área como se fosse a
                # sessão inteira - que na verdade é 15, o piso. A duração da
                # sessão vem de calculate_duration, e só de lá.
                "price_display": f"R$ {price_cents / 100:.2f}" if price_cents else None,
                "price_cents": price_cents,
            })
        return {"areas": areas}

    def _tool_check_availability(self, args, clinic_id, phone, ctx):
        recusa = self._recusa_sem_o_link("check_availability", phone, ctx)
        if recusa:
            return recusa
        if not self.availability_engine:
            return {"error": "Availability engine not available"}
        # A duração é derivada das áreas, nunca do que o modelo informa. Ver
        # duration_rules.py: ele já pediu horário para uma sessão de 4 minutos.
        total_duration = calcula_duracao(self.db, clinic_id, args.get("service_area_pairs"))
        days, sem_espaco = self._engine_de(ctx).dias_com_e_sem_espaco(clinic_id, total_duration)
        resultado = {
            "available_dates": [
                {"date": d, "label": _format_pt_br_date_label(d)} for d in days
            ]
        }
        # O dia aberto que a oferta pulou tem nome: sem ele o modelo deduz que
        # o dia "nao esta na agenda" (PRD 070).
        if sem_espaco:
            resultado["dates_without_room_for_these_areas"] = [
                {"date": d, "label": _format_pt_br_date_label(d)} for d in sem_espaco
            ]
            resultado["about_dates_without_room"] = SOBRE_DIA_SEM_ESPACO
        return resultado

    def _tool_get_time_slots(self, args, clinic_id, phone, ctx):
        recusa = self._barra_areas_nao_conversadas(args, clinic_id, ctx)
        if recusa:
            return recusa
        trocas = self._troca_por_combos(args, clinic_id)
        return _anota_combos(self._horarios(args, clinic_id, phone, ctx), trocas)

    def _horarios(self, args, clinic_id, phone, ctx):
        target_date = args.get("date")
        if not target_date:
            return {"error": "date is required"}
        # Data passada e erro, nao dia lotado. Em 23/11/2026 o modelo pediu
        # 2025-12-08 (sem a data de hoje no turno), recebeu [] e disse a
        # pessoa que nao havia horario em 08/12. O erro traz a data de hoje
        # para ele corrigir o ano sozinho.
        passada = _data_passada(target_date)
        if passada:
            return passada
        if not self.availability_engine:
            return {"error": "Availability engine not available"}
        total_duration = calcula_duracao(self.db, clinic_id, args.get("service_area_pairs"))
        engine = self._engine_de(ctx)
        slots = engine.get_available_slots_multi(clinic_id, target_date, total_duration)
        resultado = {
            "date": target_date,
            "date_label": _format_pt_br_date_label(target_date),
            "available_slots": slots,
        }
        # Sem horario, o motivo vai junto: dia aberto sem espaco para estas
        # areas nao e dia fechado (PRD 070).
        if not slots:
            try:
                status = engine.get_days_status(clinic_id, [target_date], total_duration)[target_date]["status"]
            except Exception as e:
                logger.error(f"[Slots] {phone}: nao consegui o motivo de {target_date} sem horario: {e}")
                status = None
            if status == "FULL":
                resultado["no_room_for_these_areas"] = True
                resultado["about_dates_without_room"] = SOBRE_DIA_SEM_ESPACO
            elif status == "CLOSED":
                resultado["clinic_closed_on_this_date"] = True

        # A grade sugere; ela nao responde "tem 17:45?". Em 06/10/2026 a
        # Olivia pediu 17:45 no dia 21/10, a janela 16:25-18:25 estava livre,
        # a grade de 35 em 35 devolveu 16:25, 17:00 e 17:35, e o bot disse que
        # 17:45 nao existia. Cabia. Quem pergunta por hora exata recebe a
        # resposta exata, e a hora entra na lista para a proveniencia a
        # respaldar.
        pedido = _normaliza_hora(args.get("horario_pedido"))
        if pedido:
            cabe = engine.cabe_no_horario(
                clinic_id, target_date, total_duration, pedido
            )
            resultado["horario_pedido"] = pedido
            resultado["horario_pedido_disponivel"] = cabe
            if cabe and pedido not in slots:
                resultado["available_slots"] = sorted(set(slots) | {pedido})
            logger.info(f"[Slots] {phone}: pediu {pedido} em {target_date} -> {'cabe' if cabe else 'nao cabe'}")
        return resultado

    def _tool_sem_consulta_necessaria(self, args, clinic_id, phone, ctx):
        """A saída para quando a mensagem realmente não pede dado nenhum.

        Existe porque a alternativa era o código adivinhar pelo formato do texto
        se a pessoa estava mandando um nome ou escolhendo uma área - e "Buço
        Completo" tem exatamente a cara de um nome próprio. Quem sabe o que a
        mensagem significa é quem tem a conversa inteira.

        Devolve dicionário vazio de propósito: nada aqui pode respaldar uma
        afirmação factual na resposta.
        """
        logger.info(f"[SemConsulta] {phone}: {str(args.get('motivo'))[:80]}")
        return {}

    def _tool_calculate_duration(self, args, clinic_id, phone, ctx):
        """A duração da sessão para as áreas escolhidas.

        Existe para o agente poder AFIRMAR uma duração com respaldo. Sem ela,
        em 02/09/2026 ele respondeu "quanto tempo dura?" de memória, sem
        chamar tool nenhuma - não havia o que chamar.
        """
        pares = args.get("service_area_pairs") or []
        minutos = calcula_duracao(self.db, clinic_id, pares)
        return {
            "total_duration_minutes": minutos,
            "area_count": len(pares),
        }

    def _tool_identificar_paciente(self, args, clinic_id, phone, ctx):
        """Quem e a pessoa. Le do contexto quando o agente ja identificou nesta
        mensagem - e uma consulta por mensagem, nao uma por chamada."""
        paciente = (ctx or {}).get("paciente")
        if paciente is None:
            paciente = identificar_paciente(self.db, clinic_id, phone)
        return paciente

    def _tool_lookup_appointments(self, args, clinic_id, phone, ctx):
        if not self.appointment_service:
            return {"error": "Appointment service not available"}
        appointments = self.appointment_service.get_active_appointments_by_phone(clinic_id, phone)
        result = []
        for appt in appointments:
            result.append({
                "id": str(appt["id"]),
                "date": str(appt.get("appointment_date", "")),
                "time": str(appt.get("start_time", "")),
                "status": appt.get("status", ""),
                "service_name": appt.get("service_name", ""),
                "full_name": appt.get("full_name", ""),
                # O que ela tem marcado, para "so a axila" poder ser lido como
                # "tirar a 1/2 perna" (PRD 045). A query ja trazia tudo isso.
                "areas": appt.get("areas_display") or "",
                "service_area_pairs": [
                    {"service_id": str(p.get("serviceId")), "area_id": str(p.get("areaId"))}
                    for p in (appt.get("service_area_pairs") or [])
                ],
                "duration_minutes": appt.get("total_duration_minutes"),
                "final_price_cents": appt.get("final_price_cents"),
            })
        return {"appointments": result}

    def _tool_get_faq_answer(self, args, clinic_id, phone, ctx):
        """O item do FAQ que o modelo escolheu, entregue palavra por palavra.

        Ate 10/10/2026 esta tool recebia a pergunta em texto livre, buscava
        por relevancia (busca_no_faq) e devolvia os itens ao modelo, que
        REDIGIA a resposta a partir deles - podia resumir, suavizar ou
        completar. Agora o modelo escolhe o `question_key` numa lista fechada
        (o `enum` da tool, montado por clinica) e o texto do item vai a pessoa
        como mensagem propria, byte a byte, sem passar pela redacao do modelo.
        Ver policy_do_faq.

        O item escolhido e empilhado em `ctx["faq_entregues"]`; e o agente que
        monta a bolha. O resultado diz ao modelo para nao repetir o texto.
        """
        chave = str(args.get("question_key") or "").strip()
        itens = ctx.get("faq")
        if itens is None:
            itens = policy_do_faq.itens(self.db, clinic_id)
        if not chave:
            return {
                "error": (
                    "Choose a question_key from the list in this tool's description. "
                    "If no item answers the question, do not call this tool: say you "
                    "will confirm with the team and call request_human_handoff."
                ),
            }
        item = policy_do_faq.por_chave(itens, chave)
        if item is None:
            logger.warning(f"[FAQ] {phone}: o modelo pediu a chave {chave!r}, que nao existe")
            return {
                "error": (
                    f"'{chave}' is not a FAQ item of this clinic. Choose a question_key "
                    "from the list in this tool's description; if none answers the "
                    "question, call request_human_handoff with "
                    f'reason="{MOTIVO_SEM_RESPOSTA}".'
                ),
            }
        # PRD 064 (P3): o texto volta ao modelo como FONTE. O agente confere a
        # ancoragem da fala e so cai para a bolha literal se o modelo inventar.
        consultados = ctx.get("faq_consultados")
        if isinstance(consultados, list):
            consultados.append(item)
        else:
            ctx["faq_consultados"] = [item]
        logger.info(f"[FAQ] {phone}: consultado {chave} ({item['question_label'][:50]!r})")
        return {
            "question": item["question_label"],
            "answer": item["answer"],
            "instruction": (
                "This is the clinic's own answer. Use it as your ONLY source: reply briefly "
                "to exactly what the patient asked, in your words but with the facts of this "
                "text. Do not add numbers, deadlines, products or advice that are not in it. "
                "Do not paste the whole text unless the patient asked for the full explanation."
            ),
        }

    def _tool_calculate_patient_age(self, args, clinic_id, phone, ctx):
        """A idade na DATA DA SESSÃO, em dias e em anos.

        Data de referência é a da sessão, não a de hoje: quem faz 18 entre a
        conversa e a sessão chega maior de idade. Sem data escolhida ainda, hoje
        é a melhor aproximação - e o retorno diz qual foi usada, para o modelo
        não afirmar "você será maior" a partir de uma data que ninguém marcou.
        """
        referencia = para_data(args.get("appointment_date")) or hoje_brt()

        nascimento = para_data(args.get("birth_date"))
        origem = "informada na conversa"
        if not nascimento:
            nascimento = para_data(self._nascimento_do_cadastro(clinic_id, phone))
            origem = "cadastro"

        if not nascimento:
            return {
                "error": "sem_data_de_nascimento",
                "o_que_fazer": (
                    "Não há data de nascimento para esta pessoa. Pergunte a data de "
                    "nascimento dela e chame esta tool de novo com o valor. Não "
                    "estime a idade e não siga supondo que é maior de idade."
                ),
            }

        dias = idade_em_dias(nascimento, referencia)
        if dias is not None and dias < 0:
            # Nascimento depois da sessão: digitação trocada, quase sempre ano.
            return {
                "error": "data_de_nascimento_invalida",
                "birth_date": nascimento.isoformat(),
                "o_que_fazer": (
                    "A data de nascimento é posterior à data da sessão, então está "
                    "errada. Confirme a data de nascimento com a pessoa antes de seguir."
                ),
            }

        return {
            "birth_date": nascimento.isoformat(),
            "birth_date_origem": origem,
            "reference_date": referencia.isoformat(),
            "age_in_days": dias,
            "age_in_years": idade_em_anos(nascimento, referencia),
            "is_minor": e_menor_de_idade(nascimento, referencia),
            "days_until_18": dias_para_a_maioridade(nascimento, referencia),
        }

    def _nascimento_do_cadastro(self, clinic_id, phone):
        """A data de nascimento gravada, ou None. Nunca levanta."""
        try:
            from src.utils.phone import formas_do_numero

            linhas = self.db.execute_query(
                "SELECT birth_date FROM scheduler.patients "
                "WHERE clinic_id = %s AND phone = ANY(%s) AND deleted_at IS NULL LIMIT 1",
                (clinic_id, formas_do_numero(phone)),
            )
            return linhas[0].get("birth_date") if linhas else None
        except Exception as e:
            logger.error(f"[Idade] Falha ao ler o cadastro de {phone}: {e}")
            return None

    def _tool_get_clinic_info(self, args, clinic_id, phone, ctx):
        rows = self.db.execute_query(
            """
            SELECT name, display_name, phone, address, timezone, business_hours
            FROM scheduler.clinics
            WHERE clinic_id = %s
            """,
            (clinic_id,),
        )
        if not rows:
            return {"error": "Clinic not found"}
        c = rows[0]
        return {
            "name": c.get("display_name") or c["name"],
            "phone": c.get("phone") or "",
            "address": c.get("address") or "",
            "timezone": c.get("timezone", "America/Sao_Paulo"),
            "business_hours": c.get("business_hours", {}),
        }

    # ── Write tools ──

    def _salva_cadastro_do_paciente(self, clinic_id, phone, *, birth_date=None, cpf=None, email=None):
        """Grava os dados de cadastro no paciente, se vieram.

        COALESCE preserva o que já existe: se a pessoa informar só parte dos dados
        numa conversa e o resto em outra, nada é apagado. Nunca propaga erro —
        perder o agendamento por causa de um CPF mal formatado seria pior.
        """
        if not any([birth_date, cpf, email]):
            return
        try:
            from src.utils.phone import formas_do_numero

            cpf_digitos = re.sub(r"\D", "", cpf) if cpf else None
            linhas = self.db.execute_write(
                """
                UPDATE scheduler.patients
                SET birth_date = COALESCE(%s::date, birth_date),
                    cpf = COALESCE(%s, cpf),
                    email = COALESCE(%s, email),
                    updated_at = NOW()
                WHERE clinic_id = %s AND phone = ANY(%s) AND deleted_at IS NULL
                """,
                (birth_date or None, cpf_digitos or None, email or None,
                 clinic_id, formas_do_numero(phone)),
            )
            if not linhas:
                # Zero linhas significa que o paciente nao existe. Era o defeito
                # antigo, e sem este aviso ele voltaria a ser invisivel.
                logger.warning(
                    f"[ToolExecutor] Cadastro nao gravado: paciente {phone} nao "
                    f"encontrado na clinica {clinic_id}"
                )
        except Exception as e:
            logger.warning(f"[ToolExecutor] Falha ao gravar cadastro do paciente: {e}")

    def _tool_book_appointment(self, args, clinic_id, phone, ctx):
        recusa = self._recusa_sem_o_link("book_appointment", phone, ctx)
        if recusa:
            return recusa
        recusa = self._recusa_mesmo_mes(args, phone, ctx)
        if recusa:
            return recusa
        recusa = self._pergunta_outro_mes(args, phone, ctx)
        if recusa:
            return recusa
        recusa = self._barra_areas_nao_conversadas(args, clinic_id, ctx)
        if recusa:
            return recusa
        trocas = self._troca_por_combos(args, clinic_id)
        return _anota_combos(self._agenda(args, clinic_id, phone, ctx), trocas)

    def _troca_por_combos(self, args, clinic_id):
        """Partes que formam um combo do cadastro viram o combo, nos argumentos.

        Depois da trava de areas (as PARTES e que foram conversadas; o combo
        e substituicao deterministica) e antes de preco, horario e agendamento
        - os tres leem `service_area_pairs`. Ver combos.py. Nunca levanta: sem
        catalogo ou sem preco, os pares seguem como vieram.
        """
        novos, trocas = troca_combos_no_catalogo(
            self.db, clinic_id, args.get("service_area_pairs") or [])
        if trocas:
            args["service_area_pairs"] = novos
        return trocas

    def _agenda(self, args, clinic_id, phone, ctx):
        if not self.appointment_service:
            return {"error": "Appointment service not available"}

        service_area_pairs = args.get("service_area_pairs", [])
        date = args.get("date")
        time_str = args.get("time")
        full_name = args.get("full_name")
        # Sem nome na chamada, vale o do cadastro. E o conserto estrutural do
        # pedido de CPF a paciente cadastrada: o contrato deixou de exigir o
        # nome, e quem o tem no banco nao precisa dita-lo de novo.
        if not full_name:
            paciente = (ctx or {}).get("paciente")
            if paciente is None:
                paciente = identificar_paciente(self.db, clinic_id, phone)
            if paciente.get("encontrado"):
                full_name = paciente.get("nome") or None

        if not all([service_area_pairs, date, time_str]):
            return {"error": "Missing required fields: service_area_pairs, date, time"}
        if not full_name:
            return {
                "error": "full_name_obrigatorio",
                "o_que_fazer": (
                    "Esta pessoa nao tem cadastro. Pergunte o nome completo dela "
                    "e chame book_appointment de novo com full_name."
                ),
            }

        total_duration = calcula_duracao(self.db, clinic_id, service_area_pairs)

        primary_service_id = service_area_pairs[0]["service_id"]

        # Extract optional discount fields
        discount_pct = args.get("discount_pct", 0)
        discount_reason = args.get("discount_reason")
        original_price_cents = args.get("original_price_cents")
        final_price_cents = args.get("final_price_cents")

        try:
            result = self.appointment_service.create_appointment(
                clinic_id=clinic_id,
                phone=phone,
                service_id=primary_service_id,
                date=date,
                time=time_str,
                service_area_pairs=service_area_pairs,
                total_duration_minutes=total_duration,
                full_name=full_name,
                discount_pct=discount_pct,
                discount_reason=discount_reason,
                original_price_cents=original_price_cents,
                final_price_cents=final_price_cents,
                # PRD 060: so chega True depois da pergunta (ver _pergunta_outro_mes).
                mais_uma=args.get("mais_uma") is True,
            )
        except SessaoNoMesmoMes as e:
            # A guarda do servico (PRD 056). O ctx traz so a sessao futura
            # MAIS PROXIMA; a do mesmo mes pode ser outra (legado).
            logger.info(f"[MesmoMes] {phone}: book_appointment recusado pelo servico, sessão {e.existente['id']}")
            return self._recado_do_mesmo_mes(_sessao_do_existente(e.existente))
        except OutraSessaoFutura as e:
            # O ctx nao trouxe a sessao futura (cadastro recem-criado, por
            # exemplo) e o servico enxergou: a mesma pergunta.
            logger.info(f"[OutroMes] {phone}: book_appointment devolve a pergunta pelo servico, sessão {e.existente['id']}")
            session = (ctx or {}).get("session")
            if isinstance(session, dict):
                session[self.CAMPO_PERGUNTA_MAIS_UMA] = str(e.existente.get("id"))
            return self._recado_do_outro_mes(_sessao_do_existente(e.existente))

        # Dados de cadastro: gravados no paciente, não no agendamento. São
        # opcionais na tool para o agendamento não falhar se a pessoa se recusar
        # a informar, mas o prompt instrui a pedir todos antes de chamar.
        #
        # DEPOIS de criar o agendamento, e essa ordem é o conserto. Antes vinha
        # primeiro, e `_salva_cadastro_do_paciente` faz UPDATE: para quem agenda
        # pela primeira vez o paciente ainda não existia, o UPDATE acertava zero
        # linhas e CPF, nascimento e e-mail sumiam sem erro nenhum.
        #
        # Medido em 08/09/2026: dos 272 pacientes da Essência, 3 tinham CPF - e
        # os 3 já eram pacientes antes de agendar. Nenhum cadastro novo passou.
        self._salva_cadastro_do_paciente(
            clinic_id, phone,
            birth_date=args.get("birth_date"),
            cpf=args.get("cpf"),
            email=args.get("email"),
        )

        # Sessao futura em OUTRO mes continua marcada (PRD 056): o modelo diz
        # isso a ela, em vez de deixar pensar que trocou.
        anterior = self._sessao_futura(ctx)
        return {
            "success": True,
            "appointment_id": str(result.get("id", "")),
            "date": date,
            "time": time_str,
            "full_name": full_name,
            "total_duration_minutes": total_duration,
            **({"sessao_anterior_mantida": {"date": anterior.get("data"), "time": anterior.get("hora")}}
               if anterior else {}),
            # Sem isto, dizer "agendamento confirmado" logo depois de criar o
            # agendamento era acusado de afirmação sem respaldo - o fato tinha
            # acabado de acontecer, mas a tool não o devolvia.
            #
            # Vem do RETURNING do INSERT, não de constante: cravar "CONFIRMED"
            # aqui faria a tool respaldar um status que ela mesma inventou, que
            # é o oposto do que a proveniência existe para garantir.
            "status": result.get("status"),
        }

    def _recusa_mesmo_mes(self, args, phone, ctx):
        """book_appointment para quem JA TEM sessao futura NO MESMO MES da data
        pedida: recusa sempre (PRD 056). Nao ha saida: nem a pessoa pedindo
        duas com todas as letras. So um ADMIN, pelo painel, mantem duas.

        Em 09/11/2026 (Essencia) o caminho "alterar as areas" terminava em
        book_appointment: linha nova, a antiga de pe (PRD 045). Ate 21/11 a
        tool aceitava `segunda_sessao=true`; saiu. Sessao em OUTRO mes nao
        barra: antecipar a reserva do mes seguinte e legitimo, e o sucesso
        devolve `sessao_anterior_mantida` para o modelo avisar.
        """
        futuro = self._sessao_futura(ctx)
        if not futuro or not _mesmo_mes(futuro.get("data"), args.get("date")):
            return None
        logger.info(f"[MesmoMes] {phone}: book_appointment recusado, sessão {futuro['id']} no mesmo mês")
        return self._recado_do_mesmo_mes({
            "appointment_id": futuro["id"],
            "date": futuro.get("data"),
            "time": futuro.get("hora"),
            "areas": futuro.get("areas"),
        })

    @staticmethod
    def _recado_do_mesmo_mes(sessao):
        return {
            "error": "ja_tem_sessao_marcada",
            "sessao": sessao,
            "o_que_fazer": (
                f"Esta pessoa já tem sessão em {_format_pt_br_date_label(sessao['date'])} às "
                f"{sessao['time']} e não pode ter duas no mesmo mês. Diga a ela que essa sessão "
                "será cancelada e remarcada para a data pedida, confirme com ela e chame "
                f"alterar_agendamento com appointment_id={sessao['appointment_id']}, new_date e "
                "new_time (e as áreas, se mudaram). Nunca book_appointment para isso."
            ),
        }

    # -- Sessao futura em OUTRO mes: pergunta antes de criar (PRD 060) --------
    #
    # Ate 23/11 a tool criava e devolvia `sessao_anterior_mantida` para o
    # modelo avisar. Nesse dia duas pacientes que queriam remarcar criaram a
    # sessao nova em dezembro e novembro ficou de pe. Agora a tool devolve a
    # pergunta; `mais_uma=true` so vale depois de a pergunta ter sido feita
    # NESTA conversa (gravado na sessao), para o modelo nao decidir por ela.

    CAMPO_PERGUNTA_MAIS_UMA = "pergunta_mais_uma"

    def _pergunta_outro_mes(self, args, phone, ctx):
        futuro = self._sessao_futura(ctx)
        if not futuro or _mesmo_mes(futuro.get("data"), args.get("date")):
            return None
        session = (ctx or {}).get("session")
        ja_perguntou = isinstance(session, dict) and session.get(self.CAMPO_PERGUNTA_MAIS_UMA) == str(futuro["id"])
        if args.get("mais_uma") is True and ja_perguntou:
            return None
        if isinstance(session, dict):
            session[self.CAMPO_PERGUNTA_MAIS_UMA] = str(futuro["id"])
        motivo = "mais_uma sem pergunta feita" if args.get("mais_uma") is True else "sessão futura em outro mês"
        logger.info(f"[OutroMes] {phone}: book_appointment devolve a pergunta ({motivo}), sessão {futuro['id']}")
        return self._recado_do_outro_mes({
            "appointment_id": str(futuro["id"]),
            "date": futuro.get("data"),
            "time": futuro.get("hora"),
            "areas": futuro.get("areas"),
        })

    @staticmethod
    def _recado_do_outro_mes(sessao):
        return {
            "error": "ja_tem_sessao_futura",
            "sessao": sessao,
            "o_que_fazer": (
                f"Esta pessoa já tem sessão em {_format_pt_br_date_label(sessao['date'])} às "
                f"{sessao['time']}. Antes de marcar, PERGUNTE a ela se quer REMARCAR essa sessão "
                "para a data pedida ou MARCAR MAIS UMA (ficar com as duas), e espere a resposta. "
                f"Se remarcar: alterar_agendamento com appointment_id={sessao['appointment_id']}, "
                "new_date e new_time. Se mais uma: chame book_appointment de novo com "
                "mais_uma=true. Não decida por ela."
            ),
        }

    def _tool_alterar_agendamento(self, args, clinic_id, phone, ctx):
        """Edita a sessao que existe: areas, data, hora, ou os tres (PRD 045).

        Reutiliza o que o painel usa (appointment/update.py), na mesma ordem e
        pela mesma razao: areas antes, porque mudam a duracao; o conflito so
        e conferido contra a data FINAL. `ConflictError` nao e erro para o
        modelo - e a resposta "nao cabe", com o que fazer em seguida.
        """
        from src.services.appointment_service import ConflictError

        if not self.appointment_service:
            return {"error": "Appointment service not available"}
        appointment_id = args.get("appointment_id")
        pares = args.get("service_area_pairs") or None
        new_date = args.get("new_date") or None
        new_time = _normaliza_hora(args.get("new_time")) or None
        if not appointment_id:
            return {"error": "appointment_id is required"}
        if not (pares or new_date or new_time):
            return {"error": "nada_a_alterar",
                    "o_que_fazer": "Informe as áreas completas, a nova data e/ou a nova hora."}

        if pares:
            recusa = self._barra_areas_nao_conversadas(args, clinic_id, ctx)
            if recusa:
                return recusa
            self._troca_por_combos(args, clinic_id)
            pares = args.get("service_area_pairs") or pares

        atual = self._agendamento_confirmado(appointment_id, clinic_id)
        if not atual:
            return {"error": "agendamento_nao_encontrado",
                    "o_que_fazer": "Chame lookup_appointments e use o appointment_id que ela devolver."}
        antes = atual.get("areas_display") or ""
        data_atual = str(atual["appointment_date"])
        hora_atual = str(atual["start_time"])[:5]
        data_final = new_date or data_atual
        hora_final = new_time or hora_atual
        moveu = (data_final, hora_final) != (data_atual, hora_atual)

        try:
            # PRD 054: outra data e remarcacao (antigo encerrado + novo). As
            # areas novas entram no NOVO, depois. Mesma data: areas e horario
            # no mesmo registro, como antes.
            if data_final != data_atual:
                resultado = self.appointment_service.remarca(appointment_id, data_final, hora_final)
                appointment_id = str(resultado["novo"]["id"])
                if pares:
                    self.appointment_service.update_appointment_services(
                        appointment_id, pares[0]["service_id"],
                        [{"serviceId": p["service_id"], "areaId": p["area_id"]} for p in pares],
                        verificar_conflito=True,
                    )
            else:
                if pares:
                    self.appointment_service.update_appointment_services(
                        appointment_id,
                        pares[0]["service_id"],
                        # O servico fala o dialeto do painel (camelCase); as tools
                        # do bot, snake_case. O mapa fica aqui, num lugar so.
                        [{"serviceId": p["service_id"], "areaId": p["area_id"]} for p in pares],
                        verificar_conflito=not moveu,
                    )
                if moveu:
                    self.appointment_service.reschedule_appointment(appointment_id, data_final, hora_final)
        except SessaoNoMesmoMes as e:
            sessao = _sessao_do_existente(e.existente)
            logger.info(f"[MesmoMes] {phone}: alterar {appointment_id} para {data_final} barrado por {sessao['appointment_id']}")
            return {
                "error": "ja_tem_sessao_nesse_mes",
                "sessao": sessao,
                "o_que_fazer": (
                    f"Ela já tem outra sessão em {_format_pt_br_date_label(sessao['date'])} às "
                    f"{sessao['time']}, no mês pedido, e não pode ter duas no mesmo mês. Ofereça "
                    "remarcar aquela sessão (alterar_agendamento com o appointment_id dela) ou uma "
                    "data em outro mês. A sessão atual continua como estava."
                ),
            }
        except ConflictError:
            logger.info(f"[Alteracao] {phone}: sessão {appointment_id} não cabe em "
                        f"{data_final} {hora_final} com as áreas novas")
            return {
                "error": "nao_cabe",
                "date": data_final, "time": hora_final,
                "o_que_fazer": (
                    f"As áreas novas não cabem às {hora_final} em {_format_pt_br_date_label(data_final)}. "
                    "Chame get_time_slots com as áreas novas nesse MESMO dia e ofereça "
                    "primeiro o horário mais próximo; a sessão dela continua como estava."
                ),
            }

        depois = self._agendamento_confirmado(appointment_id, clinic_id) or atual
        areas_depois = depois.get("areas_display") or antes
        if moveu:
            logger.info(f"[Alteracao] {phone}: sessão {appointment_id} movida "
                        f"{data_atual} {hora_atual} -> {data_final} {hora_final}")
        if pares:
            logger.info(f"[Alteracao] {phone}: sessão {appointment_id} áreas "
                        f"{antes!r} -> {areas_depois!r}, horário {'movido' if moveu else 'mantido'}")
        return {
            "success": True,
            "appointment_id": appointment_id,
            "date": data_final,
            "date_label": _format_pt_br_date_label(data_final),
            "time": hora_final,
            "areas": areas_depois,
            "duration_minutes": depois.get("total_duration_minutes"),
            "final_price_cents": depois.get("final_price_cents"),
            "horario_mantido": not moveu,
        }

    def _agendamento_confirmado(self, appointment_id, clinic_id):
        linhas = self.db.execute_query(
            """
            SELECT a.id, a.appointment_date, a.start_time, a.end_time,
                   a.total_duration_minutes, a.final_price_cents,
                   (SELECT string_agg(asa.area_name, ', ' ORDER BY asa.created_at)
                      FROM scheduler.appointment_service_areas asa
                     WHERE asa.appointment_id = a.id) AS areas_display
              FROM scheduler.appointments a
             WHERE a.id = %s::uuid AND a.clinic_id = %s AND a.status = 'CONFIRMED'
            """,
            (appointment_id, clinic_id),
        )
        return linhas[0] if linhas else None

    def _tool_cancel_appointment(self, args, clinic_id, phone, ctx):
        if not self.appointment_service:
            return {"error": "Appointment service not available"}
        appointment_id = args.get("appointment_id")
        if not appointment_id:
            return {"error": "appointment_id is required"}
        self.appointment_service.cancel_appointment(appointment_id)
        return {"success": True, "appointment_id": appointment_id}

    def _tool_confirm_attendance(self, args, clinic_id, phone, ctx):
        """A pessoa respondeu ao lembrete confirmando que vai (PRD 027).

        O agendamento vem da SESSAO (sobreposicao de lembrete), nao do modelo:
        ele nao tem como confirmar outro que nao o do lembrete. Idempotente: a
        segunda confirmacao nao mexe em quem confirmou primeiro.
        """
        from src.services import lembrete

        appointment_id = lembrete.appointment_id(ctx.get("session"))
        if not appointment_id:
            return {"error": "Nenhum lembrete ativo nesta conversa"}
        n = self.db.execute_write(
            """UPDATE scheduler.appointments
                  SET confirmado_em = COALESCE(confirmado_em, NOW()),
                      confirmado_por = COALESCE(confirmado_por, 'PACIENTE'),
                      updated_at = NOW()
                WHERE id = %s::uuid AND status = 'CONFIRMED'""",
            (appointment_id,),
        )
        return {"success": n > 0, "appointment_id": appointment_id}

    def _tool_request_human_handoff(self, args, clinic_id, phone, ctx):
        """Entrega a conversa, dizendo POR QUÊ.

        O `reason` ia e voltava sem ninguém gravar, e a conversa chegava à fila
        do painel como um telefone sem contexto - a atendente lia a thread
        inteira para descobrir o que a pessoa queria. Agora o agente o persiste
        na sessão (ver bot_policy.entrega_a_humano), e o painel o mostra.

        Motivo fora do vocabulário vira o genérico: o modelo escreve o que
        quiser aí, e valor livre virando rótulo de tela faria a fila falar uma
        língua diferente a cada conversa.
        """
        reason = str(args.get("reason") or "").strip()
        if reason not in MOTIVOS_LEGIVEIS:
            if reason:
                logger.info(
                    f"[Handoff] {phone}: motivo {reason!r} fora do vocabulário, "
                    f"registrando como {MOTIVO_PEDIDO}"
                )
            reason = MOTIVO_PEDIDO
        # Desistir por incompreensao antes de perguntar e cedo demais (fase 6):
        # o codigo converte o pedido na pergunta de esclarecimento, ate as
        # tentativas acabarem. Ver desambiguacao.
        session = (ctx or {}).get("session")
        if reason == MOTIVO_INCOMPREENSAO and session is not None and not desambiguacao.esgotou(session):
            logger.info(f"[Desambiguacao] {phone}: handoff por incompreensao virou pergunta")
            return desambiguacao.pede(session, None, phone)
        return {"success": True, "handoff_requested": True, "reason": reason}

    def _tool_pedir_esclarecimento(self, args, clinic_id, phone, ctx):
        """A pergunta de desambiguacao, com texto fixo e botoes; na terceira
        vez seguida, pessoa. O contador vive na sessao (ctx["session"])."""
        session = (ctx or {}).get("session")
        if session is None:
            session = {}
        return desambiguacao.pede(session, args.get("candidatas"), phone)

    def _tool_present_options(self, args, clinic_id, phone, ctx):
        return {
            "presented": True,
            "message": args.get("message", ""),
            "options": args.get("options", []),
        }

    # ── New tools ──

    def _resultado_de_desconto(self, total_cents, pct, razao, is_first=False):
        """O formato de resposta da calculate_discount, num lugar so.

        Extraido quando o desconto personalizado entrou: passaram a existir dois
        caminhos ate a resposta, e montar o dicionario duas vezes faria os
        campos divergirem - o bot le `discounted_price_display` para anunciar o
        valor, e um caminho sem esse campo daria preco vazio na conversa.
        """
        descontado = aplica_desconto(total_cents, pct)

        def reais(centavos):
            return f"R$ {centavos / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        original_display, descontado_display = reais(total_cents), reais(descontado)
        result = {
            "discount_pct": pct,
            "discount_reason": razao,
            "original_price_cents": total_cents,
            "discounted_price_cents": descontado,
            "original_price_display": original_display,
            "discounted_price_display": descontado_display,
            "is_first_session": is_first,
        }
        if pct > 0:
            result["discount_message"] = (
                f"Desconto de {pct}% aplicado! "
                f"De {original_display} por {descontado_display}"
            )
        logger.info(
            f"[ToolExecutor] calculate_discount: pct={pct} reason={razao} "
            f"original={total_cents} discounted={descontado}"
        )
        return result

    def _tool_calculate_discount(self, args, clinic_id, phone, ctx):
        recusa = self._barra_areas_nao_conversadas(args, clinic_id, ctx)
        if recusa:
            return recusa
        trocas = self._troca_por_combos(args, clinic_id)
        return _anota_combos(self._calcula_desconto(args, clinic_id, phone, ctx), trocas)

    def _calcula_desconto(self, args, clinic_id, phone, ctx):
        service_area_pairs = args.get("service_area_pairs", [])
        if not service_area_pairs:
            return {"error": "service_area_pairs is required"}

        # Calculate total price from service_area_pairs
        total_price_cents = 0
        for pair in service_area_pairs:
            rows = self.db.execute_query(
                """
                SELECT COALESCE(sa.price_cents, s.price_cents) as price_cents
                FROM scheduler.service_areas sa
                JOIN scheduler.services s ON s.id = sa.service_id
                WHERE sa.service_id = %s AND sa.area_id = %s
                """,
                (pair["service_id"], pair["area_id"]),
            )
            if rows and rows[0].get("price_cents"):
                total_price_cents += rows[0]["price_cents"]

        if not total_price_cents:
            return {
                "discount_pct": 0,
                "discount_reason": None,
                "original_price_cents": 0,
                "discounted_price_cents": 0,
                "price_display": "Valor a consultar",
            }

        # A decisao mora em politica_de_desconto, a mesma que o site publico
        # chama. As consultas que dependem da pessoa vao daqui para os testes
        # que fazem patch delas neste modulo continuarem valendo.
        decisao = decide_desconto(
            self.db, clinic_id, phone, len(service_area_pairs),
            e_primeira=e_primeira_visita, personalizado_de=desconto_do_paciente,
        )

        if decisao.sem_politica:
            return {
                "discount_pct": 0,
                "discount_reason": None,
                "original_price_cents": total_price_cents,
                "discounted_price_cents": total_price_cents,
                "price_display": f"R$ {total_price_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
            }

        return self._resultado_de_desconto(
            total_price_cents, decisao.pct, decisao.razao, decisao.is_first)

