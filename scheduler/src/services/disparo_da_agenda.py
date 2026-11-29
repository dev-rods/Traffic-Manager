# -*- coding: utf-8 -*-
"""O disparo da agenda pelo sistema (PRD 071).

Quem está apta a receber, o disparo como registro, a reivindicação atômica de
um lote, o envio de uma pessoa e a conferência de entrega. O processador e a
API são cascas finas sobre este módulo.

Por que o disparo virou registro: em 27/11/2026 a recepção da Essência mandou
o lembrete de dezembro selecionando pessoas página a página; 16 pacientes
aptas ficaram de fora em silêncio porque a lista se deslocava enquanto o envio
mudava `last_message_at`, e saber quem faltou exigiu cruzar dois bancos à mão.
"""
import csv
import io
import json
import logging
import random
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from src.services import entregas, metrica
from src.services.envio_com_campanha import depois_do_envio
from src.services.porta_do_disparo import MOTIVOS_QUE_O_DISPARO_DESTRAVA, motivo_para_nao_iniciar
from src.services.relogio import HOJE_SQL
from src.services.session_store import carrega_sessao
from src.utils.phone import normalize_phone

logger = logging.getLogger(__name__)

# Decisão do André em 28/11/2026: 25 a cada 2 minutos (750 por hora), com
# pausa curta entre mensagens. Em 27/11 saíram 17 por minuto sem bloqueio.
# Nem o WhatsApp nem o z-api publicam o limite: este é o único lugar a mexer.
LOTE_POR_RODADA = 25
PAUSA_ENTRE_MENSAGENS = (2.0, 4.0)
# Três falhas seguidas do provedor param o disparo e avisam por e-mail: ou o
# WhatsApp da clínica caiu, ou o número foi bloqueado. Insistir só piora.
FALHAS_SEGUIDAS_PARA_PAUSAR = 3
# Depois disso sem confirmação do WhatsApp, a entrega fica como SEM_CONFIRMACAO.
PRAZO_DA_ENTREGA_MIN = entregas.JANELA_MIN
# ENVIANDO (reivindicado e não enviado) mais velho que isto é de uma rodada
# que morreu no meio: volta a PENDENTE.
REIVINDICACAO_VELHA_MIN = 10
TEMPLATE = "disparo"
METRICA_NAMESPACE = "ClinicScheduler/Disparo"
METRICA_PAUSADO = "DisparoPausado"

MOTIVOS_QUE_NUNCA_ENTRAM = ("silenciado", "telefone_invalido")


class DisparoInvalido(ValueError):
    """Pedido que a API devolve como 400."""


@dataclass
class Criterios:
    dias_sem_mensagem: int = 7
    incluir_com_sessao_futura: bool = False
    so_quem_ja_fez_sessao: bool = False
    ultima_visita_ate: Optional[str] = None  # YYYY-MM-DD

    @classmethod
    def de(cls, dados: Optional[Dict[str, Any]]) -> "Criterios":
        d = dados or {}
        try:
            dias = int(d.get("dias_sem_mensagem", d.get("dias", 7)))
        except (TypeError, ValueError):
            raise DisparoInvalido("dias_sem_mensagem deve ser um número")
        if dias < 0 or dias > 365:
            raise DisparoInvalido("dias_sem_mensagem deve estar entre 0 e 365")
        ate = d.get("ultima_visita_ate") or None
        if ate:
            try:
                datetime.strptime(str(ate), "%Y-%m-%d")
            except ValueError:
                raise DisparoInvalido("ultima_visita_ate deve ser YYYY-MM-DD")
        return cls(
            dias_sem_mensagem=dias,
            incluir_com_sessao_futura=_verdade(d.get("incluir_com_sessao_futura", d.get("com_sessao_futura"))),
            so_quem_ja_fez_sessao=_verdade(d.get("so_quem_ja_fez_sessao", d.get("so_com_sessao"))),
            ultima_visita_ate=str(ate) if ate else None,
        )

    def como_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _verdade(v) -> bool:
    return str(v).lower() in ("1", "true", "sim") if v is not None else False


# ---------------------------------------------------------------- elegibilidade

