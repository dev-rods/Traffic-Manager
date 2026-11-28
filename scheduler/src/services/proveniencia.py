"""De onde veio cada afirmação da resposta.

O prompt já proíbe afirmar preço, data, horário ou status sem consultar - com
todas as letras, no limite da ênfase. Em 02/09/2026 o bot afirmou que um
agendamento cancelado estava confirmado mesmo assim: ele releu a própria
mensagem de 29/08, quando aquilo ainda era verdade. Não foi alucinação, foi
memória desatualizada, e nenhuma instrução cobre isso de forma confiável.

Este módulo é a camada determinística em volta do modelo: extrai da resposta os
fatos que não podem ser inventados e confere cada um contra o que as tools
devolveram naquela execução. Barato, reproduzível, e não flutua entre chamadas.
"""
import re
import unicodedata
from datetime import date

from src.services import relogio

MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11,
    "dezembro": 12,
}

# Só afirmações contam. "Está confirmada?" é pergunta; "Está confirmada!" é fato.
STATUS = {
    "confirmado": ("confirmada", "confirmado"),
    "cancelado": ("cancelada", "cancelado"),
    "reagendado": ("reagendada", "reagendado"),
}

_DATA_NUMERICA = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DATA_EXTENSO = re.compile(
    r"\b(\d{1,2})\s+de\s+([a-zç]+)(?:\s+de\s+(\d{4}))?\b", re.IGNORECASE
)
_HORA = re.compile(r"\b(\d{1,2})\s*(?:h|:)\s*(\d{2})?\b")
# "35 minutos", "35 min". Duração era o único fato sensível sem extrator, e
# por isso uma duração inventada passava pelo verificador como se fosse ok.
_DURACAO = re.compile(r"\b(\d{1,3})\s*(?:min\b|minutos?\b)", re.IGNORECASE)
# "Confirmado:" / "Confirmado," abrindo a frase é concordância, não status.
_INTERJEICAO_DE_STATUS = re.compile(r"^\s*(confirmad[ao]|cancelad[ao]|reagendad[ao])\s*[:,!]")
# Tempo de trajeto, não de atendimento.
_DESLOCAMENTO = re.compile(
    r"\b(\d{1,3})\s*(?:min\b|minutos?\b)\s*(?:a\s*p[ée]|de\s*(?:caminhada|carro|onibus|ônibus|metr[oô]|uber))",
    re.IGNORECASE,
)
_DINHEIRO = re.compile(r"R\$\s*(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?", re.IGNORECASE)


def _sem_acento(texto):
    return "".join(
        c for c in unicodedata.normalize("NFKD", (texto or "").lower())
        if not unicodedata.combining(c)
    )


def _data(dia, mes, ano, ano_padrao):
    try:
        dia, mes = int(dia), int(mes)
        ano = int(ano) if ano else ano_padrao
        if ano < 100:
            ano += 2000
        if not (1 <= mes <= 12 and 1 <= dia <= 31):
            return None
        return f"{ano:04d}-{mes:02d}-{dia:02d}"
    except (TypeError, ValueError):
        return None



