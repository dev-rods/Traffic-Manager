"""O valor com desconto chega junto das datas (PRD 069).

Em 26 e 28/11/2026 o bot calculou o desconto, escreveu o resumo ("De R$ 335,00
por R$ 284,75") e a paciente recebeu só as datas. O texto se perdia de dois
jeitos:

- escrito junto da chamada a check_availability, é tratado como narração de
  intenção e só a fala final sai;
- a trava de data sem consulta (PRD 064) apaga a fala inteira, preço junto,
  quando ela termina em "quer que eu veja as datas?".

As duas regras estão certas para o que vigiam. Em vez de afrouxá-las, o código
garante o valor: se o turno calculou o desconto e a mensagem que sai não traz o
valor final, a linha do total entra no começo, montada do resultado da tool.
"""
from src.services.proveniencia import dinheiro_no_texto


def do_resultado(resultado):
    """O resultado da calculate_discount que serve de resumo, ou None.

    Recusa (áreas não confirmadas, erro de banco) não tem valor a anunciar.
    """
    if not isinstance(resultado, dict) or resultado.get("error"):
        return None
    if not resultado.get("discounted_price_display"):
        return None
    return resultado


def falta_no_texto(resultado, *textos):
    """True quando nenhum dos textos traz o valor final do desconto."""
    preco = dinheiro_no_texto(resultado["discounted_price_display"])
    ditos = set()
    for texto in textos:
        ditos |= dinheiro_no_texto(texto or "")
    return not (preco & ditos)


def linha(resultado):
    """A linha do total, no formato que o modelo já usa na conversa."""
    final = resultado["discounted_price_display"]
    pct = resultado.get("discount_pct") or 0
    original = resultado.get("original_price_display")
    if pct > 0 and original and original != final:
        return f"Total: De ~{original}~ por *{final}* ({pct}% de desconto)"
    return f"Total: *{final}*"
