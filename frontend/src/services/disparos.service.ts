import { api } from './api'
import type {
  AcaoDoDisparo,
  CriarDisparoPayload,
  CriteriosDoDisparo,
  Disparo,
  PessoaDaPrevia,
  PreviaDoDisparo,
} from '@/types'

/** Os critérios como a API os lê na query string. */
export function criteriosParaQuery(c: CriteriosDoDisparo): Record<string, string> {
  const q: Record<string, string> = {
    dias_sem_mensagem: String(c.dias_sem_mensagem),
    incluir_com_sessao_futura: c.incluir_com_sessao_futura ? '1' : '0',
    so_quem_ja_fez_sessao: c.so_quem_ja_fez_sessao ? '1' : '0',
  }
  if (c.ultima_visita_ate) q.ultima_visita_ate = c.ultima_visita_ate
  return q
}

export const disparosService = {
  previa(clinicId: string, criterios: CriteriosDoDisparo) {
    return api
      .get<PreviaDoDisparo>(`/clinics/${clinicId}/disparos/elegiveis`, { params: criteriosParaQuery(criterios) })
      .then((r) => r.data)
  },

  buscar(clinicId: string, q: string, criterios: CriteriosDoDisparo) {
    return api
      .get<{ pacientes: PessoaDaPrevia[] }>(`/clinics/${clinicId}/disparos/buscar`, {
        params: { q, ...criteriosParaQuery(criterios) },
      })
      .then((r) => r.data.pacientes)
  },

  criar(clinicId: string, payload: CriarDisparoPayload) {
    return api.post<{ disparo: Disparo }>(`/clinics/${clinicId}/disparos`, payload).then((r) => r.data.disparo)
  },

  listar(clinicId: string) {
    return api.get<{ disparos: Disparo[] }>(`/clinics/${clinicId}/disparos`).then((r) => r.data.disparos)
  },

  detalhe(clinicId: string, disparoId: string) {
    return api.get<{ disparo: Disparo }>(`/clinics/${clinicId}/disparos/${disparoId}`).then((r) => r.data.disparo)
  },

  acao(clinicId: string, disparoId: string, acao: AcaoDoDisparo) {
    return api
      .patch<{ disparo: Disparo }>(`/clinics/${clinicId}/disparos/${disparoId}`, { acao })
      .then((r) => r.data.disparo)
  },

  /** O CSV como texto; quem chama decide baixar. */
  csv(clinicId: string, disparoId: string) {
    return api
      .get<string>(`/clinics/${clinicId}/disparos/${disparoId}`, {
        params: { formato: 'csv' },
        responseType: 'text',
        transformResponse: (d) => d,
      })
      .then((r) => r.data)
  },
}
