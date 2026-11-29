import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useAcaoDoDisparo, useBaixarCsv, useDisparo } from '@/hooks/useDisparos'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Confirmacao } from '@/components/ui/Confirmacao'
import { ErrorState } from '@/components/ui/ErrorState'
import { SkeletonTable } from '@/components/ui/Skeleton'
import { formatDateBR, formatTime } from '@/utils/formatDate'
import { formatPhone } from '@/utils/formatPhone'
import {
  naoRecebeu, previsaoDeTermino, rotuloDaEntrega, rotuloDoDestinatario, rotuloDoMotivo, rotuloDoStatus,
} from '@/lib/motivosDoDisparo'
import type { AcaoDoDisparo, DestinatarioDoDisparo } from '@/types'

type Filtro = 'todos' | 'nao_receberam' | 'sem_confirmacao'

const CONFIRMACOES: Record<AcaoDoDisparo, { pergunta: string; detalhe: string; acao: string; tom: 'neutro' | 'perigo' }> = {
  pausar: {
    pergunta: 'Pausar este disparo?',
    detalhe: 'Quem está na fila espera; quem já recebeu não é afetada. Dá para retomar depois.',
    acao: 'Pausar',
    tom: 'neutro',
  },
  retomar: {
    pergunta: 'Retomar o disparo?',
    detalhe: 'O próximo lote sai em até 2 minutos.',
    acao: 'Retomar',
    tom: 'neutro',
  },
  cancelar: {
    pergunta: 'Cancelar o disparo?',
    detalhe: 'Quem está na fila não recebe mais. Não dá para desfazer.',
    acao: 'Cancelar disparo',
    tom: 'perigo',
  },
}

