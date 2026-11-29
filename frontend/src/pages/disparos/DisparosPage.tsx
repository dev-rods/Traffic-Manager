import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useDisparos } from '@/hooks/useDisparos'
import { useClinic } from '@/hooks/useClinic'
import { useAvailabilityRules } from '@/hooks/useAvailabilityRules'
import { proximasDatas } from '@/utils/proximasDatas'
import { formatDateBR, formatTime } from '@/utils/formatDate'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { ErrorState } from '@/components/ui/ErrorState'
import { SkeletonTable } from '@/components/ui/Skeleton'
import { previsaoDeTermino, rotuloDoStatus } from '@/lib/motivosDoDisparo'
import { NovoDisparoModal } from './components/NovoDisparoModal'
import type { Disparo } from '@/types'

export function DisparosPage() {
  const navigate = useNavigate()
  const [novoAberto, setNovoAberto] = useState(false)
  const { data: disparos, isLoading, isError, error, refetch } = useDisparos()
  const { data: clinic } = useClinic()
  const { data: rulesData } = useAvailabilityRules()
  const availableDates = useMemo(
    () => proximasDatas(rulesData?.data, clinic?.max_future_dates),
    [rulesData, clinic],
  )

  return (
    <div className="p-4 md:p-8 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-gray-800">Disparos</h1>
          <p className="text-sm text-gray-400 mt-0.5">
            Lembrete da agenda para quem está sem sessão marcada, enviado em lotes pelo sistema
          </p>
        </div>
        <Button onClick={() => setNovoAberto(true)} className="min-h-11">Novo disparo</Button>
      </div>

      {isLoading && <SkeletonTable rows={4} />}
      {isError && (
        <ErrorState
          message={error instanceof Error ? error.message : 'Erro ao carregar os disparos.'}
          onRetry={() => refetch()}
        />
      )}
      {disparos && disparos.length === 0 && (
        <EmptyState
          title="Nenhum disparo ainda"
          description="O primeiro disparo monta a lista de quem está apta e envia em lotes, sem depender de selecionar página a página."
          action={<Button onClick={() => setNovoAberto(true)}>Criar o primeiro disparo</Button>}
        />
      )}
      {disparos && disparos.length > 0 && (
        <ul className="space-y-3" aria-label="Disparos">
          {disparos.map((d) => <LinhaDoDisparo key={d.id} disparo={d} />)}
        </ul>
      )}

      {novoAberto && (
        <NovoDisparoModal
          open
          availableDates={availableDates}
          clinicTemplate={clinic?.batch_message_template}
          onClose={() => setNovoAberto(false)}
          onCriado={(d) => { setNovoAberto(false); navigate(`/disparos/${d.id}`) }}
        />
      )}
    </div>
  )
}

function LinhaDoDisparo({ disparo }: { disparo: Disparo }) {
  const status = rotuloDoStatus(disparo.status)
  const feitos = disparo.enviados + disparo.falhas + disparo.pulados
  const pct = disparo.total ? Math.round((feitos / disparo.total) * 100) : 0
  return (
    <li>
      <Link
        to={`/disparos/${disparo.id}`}
        className="block rounded-xl border border-gray-200 bg-white p-4 hover:border-gray-300 transition-colors"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Badge variant={status.variant}>{status.label}</Badge>
            <span className="text-sm text-gray-700">{formatDateBR(disparo.criado_em)}</span>
            {disparo.criado_por && <span className="text-xs text-gray-400 truncate">por {disparo.criado_por}</span>}
          </div>
          <span className="text-sm font-medium text-gray-800">
            {disparo.enviados} de {disparo.total} enviada{disparo.total !== 1 ? 's' : ''}
          </span>
        </div>
        <div className="mt-3 h-1.5 w-full rounded-full bg-gray-100" aria-hidden>
          <div className="h-1.5 rounded-full bg-emerald-500 transition-all duration-300" style={{ width: `${pct}%` }} />
        </div>
        <p className="mt-2 text-xs text-gray-500">
          {disparo.falhas > 0 && <>{disparo.falhas} falha{disparo.falhas !== 1 ? 's' : ''} &middot; </>}
          {disparo.pulados > 0 && <>{disparo.pulados} não recebe{disparo.pulados !== 1 ? 'ram' : 'u'} &middot; </>}
          {disparo.status === 'ENVIANDO' && disparo.retoma_em && <>em silêncio, retoma às {formatTime(disparo.retoma_em)}</>}
          {disparo.status === 'ENVIANDO' && !disparo.retoma_em && disparo.pendentes > 0 && <>termina em {previsaoDeTermino(disparo.pendentes)}</>}
          {disparo.status === 'PAUSADO' && disparo.motivo_da_pausa && <>{disparo.motivo_da_pausa}</>}
          {disparo.status === 'CONCLUIDO' && <>{disparo.entregues} entregue{disparo.entregues !== 1 ? 's' : ''}</>}
        </p>
      </Link>
    </li>
  )
}
