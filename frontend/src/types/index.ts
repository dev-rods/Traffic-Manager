// ── Clinic ────────────────────────────────────────────────────
export interface Clinic {
  clinic_id: string
  name: string
  owner_email: string
  phone: string | null
  address: string | null
  timezone: string | null
  buffer_minutes: number | null
  max_future_dates: number | null
  display_name: string | null
  welcome_message: string | null
  welcome_intro_message: string | null
  pre_session_instructions: string | null
  zapi_instance_id: string | null
  zapi_instance_token: string | null
  bot_paused: boolean
  batch_message_template: string | null
  /** Lembrete de sessao (PRD 027): lote automatico e antecedencia em horas. */
  lembrete_automatico: boolean
  lembrete_antecedencia_horas: number
  active: boolean
  logo_url: string | null
  favicon_url: string | null
  custom_domain: string | null
  custom_domain_status?: CustomDomainStatus
  /** Termo de consentimento (PRD 036): a responsável técnica e a cidade impressas no termo. */
  responsible_professional_id: string | null
  /** Profissional que o "Novo registro de sessão" propõe. */
  default_professional_id: string | null
  cidade: string | null
}

export interface CustomDomainStatus {
  registered: boolean
  verified: boolean
  dns_records: { type: string; name: string; value: string }[]
}

export interface UpdateClinicPayload {
  name?: string
  display_name?: string
  phone?: string
  address?: string
  buffer_minutes?: number
  max_future_dates?: number
  welcome_message?: string
  welcome_intro_message?: string
  pre_session_instructions?: string
  zapi_instance_id?: string
  zapi_instance_token?: string
  bot_paused?: boolean
  batch_message_template?: string
  lembrete_automatico?: boolean
  lembrete_antecedencia_horas?: number
  logo_url?: string
  favicon_url?: string
  custom_domain?: string | null
  responsible_professional_id?: string | null
  default_professional_id?: string | null
  cidade?: string | null
}

// ── Booking site assets (upload) ────────────────────────────────
export type ClinicAssetKind = 'logo' | 'favicon'

export interface AssetUploadUrlResponse {
  uploadUrl: string
  publicUrl: string
  expiresIn: number
}

// ── Patient ───────────────────────────────────────────────────
export interface Patient {
  /**
   * Marcado SO pela profissional, no painel. Decide qual protocolo de laser
   * alimenta a sugestao de parametro. O bot nunca escreve aqui.
   */
  skin_type: SkinType | null
  id: string
  clinic_id: string
  phone: string
  name: string
  gender: 'M' | 'F'
  /** Só dígitos, como o backend guarda. Vazio = ainda não informado. */
  cpf: string | null
  /** ISO `YYYY-MM-DD`. */
  birth_date: string | null
  email: string | null
  /**
   * Desconto fixo combinado com a paciente, em porcento.
   *
   * `null` e `0` sao coisas DIFERENTES: null significa "sem combinado, vale a
   * politica da clinica"; 0 significa "combinado, e o combinado e nenhum
   * desconto". Nunca troque um pelo outro com `?? 0`.
   */
  custom_discount_pct: number | null
  /**
   * O bot está silenciado para este telefone (PRD 039). Presente SÓ quando
   * verdadeiro: o backend não manda o campo para quem não está silenciado.
   */
  silenciado?: boolean
  deleted_at?: string | null
  created_at: string
  updated_at: string
}

export interface CreatePatientPayload {
  name: string
  phone: string
  gender?: 'M' | 'F'
  /** Opcionais: o cadastro completo raramente existe no primeiro contato. */
  cpf?: string
  birth_date?: string
  email?: string
  /** null = sem combinado; inteiro = o percentual fixo da paciente. */
  custom_discount_pct?: number | null
  /**
   * Tipo de pele. Marcado pela profissional, no painel, e so por ela: decide
   * qual protocolo de laser sugere os parametros no historico de sessao.
   * `null` desfaz a marcacao.
   */
  skin_type?: SkinType | null
}

export interface CreatePatientResponse {
  status: 'CREATED' | 'RESTORED'
  patient: Patient
}

export interface PatientWithStats extends Patient {
  total_visits: number
  last_visit: string | null
  next_visit: string | null
  total_spent_cents: number
  last_message_at: string | null
  /** Termo e anamnese (PRD 047): o estado da versão vigente, como a agenda.
   *  null = nada; `SIGNING` = começou no iPad e não terminou. */
  consent_status: ConsentStatus | null
}