export function DisparoPage() {
  const { disparoId } = useParams<{ disparoId: string }>()
  const { data: disparo, isLoading, isError, error, refetch } = useDisparo(disparoId)
  const acao = useAcaoDoDisparo()
  const csv = useBaixarCsv()
  const [confirmando, setConfirmando] = useState<AcaoDoDisparo | null>(null)
  const [filtro, setFiltro] = useState<Filtro>('todos')
  const [erroDaAcao, setErroDaAcao] = useState<string | null>(null)

  const linhas = useMemo(() => {
    const todas = disparo?.destinatarios ?? []
    if (filtro === 'nao_receberam') return todas.filter((d) => naoRecebeu(d.status))
    if (filtro === 'sem_confirmacao') return todas.filter((d) => d.entrega === 'SEM_CONFIRMACAO')
    return todas
  }, [disparo, filtro])

  const executa = async (nome: AcaoDoDisparo) => {
    if (!disparoId) return
    setErroDaAcao(null)
    try {
      await acao.mutateAsync({ disparoId, acao: nome })
      setConfirmando(null)
    } catch (e) {
      const resposta = (e as { response?: { data?: { message?: string } } } | null)?.response
      setErroDaAcao(resposta?.data?.message ?? 'Não foi possível executar a ação.')
    }
  }

  if (isLoading) return <div className="p-4 md:p-8"><SkeletonTable rows={6} /></div>
  if (isError || !disparo) {
    return (
      <div className="p-4 md:p-8">
        <ErrorState
          message={error instanceof Error ? error.message : 'Disparo não encontrado.'}
          onRetry={() => refetch()}
        />
      </div>
    )
  }

  const status = rotuloDoStatus(disparo.status)
  const feitos = disparo.enviados + disparo.falhas + disparo.pulados
  const pct = disparo.total ? Math.round((feitos / disparo.total) * 100) : 0
  const acoesPossiveis: AcaoDoDisparo[] =
    disparo.status === 'ENVIANDO' ? ['pausar', 'cancelar']
    : disparo.status === 'PAUSADO' ? ['retomar', 'cancelar']
    : []

  return (
    <div className="p-4 md:p-8 space-y-6 max-w-5xl">
      <div>
        <Link to="/disparos" className="text-sm text-gray-500 hover:text-gray-700">&larr; Disparos</Link>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-bold text-gray-800">Disparo de {formatDateBR(disparo.criado_em)}</h1>
          <Badge variant={status.variant}>{status.label}</Badge>
        </div>
        <p className="text-sm text-gray-400 mt-0.5">
          {disparo.criado_por ? `Criado por ${disparo.criado_por}` : 'Criado pelo painel'}
          {disparo.bot_conduz && disparo.datas.length > 0 && (
            <> &middot; o bot oferece {disparo.datas.map((d) => d.slice(8, 10) + '/' + d.slice(5, 7)).join(', ')}</>
          )}
        </p>
      </div>

      {/* Progresso */}
      <section className="rounded-xl border border-gray-200 bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <p className="text-sm font-medium text-gray-800" aria-live="polite">
            {disparo.enviados} de {disparo.total} enviada{disparo.total !== 1 ? 's' : ''}
          </p>
          <p className="text-xs text-gray-500">
            {disparo.status === 'ENVIANDO' && disparo.retoma_em && <>Em silêncio: retoma às {formatTime(disparo.retoma_em)}</>}
            {disparo.status === 'ENVIANDO' && !disparo.retoma_em && disparo.pendentes > 0 && <>Termina em {previsaoDeTermino(disparo.pendentes)}</>}
            {disparo.status === 'PAUSADO' && <>Pausado: {disparo.motivo_da_pausa ?? 'pela recepção'}</>}
            {disparo.status === 'CONCLUIDO' && disparo.concluido_em && <>Concluído em {formatDateBR(disparo.concluido_em)}</>}
          </p>
        </div>
        <div className="h-2 w-full rounded-full bg-gray-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-2 rounded-full bg-emerald-500 transition-all duration-300" style={{ width: `${pct}%` }} />
        </div>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5 text-sm">
          <Numero rotulo="Na fila" valor={disparo.pendentes} />
          <Numero rotulo="Entregues" valor={disparo.entregues} />
          <Numero rotulo="Sem confirmação" valor={disparo.sem_confirmacao} />
          <Numero rotulo="Falhas" valor={disparo.falhas} />
          <Numero rotulo="Não receberam" valor={disparo.pulados} />
        </dl>

        {acoesPossiveis.length > 0 && (
          <div className="pt-1">
            {confirmando ? (
              <Confirmacao
                {...CONFIRMACOES[confirmando]}
                loading={acao.isPending}
                onConfirmar={() => void executa(confirmando)}
                onVoltar={() => setConfirmando(null)}
              />
            ) : (
              <div className="flex flex-wrap gap-2">
                {acoesPossiveis.map((nome) => (
                  <Button
                    key={nome}
                    size="sm"
                    variant={nome === 'cancelar' ? 'danger' : 'secondary'}
                    className="min-h-11 sm:min-h-0"
                    onClick={() => setConfirmando(nome)}
                  >
                    {CONFIRMACOES[nome].acao}
                  </Button>
                ))}
              </div>
            )}
            {erroDaAcao && <p className="mt-2 text-sm text-red-600" role="alert">{erroDaAcao}</p>}
          </div>
        )}
      </section>

      {/* Mensagem */}
      <section className="space-y-1.5">
        <h2 className="text-sm font-semibold text-gray-800">Mensagem</h2>
        <p className="rounded-lg bg-gray-50 border border-gray-200 px-4 py-3 text-sm text-gray-700 whitespace-pre-line">
          {disparo.texto}
        </p>
      </section>

      {/* Pessoas */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex gap-1" role="group" aria-label="Filtrar pessoas">
            {([
              { key: 'todos', label: `Todas (${disparo.total})` },
              { key: 'nao_receberam', label: `Não receberam (${disparo.falhas + disparo.pulados})` },
              { key: 'sem_confirmacao', label: `Sem confirmação (${disparo.sem_confirmacao})` },
            ] as { key: Filtro; label: string }[]).map(({ key, label }) => (
              <button
                key={key}
                type="button"
                aria-pressed={filtro === key}
                onClick={() => setFiltro(key)}
                className={[
                  'rounded-md px-3 py-1.5 text-sm transition-colors min-h-11 sm:min-h-0 whitespace-nowrap',
                  filtro === key ? 'bg-gray-800 text-white' : 'text-gray-600 hover:bg-gray-100',
                ].join(' ')}
              >
                {label}
              </button>
            ))}
          </div>
          <Button size="sm" variant="ghost" className="min-h-11 sm:min-h-0" loading={csv.isPending} onClick={() => csv.mutate(disparo.id)}>
            Exportar CSV
          </Button>
        </div>

        {linhas.length === 0 ? (
          <p className="text-sm text-gray-500 py-6 text-center">Ninguém neste filtro.</p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs font-medium text-gray-500">
                <tr>
                  <th className="px-4 py-2.5">Paciente</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Motivo</th>
                  <th className="px-4 py-2.5">Entrega</th>
                  <th className="px-4 py-2.5">Enviada às</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {linhas.map((d) => <LinhaDaPessoa key={d.id} d={d} />)}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

function Numero({ rotulo, valor }: { rotulo: string; valor: number }) {
  return (
    <div>
      <dt className="text-xs text-gray-500">{rotulo}</dt>
      <dd className="text-base font-semibold text-gray-800">{valor}</dd>
    </div>
  )
}

function LinhaDaPessoa({ d }: { d: DestinatarioDoDisparo }) {
  const status = rotuloDoDestinatario(d.status)
  return (
    <tr>
      {/* Largura mínima e telefone sem quebra: no celular a coluna
          espremia o nome palavra por palavra. A tabela rola na horizontal. */}
      <td className="px-4 py-2.5 min-w-[12rem]">
        <p className="text-gray-800">{d.nome ?? 'Sem nome'}</p>
        <p className="text-xs text-gray-400 whitespace-nowrap">{formatPhone(d.phone)}</p>
      </td>
      <td className="px-4 py-2.5"><Badge variant={status.variant}>{status.label}</Badge></td>
      <td className="px-4 py-2.5 text-gray-600">{rotuloDoMotivo(d.motivo)}</td>
      <td className="px-4 py-2.5 text-gray-600 whitespace-nowrap">{rotuloDaEntrega(d.entrega)}</td>
      <td className="px-4 py-2.5 text-gray-600 whitespace-nowrap">{d.enviado_em ? formatTime(d.enviado_em) : ''}</td>
    </tr>
  )
}
