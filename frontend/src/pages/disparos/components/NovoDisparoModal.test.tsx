import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NovoDisparoModal } from './NovoDisparoModal'
import type { CriteriosDoDisparo, PessoaDaPrevia, PreviaDoDisparo } from '@/types'

/**
 * A prévia é do servidor e editável (decisão 1 do PRD 071): mudar um filtro
 * refaz a consulta, remover tira da lista enviada, acrescentar pela busca põe
 * com origem `manual`, e quem nunca pode entrar (silenciada, telefone
 * inválido) não ganha botão. Em modo lista fixa não há filtro nem busca.
 */
const mutateAsync = vi.fn()
const previaMock = vi.fn()
const buscaMock = vi.fn()

vi.mock('@/hooks/useDisparos', () => ({
  usePreviaDoDisparo: (c: CriteriosDoDisparo, enabled: boolean) => previaMock(c, enabled),
  useBuscaDePacientes: (q: string) => buscaMock(q),
  useCriarDisparo: () => ({ mutateAsync, isPending: false }),
}))
vi.mock('@/hooks/useDebounce', () => ({ useDebounce: (v: string) => v }))

function pessoa(id: string, name: string, extra: Partial<PessoaDaPrevia> = {}): PessoaDaPrevia {
  return { id, name, phone: '5511999990000', ultima: null, proxima: null, last_message_at: null, motivo: null, ...extra }
}

const PREVIA: PreviaDoDisparo = {
  aptas: [pessoa('p1', 'Ana Apta'), pessoa('p2', 'Bia Apta')],
  excluidas: { com_sessao_futura: [pessoa('p3', 'Cris', { motivo: 'com_sessao_futura' })] },
  totais: { aptas: 2, ativas: 3, com_sessao_futura: 1 },
  criterios: { dias_sem_mensagem: 7, incluir_com_sessao_futura: false, so_quem_ja_fez_sessao: false, ultima_visita_ate: null },
}
const DATAS = ['2026-12-08', '2026-12-15']

function renderiza(props: Partial<React.ComponentProps<typeof NovoDisparoModal>> = {}) {
  const onCriado = vi.fn()
  render(
    <NovoDisparoModal
      open
      onClose={vi.fn()}
      onCriado={onCriado}
      availableDates={DATAS}
      clinicTemplate="Oi {nome}! Datas: {datas}."
      {...props}
    />,
  )
  return { onCriado }
}

beforeEach(() => {
  mutateAsync.mockReset().mockResolvedValue({ id: 'd1' })
  previaMock.mockReset().mockReturnValue({ data: PREVIA, isPending: false, isError: false, refetch: vi.fn() })
  buscaMock.mockReset().mockReturnValue({ data: undefined })
})

describe('NovoDisparoModal: prévia editável', () => {
  it('lista as aptas e os totais, e manda a lista com origem filtro', async () => {
    const { onCriado } = renderiza()
    const lista = screen.getByRole('list', { name: 'Quem vai receber' })
    expect(within(lista).getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText('2 aptas')).toBeInTheDocument()
    expect(screen.getByText('1 já tem sessão marcada')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo para 2 pessoas/ }))
    expect(mutateAsync).toHaveBeenCalledWith(expect.objectContaining({
      botConduz: true,
      datas: DATAS,
      destinatarios: [{ patientId: 'p1', origem: 'filtro' }, { patientId: 'p2', origem: 'filtro' }],
    }))
    expect(mutateAsync.mock.calls[0][0].texto).toBe('Oi {nome}! Datas: 08/12, 15/12.')
    expect(onCriado).toHaveBeenCalledWith({ id: 'd1' })
  })

  it('mudar um filtro refaz a prévia com os critérios novos', async () => {
    renderiza()
    await userEvent.click(screen.getByLabelText('Incluir quem já tem sessão marcada'))
    const ultimo = previaMock.mock.calls[previaMock.mock.calls.length - 1][0] as CriteriosDoDisparo
    expect(ultimo.incluir_com_sessao_futura).toBe(true)
    expect(previaMock.mock.calls[previaMock.mock.calls.length - 1][1]).toBe(true)

    const dias = screen.getByLabelText('Sem mensagem há (dias)')
    await userEvent.clear(dias)
    await userEvent.type(dias, '14')
    expect((previaMock.mock.calls[previaMock.mock.calls.length - 1][0] as CriteriosDoDisparo).dias_sem_mensagem).toBe(14)
  })

  it('remover tira da lista enviada', async () => {
    renderiza()
    await userEvent.click(screen.getByRole('button', { name: 'Remover Ana Apta' }))
    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo para 1 pessoa$/ }))
    expect(mutateAsync.mock.calls[0][0].destinatarios).toEqual([{ patientId: 'p2', origem: 'filtro' }])
  })

  it('acrescentar pela busca entra como manual; silenciada não tem como entrar', async () => {
    buscaMock.mockReturnValue({
      data: [
        pessoa('p3', 'Cris Futura', { motivo: 'com_sessao_futura', pode_entrar: true }),
        pessoa('p5', 'Eva Silenciada', { motivo: 'silenciado', pode_entrar: false }),
      ],
    })
    renderiza()
    await userEvent.type(screen.getByLabelText('Acrescentar paciente'), 'Cr')
    const resultado = screen.getByRole('list', { name: 'Resultado da busca' })
    expect(within(resultado).getByText('Já tem sessão marcada', { exact: false })).toBeInTheDocument()
    expect(within(resultado).getByRole('button', { name: 'Não pode' })).toBeDisabled()
    await userEvent.click(within(resultado).getByRole('button', { name: 'Acrescentar' }))

    const lista = screen.getByRole('list', { name: 'Quem vai receber' })
    expect(within(lista).getAllByRole('listitem')).toHaveLength(3)
    expect(within(lista).getByText('Acrescentada à mão')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo para 3 pessoas/ }))
    expect(mutateAsync.mock.calls[0][0].destinatarios).toContainEqual({ patientId: 'p3', origem: 'manual' })
  })

  it('sem bot, o disparo sai sem datas', async () => {
    renderiza()
    await userEvent.click(screen.getByLabelText(/O bot conduz o agendamento/))
    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo/ }))
    expect(mutateAsync.mock.calls[0][0]).toMatchObject({ botConduz: false, datas: [] })
  })

  it('erro do servidor aparece e não fecha', async () => {
    mutateAsync.mockRejectedValue({ response: { data: { message: 'não podem receber: Eva' } } })
    const { onCriado } = renderiza()
    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('não podem receber: Eva')
    expect(onCriado).not.toHaveBeenCalled()
  })
})

describe('NovoDisparoModal: lista fixa (seleção na lista de pacientes)', () => {
  it('não consulta a prévia, não mostra filtros e manda origem selecao', async () => {
    renderiza({
      listaFixa: [
        { id: 'a', name: 'Ana', phone: '5511999990000' },
        { id: 'b', name: 'Bia Muda', phone: '5511987654321', silenciado: true },
      ],
    })
    expect(previaMock.mock.calls.every((c) => c[1] === false)).toBe(true)
    expect(screen.queryByLabelText('Sem mensagem há (dias)')).toBeNull()
    expect(screen.queryByLabelText('Acrescentar paciente')).toBeNull()
    expect(screen.getByText(/1 contato silenciado fica de fora/)).toHaveTextContent('Bia Muda')

    await userEvent.click(screen.getByRole('button', { name: /Agendar disparo para 1 pessoa$/ }))
    expect(mutateAsync.mock.calls[0][0].destinatarios).toEqual([{ patientId: 'a', origem: 'selecao' }])
  })
})