# Negacao de disponibilidade. Para dizer que NAO tem 9h, o bot precisa escrever
# "9h" - e nenhuma tool devolveu 9h, justamente porque nao existe. Sem isto a
# guarda barra a resposta honesta: em 11/09/2026 uma paciente pediu 9h, o bot
# respondeu com os horarios reais mais "nao temos 9h nesse dia" e a mensagem
# inteira foi descartada.
#
# A mascara cobre SO o valor que a negacao governa - o primeiro logo depois do
# marcador, ou o ultimo logo antes. Dispensar a frase inteira abriria a brecha
# de verdade: "nao temos 9h, mas tenho 10:30" passaria com o 10:30 inventado.
_NEGACAO = re.compile(
    r"n[ãa]o\s+(?:temos|tenho|h[áa]|tem|possu[íi]mos|est[áa]\s+dispon[íi]ve(?:l|is))",
    re.I,
)
# O que conta como valor mascaravel: hora, "dia N" ou data numerica.
_VALOR = re.compile(
    r"\b\d{1,2}\s*[:h](?:\d{2})?"  # minutos COLADOS: "9h 14:00" nao pode virar um valor so
    r"|\bdia\s+\d{1,2}(?:/\d{1,2})?"
    r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?",
    re.I,
)
# Janela curta de proposito. No caso real, "o mais proximo e *09:45*" comeca 30
# caracteres depois do marcador: uma janela larga mascararia o 09:45 tambem, e
# ele PRECISA continuar sendo conferido.
_ALCANCE = 25
# Encadeadores de negacao. Deliberadamente sem virgula e sem "e".
_ELO = re.compile(r"\s*(?:nem|ou)\s+", re.I)


def _mascara_negacoes(texto):
    """Apaga do texto os valores negados, preservando o resto.

    Mascarar em vez de subtrair depois resolve de graca o caso "aparece negado
    aqui e afirmado ali": a ocorrencia afirmada sobrevive no texto e continua
    sendo cobrada.
    """
    if not texto:
        return texto
    fora = []
    for neg in _NEGACAO.finditer(texto):
        depois = _VALOR.search(texto, neg.end(), neg.end() + _ALCANCE)
        if depois:
            fora.append(depois.span())
            # "nao temos 8h nem 9h": a negacao governa os dois. So "nem" e "ou"
            # encadeiam - virgula nao, porque "nao temos 8h, 17:45 esta livre"
            # e afirmacao do 17:45 e precisa continuar sendo conferida.
            fim = depois.end()
            while True:
                elo = _ELO.match(texto, fim)
                if not elo:
                    break
                seguinte = _VALOR.match(texto, elo.end())
                if not seguinte:
                    break
                fora.append(seguinte.span())
                fim = seguinte.end()
        janela = texto[max(0, neg.start() - _ALCANCE):neg.start()]
        antes = list(_VALOR.finditer(janela))
        if antes:
            base = max(0, neg.start() - _ALCANCE)
            fora.append((base + antes[-1].start(), base + antes[-1].end()))

    if not fora:
        return texto
    chars = list(texto)
    for ini, fim in fora:
        for i in range(ini, fim):
            chars[i] = " "
    return "".join(chars)


def fatos_sensiveis(texto, ano=None):
    """Os fatos de banco afirmados neste texto, normalizados.

    Datas viram YYYY-MM-DD, horários HH:MM, dinheiro R$0.00, durações
    'duracao:35' e status 'status:confirmado'. A normalização é o que permite comparar "23/09" da
    resposta com "2026-09-23" da tool.

    Perguntas não entram: quem pergunta não está afirmando nada.
    """
    return _extrai(texto, ano)[0]


