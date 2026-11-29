import { useMemo, useState } from 'react'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { useDebounce } from '@/hooks/useDebounce'
import { useBuscaDePacientes, useCriarDisparo, usePreviaDoDisparo } from '@/hooks/useDisparos'
import { formatPhone } from '@/utils/formatPhone'
import { mensagemDoDisparo } from '@/utils/buildDefaultMessage'
import { CampanhaDoBot } from '@/pages/pacientes/components/CampanhaDoBot'
import { MOTIVOS, ORDEM_DAS_EXCLUSOES, rotuloDoMotivo } from '@/lib/motivosDoDisparo'
import type { CriteriosDoDisparo, Disparo, OrigemDoDestinatario, PessoaDaPrevia } from '@/types'

/** Quem vem da seleção da lista de pacientes (modo lista fixa). */
export interface PessoaDaSelecao {
  id: string
  name: string | null
  phone: string
  silenciado?: boolean
}

interface NovoDisparoModalProps {
  open: boolean
  onClose: () => void
  onCriado: (disparo: Disparo) => void
  availableDates: string[]
  clinicTemplate?: string | null
  /**
   * Com lista fixa, não há filtros nem busca: a lista são os selecionados na
   * tela de pacientes (decisão 5 do PRD 071). Sem ela, a prévia vem do
   * servidor a partir dos critérios.
   */
  listaFixa?: PessoaDaSelecao[]
}

const CRITERIOS_PADRAO: CriteriosDoDisparo = {
  dias_sem_mensagem: 7,
  incluir_com_sessao_futura: false,
  so_quem_ja_fez_sessao: false,
  ultima_visita_ate: null,
}

interface Escolhida {
  id: string
  name: string | null
  phone: string
  origem: OrigemDoDestinatario
}

/**
 * Montado SÓ enquanto aberto (a página faz `{aberto && ...}`): texto e datas
 * nascem do que a clínica já carregou, como no modal antigo.
 */
