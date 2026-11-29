import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { disparosService } from '@/services/disparos.service'
import type { AcaoDoDisparo, CriarDisparoPayload, CriteriosDoDisparo, Disparo } from '@/types'
import { useAuth } from './useAuth'

export const disparoKeys = {
  all: ['disparos'] as const,
  lista: (clinicId: string) => [...disparoKeys.all, clinicId, 'lista'] as const,
  detalhe: (clinicId: string, id: string) => [...disparoKeys.all, clinicId, 'detalhe', id] as const,
  previa: (clinicId: string, c: CriteriosDoDisparo) => [...disparoKeys.all, clinicId, 'previa', c] as const,
  busca: (clinicId: string, q: string, c: CriteriosDoDisparo) => [...disparoKeys.all, clinicId, 'busca', q, c] as const,
}

/** Enquanto algum disparo está enviando, a tela acompanha sozinha. */
const ACOMPANHAMENTO_MS = 15_000

function temAberto(disparos: Disparo[] | undefined): boolean {
  return (disparos ?? []).some((d) => d.status === 'ENVIANDO')
}

export function usePreviaDoDisparo(criterios: CriteriosDoDisparo, enabled = true) {
  const { clinicId } = useAuth()
  return useQuery({
    queryKey: disparoKeys.previa(clinicId!, criterios),
    queryFn: () => disparosService.previa(clinicId!, criterios),
    enabled: !!clinicId && enabled,
    // Mudar um filtro refaz a prévia; a lista anterior fica na tela até a
    // nova chegar, em vez de piscar para o esqueleto.
    placeholderData: keepPreviousData,
  })
}

export function useBuscaDePacientes(q: string, criterios: CriteriosDoDisparo) {
  const { clinicId } = useAuth()
  return useQuery({
    queryKey: disparoKeys.busca(clinicId!, q, criterios),
    queryFn: () => disparosService.buscar(clinicId!, q, criterios),
    enabled: !!clinicId && q.trim().length >= 2,
    placeholderData: keepPreviousData,
  })
}

export function useDisparos() {
  const { clinicId } = useAuth()
  return useQuery({
    queryKey: disparoKeys.lista(clinicId!),
    queryFn: () => disparosService.listar(clinicId!),
    enabled: !!clinicId,
    refetchInterval: (query) => (temAberto(query.state.data) ? ACOMPANHAMENTO_MS : false),
  })
}

export function useDisparo(disparoId: string | undefined) {
  const { clinicId } = useAuth()
  return useQuery({
    queryKey: disparoKeys.detalhe(clinicId!, disparoId ?? ''),
    queryFn: () => disparosService.detalhe(clinicId!, disparoId!),
    enabled: !!clinicId && !!disparoId,
    refetchInterval: (query) => (query.state.data?.status === 'ENVIANDO' ? ACOMPANHAMENTO_MS : false),
  })
}

export function useCriarDisparo() {
  const { clinicId } = useAuth()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: CriarDisparoPayload) => disparosService.criar(clinicId!, payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: disparoKeys.all }),
  })
}

/** Pausar, retomar ou cancelar. Sem update otimista: o servidor decide o que cabe no estado. */
export function useAcaoDoDisparo() {
  const { clinicId } = useAuth()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ disparoId, acao }: { disparoId: string; acao: AcaoDoDisparo }) =>
      disparosService.acao(clinicId!, disparoId, acao),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: disparoKeys.all }),
  })
}

export function useBaixarCsv() {
  const { clinicId } = useAuth()
  return useMutation({
    mutationFn: async (disparoId: string) => {
      const texto = await disparosService.csv(clinicId!, disparoId)
      const blob = new Blob([texto], { type: 'text/csv;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `disparo-${disparoId.slice(0, 8)}.csv`
      a.click()
      URL.revokeObjectURL(url)
    },
  })
}