/** Filtro da lista de pacientes pelo termo (PRD 047). */
export type ConsentFilter = 'all' | 'missing' | 'ok'

// ── Service & Area ────────────────────────────────────────────
export interface Area {
  id: string
  name: string
  service_id: string
  price_cents: number
  duration_minutes: number
}

export interface Service {
  id: string
  name: string
  clinic_id: string
  price_cents: number
  areas?: Area[]
}

// ── Discount ──────────────────────────────────────────────────
export interface DiscountRule {
  clinic_id: string
  first_session_discount_pct: number
  tier_2_min_areas: number
  tier_2_max_areas: number
  tier_2_discount_pct: number
  tier_3_min_areas: number
  tier_3_discount_pct: number
  is_active: boolean
}

/**
 * Duração da sessão por quantidade de áreas.
 *
 * A duração é a soma das durações por área, arredondada para cima ao passo e
 * limitada por piso e teto. O backend é a autoridade: o que o painel calcula
 * é preview, e é reaplicado no servidor antes de virar agenda.
 */
export interface DurationRule {
  clinic_id: string
  /** Nenhuma sessão é mais curta que isto. */
  floor_minutes: number
  /** Nenhuma sessão é mais longa que isto. */
  ceiling_minutes: number
  /** Toda duração é múltiplo disto. */
  step_minutes: number
  is_active: boolean
}

/** `none` = "Sem desconto" escolhido no painel, de propósito (PRD 053). */
export type DiscountReason = 'first_session' | 'tier_2' | 'tier_3' | 'partnership' | 'custom' | 'none' | null

/** `POST appointments?simular=true`: o que a política da clínica decide (PRD 053). */
export interface CotacaoPayload {
  clinicId: string
  serviceIds: string[]
  serviceAreaPairs?: { serviceId: string; areaId: string }[]
  phone?: string | null
}

export interface Cotacao {
  originalPriceCents: number | null
  discountPct: number
  discountReason: DiscountReason
  finalPriceCents: number | null
  areaCount: number
  /** O banco considera esta a primeira sessão (só CONFIRMED conta). */
  isFirst: boolean
}

export interface DiscountBreakdown {
  original_price_cents: number
  discount_pct: number
  discount_reason: DiscountReason
  final_price_cents: number
}

// ── Appointment ───────────────────────────────────────────────
// NO_SHOW entrou em 04/10/2026. Falta e diferente de cancelamento: quem cancela
// com antecedencia libera a agenda, quem nao aparece queima o horario. A
// conversao offline depende da distincao - ela afirma uma COMPRA ao Google Ads.
export type AppointmentStatus = 'CONFIRMED' | 'CANCELLED' | 'NO_SHOW'

export interface Appointment {
  id: string
  clinic_id: string
  service_id: string
  /** Leva ao prontuario pelo atalho "Registrar sessao" na agenda. */
  patient_id: string | null
  appointment_date: string   // YYYY-MM-DD
  start_time: string         // HH:MM:SS
  end_time: string           // HH:MM:SS
  status: AppointmentStatus
  notes: string | null
  /** Marca visual na agenda: a pessoa esta pisando na clinica pela primeira vez. */
  is_first_visit: boolean
  patient_name: string | null
  patient_phone: string | null
  service_name: string | null
  professional_name: string | null
  areas: string | null       // comma-separated area names
  area_ids: string | null    // comma-separated area UUIDs
  duration_minutes: number | null
  /** Duracao que uma pessoa fixou para ESTE agendamento. null = segue o calculo. */
  manual_duration_minutes: number | null
  discount_pct: number
  /**
   * Desconto em reais (PRD 050). null = o desconto e o percentual acima;
   * preenchido = e este valor, e discount_pct e so o equivalente para leitura.
   * Opcional ate o prod servir a coluna.
   */
  discount_cents?: number | null
  discount_reason: DiscountReason
  original_price_cents: number | null
  final_price_cents: number | null
  full_name: string | null
  /** Rastro do lembrete de sessao (PRD 027). null = nunca enfileirado. */
  lembrete_enviado_em: string | null
  lembrete_status: 'ENFILEIRADO' | 'ADIADO' | 'ENVIADO' | 'FALHOU' | null
  lembrete_erro: string | null
  /** Presenca confirmada pela pessoa (bot) ou pela equipe (popover). */
  confirmado_em: string | null
  confirmado_por: 'PACIENTE' | 'EQUIPE' | null
  version: number
  created_at: string
  updated_at: string
  /** Check-in feito pela paciente no iPad da recepção (PRD 026). */
  checked_in_at: string | null
  /** Reagendamento (PRD 035): gravado no registro ANTIGO, aponta para o que
   *  o substituiu. Reagendado = CANCELLED + rescheduled_to_id; não é cancelamento. */
  rescheduled_to_id: string | null
  rescheduled_to_date: string | null   // YYYY-MM-DD
  /** PRD 054: gravado no registro NOVO, aponta para o que ele substituiu. */
  rescheduled_from_id?: string | null
  rescheduled_from_date?: string | null
  /** Motivo de a recepção ter trocado o desfecho automático (PRD 054); null quando foi o automático. */
  outcome_reason?: string | null
  /** O pagamento vivo do agendamento (pendente, aguardando dinheiro ou pago). */
  payment_id: string | null
  payment_method: PaymentMethod | null
  payment_status: PaymentStatus | null
  payment_paid_at: string | null
  /** Ausente para quem não vê valores: o servidor remove. */
  payment_price_cents?: number | null
  /** Termo de consentimento (PRD 036). O estado vem do servidor; a regra
   *  "precisa assinar" mora lá. null = nenhum termo da versão vigente. */
  consent_status: ConsentStatus | null
  consent_waived_at: string | null
  consent_waived_reason: ConsentWaiveReason | null
  consent_waived_by: string | null
  /** Quando a recepção mandou o link dos documentos pelo WhatsApp (PRD 048); null se nunca. */
  consent_link_sent_at: string | null
  /** Há uma versão do termo configurada: sem ela nada é pendente. */
  consent_enabled: boolean
}

