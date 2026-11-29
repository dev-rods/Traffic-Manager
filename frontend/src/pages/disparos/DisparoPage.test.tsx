import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DisparoPage } from './DisparoPage'
import type { DestinatarioDoDisparo, Disparo } from '@/types'

/**
 * O detalhe mostra o progresso, filtra "não receberam" e pede confirmação
 * antes de pausar ou cancelar (PRD 053: ação que fala com paciente ou
 * interrompe não executa no primeiro clique).
 */
const mutateAsync = vi.fn()
const disparoMock = vi.fn()

vi.mock('@/hooks/useDisparos', () => ({
  useDisparo: () => disparoMock(),
  useAcaoDoDisparo: () => ({ mutateAsync, isPending: false }),
  useBaixarCsv: () => ({ mutate: vi.fn(), isPending: false }),
}))

function dest(id: string, nome: string, extra: Partial<DestinatarioDoDisparo> = {}): DestinatarioDoDisparo {
  return {
    id, patient_id: `p${id}`, phone: '5511999990000', nome, origem: 'filtro', status: 'ENVIADO', motivo: null,
    provider_message_id: '3EB0', enviado_em: '2026-11-28T15:00:00+00:00', entrega: 'LIDA', entrega_em: null, ...extra,
  }
}

const DISPARO: Disparo = {
  id: 'd1', clinic_id: 'c1', criado_por: 'Recepção', texto: 'Oi {nome}!', datas: ['2026-12-08'], bot_conduz: true,
  criterios: { dias_sem_mensagem: 7, incluir_com_sessao_futura: false, so_quem_ja_fez_sessao: false, ultima_visita_ate: null },
  status: 'ENVIANDO', motivo_da_pausa: null, total: 4, criado_em: '2026-11-28T14:00:00+00:00', concluido_em: null,
  enviados: 2, falhas: 1, pulados: 0, pendentes: 1, entregues: 1, sem_confirmacao: 0,
  destinatarios: [
    dest('1', 'Ana'),
    dest('2', 'Bia', { entrega: null }),
    dest('3', 'Cris', { status: 'FALHOU', motivo: 'z-api 500', entrega: null, enviado_em: null }),
    dest('4', 'Dani', { status: 'PENDENTE', entrega: null, enviado_em: null }),
  ],
}

function renderiza() {
  render(
    <MemoryRouter initialEntries={['/disparos/d1']}>
      <Routes>
        <Route path="/disparos/:disparoId" element={<DisparoPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  mutateAsync.mockReset().mockResolvedValue(DISPARO)
  disparoMock.mockReset().mockReturnValue({ data: DISPARO, isLoading: false, isError: false, refetch: vi.fn() })
})

describe('DisparoPage', () => {
  it('mostra o progresso e a previsão', () => {
    renderiza()
    expect(screen.getByText('2 de 4 enviadas')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '75')
    expect(screen.getByText('Termina em cerca de 2 min')).toBeInTheDocument()
  })

  it('"Não receberam" filtra falhas e puladas, com o motivo', async () => {
    renderiza()
    expect(screen.getAllByRole('row')).toHaveLength(5)
    await userEvent.click(screen.getByRole('button', { name: 'Não receberam (1)' }))
    const linhas = screen.getAllByRole('row')
    expect(linhas).toHaveLength(2)
    expect(within(linhas[1]).getByText('Cris')).toBeInTheDocument()
    expect(within(linhas[1]).getByText('z-api 500')).toBeInTheDocument()
  })

  it('pausar pede confirmação e só então chama a ação', async () => {
    renderiza()
    await userEvent.click(screen.getByRole('button', { name: 'Pausar' }))
    expect(mutateAsync).not.toHaveBeenCalled()
    const grupo = screen.getByRole('group', { name: 'Pausar este disparo?' })
    await userEvent.click(within(grupo).getByRole('button', { name: 'Pausar' }))
    expect(mutateAsync).toHaveBeenCalledWith({ disparoId: 'd1', acao: 'pausar' })
  })

  it('concluído não oferece ações', () => {
    disparoMock.mockReturnValue({
      data: { ...DISPARO, status: 'CONCLUIDO', pendentes: 0, concluido_em: '2026-11-28T15:30:00+00:00' },
      isLoading: false, isError: false, refetch: vi.fn(),
    })
    renderiza()
    expect(screen.queryByRole('button', { name: 'Pausar' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancelar disparo' })).toBeNull()
    expect(screen.getByText(/Concluído em/)).toBeInTheDocument()
  })

  it('em silêncio diz quando retoma', () => {
    disparoMock.mockReturnValue({
      data: { ...DISPARO, retoma_em: '2026-11-29T08:00:00+00:00' },
      isLoading: false, isError: false, refetch: vi.fn(),
    })
    renderiza()
    expect(screen.getByText(/Em silêncio: retoma às/)).toBeInTheDocument()
  })
})