def _extrai(texto, ano=None):
    """Os fatos do texto e, à parte, as datas que só apareceram sem ano.

    Data sem ano recebe o ano corrente só para caber no formato YYYY-MM-DD; o
    ano não foi dito. Quem confere a origem precisa saber disso, senão o
    "15 de janeiro" escrito em novembro vira 2026-01-15 e nunca bate com o
    2027-01-15 que a agenda devolveu (PRD 069).
    """
    texto = texto or ""
    ano = ano or relogio.hoje_na_clinica().year
    achados = set()
    com_ano = set()
    sem_ano = set()

    for trecho in _frases_afirmativas(texto):
        # Negar disponibilidade nao e afirma-la: o valor negado sai daqui.
        trecho = _mascara_negacoes(trecho)
        plano = _sem_acento(trecho)

        datas = list(_DATA_NUMERICA.findall(trecho))
        for dia, mes_txt, ano_txt in _DATA_EXTENSO.findall(trecho):
            mes = MESES.get(_sem_acento(mes_txt))
            if mes:
                datas.append((dia, mes, ano_txt))
        for dia, mes, ano_txt in datas:
            d = _data(dia, mes, ano_txt, ano)
            if d:
                achados.add(d)
                (com_ano if ano_txt else sem_ano).add(d)

        for hora, minuto in _HORA.findall(trecho):
            h = int(hora)
            if 0 <= h <= 23:
                achados.add(f"{h:02d}:{int(minuto or 0):02d}")

        for minutos in _DURACAO.findall(trecho):
            achados.add(f"duracao:{int(minutos)}")
        # "13 minutos a pé" é o trajeto do metrô até a clínica, que está no
        # endereço do prompt - não a duração da sessão. Era acusado como fato
        # inventado em toda mensagem de confirmação.
        for minutos in _DESLOCAMENTO.findall(trecho):
            achados.discard(f"duracao:{int(minutos)}")

        achados |= dinheiro_no_texto(trecho)

        # "Confirmado: o horário 07:45 está disponível" abre com a palavra como
        # interjeição - é o bot concordando, não afirmando o estado de uma
        # sessão. Afirmação de status vem depois do sujeito ("sua sessão está
        # confirmada"), nunca abrindo a frase seguida de dois-pontos ou vírgula.
        sem_interjeicao = _INTERJEICAO_DE_STATUS.sub("", plano, count=1)
        for chave, palavras in STATUS.items():
            if any(p in sem_interjeicao for p in palavras):
                achados.add(f"status:{chave}")

    return achados, sem_ano - com_ano


def dinheiro_no_texto(texto):
    """Valores em reais de um texto, normalizados.

    UMA funcao para os dois lados da comparacao. Antes a resposta do modelo era
    normalizada aqui e o valor da tool em `_valor_simples`, e as duas rotinas
    divergiam: o bot dizia "R$ 65" (virava `R$65.00`) e a tool devolvia
    `price_display: "R$ 65,00"`, que caia no ramo de string e so era vasculhado
    por datas. Resultado: TODO preco vindo de tool era acusado como fato sem
    origem, em toda mensagem que citasse valor.

    Nao bloqueava - dinheiro so gera aviso -, mas poluia o log exatamente na
    classe de fato que mais se quer vigiar quando o bot atende mais gente.
    """
    achados = set()
    for inteiro, centavos in _DINHEIRO.findall(texto or ""):
        valor = float(inteiro.replace(".", "")) + int(centavos or 0) / 100
        achados.add(f"R${valor:.2f}")
    return achados


def _frases_afirmativas(texto):
    r"""Separa o texto em frases, descartando as interrogativas.

    "Qual horário prefere?" não afirma horário nenhum - cobrar origem dela
    faria o guardrail disparar em conversa normal.

    O `(?!\d)` impede que o separador de milhar vire fim de frase. Sem ele,
    "R$ 1.234,56" era partido em "R$ 1" e "234,56", e o valor extraído virava
    R$ 1,00 - que nenhuma tool respaldaria. Decimal solto ("3.5 cm") tinha o
    mesmo problema.
    """
    for frase in re.split(r"(?<=[.!?\n])(?!\d)\s*", texto or ""):
        if frase.strip() and not frase.rstrip().endswith("?"):
            yield frase


def _valores_das_tools(resultado, encontrados, chave_pai=None):
    """Percorre o resultado da tool em qualquer profundidade.

    Os retornos chegam embrulhados de formas diferentes por tool; procurar por
    caminho fixo deixaria passar valor legítimo e o guardrail barraria resposta
    correta.

    Escalar solto dentro de lista herda a chave de quem o contém. Sem isso,
    `available_slots: ["18:00", "18:15"]` ficava invisível - os horários não
    tinham chave própria e nunca chegavam ao extrator, então o bot listava os
    horários que a tool devolveu e era acusado de tê-los inventado.
    """
    if isinstance(resultado, dict):
        for chave, valor in resultado.items():
            if isinstance(valor, (dict, list)):
                _valores_das_tools(valor, encontrados, chave)
            else:
                _valor_simples(chave, valor, encontrados)
    elif isinstance(resultado, list):
        for item in resultado:
            if isinstance(item, (dict, list)):
                _valores_das_tools(item, encontrados, chave_pai)
            else:
                _valor_simples(chave_pai or "", item, encontrados)