// ── Termo de consentimento (PRD 036) ──────────────────────────
/** `FILLING`: ficha pela metade, respondida pelo link do celular (PRD 048). */
export type ConsentStatus = 'SIGNED' | 'PAPER' | 'SIGNING' | 'FILLING'
export type ConsentWaiveReason = 'SEM_CELULAR' | 'RECUSOU' | 'SISTEMA_FORA' | 'OUTRO'

/** Um "Sim" da ficha de anamnese que muda a conduta (PRD 038). Exibido, nunca interpretado. */
export interface AlertaDaAnamnese {
  key: string
  label: string
}

export interface PatientConsent {
  id: string
  appointment_id: string | null
  term_version: string
  // FILLING (respondendo a ficha) não aparece na lista; REVOKED é "pediu nova assinatura".
  status: 'FILLING' | 'SIGNING' | 'SIGNED' | 'CANCELLED' | 'EXPIRED' | 'PAPER' | 'REVOKED'
  signer_kind: 'PATIENT' | 'GUARDIAN'
  signer_name: string | null
  image_authorized: boolean | null
  signed_at: string | null
  paper_signed_at: string | null
  paper_registered_by: string | null
  has_pdf: boolean
  has_zip: boolean
  /** Assinado no sandbox ou no provedor simulado: sem valor jurídico. */
  test: boolean
  created_at: string
  /** Ficha de anamnese no mesmo documento (PRD 038). null nas versões só com o termo. */
  answers: Record<string, boolean | string> | null
  alertas: AlertaDaAnamnese[]
  has_anamnesis: boolean
  revoked_at: string | null
  revoked_by: string | null
}

export interface ListConsentsResponse {
  consents: PatientConsent[]
  consent_enabled: boolean
  term_version: string | null
}

/** Resposta do botao "Lembrar agenda do dia" (previa ou envio). */
export interface LembretesDoDiaResponse {
  status: string
  enfileirados: number
  ja_lembrados: number
  sem_telefone: number
  enfileirados_antes: number
  send_at: string
  /** ISO quando o lote caiu na janela de silencio; null quando sai agora. */
  adiados_para: string | null
  tem_link_de_autoatendimento: boolean
}

export interface MessageTemplate {
  id: string
  clinic_id: string
  template_key: string
  content: string
  active: boolean
}

// LINK: link de cobrança mandado pelo WhatsApp; a paciente escolhe a forma na fatura (PRD 029).
export type PaymentMethod = 'PIX' | 'CREDIT_CARD' | 'DEBIT_CARD' | 'CASH' | 'LINK'

export type PaymentStatus =
  | 'PENDING'
  | 'AWAITING_CASH'
  | 'PAID'
  | 'CANCELLED'
  | 'FAILED'
  | 'REFUNDED'

