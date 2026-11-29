import { describe, expect, it } from 'vitest'
import { MOTIVOS, ORDEM_DAS_EXCLUSOES, naoRecebeu, previsaoDeTermino, rotuloDoMotivo } from './motivosDoDisparo'

describe('motivos do disparo', () => {
  it('toda exclusão da prévia tem texto e ordem', () => {
    for (const chave of ORDEM_DAS_EXCLUSOES) {
      expect(MOTIVOS[chave], chave).toBeTruthy()
    }
  })

  it('chave desconhecida volta como veio, vazio vira vazio', () => {
    expect(rotuloDoMotivo('agendou')).toBe('Agendou antes do envio')
    expect(rotuloDoMotivo('coisa_nova')).toBe('coisa_nova')
    expect(rotuloDoMotivo(null)).toBe('')
  })

  it('não recebeu é falhou ou pulada; na fila ainda pode receber', () => {
    expect(naoRecebeu('FALHOU')).toBe(true)
    expect(naoRecebeu('PULADO')).toBe(true)
    expect(naoRecebeu('PENDENTE')).toBe(false)
    expect(naoRecebeu('ENVIADO')).toBe(false)
  })

  it('previsão segue o ritmo de 25 a cada 2 minutos', () => {
    expect(previsaoDeTermino(0)).toBe('')
    expect(previsaoDeTermino(1)).toBe('cerca de 2 min')
    expect(previsaoDeTermino(25)).toBe('cerca de 2 min')
    expect(previsaoDeTermino(26)).toBe('cerca de 4 min')
    expect(previsaoDeTermino(300)).toBe('cerca de 24 min')
    expect(previsaoDeTermino(800)).toBe('cerca de 1 h 4 min')
  })
})