def _valor_simples(chave, valor, encontrados):
    if valor is None:
        return
    texto = str(valor)
    chave_plana = _sem_acento(chave)

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        encontrados.add(texto)
    elif re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", texto):
        h, m = texto.split(":")[:2]
        encontrados.add(f"{int(h):02d}:{int(m):02d}")
    elif "cents" in chave_plana and str(valor).isdigit():
        encontrados.add(f"R${int(valor) / 100:.2f}")
    elif chave_plana.endswith("price") and str(valor).replace(".", "").isdigit():
        encontrados.add(f"R${float(valor):.2f}")
    elif "duration" in chave_plana and str(valor).isdigit():
        encontrados.add(f"duracao:{int(valor)}")
    elif chave_plana == "status":
        mapa = {"CONFIRMED": "confirmado", "CANCELLED": "cancelado",
                "RESCHEDULED": "reagendado"}
        rotulo = mapa.get(texto.upper())
        if rotulo:
            encontrados.add(f"status:{rotulo}")
    elif isinstance(valor, str):
        # Datas e horas também aparecem no meio de textos que a tool devolve.
        for d, m, a in _DATA_NUMERICA.findall(texto):
            achado = _data(d, m, a, relogio.hoje_na_clinica().year)
            if achado:
                encontrados.add(achado)

    # Dinheiro pode vir em QUALQUER campo de texto, e vem: `price_display`,
    # `original_price_display`, `discount_message`. Fora do elif porque as
    # chaves acima nao se excluem - um campo pode ter data e valor.
    if isinstance(valor, str):
        encontrados |= dinheiro_no_texto(texto)


_DATA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FATO_DE_AGENDA = re.compile(r"^(?:\d{4}-\d{2}-\d{2}|\d{2}:\d{2})$")


def fatos_de_agenda(fatos):
    """Dos fatos sem origem, os que marcam um compromisso: data e horário.

    São os únicos que a pessoa anota e organiza o dia em volta. Um preço errado
    se corrige na mensagem seguinte; uma paciente que aparece numa quarta que
    não existe perdeu a tarde dela.

    Duração, preço e status ficam de fora do bloqueio de propósito: erram para
    o lado do constrangimento, não da viagem perdida, e barrar tudo calaria o
    bot na maioria das respostas.
    """
    return {f for f in fatos or () if _FATO_DE_AGENDA.match(str(f))}


def fatos_sem_origem(resposta, resultados_de_tools, ano=None):
    """Os fatos afirmados na resposta que nenhuma tool respaldou.

    Conjunto vazio significa que tudo que a resposta afirma tem origem. Qualquer
    item devolvido é uma afirmação que o modelo produziu sozinho.
    """
    afirmados, sem_ano = _extrai(resposta, ano=ano)
    if not afirmados:
        return set()

    respaldados = set()
    for resultado in resultados_de_tools or []:
        _valores_das_tools(resultado, respaldados)

    # Data escrita sem ano vale pelo dia e mês: "15 de janeiro" tem origem se
    # alguma tool devolveu um 15/01, de qualquer ano. A agenda abre poucos
    # meses à frente, então não há dois 15/01 em jogo; adivinhar o ano é que
    # errava (PRD 069).
    dias_respaldados = {f[5:] for f in respaldados if _DATA_ISO.match(f)}
    return {
        f for f in afirmados - respaldados
        if not (f in sem_ano and f[5:] in dias_respaldados)
    }