def telefone_valido(phone: Optional[str]) -> bool:
    """Dígitos que o z-api aceita: brasileiro com 55 e 12 ou 13 dígitos, ou
    estrangeiro com 10 a 15. O cadastro com 14 dígitos de 27/11 cai aqui."""
    digits = normalize_phone(phone or "")
    if not digits or not digits.isdigit():
        return False
    if digits.startswith("55"):
        return len(digits) in (12, 13)
    return 10 <= len(digits) <= 15


def motivo_de_exclusao(linha: Dict[str, Any], criterios: Criterios) -> Optional[str]:
    """Por que esta paciente fica fora da lista; None se entra. Função pura.

    A ordem importa para o motivo que a tela mostra: o que nunca entra vem
    primeiro, depois o que um filtro pode trazer de volta.
    """
    if not telefone_valido(linha.get("phone")):
        return "telefone_invalido"
    if linha.get("silenciada"):
        return "silenciado"
    if linha.get("mensagem_recente"):
        return "mensagem_recente"
    if linha.get("proxima") and not criterios.incluir_com_sessao_futura:
        return "com_sessao_futura"
    ultima = linha.get("ultima")
    if criterios.so_quem_ja_fez_sessao and not ultima:
        return "sem_sessao"
    if criterios.ultima_visita_ate and ultima and str(ultima) > criterios.ultima_visita_ate:
        return "visita_recente"
    return None


_COLUNAS_DA_PESSOA = f"""
    p.id, p.name, p.phone, p.last_message_at,
    (SELECT MIN(a.appointment_date) FROM scheduler.appointments a
      WHERE a.patient_id = p.id AND a.status = 'CONFIRMED' AND a.appointment_date >= {HOJE_SQL}) AS proxima,
    (SELECT MAX(a.appointment_date) FROM scheduler.appointments a
      WHERE a.patient_id = p.id AND a.status != 'CANCELLED' AND a.appointment_date < {HOJE_SQL}) AS ultima,
    EXISTS (SELECT 1 FROM scheduler.contatos_silenciados s
             WHERE s.clinic_id = p.clinic_id AND s.phone = p.phone AND s.reativado_em IS NULL) AS silenciada,
    (p.last_message_at IS NOT NULL AND p.last_message_at >= NOW() - (%s * INTERVAL '1 day')) AS mensagem_recente
"""


def _pessoa(linha: Dict[str, Any], motivo: Optional[str]) -> Dict[str, Any]:
    return {
        "id": str(linha["id"]),
        "name": linha.get("name"),
        "phone": linha.get("phone"),
        "ultima": _iso(linha.get("ultima")),
        "proxima": _iso(linha.get("proxima")),
        "last_message_at": _iso(linha.get("last_message_at")),
        "motivo": motivo,
    }


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def previa(db, clinic_id: str, criterios: Criterios) -> Dict[str, Any]:
    """Quem recebe e quem fica de fora, com o motivo, para a tela."""
    linhas = db.execute_query(
        f"SELECT {_COLUNAS_DA_PESSOA} FROM scheduler.patients p "
        "WHERE p.clinic_id = %s AND p.deleted_at IS NULL ORDER BY p.name NULLS LAST, p.id",
        (criterios.dias_sem_mensagem, clinic_id),
    )
    aptas: List[Dict] = []
    excluidas: Dict[str, List[Dict]] = {}
    for linha in linhas:
        motivo = motivo_de_exclusao(linha, criterios)
        if motivo is None:
            aptas.append(_pessoa(linha, None))
        else:
            excluidas.setdefault(motivo, []).append(_pessoa(linha, motivo))
    totais = {"aptas": len(aptas), "ativas": len(linhas)}
    totais.update({m: len(v) for m, v in excluidas.items()})
    return {"aptas": aptas, "excluidas": excluidas, "totais": totais, "criterios": criterios.como_dict()}


def buscar(db, clinic_id: str, termo: str, criterios: Criterios, limite: int = 10) -> List[Dict[str, Any]]:
    """Até `limite` pacientes ativas por nome ou telefone, cada uma com o motivo
    de exclusão que teria (None = apta) e se pode entrar à mão."""
    termo = (termo or "").strip()
    if len(termo) < 2:
        return []
    digitos = "".join(c for c in termo if c.isdigit())
    padrao_fone = f"%{normalize_phone(termo)}%" if len(digitos) >= 4 else f"%{termo}%"
    linhas = db.execute_query(
        f"SELECT {_COLUNAS_DA_PESSOA} FROM scheduler.patients p "
        "WHERE p.clinic_id = %s AND p.deleted_at IS NULL AND (p.name ILIKE %s OR p.phone LIKE %s) "
        "ORDER BY p.name NULLS LAST LIMIT %s",
        (criterios.dias_sem_mensagem, clinic_id, f"%{termo}%", padrao_fone, limite),
    )
    saida = []
    for linha in linhas:
        motivo = motivo_de_exclusao(linha, criterios)
        pessoa = _pessoa(linha, motivo)
        pessoa["pode_entrar"] = motivo not in MOTIVOS_QUE_NUNCA_ENTRAM
        saida.append(pessoa)
    return saida