export function NovoDisparoModal({
  open, onClose, onCriado, availableDates, clinicTemplate, listaFixa,
}: NovoDisparoModalProps) {
  const fixa = listaFixa !== undefined
  const [criterios, setCriterios] = useState<CriteriosDoDisparo>(CRITERIOS_PADRAO)
  const [removidas, setRemovidas] = useState<Set<string>>(new Set())
  const [acrescentadas, setAcrescentadas] = useState<Map<string, PessoaDaPrevia>>(new Map())
  const [busca, setBusca] = useState('')
  const buscaDebounced = useDebounce(busca)
  const [datasDaCampanha, setDatasDaCampanha] = useState(() => availableDates.slice(0, 3))
  const [botAssume, setBotAssume] = useState(true)
  const [textoEditado, setTextoEditado] = useState<string | null>(null)
  const [erro, setErro] = useState<string | null>(null)

  const previa = usePreviaDoDisparo(criterios, !fixa)
  const resultadoDaBusca = useBuscaDePacientes(buscaDebounced, criterios)
  const criar = useCriarDisparo()

  const texto = textoEditado ?? mensagemDoDisparo(clinicTemplate, datasDaCampanha)
  const campanhaAtiva = botAssume && datasDaCampanha.length > 0

  const escolhidas: Escolhida[] = useMemo(() => {
    if (fixa) {
      return (listaFixa ?? [])
        .filter((p) => !p.silenciado && !removidas.has(p.id))
        .map((p) => ({ id: p.id, name: p.name, phone: p.phone, origem: 'selecao' as const }))
    }
    const aptas = (previa.data?.aptas ?? [])
      .filter((p) => !removidas.has(p.id))
      .map((p) => ({ id: p.id, name: p.name, phone: p.phone, origem: 'filtro' as const }))
    const ids = new Set(aptas.map((p) => p.id))
    const manuais = [...acrescentadas.values()]
      .filter((p) => !ids.has(p.id) && !removidas.has(p.id))
      .map((p) => ({ id: p.id, name: p.name, phone: p.phone, origem: 'manual' as const }))
    return [...aptas, ...manuais]
  }, [fixa, listaFixa, previa.data, removidas, acrescentadas])

  const silenciadasDaSelecao = fixa ? (listaFixa ?? []).filter((p) => p.silenciado) : []

  const mudaCriterio = <K extends keyof CriteriosDoDisparo>(chave: K, valor: CriteriosDoDisparo[K]) => {
    setCriterios((c) => ({ ...c, [chave]: valor }))
    // Mudar o filtro refaz a lista; o que foi tirado à mão volta a valer a regra.
    setRemovidas(new Set())
  }

  const remove = (id: string) => setRemovidas((prev) => new Set([...prev, id]))
  const acrescenta = (p: PessoaDaPrevia) => {
    setAcrescentadas((prev) => new Map(prev).set(p.id, p))
    setRemovidas((prev) => {
      const n = new Set(prev)
      n.delete(p.id)
      return n
    })
    setBusca('')
  }

  const enviar = async () => {
    setErro(null)
    try {
      const disparo = await criar.mutateAsync({
        texto,
        datas: campanhaAtiva ? datasDaCampanha : [],
        botConduz: campanhaAtiva,
        criterios,
        destinatarios: escolhidas.map((p) => ({ patientId: p.id, origem: p.origem })),
      })
      onCriado(disparo)
    } catch (e) {
      const resposta = (e as { response?: { data?: { message?: string } } } | null)?.response
      setErro(resposta?.data?.message ?? (e instanceof Error ? e.message : 'Não foi possível criar o disparo.'))
    }
  }

  const previewMessage = texto.replace(/\{nome\}/g, escolhidas[0]?.name?.split(' ')[0] || 'Maria')
  const plural = escolhidas.length !== 1

  return (
    <Modal open={open} onClose={onClose} title={fixa ? 'Disparo para as selecionadas' : 'Novo disparo da agenda'} width="lg">
      <div className="space-y-6">
        {/* 1. Quem recebe */}
        <section className="space-y-3">
          <h3 className="text-sm font-semibold text-gray-800">Quem recebe</h3>

          {!fixa && (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label="Sem mensagem há (dias)"
                  type="number"
                  min={0}
                  max={365}
                  value={criterios.dias_sem_mensagem}
                  onChange={(e) => mudaCriterio('dias_sem_mensagem', Math.max(0, Number(e.target.value) || 0))}
                />
                <Input
                  label="Última visita até"
                  type="date"
                  value={criterios.ultima_visita_ate ?? ''}
                  onChange={(e) => mudaCriterio('ultima_visita_ate', e.target.value || null)}
                />
              </div>
              <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-gray-700">
                <label className="flex items-center gap-2 cursor-pointer min-h-11 sm:min-h-0">
                  <input
                    type="checkbox"
                    className="accent-emerald-600 w-4 h-4"
                    checked={criterios.incluir_com_sessao_futura}
                    onChange={(e) => mudaCriterio('incluir_com_sessao_futura', e.target.checked)}
                  />
                  Incluir quem já tem sessão marcada
                </label>
                <label className="flex items-center gap-2 cursor-pointer min-h-11 sm:min-h-0">
                  <input
                    type="checkbox"
                    className="accent-emerald-600 w-4 h-4"
                    checked={criterios.so_quem_ja_fez_sessao}
                    onChange={(e) => mudaCriterio('so_quem_ja_fez_sessao', e.target.checked)}
                  />
                  Só quem já fez sessão
                </label>
              </div>

              {previa.isError && (
                <p className="text-sm text-red-600">
                  Não foi possível montar a prévia.{' '}
                  <button type="button" className="underline" onClick={() => void previa.refetch()}>Tentar de novo</button>
                </p>
              )}
              {previa.data && (
                <ul className="flex flex-wrap gap-1.5 text-xs" aria-label="Totais da prévia">
                  <li className="rounded-md bg-emerald-50 px-2 py-1 font-medium text-emerald-800 ring-1 ring-inset ring-emerald-600/20">
                    {previa.data.totais.aptas} apta{previa.data.totais.aptas !== 1 ? 's' : ''}
                  </li>
                  {ORDEM_DAS_EXCLUSOES.filter((m) => previa.data!.totais[m]).map((m) => (
                    <li key={m} className="rounded-md bg-gray-50 px-2 py-1 text-gray-600 ring-1 ring-inset ring-gray-500/20">
                      {previa.data!.totais[m]} {MOTIVOS[m].toLowerCase()}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {silenciadasDaSelecao.length > 0 && (
            <p className="text-xs text-amber-700">
              {silenciadasDaSelecao.length} contato{silenciadasDaSelecao.length !== 1 ? 's' : ''} silenciado
              {silenciadasDaSelecao.length !== 1 ? 's' : ''} fica{silenciadasDaSelecao.length !== 1 ? 'm' : ''} de fora:{' '}
              {silenciadasDaSelecao.map((p) => p.name ?? formatPhone(p.phone)).join(', ')}.
            </p>
          )}

          <div>
            <span className="text-xs font-medium text-gray-500 block mb-1.5">
              Contatos ({escolhidas.length})
            </span>
            <ul className="rounded-lg border border-gray-200 max-h-48 overflow-y-auto divide-y divide-gray-50" aria-label="Quem vai receber">
              {!fixa && previa.isPending && (
                <li className="px-3 py-2 text-sm text-gray-400">Montando a prévia...</li>
              )}
              {escolhidas.length === 0 && !previa.isPending && (
                <li className="px-3 py-3 text-sm text-gray-500">Ninguém na lista. Mude os filtros ou acrescente pela busca.</li>
              )}
              {escolhidas.map((p) => (
                <li key={p.id} className="flex items-center justify-between px-3 py-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <p className="text-sm text-gray-800 truncate">{p.name ?? 'Sem nome'}</p>
                    <span className="text-xs text-gray-400 shrink-0">{formatPhone(p.phone)}</span>
                    {p.origem === 'manual' && (
                      <span className="text-xs text-brand-700 shrink-0">{rotuloDoMotivo('manual')}</span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => remove(p.id)}
                    aria-label={`Remover ${p.name ?? formatPhone(p.phone)}`}
                    className="text-xs text-gray-400 hover:text-red-500 transition-colors min-h-11 px-2 sm:min-h-0"
                  >
                    &times;
                  </button>
                </li>
              ))}
            </ul>
          </div>

          {!fixa && (
            <div>
              <Input
                label="Acrescentar paciente"
                placeholder="Nome ou telefone"
                value={busca}
                onChange={(e) => setBusca(e.target.value)}
              />
              {buscaDebounced.trim().length >= 2 && resultadoDaBusca.data && (
                <ul className="mt-1 rounded-lg border border-gray-200 divide-y divide-gray-50" aria-label="Resultado da busca">
                  {resultadoDaBusca.data.length === 0 && (
                    <li className="px-3 py-2 text-sm text-gray-500">Ninguém com esse nome ou telefone.</li>
                  )}
                  {resultadoDaBusca.data.map((p) => {
                    const jaEsta = escolhidas.some((e) => e.id === p.id)
                    return (
                      <li key={p.id} className="flex items-center justify-between px-3 py-2 gap-2">
                        <div className="min-w-0">
                          <p className="text-sm text-gray-800 truncate">{p.name ?? 'Sem nome'}</p>
                          <p className="text-xs text-gray-400">
                            {formatPhone(p.phone)}
                            {p.motivo && <> &middot; {rotuloDoMotivo(p.motivo)}</>}
                          </p>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          disabled={jaEsta || p.pode_entrar === false}
                          onClick={() => acrescenta(p)}
                        >
                          {jaEsta ? 'Na lista' : p.pode_entrar === false ? 'Não pode' : 'Acrescentar'}
                        </Button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          )}
        </section>

        {/* 2. Bot */}
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-gray-800">Bot</h3>
          <CampanhaDoBot
            datasDisponiveis={availableDates}
            selecionadas={datasDaCampanha}
            onSelecionar={setDatasDaCampanha}
            ativa={botAssume}
            onAtivar={setBotAssume}
          />
        </section>

        {/* 3. Mensagem */}
        <section className="space-y-3">
          <div className="flex items-baseline justify-between">
            <h3 className="text-sm font-semibold text-gray-800">
              Mensagem <span className="text-xs font-normal text-gray-400">({'{nome}'} = primeiro nome)</span>
            </h3>
            {textoEditado !== null && (
              <button type="button" onClick={() => setTextoEditado(null)} className="text-xs text-brand-600 hover:text-brand-700">
                Voltar ao texto padrão
              </button>
            )}
          </div>
          <textarea
            value={texto}
            onChange={(e) => setTextoEditado(e.target.value)}
            rows={5}
            aria-label="Mensagem"
            className="w-full border border-gray-200 rounded-lg px-3 py-2.5 text-sm text-gray-800 bg-white focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 resize-none"
          />
          <div className="rounded-lg bg-emerald-50 border border-emerald-100 px-4 py-3 text-sm text-gray-700 whitespace-pre-line">
            {previewMessage}
          </div>
          <p className="text-xs text-gray-500">
            O sistema envia 25 mensagens a cada 2 minutos, fora do horário de silêncio da clínica.
            Quem agendar antes de receber é pulada.
          </p>
        </section>

        {erro && <p className="text-sm text-red-600" role="alert">{erro}</p>}

        <div className="flex justify-end gap-3 pt-2">
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button
            onClick={() => void enviar()}
            loading={criar.isPending}
            disabled={escolhidas.length === 0 || !texto.trim() || (botAssume && datasDaCampanha.length === 0 && availableDates.length > 0)}
          >
            Agendar disparo para {escolhidas.length} pessoa{plural ? 's' : ''}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