export interface ListAppointmentsResponse {
  status: string
  clinicId: string
  appointments: Appointment[]
  total: number
  consent_enabled: boolean
}

export interface CreateAppointmentPayload {
  clinicId: string
  phone: string
  serviceId: string
  date: string
  time: string
  serviceAreaPairs?: { serviceId: string; areaId: string }[]
  professionalId?: string
  fullName?: string
  discountPct?: number
  /** Desconto em reais, em centavos. Exclusivo com discountPct. */
  discountCents?: number
  discountReason?: string
  /** Observacao curta da atendente. Aparece no popover da agenda. */
  notes?: string
  /**
   * Estreia na clinica. Obrigatorio, e nao opcional: omitir faz o backend
   * decidir pela contagem do banco, que e o comportamento revertido em
   * 09/09/2026. Pelo painel quem decide e a recepcao.
   */
  isFirstVisit: boolean
  /** Fixa a duracao DESTE agendamento. Omitir = calculada pelas areas. */
  manualDurationMinutes?: number | null
  /**
   * Uma sessão por mês (PRD 056). `substituir`: a pessoa confirmou que a sessão
   * do mesmo mês será cancelada e remarcada. `manterAsDuas` + `motivoDasDuas`:
   * só ADMIN; o backend recusa STAFF (403) e ADMIN sem motivo (400).
   */
  substituir?: boolean
  manterAsDuas?: boolean
  motivoDasDuas?: string
  /**
   * Sessão futura em OUTRO mês (PRD 060): o 409 OTHER_MONTH_APPOINTMENT vira a
   * pergunta "remarcar essa sessão ou marcar mais uma?". Sem ADMIN nem motivo.
   */
  remarcarExistente?: boolean
  maisUma?: boolean
}

/** A sessão que a paciente já tem no mês pedido (409 SAME_MONTH_APPOINTMENT, PRD 056). */
export interface SessaoExistente {
  id: string
  date: string // YYYY-MM-DD
  time: string // HH:MM
  areas: string | null
  patientName: string | null
}

export interface UpdateAppointmentPayload {
  /** Desmarcar quando a pessoa ja veio antes por fora do sistema. */
  isFirstVisit?: boolean
  status?: AppointmentStatus
  notes?: string
  date?: string
  time?: string
  serviceId?: string
  serviceAreaPairs?: { serviceId: string; areaId: string }[]
  discountPct?: number
  /** Desconto em reais, em centavos. Exclusivo com discountPct. */
  discountCents?: number
  discountReason?: string | null
  /**
   * Re-decide o desconto pela política da clínica, depois de trocar as áreas
   * (PRD 053). Exclusivo com discountPct/discountCents.
   */
  discountPolicy?: boolean
  /**
   * Desfecho do registro encerrado ao cancelar ou remarcar (PRD 054). Omitido,
   * o backend classifica pela antecedência; informado e diferente do
   * automático, exige `outcomeReason`.
   */
  outcome?: 'CANCELLED' | 'NO_SHOW'
  outcomeReason?: string
  /**
   * Fixa a duracao DESTE agendamento. `null` volta ao calculado; omitir nao mexe.
   * A distincao importa: e `null` que solta o override.
   */
  manualDurationMinutes?: number | null
  /**
   * Uma sessão por mês (PRD 056). `substituir`: a pessoa confirmou que a sessão
   * do mesmo mês será cancelada e remarcada. `manterAsDuas` + `motivoDasDuas`:
   * só ADMIN; o backend recusa STAFF (403) e ADMIN sem motivo (400).
   */
  substituir?: boolean
  manterAsDuas?: boolean
  motivoDasDuas?: string
}

// ── Availability Rule ────────────────────────────────────────
export interface AvailabilityRule {
  id: string
  clinic_id: string
  day_of_week: number | null  // 0=Sun, 6=Sat
  rule_date: string | null    // YYYY-MM-DD
  start_time: string          // HH:MM:SS
  end_time: string            // HH:MM:SS
  professional_id: string | null
  active: boolean
}

export interface CreateAvailabilityRulePayload {
  day_of_week?: number
  rule_date?: string
  start_time: string
  end_time: string
}

export interface UpdateAvailabilityRulePayload {
  start_time?: string
  end_time?: string
}

export interface AvailabilityException {
  id: string
  clinic_id: string
  exception_date: string
  exception_type: 'BLOCKED' | 'SPECIAL_HOURS'
  start_time: string | null
  end_time: string | null
  reason: string | null
}

