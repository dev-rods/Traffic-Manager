import type { DestinatarioStatus, DisparoStatus, EntregaDoDisparo } from '@/types'

/**
 * Os textos do disparo da agenda (PRD 071), num lugar só.
 *
 * Os motivos vêm do backend como chaves (`com_sessao_futura`, `agendou`) e
 * a recepção precisa ler em português. Fonte única: a prévia, o detalhe e o
 * CSV mostram a mesma palavra para a mesma chave.
 */

/** Por que alguém ficou fora da prévia ou foi pulada no envio. */
export const MOTIVOS: Record<string, string> = {
  telefone_invalido: 'Telefone inválido',
  silenciado: 'Contato silenciado',
  mensagem_recente: 'Recebeu mensagem há pouco',
  com_sessao_futura: 'Já tem sessão marcada',
  sem_sessao: 'Nunca fez sessão',
  visita_recente: 'Última visita recente',
  agendou: 'Agendou antes do envio',
  cancelado: 'Disparo cancelado',
  cadastro_excluido: 'Cadastro excluído',
  manual: 'Acrescentada à mão',
}

export function rotuloDoMotivo(motivo: string | null | undefined): string {
  if (!motivo) return ''
  return MOTIVOS[motivo] ?? motivo
}

/** A ordem em que os chips de excluídas aparecem na prévia. */
export const ORDEM_DAS_EXCLUSOES = [
  'com_sessao_futura',
  'mensagem_recente',
  'sem_sessao',
  'visita_recente',
  'silenciado',
  'telefone_invalido',
] as const

type Variante = 'success' | 'warning' | 'danger' | 'neutral' | 'info'

export function rotuloDoStatus(status: DisparoStatus): { label: string; variant: Variante } {
  switch (status) {
    case 'ENVIANDO':
      return { label: 'Enviando', variant: 'info' }
    case 'PAUSADO':
      return { label: 'Pausado', variant: 'warning' }
    case 'CONCLUIDO':
      return { label: 'Concluído', variant: 'success' }
    case 'CANCELADO':
      return { label: 'Cancelado', variant: 'neutral' }
  }
}

export function rotuloDoDestinatario(status: DestinatarioStatus): { label: string; variant: Variante } {
  switch (status) {
    case 'PENDENTE':
      return { label: 'Na fila', variant: 'neutral' }
    case 'ENVIANDO':
      return { label: 'Enviando', variant: 'info' }
    case 'ENVIADO':
      return { label: 'Enviada', variant: 'success' }
    case 'FALHOU':
      return { label: 'Falhou', variant: 'danger' }
    case 'PULADO':
      return { label: 'Não recebeu', variant: 'warning' }
  }
}

export function rotuloDaEntrega(entrega: EntregaDoDisparo | null): string {
  switch (entrega) {
    case 'ENTREGUE':
      return 'Entregue'
    case 'LIDA':
      return 'Lida'
    case 'SEM_CONFIRMACAO':
      return 'Sem confirmação'
    default:
      return ''
  }
}

/** Quem "não recebeu": falhou ou foi pulada. Na fila ainda pode receber. */
export function naoRecebeu(status: DestinatarioStatus): boolean {
  return status === 'FALHOU' || status === 'PULADO'
}

// O mesmo ritmo do processador (disparo_da_agenda.LOTE_POR_RODADA e o cron
// de 2 minutos). Só para a estimativa da tela; quem manda é o servidor.
export const LOTE_POR_RODADA = 25
export const MINUTOS_POR_RODADA = 2

/** "cerca de 12 min" para o que ainda falta sair; vazio quando não falta nada. */
export function previsaoDeTermino(pendentes: number): string {
  if (pendentes <= 0) return ''
  const minutos = Math.ceil(pendentes / LOTE_POR_RODADA) * MINUTOS_POR_RODADA
  if (minutos < 60) return `cerca de ${minutos} min`
  const horas = Math.floor(minutos / 60)
  const resto = minutos % 60
  return resto ? `cerca de ${horas} h ${resto} min` : `cerca de ${horas} h`
}