# ---------------------------------------------------------------------- criação

def texto_para(texto: str, nome: Optional[str]) -> str:
    """`{nome}` vira o primeiro nome, como no modal do painel."""
    primeiro = (nome or "").split(" ")[0] or "Ola"
    return texto.replace("{nome}", primeiro)


def cria(db, clinic_id: str, criado_por: Optional[str], texto: str, datas: List[str],
         bot_conduz: bool, criterios: Criterios, destinatarios: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Grava o disparo e congela a lista. Levanta DisparoInvalido no que a API
    devolve como 400. A lista vem da tela, mas é revalidada aqui: silenciada e
    telefone inválido não entram nem que a tela mande."""
    if not (texto or "").strip():
        raise DisparoInvalido("texto é obrigatório")
    if not destinatarios:
        raise DisparoInvalido("nenhum destinatário")
    if bot_conduz and not datas:
        raise DisparoInvalido("com o bot conduzindo, é preciso ao menos uma data")
    ids, origens = [], {}
    for d in destinatarios:
        pid = str((d or {}).get("patientId") or (d or {}).get("patient_id") or "")
        if not pid:
            raise DisparoInvalido("destinatário sem patientId")
        ids.append(pid)
        origem = (d or {}).get("origem") or "filtro"
        if origem not in ("filtro", "manual", "selecao"):
            raise DisparoInvalido(f"origem desconhecida: {origem}")
        origens[pid] = origem

    linhas = db.execute_query(
        f"SELECT {_COLUNAS_DA_PESSOA} FROM scheduler.patients p "
        "WHERE p.clinic_id = %s AND p.deleted_at IS NULL AND p.id = ANY(%s::uuid[])",
        (criterios.dias_sem_mensagem, clinic_id, ids),
    )
    por_id = {str(l["id"]): l for l in linhas}
    faltando = [pid for pid in ids if pid not in por_id]
    if faltando:
        raise DisparoInvalido(f"{len(faltando)} destinatário(s) não encontrado(s) nesta clínica")
    barradas = [l.get("name") or l.get("phone") for l in linhas
                if motivo_de_exclusao(l, criterios) in MOTIVOS_QUE_NUNCA_ENTRAM]
    if barradas:
        raise DisparoInvalido("não podem receber (silenciadas ou telefone inválido): " + ", ".join(map(str, barradas)))

    disparo = db.execute_write_returning(
        """INSERT INTO scheduler.disparos (clinic_id, criado_por, texto, datas, bot_conduz, criterios, total)
           VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING *""",
        (clinic_id, criado_por, texto.strip(), list(datas or []), bool(bot_conduz),
         json.dumps(criterios.como_dict()), len(ids)),
    )
    db.execute_many(
        """INSERT INTO scheduler.disparo_destinatarios (disparo_id, patient_id, phone, nome, origem)
           VALUES (%s::uuid, %s::uuid, %s, %s, %s) ON CONFLICT (disparo_id, patient_id) DO NOTHING""",
        [(str(disparo["id"]), pid, normalize_phone(por_id[pid]["phone"]), por_id[pid].get("name"), origens[pid])
         for pid in dict.fromkeys(ids)],
    )
    logger.info(f"[Disparo] {clinic_id} criado {disparo['id']} com {len(ids)} destinatarios por {criado_por}")
    return detalhe(db, clinic_id, str(disparo["id"]))


# ---------------------------------------------------------------------- leitura

_CONTADORES = """
    COUNT(x.id) FILTER (WHERE x.status = 'ENVIADO') AS enviados,
    COUNT(x.id) FILTER (WHERE x.status = 'FALHOU') AS falhas,
    COUNT(x.id) FILTER (WHERE x.status = 'PULADO') AS pulados,
    COUNT(x.id) FILTER (WHERE x.status IN ('PENDENTE', 'ENVIANDO')) AS pendentes,
    COUNT(x.id) FILTER (WHERE x.entrega IN ('ENTREGUE', 'LIDA')) AS entregues,
    COUNT(x.id) FILTER (WHERE x.entrega = 'SEM_CONFIRMACAO') AS sem_confirmacao
"""


def _serializa(linha: Dict[str, Any]) -> Dict[str, Any]:
    saida = {}
    for k, v in linha.items():
        if isinstance(v, uuid.UUID):
            saida[k] = str(v)
        elif hasattr(v, "isoformat"):
            saida[k] = v.isoformat()
        else:
            saida[k] = v
    return saida


def lista(db, clinic_id: str, limite: int = 50) -> List[Dict[str, Any]]:
    linhas = db.execute_query(
        f"""SELECT d.*, {_CONTADORES}
              FROM scheduler.disparos d
              LEFT JOIN scheduler.disparo_destinatarios x ON x.disparo_id = d.id
             WHERE d.clinic_id = %s
             GROUP BY d.id ORDER BY d.criado_em DESC LIMIT %s""",
        (clinic_id, limite),
    )
    return [_serializa(l) for l in linhas]


def detalhe(db, clinic_id: str, disparo_id: str) -> Optional[Dict[str, Any]]:
    linhas = db.execute_query(
        f"""SELECT d.*, {_CONTADORES}
              FROM scheduler.disparos d
              LEFT JOIN scheduler.disparo_destinatarios x ON x.disparo_id = d.id
             WHERE d.clinic_id = %s AND d.id = %s::uuid GROUP BY d.id""",
        (clinic_id, disparo_id),
    )
    if not linhas:
        return None
    disparo = _serializa(linhas[0])
    disparo["destinatarios"] = [_serializa(l) for l in db.execute_query(
        """SELECT id, patient_id, phone, nome, origem, status, motivo, provider_message_id,
                  enviado_em, entrega, entrega_em
             FROM scheduler.disparo_destinatarios WHERE disparo_id = %s::uuid
            ORDER BY nome NULLS LAST, id""",
        (disparo_id,),
    )]
    return disparo


def como_csv(disparo: Dict[str, Any]) -> str:
    saida = io.StringIO()
    w = csv.writer(saida, delimiter=";", lineterminator="\n")
    w.writerow(["nome", "telefone", "status", "motivo", "entrega", "enviado_em"])
    for d in disparo.get("destinatarios", []):
        w.writerow([d.get("nome") or "", d.get("phone") or "", d.get("status") or "",
                    d.get("motivo") or "", d.get("entrega") or "", d.get("enviado_em") or ""])
    return saida.getvalue()


# ------------------------------------------------------------------------ ações

ACOES = ("pausar", "retomar", "cancelar")


def acao(db, clinic_id: str, disparo_id: str, nome: str) -> Optional[Dict[str, Any]]:
    """pausar, retomar ou cancelar. Devolve o detalhe, ou None se não existe.
    Levanta DisparoInvalido quando a ação não cabe no estado."""
    atual = detalhe(db, clinic_id, disparo_id)
    if atual is None:
        return None
    status = atual["status"]
    if nome == "pausar":
        if status != "ENVIANDO":
            raise DisparoInvalido(f"não dá para pausar um disparo {status}")
        db.execute_write("UPDATE scheduler.disparos SET status = 'PAUSADO', motivo_da_pausa = 'pausado pela recepção' "
                         "WHERE id = %s::uuid", (disparo_id,))
    elif nome == "retomar":
        if status != "PAUSADO":
            raise DisparoInvalido(f"não dá para retomar um disparo {status}")
        db.execute_write("UPDATE scheduler.disparos SET status = 'ENVIANDO', motivo_da_pausa = NULL "
                         "WHERE id = %s::uuid", (disparo_id,))
    elif nome == "cancelar":
        if status not in ("ENVIANDO", "PAUSADO"):
            raise DisparoInvalido(f"não dá para cancelar um disparo {status}")
        db.execute_write("UPDATE scheduler.disparo_destinatarios SET status = 'PULADO', motivo = 'cancelado' "
                         "WHERE disparo_id = %s::uuid AND status = 'PENDENTE'", (disparo_id,))
        db.execute_write("UPDATE scheduler.disparos SET status = 'CANCELADO', concluido_em = NOW() "
                         "WHERE id = %s::uuid", (disparo_id,))
    else:
        raise DisparoInvalido(f"ação desconhecida: {nome}")
    return detalhe(db, clinic_id, disparo_id)


def pausa_por_falhas(db, disparo_id: str, motivo: str) -> None:
    db.execute_write("UPDATE scheduler.disparos SET status = 'PAUSADO', motivo_da_pausa = %s "
                     "WHERE id = %s::uuid AND status = 'ENVIANDO'", (motivo, disparo_id))


# ----------------------------------------------------------------------- rodada

@dataclass
class Deps:
    """O que `envia_um` usa. Injetável para o teste não subir AWS."""
    db: Any
    tracker: Any
    provider: Any
    tabela_sessoes: Any
    tabela_eventos: Any = None
    carrega_sessao: Callable = carrega_sessao
    dormir: Callable = None  # time.sleep; None = sem pausa (testes)
    sorteia: Callable = random.uniform


def clinicas_com_disparo_aberto(db) -> List[Dict[str, Any]]:
    return db.execute_query(
        """SELECT DISTINCT c.* FROM scheduler.clinics c
             JOIN scheduler.disparos d ON d.clinic_id = c.clinic_id
            WHERE c.active = TRUE AND d.status = 'ENVIANDO'"""
    )


def clinicas_com_entrega_pendente(db) -> List[str]:
    return [l["clinic_id"] for l in db.execute_query(
        """SELECT DISTINCT d.clinic_id FROM scheduler.disparos d
             JOIN scheduler.disparo_destinatarios x ON x.disparo_id = d.id
            WHERE x.status = 'ENVIADO' AND x.entrega IS NULL"""
    )]


def devolve_reivindicacoes_velhas(db) -> int:
    return db.execute_write(
        "UPDATE scheduler.disparo_destinatarios SET status = 'PENDENTE', reivindicado_em = NULL "
        "WHERE status = 'ENVIANDO' AND reivindicado_em < NOW() - (%s * INTERVAL '1 minute')",
        (REIVINDICACAO_VELHA_MIN,),
    )


def reivindica_lote(db, clinic_id: str, n: int) -> List[Dict[str, Any]]:
    """Toma até `n` PENDENTE da clínica, de todos os disparos ENVIANDO dela, num
    só UPDATE. O limite é da LINHA do WhatsApp, por isso é por clínica e não
    por disparo. `FOR UPDATE SKIP LOCKED`: duas rodadas sobrepostas nunca
    tomam a mesma pessoa."""
    return db.execute_write_returning_all(
        """UPDATE scheduler.disparo_destinatarios x
              SET status = 'ENVIANDO', reivindicado_em = NOW()
            WHERE x.id IN (
                SELECT dd.id FROM scheduler.disparo_destinatarios dd
                  JOIN scheduler.disparos di ON di.id = dd.disparo_id
                 WHERE di.clinic_id = %s AND di.status = 'ENVIANDO' AND dd.status = 'PENDENTE'
                 ORDER BY di.criado_em, dd.nome NULLS LAST, dd.id
                 LIMIT %s FOR UPDATE SKIP LOCKED)
        RETURNING x.*""",
        (clinic_id, n),
    )


def _marca(db, dest_id, status, motivo=None, **extras) -> None:
    sets = ["status = %s", "motivo = %s"]
    params: List[Any] = [status, motivo]
    for k, v in extras.items():
        sets.append(f"{k} = %s")
        params.append(v)
    params.append(str(dest_id))
    db.execute_write(f"UPDATE scheduler.disparo_destinatarios SET {', '.join(sets)} WHERE id = %s::uuid",
                     tuple(params))


def _devolve(db, dest_id) -> None:
    db.execute_write("UPDATE scheduler.disparo_destinatarios SET status = 'PENDENTE', reivindicado_em = NULL "
                     "WHERE id = %s::uuid", (str(dest_id),))


def envia_um(dest: Dict[str, Any], disparo: Dict[str, Any], clinic: Dict[str, Any],
             deps: Deps, agora: datetime) -> str:
    """Um destinatário já reivindicado. Devolve "enviado", "pulado", "falhou",
    ou "bot_pausado" (devolvido a PENDENTE; o disparo deve pausar)."""
    db, clinic_id = deps.db, clinic["clinic_id"]
    phone, dest_id = dest["phone"], dest["id"]
    criterios = Criterios.de(disparo.get("criterios") if isinstance(disparo.get("criterios"), dict)
                             else json.loads(disparo.get("criterios") or "{}"))

    # Reconfere no instante do envio: a lista foi congelada na criação.
    linhas = db.execute_query(
        f"SELECT {_COLUNAS_DA_PESSOA} FROM scheduler.patients p WHERE p.id = %s::uuid AND p.deleted_at IS NULL",
        (criterios.dias_sem_mensagem, str(dest["patient_id"])),
    )
    if not linhas:
        _marca(db, dest_id, "PULADO", "cadastro_excluido")
        return "pulado"
    pessoa = linhas[0]
    if pessoa.get("silenciada"):
        _marca(db, dest_id, "PULADO", "silenciado")
        return "pulado"
    if pessoa.get("proxima") and not criterios.incluir_com_sessao_futura:
        _marca(db, dest_id, "PULADO", "agendou")
        return "pulado"

    bot_conduz = bool(disparo.get("bot_conduz")) and bool(disparo.get("datas"))
    sessao, destrava = {}, None
    if bot_conduz:
        # A mesma porta do /send com campanha. Sem bot é mensagem simples, e
        # nada barra, como a mensagem manual da atendente.
        sessao = deps.carrega_sessao(clinic_id, phone, deps.tabela_sessoes)
        motivo = motivo_para_nao_iniciar(clinic, sessao, int(agora.timestamp()))
        if motivo == "bot_da_clinica_pausado":
            _devolve(db, dest_id)
            return "bot_pausado"
        if motivo in MOTIVOS_QUE_O_DISPARO_DESTRAVA:
            destrava = motivo
        # janela_de_silencio: a rodada já conferiu antes de reivindicar.

    conteudo = texto_para(disparo["texto"], dest.get("nome"))
    msg_id, conversation_id = str(uuid.uuid4()), f"{clinic_id}#{phone}"
    metadata = {"disparo_id": str(disparo["id"]), "patient_id": str(dest["patient_id"]), "template": TEMPLATE}
    deps.tracker.track_outbound(
        clinic_id=clinic_id, phone=phone, message_id=msg_id, conversation_id=conversation_id,
        message_type="TEXT", content=conteudo, status="QUEUED", metadata=metadata,
    )
    resp = deps.provider.send_text(phone, conteudo)
    if not resp.success:
        deps.tracker.track_outbound(
            clinic_id=clinic_id, phone=phone, message_id=msg_id, conversation_id=conversation_id,
            message_type="TEXT", content=conteudo, status="FAILED",
            provider_response=getattr(resp, "raw_response", None), metadata={"error": resp.error},
        )
        _marca(db, dest_id, "FALHOU", (resp.error or "erro de envio")[:200], message_id=msg_id)
        return "falhou"

    deps.tracker.track_outbound(
        clinic_id=clinic_id, phone=phone, message_id=msg_id, conversation_id=conversation_id,
        message_type="TEXT", content=conteudo, status="SENT",
        provider_message_id=resp.provider_message_id, provider_response=getattr(resp, "raw_response", None),
    )
    db.execute_write(
        "UPDATE scheduler.disparo_destinatarios SET status = 'ENVIADO', motivo = NULL, message_id = %s::uuid, "
        "provider_message_id = %s, enviado_em = NOW() WHERE id = %s::uuid",
        (msg_id, resp.provider_message_id or None, str(dest_id)),
    )
    depois_do_envio(db, deps.tabela_sessoes, clinic_id, phone, sessao, destrava,
                    list(disparo.get("datas") or []) if bot_conduz else None, origem="DisparoProcessor")
    return "enviado"


def rodada(clinic: Dict[str, Any], deps: Deps, agora: datetime) -> Dict[str, int]:
    """Um lote da clínica: reivindica, envia com pausa, pausa o disparo em
    falhas seguidas ou bot pausado. Devolve a contagem."""
    contagem = {"enviado": 0, "pulado": 0, "falhou": 0, "devolvido": 0}
    lote = reivindica_lote(deps.db, clinic["clinic_id"], LOTE_POR_RODADA)
    disparos: Dict[str, Dict] = {}
    falhas_seguidas = 0
    parado: Optional[str] = None
    for i, dest in enumerate(lote):
        did = str(dest["disparo_id"])
        if parado:
            _devolve(deps.db, dest["id"])
            contagem["devolvido"] += 1
            continue
        if did not in disparos:
            linhas = deps.db.execute_query("SELECT * FROM scheduler.disparos WHERE id = %s::uuid", (did,))
            disparos[did] = linhas[0] if linhas else {}
        disparo = disparos[did]
        if not disparo or disparo.get("status") != "ENVIANDO":
            # Cancelado ou pausado entre a reivindicação e o envio.
            if disparo.get("status") == "CANCELADO":
                _marca(deps.db, dest["id"], "PULADO", "cancelado")
            else:
                _devolve(deps.db, dest["id"])
            contagem["devolvido"] += 1
            continue
        if i and deps.dormir:
            deps.dormir(deps.sorteia(*PAUSA_ENTRE_MENSAGENS))
        try:
            resultado = envia_um(dest, disparo, clinic, deps, agora)
        except Exception as e:
            logger.error(f"[Disparo] {clinic['clinic_id']} destinatario {dest['id']} levantou: {e}", exc_info=True)
            _marca(deps.db, dest["id"], "FALHOU", str(e)[:200])
            resultado = "falhou"
        if resultado == "bot_pausado":
            pausa_por_falhas(deps.db, did, "bot da clínica pausado")
            parado = "bot pausado"
            continue
        contagem[resultado] += 1
        if resultado == "falhou":
            falhas_seguidas += 1
            if falhas_seguidas >= FALHAS_SEGUIDAS_PARA_PAUSAR:
                pausa_por_falhas(deps.db, did, f"{falhas_seguidas} falhas seguidas do WhatsApp")
                metrica.conta(METRICA_NAMESPACE, METRICA_PAUSADO)
                logger.error(f"[Disparo] {clinic['clinic_id']} disparo {did} PAUSADO por {falhas_seguidas} falhas seguidas")
                parado = "falhas"
        else:
            falhas_seguidas = 0
    return contagem


def confere_entregas(db, tabela_eventos, clinic_id: str, agora: datetime) -> Dict[str, int]:
    """ENVIADO sem entrega: pergunta ao GSI; passado o prazo, SEM_CONFIRMACAO."""
    linhas = db.execute_query(
        """SELECT x.id, x.provider_message_id, x.enviado_em
             FROM scheduler.disparo_destinatarios x JOIN scheduler.disparos d ON d.id = x.disparo_id
            WHERE d.clinic_id = %s AND x.status = 'ENVIADO' AND x.entrega IS NULL""",
        (clinic_id,),
    )
    if not linhas:
        return {"entregue": 0, "lida": 0, "sem_confirmacao": 0}
    com_id = [l for l in linhas if l.get("provider_message_id")]
    status: Dict[str, str] = {}
    if com_id and tabela_eventos is not None:
        desde = min(l["enviado_em"] for l in com_id).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ate = agora.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            status = entregas.status_por_mensagem(tabela_eventos, clinic_id, [l["provider_message_id"] for l in com_id], desde, ate)
        except Exception as e:
            logger.error(f"[Disparo] {clinic_id} falha ao conferir entregas: {e}")
    contagem = {"entregue": 0, "lida": 0, "sem_confirmacao": 0}
    for l in linhas:
        visto = status.get(l.get("provider_message_id") or "")
        if visto:
            entrega = "LIDA" if visto in entregas.LIDOS else "ENTREGUE"
        elif (agora - l["enviado_em"].astimezone(timezone.utc)).total_seconds() >= PRAZO_DA_ENTREGA_MIN * 60:
            entrega = "SEM_CONFIRMACAO"
        else:
            continue
        db.execute_write("UPDATE scheduler.disparo_destinatarios SET entrega = %s, entrega_em = NOW() WHERE id = %s::uuid",
                         (entrega, str(l["id"])))
        contagem[entrega.lower()] += 1
    return contagem


def fecha_se_acabou(db, clinic_id: str) -> int:
    return db.execute_write(
        """UPDATE scheduler.disparos d SET status = 'CONCLUIDO', concluido_em = NOW()
            WHERE d.clinic_id = %s AND d.status = 'ENVIANDO'
              AND NOT EXISTS (SELECT 1 FROM scheduler.disparo_destinatarios x
                               WHERE x.disparo_id = d.id AND x.status IN ('PENDENTE', 'ENVIANDO'))""",
        (clinic_id,),
    )