export interface CreateAvailabilityExceptionPayload {
  exception_date: string
  exception_type: 'BLOCKED' | 'SPECIAL_HOURS'
  start_time?: string
  end_time?: string
  reason?: string
}

// ── Clinic Area (global catalog) ─────────────────────────────
export interface ClinicArea {
  id: string
  clinic_id: string
  name: string
  display_order: number
  active: boolean
}

export interface CreateAreaPayload {
  name: string
  display_order?: number
}

// ── FAQ ──────────────────────────────────────────────────────
export interface FaqItem {
  id: string
  clinic_id: string
  question_key: string
  question_label: string
  answer: string
  display_order: number
  active: boolean
}

export interface CreateFaqPayload {
  question_key: string
  question_label: string
  answer: string
  display_order?: number
}

// ── Auth ──────────────────────────────────────────────────────
export interface AuthCredentials {
  email: string
  password: string
}

/**
 * ADMIN vê tudo. STAFF vê a agenda, os pacientes e o prontuário, dentro de uma
 * janela de datas, e sem nenhum valor em reais.
 *
 * Isto serve para a tela não OFERECER o que o servidor vai recusar. Quem
 * autoriza de verdade é o backend: o token do funcionário chama a API direto
 * se alguém quiser, e é lá que a porta está fechada.
 */
export type PapelDoUsuario = 'ADMIN' | 'STAFF'

/**
 * Os dois interruptores que o administrador liga por pessoa.
 *
 * Servem para a tela não oferecer o que não há. O servidor aplica os mesmos
 * dois por conta própria - o preço nem sequer chega no navegador de quem não
 * pode vê-lo.
 */
export interface PermissoesDoUsuario {
  see_prices: boolean
  see_patient_list: boolean
}

export interface JanelaDaAgenda {
  /** YYYY-MM-DD, inclusive. */
  from: string
  /** YYYY-MM-DD, inclusive. */
  to: string
}

export interface AuthResponse {
  token: string
  clinic_id: string
  clinic: Clinic
  role?: PapelDoUsuario
  agenda_window?: JanelaDaAgenda | null
  permissions?: PermissoesDoUsuario
  user?: { id: string; name: string | null; email: string }
}

// ── API responses ─────────────────────────────────────────────
export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  per_page: number
  /** Lista de pacientes (PRD 047): há versão do termo configurada na clínica. */
  consent_enabled?: boolean
}

export interface ApiError {
  message: string
  code?: string
}

// ── Bot / Conversations ──────────────────────────────────────
/** Por que o bot não responde uma conversa. null quando ele está respondendo. */
export type PauseReason = 'attendant' | 'clinic_paused' | 'not_eligible' | 'muted' | null

/** Quem silenciou o bot para um contato, quando e por quê (PRD 039). */
export interface SilencioDoContato {
  motivo: string
  silenciado_por: string
  /** ISO 8601. */
  silenciado_em: string
}

export interface ActiveConversation {
  phone: string
  /** O bot entregou (handoff ou instabilidade) e ninguem assumiu: fila da especialista. */
  aguarda_especialista: boolean
  bot_paused: boolean
  pause_reason: PauseReason
  attendant_active_until: number | null
  /** Nome da paciente, quando ela esta cadastrada. Vazio para quem nao esta. */
  name?: string
  /**
   * Epoch em segundos de quando o bot entregou a conversa.
   *
   * A fila ordena por ISTO, nao por `updated_at`: updated_at muda a cada
   * mensagem que a paciente manda enquanto ninguem responde, e usa-lo
   * empurraria a conversa mais negligenciada para o fim da lista.
   */
  handoff_requested_at: number | null
  /** Motivo em vocabulario fechado (bot_policy.MOTIVOS_LEGIVEIS). */
  handoff_reason: string | null
  /**
   * O motivo em portugues, pronto para a tela.
   *
   * Vem do servidor de proposito: a traducao mora em `bot_policy`, e repeti-la
   * aqui criaria a mesma regra em dois lugares - divergencia que ninguem ve,
   * porque um rotulo errado ainda parece um rotulo.
   */
  handoff_reason_label: string
  updated_at: string
  /**
   * Quem atende agora (PRD 020): BOT_ACTIVE, HUMAN_ACTIVE, HUMAN_PENDING,
   * COOLDOWN. HUMAN_PENDING e a conversa que o bot entregou com assunto em
   * aberto e cujo prazo humano venceu - fica com uma pessoa ate a tarefa
   * fechar.
   */
  handler?: string
  /** O que o bot nao conseguiu atender ao entregar (vocabulario de motivos). */
  pending_intent?: string | null
  /** A tarefa humana aberta para esta conversa, se houver. */
  pending_task_id?: string | null
  /** O cron decidiu calar com a ultima fala sendo da paciente. Chave fechada. */
  alerta?: string | null
  /** O alerta em portugues, vindo do servidor pela mesma razao do handoff_reason_label. */
  alerta_label?: string
}

export interface Tarefa {
  id: string
  phone: string
  intent: string
  motivo: string
  aberta_em: string
}

export interface ConversationPreview {
  phone: string
  last_message: string
  last_direction: 'INBOUND' | 'OUTBOUND'
  last_message_at: string
  sender_name: string
  /** Por que o bot está calado nesta conversa (PRD 031). Ausente no backend antigo. */
  bot_paused?: boolean
  pause_reason?: PauseReason
}

export type MessageStatus =
  | 'QUEUED'
  | 'SENT'
  | 'RECEIVED'
  | 'READ'
  | 'READ_BY_ME'
  | 'PLAYED'
  | 'FAILED'
  | ''

export interface ConversationMessage {
  id: string
  direction: 'INBOUND' | 'OUTBOUND'
  content: string
  message_type: string
  status: MessageStatus
  created_at: string
  sender_name: string
  /** Só em OUTBOUND: BOT (agente), HUMANO (celular da atendente) ou SISTEMA (OTP, confirmação do site, check-in). */
  autor?: 'BOT' | 'HUMANO' | 'SISTEMA' | null
}

export interface BotMetrics {
  total_conversations: number
  messages_sent: number
  conversion_rate: number
  total_leads: number
  booked_leads: number
  handoff_count: number
  daily_conversations: Record<string, number>
}

// ── Lead ─────────────────────────────────────────────────────
/** Estagio da fila do CRM (PRD 057). Espelha ESTAGIOS do backend. */
export type LeadStage =
  | 'SEM_CONVERSA' | 'INICIADA_SEM_RESPOSTA' | 'EM_ANDAMENTO' | 'AGUARDANDO_NOS' | 'SUMIU'
  | 'NAO_AGENDOU' | 'CANCELOU' | 'FALTOU' | 'AGENDOU' | 'NAO_E_LEAD'
/** Quem decidiu o estagio: a regra, o modelo, a equipe, ou so o espelho antigo. */
export type StageSource = 'REGRA' | 'MODELO' | 'MANUAL' | 'HISTORICO'

export interface Lead {
  id: string
  clinic_id: string
  phone: string
  name: string | null
  booked: boolean
  source: string
  first_appointment_id: string | null
  first_appointment_value: number | null
  raw_message: string | null
  /** Estado da abordagem ativa do bot: QUEUED enfileirada, SENT enviada, FAILED falhou. */
  first_contact_status: 'QUEUED' | 'SENT' | 'FAILED' | null
  /** Quando o bot falou com o lead. */
  first_contact_at: string | null
  /** Quando o lead respondeu. Distinto de first_contact_at: é o que mede a taxa de resposta. */
  conversation_started_at: string | null
  /**
   * Quem está conduzindo a conversa agora. Vem das sessões e do espelho do
   * WhatsApp na hora da listagem, não de coluna gravada no lead - foi um campo
   * copiado que mostrou "sem contato" para quem tinha conversa desenvolvida.
   */
  conversation_status: 'BOT' | 'HUMANO' | 'AGUARDA_HUMANO' | 'SEM_CONVERSA' | null
  /**
   * Existe conversa no WhatsApp, mesmo que nunca tenha passado pelo bot. O
   * atendimento humano nao deixa rastro no webhook: a atendente responde pelo
   * celular e a mensagem chega com LID sem vinculo.
   */
  has_whatsapp_chat: boolean | null
  /** Ultima mensagem trocada no WhatsApp, do espelho do z-api. */
  whatsapp_last_message_at: string | null
  /** Quem iniciou a conversa. NULL = ninguem iniciou ainda. */
  first_contact_channel: 'BOT' | 'HUMANO' | null
  /**
   * O bot pode abrir conversa com este lead?
   *
   * Calculado no SERVIDOR e so renderizado aqui. A regra tem seis condicoes e
   * duplica-la no frontend criaria duas fontes que divergem em silencio - o
   * defeito que originou esta tela.
   */
  can_start_bot: boolean | null
  /** Chave do motivo do bloqueio, para telemetria. */
  bot_block_reason: string | null
  /** Texto pronto para a tela. Botao apagado sem explicacao vira suporte. */
  bot_block_message: string | null
  /** Da para desfazer o "Ja iniciada"? So o que uma pessoa marcou. */
  can_unmark_contact: boolean | null
  /**
   * A conversa ja comecou, por qualquer caminho que a gente consiga enxergar.
   * Derivado no servidor - a tela nao recalcula, so mostra.
   */
  contact_started: boolean | null
  /** De onde veio essa certeza. NULL = ninguem iniciou que a gente saiba. */
  contact_started_source: 'RESPONDEU' | 'BOT' | 'HUMANO' | 'WHATSAPP' | null
  /** Texto pronto explicando a origem, para o title do botao. */
  contact_started_message: string | null
  /**
   * O Google Ads ja soube deste lead?
   *
   * Distinto de `booked`, e a distincao e o ponto: `booked` diz que a pessoa
   * agendou; isto diz se a conversao chegou ao Google. Foram semanas com 24
   * leads convertidos e zero enviados, sem nada na tela que revelasse o vao.
   *
   * NULL quando nao ha o que enviar (lead sem gclid) - ausencia e a informacao
   * correta, nao um estado a mais.
   */
  conversion_status: 'ENVIADO' | 'AGUARDANDO' | 'RETRATADO' | null
  /** Contato silenciado (PRD 039). Presente so quando true. */
  bot_silenciado?: boolean
  /**
   * Retrato noturno do job ClassificaLeads (PRD 057). null = ainda nao
   * processado. Nao e o conversation_status (quem conduz agora): e em que pe
   * a conversa esta.
   */
  stage: LeadStage | null
  stage_reason: string | null
  stage_source: StageSource | null
  stage_updated_at: string | null
  ultima_mensagem_em: string | null
  ultima_mensagem_de: 'LEAD' | 'NOS' | null
  /** Dias desde a ultima mensagem, calculado no servidor na listagem. */
  dias_parado: number | null
  created_at: string
  updated_at: string
}


// ── Prontuario: historico por sessao ─────────────────────────

export type SkinType = 'BRANCA' | 'NEGRA'

export type MetodoLaser = 'SHR' | 'SHR_STACKING' | 'HR'

/** Uma linha da tabela de referencia dos protocolos. */
export interface ParametroDoProtocolo {
  skin_type: SkinType
  method: MetodoLaser
  protocol_area_key: string
  protocol_area_name: string
  fluence_j: number
  energy_kj: number | null
  stacks: number | null
  passes: number | null
  /** 'PDF' = material da clinica; 'CLINICA' = acrescentado depois. */
  source: 'PDF' | 'CLINICA'
}

export interface LigacaoDeArea {
  area_id: string
  area_name: string
  protocol_area_key: string
  display_order: number
}

export interface ProtocoloLaser {
  methods: { key: MetodoLaser; label: string; fields: string[]; movement: string }[]
  parameters: ParametroDoProtocolo[]
  area_map: LigacaoDeArea[]
}

/** Uma area aplicada na sessao. */
export interface AplicacaoDeSessao {
  id?: string
  area_id: string | null
  /** Snapshot: renomear a area no catalogo nao reescreve o passado. */
  area_name: string
  protocol_area_key: string | null
  /**
   * Nome do protocolo de referencia ("Meia perna" para "Perna Completa"), so
   * para a tela mostrar como subtitulo (PRD 051). Nao e gravado.
   */
  protocol_area_name?: string | null
  /**
   * Area comercial de origem quando esta linha e parte de uma composta
   * desmembrada ("Virilha Completa + anus" -> Virilha completa, Grandes labios,
   * Perianal). null = nao e parte (PRD 052). Gravado.
   */
  source_area_name?: string | null
  method: MetodoLaser | null
  fluence_j: number | null
  energy_kj: number | null
  stacks: number | null
  passes: number | null
  display_order: number
}

export interface RegistroDeSessao {
  id: string
  clinic_id: string
  patient_id: string
  appointment_id: string | null
  professional_id: string | null
  professional_name: string | null
  session_date: string
  tanned_skin: boolean
  skin_type_snapshot: SkinType | null
  notes: string | null
  applications: AplicacaoDeSessao[]
  /** Quantas vezes foi editado. Alimenta o selo "editado". */
  edit_count: number
  version: number
  created_at: string
  updated_at: string
}

/** Agendamento do paciente que ainda nao virou registro. */
export interface SessaoSemRegistro {
  id: string
  appointment_date: string
  start_time: string
  areas: string
}

export interface PacienteDoProntuario {
  id: string
  name: string | null
  phone: string
  skin_type: SkinType | null
}

export interface ListaDeRegistros {
  /** Vem junto para a pagina nao precisar de uma segunda chamada. */
  patient: PacienteDoProntuario
  records: RegistroDeSessao[]
  appointments_without_record: SessaoSemRegistro[]
}

/** GET .../appointments/{id}/session-applications (PRD 051). */
export interface AplicacoesDoAgendamento {
  skin_type: SkinType | null
  applications: AplicacaoDeSessao[]
}

export interface AplicacaoPayload {
  areaId: string | null
  areaName: string
  sourceAreaName: string | null
  protocolAreaKey: string | null
  method: MetodoLaser | null
  fluenceJ: number | null
  energyKj: number | null
  stacks: number | null
  passes: number | null
  displayOrder: number
}

export interface RegistroPayload {
  appointmentId?: string | null
  sessionDate?: string
  professionalId?: string | null
  tannedSkin?: boolean
  notes?: string
  applications?: AplicacaoPayload[]
  /** Quem declarou a edicao. Autoria declarada, nao provada - ver PRD 012. */
  changedBy?: string
}

export interface EdicaoDoRegistro {
  id: string
  action: 'CREATE' | 'UPDATE' | 'DELETE'
  snapshot: RegistroDeSessao
  changed_by_name: string | null
  changed_at: string
}

export interface TrilhaDeEdicoes {
  history: EdicaoDoRegistro[]
}

// ── Disparo da agenda (PRD 071) ─────────────────────────────────
export type DisparoStatus = 'ENVIANDO' | 'PAUSADO' | 'CONCLUIDO' | 'CANCELADO'
export type DestinatarioStatus = 'PENDENTE' | 'ENVIANDO' | 'ENVIADO' | 'FALHOU' | 'PULADO'
export type EntregaDoDisparo = 'ENTREGUE' | 'LIDA' | 'SEM_CONFIRMACAO'
export type OrigemDoDestinatario = 'filtro' | 'manual' | 'selecao'

export interface CriteriosDoDisparo {
  dias_sem_mensagem: number
  incluir_com_sessao_futura: boolean
  so_quem_ja_fez_sessao: boolean
  ultima_visita_ate: string | null
}

/** Uma paciente na prévia: apta (motivo null) ou excluída com o motivo. */
export interface PessoaDaPrevia {
  id: string
  name: string | null
  phone: string
  ultima: string | null
  proxima: string | null
  last_message_at: string | null
  motivo: string | null
  /** Só na busca: silenciada e telefone inválido nunca entram. */
  pode_entrar?: boolean
}

export interface PreviaDoDisparo {
  aptas: PessoaDaPrevia[]
  excluidas: Record<string, PessoaDaPrevia[]>
  totais: Record<string, number>
  criterios: CriteriosDoDisparo
}

export interface DestinatarioDoDisparo {
  id: string
  patient_id: string
  phone: string
  nome: string | null
  origem: OrigemDoDestinatario
  status: DestinatarioStatus
  motivo: string | null
  provider_message_id: string | null
  enviado_em: string | null
  entrega: EntregaDoDisparo | null
  entrega_em: string | null
}

export interface Disparo {
  id: string
  clinic_id: string
  criado_por: string | null
  texto: string
  datas: string[]
  bot_conduz: boolean
  criterios: CriteriosDoDisparo
  status: DisparoStatus
  motivo_da_pausa: string | null
  total: number
  criado_em: string
  concluido_em: string | null
  enviados: number
  falhas: number
  pulados: number
  pendentes: number
  entregues: number
  sem_confirmacao: number
  /** Só quando a clínica está na janela de silêncio: quando volta a enviar. */
  retoma_em?: string
  destinatarios?: DestinatarioDoDisparo[]
}

export interface CriarDisparoPayload {
  texto: string
  datas: string[]
  botConduz: boolean
  criterios: CriteriosDoDisparo
  destinatarios: { patientId: string; origem: OrigemDoDestinatario }[]
}

export type AcaoDoDisparo = 'pausar' | 'retomar' | 'cancelar'
