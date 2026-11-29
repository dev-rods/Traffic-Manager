"""
Script para criar o schema e tabelas do scheduler no PostgreSQL.
Executar localmente: python -m src.scripts.setup_database
"""
import os
import sys
import psycopg2
from dotenv import load_dotenv

load_dotenv()

SQL_STATEMENTS = [
    # Schema
    "CREATE SCHEMA IF NOT EXISTS scheduler",

    # Clínicas (tenants)
    """
    CREATE TABLE IF NOT EXISTS scheduler.clinics (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) UNIQUE NOT NULL,
        name VARCHAR(255) NOT NULL,
        phone VARCHAR(20),
        address TEXT,
        timezone VARCHAR(50) DEFAULT 'America/Sao_Paulo',
        business_hours JSONB NOT NULL,
        buffer_minutes INTEGER DEFAULT 10,
        welcome_message TEXT,
        pre_session_instructions TEXT,
        zapi_instance_id VARCHAR(255),
        zapi_instance_token VARCHAR(255),
        google_spreadsheet_id VARCHAR(255),  -- DEPRECATED: will be dropped by migration
        google_sheet_name VARCHAR(100) DEFAULT 'Agenda',  -- DEPRECATED: will be dropped by migration
        owner_email VARCHAR(255),
        -- Google Ads. As tres entraram por migration e nunca estiveram aqui;
        -- numa base nova as migrations as acrescentariam de todo jeito, entao
        -- listar nao muda comportamento - muda o que o arquivo diz existir.
        google_ads_customer_id VARCHAR(20),
        -- A action de COMPRA: so confirmado, sessao passada. Ver PRD 016.
        offline_conversion_action_id VARCHAR(30),
        -- A action de AGENDAMENTO: todo agendamento, inclusive cancelado e
        -- falta. Um evento otimiza, o outro mede. Ver PRD 017.
        booking_conversion_action_id VARCHAR(30),
        welcome_intro_message TEXT,
        display_name VARCHAR(255),
        bot_paused BOOLEAN DEFAULT FALSE,
        bot_autoreply_policy VARCHAR(20) NOT NULL DEFAULT 'ALL',
        debounce_seconds INTEGER NOT NULL DEFAULT 68,
        bot_pilot_phones TEXT[] NOT NULL DEFAULT '{}',
        -- Procedimentos que o bot NAO atende, alem da lista do codigo.
        -- Ver fora_do_escopo.
        bot_procedimentos_fora_do_escopo TEXT[] NOT NULL DEFAULT '{}',
        -- Termos que mandam a conversa para uma pessoa antes do modelo
        -- (PRD 020 §4.3, nivel 3), alem da lista do codigo. Ver nivel_de_risco.
        bot_termos_de_risco TEXT[] NOT NULL DEFAULT '{}',
        -- Janela em que o bot NAO inicia conversa (PRD 020 §3.5). NULL usa o
        -- padrao do codigo, 22:59-04:59. Formato {"start": "HH:MM", "end": "HH:MM"}.
        janela_de_silencio JSONB,
        -- Idade maxima de uma pergunta sem resposta para a retomada automatica
        -- (PRD 020 §3.7). Tem de ser maior que o TTL humano de 24h.
        idade_maxima_da_pendencia_horas INTEGER NOT NULL DEFAULT 72,
        batch_message_template TEXT,
        -- Lembrete de sessao (PRD 027): lote automatico do dia, `antecedencia`
        -- horas antes do primeiro horario. Desligado ate a clinica decidir.
        lembrete_automatico BOOLEAN NOT NULL DEFAULT FALSE,
        lembrete_antecedencia_horas INTEGER NOT NULL DEFAULT 24,
        active BOOLEAN DEFAULT TRUE,
        logo_url VARCHAR(500),
        favicon_url VARCHAR(500),
        custom_domain VARCHAR(255),
        -- Termo de consentimento (PRD 036): quem assina como responsavel
        -- tecnica no documento e a cidade do "Local:". A FK para
        -- professionals vem por migration, porque professionals e criada
        -- depois desta tabela.
        responsible_professional_id UUID,
        -- Quem o "Novo registro de sessao" propoe como profissional.
        default_professional_id UUID,
        cidade VARCHAR(120),
        -- PRD 057: dias sem resposta ate o lead contar como "sumiu".
        crm_dias_parado INTEGER NOT NULL DEFAULT 7,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW()
    )
    """,

    # Serviços
    """
    CREATE TABLE IF NOT EXISTS scheduler.services (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        name VARCHAR(255) NOT NULL,
        duration_minutes INTEGER NOT NULL,
        price_cents INTEGER,
        description TEXT,
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW()
    )
    """,

    # Profissionais
    """
    CREATE TABLE IF NOT EXISTS scheduler.professionals (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        name VARCHAR(255) NOT NULL,
        role VARCHAR(100),
        active BOOLEAN DEFAULT TRUE,
        photo_url VARCHAR(500),
        -- Registro no conselho (PRD 036), ex. "CRBM-SP 44657". Sai no termo
        -- ao lado do nome e do titulo (`role`).
        registro_conselho VARCHAR(60),
        created_at TIMESTAMP DEFAULT NOW()
    )
    """,

    # Regras de disponibilidade
    """
    CREATE TABLE IF NOT EXISTS scheduler.availability_rules (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        professional_id UUID REFERENCES scheduler.professionals(id),
        day_of_week INTEGER,
        rule_date DATE,
        start_time TIME NOT NULL,
        end_time TIME NOT NULL,
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW()
    )
    """,

    # Exceções de disponibilidade
    """
    CREATE TABLE IF NOT EXISTS scheduler.availability_exceptions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        exception_date DATE NOT NULL,
        exception_type VARCHAR(20) NOT NULL,
        start_time TIME,
        end_time TIME,
        reason VARCHAR(255),
        created_at TIMESTAMP DEFAULT NOW()
    )
    """,

    # Pacientes
    """
    CREATE TABLE IF NOT EXISTS scheduler.patients (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        phone VARCHAR(20) NOT NULL,
        name VARCHAR(255),
        gender VARCHAR(1) CHECK (gender IN ('M', 'F')),
        birth_date DATE,
        cpf VARCHAR(14),
        email VARCHAR(255),
        custom_discount_pct NUMERIC(5,2) CHECK (custom_discount_pct IS NULL
            OR (custom_discount_pct >= 0 AND custom_discount_pct <= 100)),
        last_message_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(clinic_id, phone)
    )
    """,

    # Agendamentos
    """
    CREATE TABLE IF NOT EXISTS scheduler.appointments (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        patient_id UUID REFERENCES scheduler.patients(id),
        professional_id UUID REFERENCES scheduler.professionals(id),
        service_id UUID REFERENCES scheduler.services(id),
        appointment_date DATE NOT NULL,
        start_time TIME NOT NULL,
        end_time TIME NOT NULL,
        -- CONFIRMED | CANCELLED | NO_SHOW. A CHECK vem por migration,
        -- porque esta tabela ja existe em producao e o IF NOT EXISTS
        -- daqui nao reexecuta - ver appointments_status_check.
        status VARCHAR(20) DEFAULT 'CONFIRMED',
        notes TEXT,
        full_name VARCHAR(255),
        manual_duration_minutes INTEGER,
        -- Lembrete de sessao (PRD 027): rastro do envio por agendamento e a
        -- confirmacao da pessoa ou da equipe. Confirmacao NAO e status.
        lembrete_enviado_em TIMESTAMPTZ,
        lembrete_status VARCHAR(16),
        lembrete_erro VARCHAR(120),
        confirmado_em TIMESTAMPTZ,
        confirmado_por VARCHAR(16),
        checked_in_at TIMESTAMPTZ,
        -- Reagendamento (PRD 035): gravado no registro ANTIGO, aponta para o
        -- que o substituiu. Reagendado = CANCELLED + rescheduled_to_id.
        rescheduled_to_id UUID REFERENCES scheduler.appointments(id),
        -- PRD 054: o novo aponta de volta; e a sobreposicao do desfecho pelo
        -- painel (quem e por que), nula quando foi o automatico.
        rescheduled_from_id UUID REFERENCES scheduler.appointments(id),
        outcome_overridden_by VARCHAR(100),
        outcome_reason VARCHAR(200),
        -- PRD 056: segunda sessao no mesmo mes autorizada por ADMIN, pelo
        -- painel, com motivo. Nulas em todo agendamento normal.
        second_in_month_by VARCHAR(100),
        second_in_month_reason VARCHAR(200),
        -- Termo de consentimento (PRD 036): dispensa da assinatura NESTA
        -- sessao, pela recepcao. Na proxima o iPad pede de novo.
        consent_waived_at TIMESTAMPTZ,
        consent_waived_by VARCHAR(120),
        consent_waived_reason VARCHAR(20),
        consent_waived_note VARCHAR(200),
        consent_link_sent_at TIMESTAMPTZ,
        -- Desconto em reais (PRD 050). NULL = o desconto e o percentual de
        -- discount_pct; preenchido = e este valor, e discount_pct guarda o
        -- equivalente so para leitura. Zero nao existe.
        discount_cents INTEGER CHECK (discount_cents IS NULL OR discount_cents > 0),
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        version INTEGER DEFAULT 1
    )
    """,

    # Templates de mensagem
    """
    CREATE TABLE IF NOT EXISTS scheduler.message_templates (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        template_key VARCHAR(100) NOT NULL,
        content TEXT NOT NULL,
        buttons JSONB,
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(clinic_id, template_key)
    )
    """,

    # FAQ
    """
    CREATE TABLE IF NOT EXISTS scheduler.faq_items (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        question_key VARCHAR(100) NOT NULL,
        question_label VARCHAR(255) NOT NULL,
        answer TEXT NOT NULL,
        display_order INTEGER DEFAULT 0,
        active BOOLEAN DEFAULT TRUE,
        UNIQUE(clinic_id, question_key)
    )
    """,

    # Areas de tratamento (independentes, reutilizaveis entre servicos)
    """
    CREATE TABLE IF NOT EXISTS scheduler.areas (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        name VARCHAR(255) NOT NULL,
        display_order INTEGER DEFAULT 0,
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(clinic_id, name)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_areas_clinic ON scheduler.areas(clinic_id)",

    # Junction: servico <-> area
    """
    CREATE TABLE IF NOT EXISTS scheduler.service_areas (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        service_id UUID NOT NULL REFERENCES scheduler.services(id) ON DELETE CASCADE,
        area_id UUID NOT NULL REFERENCES scheduler.areas(id) ON DELETE CASCADE,
        duration_minutes INTEGER,
        price_cents INTEGER,
        pre_session_instructions TEXT,
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(service_id, area_id)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_service_areas_service ON scheduler.service_areas(service_id)",
    "CREATE INDEX IF NOT EXISTS idx_service_areas_area ON scheduler.service_areas(area_id)",

    # Appointment-services junction table (multi-service per appointment)
    """
    CREATE TABLE IF NOT EXISTS scheduler.appointment_services (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        appointment_id UUID NOT NULL REFERENCES scheduler.appointments(id) ON DELETE CASCADE,
        service_id UUID NOT NULL REFERENCES scheduler.services(id),
        service_name VARCHAR(255) NOT NULL,
        duration_minutes INTEGER NOT NULL,
        price_cents INTEGER,
        created_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(appointment_id, service_id)
    )
    """,

    # Add total_duration_minutes to appointments
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS total_duration_minutes INTEGER",

    # A duracao que uma PESSOA fixou para ESTE agendamento. NULL = sem override,
    # que e o comportamento de sempre.
    #
    # Separada de total_duration_minutes de proposito: aquela guarda a duracao
    # que vale (a efetiva), esta guarda que alguem decidiu. Poder comparar as
    # duas e o que permite mostrar "a regra calcula 30, a recepcao marcou 50" e
    # o que permite voltar atras. Ver src/services/duracao_manual.py.
    #
    # Sem CHECK de faixa aqui: a faixa vive em duracao_manual.py, e escreve-la
    # tambem no schema criaria duas fontes que divergem quando uma muda.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS manual_duration_minutes INTEGER",

    # Add rule_date column to availability_rules (fixed-date rules)
    "ALTER TABLE scheduler.availability_rules ALTER COLUMN day_of_week DROP NOT NULL",
    "ALTER TABLE scheduler.availability_rules ADD COLUMN IF NOT EXISTS rule_date DATE",

    # Check constraint: either day_of_week or rule_date, never both
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'chk_rule_type'
        ) THEN
            ALTER TABLE scheduler.availability_rules
            ADD CONSTRAINT chk_rule_type CHECK (
                (day_of_week IS NOT NULL AND rule_date IS NULL)
                OR (day_of_week IS NULL AND rule_date IS NOT NULL)
            );
        END IF;
    END $$
    """,

    "CREATE INDEX IF NOT EXISTS idx_availability_rules_date ON scheduler.availability_rules(clinic_id, rule_date)",

    # Add max_future_dates to clinics
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS max_future_dates INTEGER DEFAULT 5",

    # Add gender to patients
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS gender VARCHAR(1) CHECK (gender IN ('M', 'F'))",

    # Unique constraints
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'uq_availability_rules_clinic_day'
        ) THEN
            ALTER TABLE scheduler.availability_rules
            ADD CONSTRAINT uq_availability_rules_clinic_day UNIQUE (clinic_id, day_of_week);
        END IF;
    END $$
    """,

    # Impede data fixa duplicada (mesma data + mesmo horario de inicio).
    # Indice parcial: nao afeta regras recorrentes, onde rule_date e NULL.
    # Inclui start_time para permitir faixas distintas na mesma data (manha e tarde).
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_availability_rules_clinic_date
    ON scheduler.availability_rules (clinic_id, rule_date, start_time)
    WHERE rule_date IS NOT NULL
    """,

    # Índices
    "CREATE INDEX IF NOT EXISTS idx_appointments_clinic_date ON scheduler.appointments(clinic_id, appointment_date)",
    "CREATE INDEX IF NOT EXISTS idx_appointments_patient ON scheduler.appointments(patient_id)",
    "CREATE INDEX IF NOT EXISTS idx_appointments_status ON scheduler.appointments(clinic_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_patients_phone ON scheduler.patients(clinic_id, phone)",
    "CREATE INDEX IF NOT EXISTS idx_availability_rules_clinic ON scheduler.availability_rules(clinic_id, day_of_week)",
    "CREATE INDEX IF NOT EXISTS idx_availability_exceptions_clinic ON scheduler.availability_exceptions(clinic_id, exception_date)",
    "CREATE INDEX IF NOT EXISTS idx_appointment_services_appointment ON scheduler.appointment_services(appointment_id)",

    # Add duration_minutes override to service_areas (nullable, falls back to services.duration_minutes)
    "ALTER TABLE scheduler.service_areas ADD COLUMN IF NOT EXISTS duration_minutes INTEGER",

    # Add price_cents override to service_areas (nullable, falls back to services.price_cents)
    "ALTER TABLE scheduler.service_areas ADD COLUMN IF NOT EXISTS price_cents INTEGER",

    # Add pre_session_instructions to service_areas (hierarchical: service_area > clinic)
    "ALTER TABLE scheduler.service_areas ADD COLUMN IF NOT EXISTS pre_session_instructions TEXT",

    # Appointment-service-areas junction table (normalized areas per appointment)
    """
    CREATE TABLE IF NOT EXISTS scheduler.appointment_service_areas (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        appointment_id UUID NOT NULL REFERENCES scheduler.appointments(id) ON DELETE CASCADE,
        service_id UUID NOT NULL REFERENCES scheduler.services(id),
        area_id UUID NOT NULL REFERENCES scheduler.areas(id),
        area_name VARCHAR(255) NOT NULL,
        service_name VARCHAR(255) NOT NULL,
        duration_minutes INTEGER NOT NULL,
        price_cents INTEGER,
        created_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(appointment_id, service_id, area_id)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_appt_svc_areas_appointment ON scheduler.appointment_service_areas(appointment_id)",

    # Drop legacy TEXT areas column from appointments
    "ALTER TABLE scheduler.appointments DROP COLUMN IF EXISTS areas",

    # Add owner_email to clinics
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS owner_email VARCHAR(255)",

    # Discount rules per clinic (configurable progressive discounts)
    """
    CREATE TABLE IF NOT EXISTS scheduler.duration_rules (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        floor_minutes INTEGER NOT NULL DEFAULT 10,
        ceiling_minutes INTEGER NOT NULL DEFAULT 50,
        step_minutes INTEGER NOT NULL DEFAULT 5,
        is_active BOOLEAN NOT NULL DEFAULT true,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(clinic_id)
    )
    """,

    """
    CREATE TABLE IF NOT EXISTS scheduler.discount_rules (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        first_session_discount_pct INTEGER NOT NULL DEFAULT 0,
        tier_2_min_areas INTEGER NOT NULL DEFAULT 2,
        tier_2_max_areas INTEGER NOT NULL DEFAULT 4,
        tier_2_discount_pct INTEGER NOT NULL DEFAULT 0,
        tier_3_min_areas INTEGER NOT NULL DEFAULT 5,
        tier_3_discount_pct INTEGER NOT NULL DEFAULT 0,
        is_active BOOLEAN NOT NULL DEFAULT true,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(clinic_id)
    )
    """,

    # Max session minutes and welcome intro message for clinics
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS welcome_intro_message TEXT",

    # Discount fields on appointments
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS discount_pct NUMERIC(5,2) DEFAULT 0",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS discount_reason VARCHAR(50)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS original_price_cents INTEGER",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS final_price_cents INTEGER",

    # Full name on appointments (collected during WhatsApp flow)
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS full_name VARCHAR(255)",

    # Clinic users (login for frontend panel)
    """
    CREATE TABLE IF NOT EXISTS scheduler.clinic_users (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        email VARCHAR(255) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        name VARCHAR(255),
        active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(email)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_clinic_users_email ON scheduler.clinic_users(email)",

    # Normalize existing patient phone numbers to digits-only format (55DDDNNNNNNNNN).
    # Must temporarily drop unique constraint, normalize all phones, merge duplicates,
    # then recreate the constraint.
    """
    DO $$
    DECLARE
        dup RECORD;
        keeper_id UUID;
        keeper_name VARCHAR;
        keeper_gender VARCHAR;
        donor RECORD;
    BEGIN
        -- 1. Drop unique constraint temporarily
        ALTER TABLE scheduler.patients DROP CONSTRAINT IF EXISTS patients_clinic_id_phone_key;

        -- 2. Normalize all phone numbers: strip non-digits, prepend 55 if missing
        UPDATE scheduler.patients
        SET phone = CASE
            WHEN regexp_replace(phone, '[^0-9]', '', 'g') ~ '^55'
            THEN regexp_replace(phone, '[^0-9]', '', 'g')
            ELSE '55' || regexp_replace(phone, '[^0-9]', '', 'g')
        END,
        updated_at = NOW()
        WHERE phone ~ '[^0-9]';

        -- 3. Strip leading 0 after country code (e.g. 5501199... -> 551199...)
        UPDATE scheduler.patients
        SET phone = '55' || substring(phone from 4),
            updated_at = NOW()
        WHERE phone ~ '^550';

        -- 4. Merge duplicates: for each (clinic_id, phone) with >1 row, keep the oldest
        FOR dup IN
            SELECT clinic_id, phone
            FROM scheduler.patients
            GROUP BY clinic_id, phone
            HAVING COUNT(*) > 1
        LOOP
            -- Find keeper (oldest)
            SELECT id, name, gender INTO keeper_id, keeper_name, keeper_gender
            FROM scheduler.patients
            WHERE clinic_id = dup.clinic_id AND phone = dup.phone
            ORDER BY created_at ASC LIMIT 1;

            -- Reassign appointments from duplicates to keeper
            UPDATE scheduler.appointments
            SET patient_id = keeper_id
            WHERE patient_id IN (
                SELECT id FROM scheduler.patients
                WHERE clinic_id = dup.clinic_id AND phone = dup.phone AND id != keeper_id
            );

            -- Fill in keeper's missing name/gender from duplicates
            IF keeper_name IS NULL OR keeper_gender IS NULL THEN
                FOR donor IN
                    SELECT name, gender FROM scheduler.patients
                    WHERE clinic_id = dup.clinic_id AND phone = dup.phone AND id != keeper_id
                    ORDER BY created_at ASC
                LOOP
                    IF keeper_name IS NULL AND donor.name IS NOT NULL THEN
                        keeper_name := donor.name;
                    END IF;
                    IF keeper_gender IS NULL AND donor.gender IS NOT NULL THEN
                        keeper_gender := donor.gender;
                    END IF;
                END LOOP;

                UPDATE scheduler.patients
                SET name = keeper_name, gender = keeper_gender, updated_at = NOW()
                WHERE id = keeper_id;
            END IF;

            -- Delete duplicates
            DELETE FROM scheduler.patients
            WHERE clinic_id = dup.clinic_id AND phone = dup.phone AND id != keeper_id;
        END LOOP;

        -- 5. Recreate unique constraint
        ALTER TABLE scheduler.patients ADD CONSTRAINT patients_clinic_id_phone_key UNIQUE (clinic_id, phone);
    END $$
    """,

    # display_name on clinics
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS display_name VARCHAR(255)",

    # Remove legacy AI flow column
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS use_ai_flow",

    # Leads table (unified lead tracking with GCLID for Google Ads conversion)
    """
    CREATE TABLE IF NOT EXISTS scheduler.leads (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        phone VARCHAR(20) NOT NULL,
        name VARCHAR(255),
        first_name VARCHAR(120) NOT NULL DEFAULT '',
        email VARCHAR(255),
        gclid VARCHAR(255),
        source VARCHAR(50) NOT NULL DEFAULT 'whatsapp',
        booked BOOLEAN NOT NULL DEFAULT FALSE,
        first_appointment_id UUID REFERENCES scheduler.appointments(id),
        first_appointment_value DECIMAL(10,2),
        raw_message TEXT,
        first_contact_status VARCHAR(20),
        first_contact_at TIMESTAMPTZ,
        conversation_started_at TIMESTAMPTZ,
        -- PRD 057: retrato noturno do estagio (ClassificaLeads). Nao e o
        -- conversation_status da listagem, que diz quem conduz a conversa agora.
        stage VARCHAR(32),
        stage_reason VARCHAR(120),
        stage_source VARCHAR(16),
        stage_updated_at TIMESTAMPTZ,
        triagem_feita_em TIMESTAMPTZ,
        desfecho_tentado_em TIMESTAMPTZ,
        ultima_mensagem_em TIMESTAMPTZ,
        ultima_mensagem_de VARCHAR(4),
        metadata JSONB DEFAULT '{}',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE(clinic_id, phone, first_name)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_leads_clinic_id ON scheduler.leads(clinic_id)",
    "CREATE INDEX IF NOT EXISTS idx_leads_phone ON scheduler.leads(phone)",
    "CREATE INDEX IF NOT EXISTS idx_leads_gclid ON scheduler.leads(gclid) WHERE gclid IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_leads_created_at ON scheduler.leads(clinic_id, created_at)",
    # Note: idx_leads_identity (needs first_name) is created in the migrations section,
    # after the first_name column is added, so existing DBs don't fail on ordering.

    # Lead conversions: one row per appointment tied to a gclid lead (recurring return tracking)
    """
    CREATE TABLE IF NOT EXISTS scheduler.lead_conversions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        lead_id UUID NOT NULL REFERENCES scheduler.leads(id),
        appointment_id UUID NOT NULL REFERENCES scheduler.appointments(id),
        gclid VARCHAR(255) NOT NULL,
        value_cents INTEGER NOT NULL,
        conversion_date TIMESTAMPTZ NOT NULL,
        click_date TIMESTAMPTZ NOT NULL,
        -- `uploaded_at` e do evento de COMPRA, por acidente historico:
        -- ele nasceu quando havia um evento so. Ver PRD 017.
        uploaded_at TIMESTAMPTZ,
        booking_uploaded_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE(appointment_id)
    )
    """,

    "CREATE INDEX IF NOT EXISTS idx_lead_conversions_pending ON scheduler.lead_conversions(clinic_id) WHERE uploaded_at IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_lead_conversions_lead ON scheduler.lead_conversions(lead_id)",

    # Agent mode flag per clinic

    # Remove deprecated Google Sheets columns
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS google_spreadsheet_id",
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS google_sheet_name",

    # Bot pause flag per clinic
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS bot_paused BOOLEAN DEFAULT FALSE",

    # Política de resposta automática do bot, por clínica.
    # ALL preserva o comportamento atual de quem já usa o bot; as demais restringem.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS bot_autoreply_policy VARCHAR(20) NOT NULL DEFAULT 'ALL'",

    # Segundos que o bot espera juntando a rajada antes de comecar a pensar.
    # 68s veio da medicao das conversas reais: junta 49% dos turnos e fica no
    # joelho da curva (90s so acrescenta 0,6pp). 0 desliga o agrupamento.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS debounce_seconds INTEGER NOT NULL DEFAULT 68",

    # Quem iniciou a conversa: 'BOT' (a atendente clicou em Iniciar pelo Bot) ou
    # 'HUMANO' (ela marcou Ja iniciada). NULL = ninguem iniciou. Sem esta coluna
    # nao da para saber se o "Ja iniciada" pode ser desfeito - desmarcar um envio
    # do bot apagaria o registro de uma mensagem que existe.
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS first_contact_channel VARCHAR(10)",

    # Marca visual na agenda: quem esta pisando na clinica pela primeira vez.
    # Gravada e nao derivada porque a atendente precisa poder desmarcar - a
    # pessoa pode ter vindo antes por fora do sistema.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS is_first_visit BOOLEAN NOT NULL DEFAULT FALSE",

    # Espelho da lista de conversas do WhatsApp (z-api GET /chats). Existe
    # porque o atendimento humano nao passa pelo webhook: a atendente responde
    # pelo celular, a mensagem chega com LID sem vinculo e e descartada. Sem
    # isto, 17 dos 37 leads do site apareciam como sem contato tendo conversa.
    #
    # E espelho, nao fonte: o z-api manda. Recriar do zero e seguro.
    """
    CREATE TABLE IF NOT EXISTS scheduler.whatsapp_chats (
        clinic_id VARCHAR(100) NOT NULL,
        phone VARCHAR(20) NOT NULL,
        lid VARCHAR(50),
        name VARCHAR(255),
        last_message_at TIMESTAMPTZ,
        unread_count INTEGER DEFAULT 0,
        synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (clinic_id, phone)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_whatsapp_chats_clinic ON scheduler.whatsapp_chats(clinic_id)",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_bot_autoreply_policy') THEN
            ALTER TABLE scheduler.clinics ADD CONSTRAINT chk_bot_autoreply_policy
            CHECK (bot_autoreply_policy IN ('ALL', 'PILOT', 'LEADS_ONLY', 'OFF'));
        END IF;
    END $$
    """,
    # Telefones do piloto, normalizados (55DDDNNNNNNNNN). Só usado com policy=PILOT.
    # Separado de ALLOWED_PHONES do SSM de propósito: aquela governa também lembretes
    # de consulta e disparos do painel, e restringi-la deixaria pacientes sem lembrete.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS bot_pilot_phones TEXT[] NOT NULL DEFAULT '{}'",

    # Procedimentos que o bot NAO atende nesta clinica, ACRESCENTADOS a lista do
    # codigo. Texto simples, nao regex: quem preenche e a recepcao.
    #
    # Vazio e o normal. A Essencia vende preenchimento, toxina botulinica e
    # bioestimulador, e os tres ja estao em [fora_do_escopo.PROCEDIMENTOS] -
    # esta coluna existe para o procedimento novo que entra no cardapio antes de
    # a gente saber dele, e que a clinica consegue barrar sozinha.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS "
    "bot_procedimentos_fora_do_escopo TEXT[] NOT NULL DEFAULT '{}'",

    # PRD 020 §3.5 e §3.7: a janela em que o bot nao inicia conversa (NULL =
    # 22:59-04:59 do codigo) e a idade maxima da pendencia para a retomada.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS janela_de_silencio JSONB",

    # PRD 020 §3.6: tarefa humana. Nasce no handoff do bot com a intencao que
    # ele nao atendeu; fecha pelo painel, e fechar devolve a conversa ao cooldown.
    """
    CREATE TABLE IF NOT EXISTS scheduler.tarefas (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) REFERENCES scheduler.clinics(clinic_id),
        phone VARCHAR(20) NOT NULL,
        intent VARCHAR(40) NOT NULL,
        motivo VARCHAR(40) NOT NULL,
        status VARCHAR(10) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
        aberta_em TIMESTAMPTZ DEFAULT NOW(),
        fechada_em TIMESTAMPTZ,
        fechada_por VARCHAR(100)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tarefas_abertas ON scheduler.tarefas (clinic_id) WHERE status = 'OPEN'",

    # PRD 020 §3.1 (fase 4): estado comercial derivado a cada mensagem. O
    # indice serve as subconsultas de identificar() (sessoes feitas, ultima,
    # futuro), que filtram por paciente, status e data.
    "CREATE INDEX IF NOT EXISTS idx_appointments_estado_comercial "
    "ON scheduler.appointments (clinic_id, patient_id, status, appointment_date)",
    # PRD 020 §4.3, nivel 3: termos extras de risco por clinica, mesmo padrao
    # de bot_procedimentos_fora_do_escopo.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS "
    "bot_termos_de_risco TEXT[] NOT NULL DEFAULT '{}'",
    # A "janela de retorno" (coluna criada em 09/10/2026) caiu no mesmo dia:
    # a distincao DUE_FOR_NEXT x INACTIVE nao mudava a resposta do bot.
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS janela_de_retorno_dias",
    # PRD 020 fase 8b: so o agente atende desde a 8a; a coluna nao decidia nada.
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS use_agent",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS "
    "idade_maxima_da_pendencia_horas INTEGER NOT NULL DEFAULT 72",

    # FAQ da Essencia: "Qual o intervalo entre as sessoes?". Em 06/10/2026 uma
    # paciente perguntou "fiz 29/9, faco 28/10?", a informacao existia so
    # dentro de outras respostas, a busca nao achou e o bot pediu
    # especialista. A resposta e a que a atendente deu. Dado da clinica, nao
    # regra - fica aqui porque o Andre pediu no mesmo PR, e e idempotente.
    # Aplicado a mao em dev e prod em 06/10/2026.
    """
    INSERT INTO scheduler.faq_items (clinic_id, question_key, question_label, answer, display_order, active)
    SELECT 'clinicaessenciaestetica-9668a4', 'SESSION_INTERVAL', 'Qual o intervalo entre as sessões?',
           'O intervalo entre as sessões é de aproximadamente 30 dias, podendo variar um pouco para mais ou para menos conforme as datas de cada mês. Uma diferença de poucos dias não interfere no tratamento - só não podemos fugir muito desse intervalo.',
           COALESCE((SELECT MAX(display_order) FROM scheduler.faq_items
                      WHERE clinic_id = 'clinicaessenciaestetica-9668a4'), 0) + 1, TRUE
    WHERE EXISTS (SELECT 1 FROM scheduler.clinics WHERE clinic_id = 'clinicaessenciaestetica-9668a4')
      AND NOT EXISTS (SELECT 1 FROM scheduler.faq_items
                       WHERE clinic_id = 'clinicaessenciaestetica-9668a4' AND question_key = 'SESSION_INTERVAL')
    """,

    # Dados de cadastro coletados na confirmação do agendamento.
    # Sem estas colunas o bot pediria CPF e data de nascimento e descartaria a
    # resposta, que além de inútil é ruim para dado pessoal.
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS birth_date DATE",
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS cpf VARCHAR(14)",
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS email VARCHAR(255)",

    # Desconto fixo da paciente, em porcento. NULO e o normal: sem personalizado,
    # vale a politica da clinica (primeira sessao, faixas de areas).
    #
    # NULO e nao zero, e a diferenca nao e detalhe: zero e um valor legitimo -
    # "esta paciente nunca recebe desconto" - e so o nulo consegue dizer "nao ha
    # personalizado aqui". Com zero como padrao, as duas situacoes ficariam
    # indistinguiveis e ninguem descobriria o engano olhando a tabela.
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS custom_discount_pct NUMERIC(5,2)",
    # Duas casas decimais (11/09/2026). 12,5% e 33,33% sao combinados reais e o
    # inteiro os arredondava calado.
    #
    # `appointments.discount_pct` vai junto por obrigacao: o percentual e
    # GRAVADO no agendamento, e deixa-la inteira faria o 12,5 do cadastro virar
    # 12 na hora de marcar - o cadastro diria uma coisa e a sessao outra.
    #
    # USING converte o que ja existe; inteiro cabe em NUMERIC(5,2) sem perda.
    """
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'scheduler' AND table_name = 'patients'
                     AND column_name = 'custom_discount_pct'
                     AND data_type = 'integer') THEN
            ALTER TABLE scheduler.patients
                ALTER COLUMN custom_discount_pct TYPE NUMERIC(5,2)
                USING custom_discount_pct::NUMERIC(5,2);
        END IF;
    END $$;
    """,
    """
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'scheduler' AND table_name = 'appointments'
                     AND column_name = 'discount_pct'
                     AND data_type = 'integer') THEN
            ALTER TABLE scheduler.appointments
                ALTER COLUMN discount_pct TYPE NUMERIC(5,2)
                USING discount_pct::NUMERIC(5,2);
        END IF;
    END $$;
    """,
    """
    DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'patients_custom_discount_pct_range'
        ) THEN
            ALTER TABLE scheduler.patients
                ADD CONSTRAINT patients_custom_discount_pct_range
                CHECK (custom_discount_pct IS NULL
                       OR (custom_discount_pct >= 0 AND custom_discount_pct <= 100));
        END IF;
    END $$;
    """,

    # Rastreio do primeiro contato ativo com o lead.
    # first_contact_at é "falamos com ele"; conversation_started_at é "ele respondeu".
    # Sem separar não dá para medir a taxa de resposta da abordagem.
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS first_contact_status VARCHAR(20)",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS first_contact_at TIMESTAMPTZ",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS conversation_started_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS idx_leads_first_contact ON scheduler.leads(clinic_id, first_contact_status)",

    # Configurable default message template for batch WhatsApp sends
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS batch_message_template TEXT",

    # Last message timestamp on patients (updated when outbound message is sent)
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS last_message_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS idx_patients_last_message ON scheduler.patients(clinic_id, last_message_at)",

    # Soft-delete column on patients (set when patient is excluded by clinic owner)
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS idx_patients_deleted ON scheduler.patients(clinic_id, deleted_at)",

    # --- Lead identity key (clinic_id + phone + first_name) and offline conversions ---
    # first_name on leads (normalized: lowercase, unaccented first token of name)
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS first_name VARCHAR(120) NOT NULL DEFAULT ''",
    # Backfill first_name from existing name (lower, unaccent-ish, first token)
    """
    UPDATE scheduler.leads
    SET first_name = COALESCE(
        NULLIF(
            split_part(
                lower(translate(name,
                    'ÁÀÂÃÄáàâãäÉÈÊËéèêëÍÌÎÏíìîïÓÒÔÕÖóòôõöÚÙÛÜúùûüÇç',
                    'aaaaaaaaaaeeeeeeeeiiiiiiiiooooooooooouuuuuuuucc')),
                ' ', 1),
            ''),
        '')
    WHERE (first_name IS NULL OR first_name = '') AND name IS NOT NULL
    """,
    # Replace old unique(clinic_id, phone) with unique(clinic_id, phone, first_name)
    "ALTER TABLE scheduler.leads DROP CONSTRAINT IF EXISTS leads_clinic_id_phone_key",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'leads_clinic_id_phone_first_name_key'
        ) THEN
            ALTER TABLE scheduler.leads
                ADD CONSTRAINT leads_clinic_id_phone_first_name_key UNIQUE (clinic_id, phone, first_name);
        END IF;
    END $$
    """,
    "CREATE INDEX IF NOT EXISTS idx_leads_identity ON scheduler.leads(clinic_id, phone, first_name)",

    # Clinic -> Google Ads mapping for offline conversion upload
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS google_ads_customer_id VARCHAR(20)",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS offline_conversion_action_id VARCHAR(30)",
    # Note: scheduler.lead_conversions is defined (CREATE IF NOT EXISTS) in the tables
    # section above, which also covers existing DBs on re-run.

    # --- Site público de agendamento (booking-site) ---
    # Logo do salão (header/hero do site público) e foto do profissional (avatar no wizard)
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS logo_url VARCHAR(500)",
    "ALTER TABLE scheduler.professionals ADD COLUMN IF NOT EXISTS photo_url VARCHAR(500)",

    # Favicon do salão (ícone da aba do navegador no site público), configurável no painel
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS favicon_url VARCHAR(500)",

    # Regras de duração da sessão por quantidade de áreas.
    # Semeia uma linha por clínica com o padrão da Essência: quem já opera não
    # fica sem regra, e quem quiser ajusta pelo painel.
    """
    INSERT INTO scheduler.duration_rules (clinic_id)
    SELECT clinic_id FROM scheduler.clinics
    ON CONFLICT (clinic_id) DO NOTHING
    """,

    # A duracao deixou de ser faixa por quantidade de areas e passou a ser a
    # soma das duracoes das areas, limitada por piso e teto e arredondada ao
    # passo. As colunas de faixa nao decidem mais nada. Ver duration_rules.py.
    "ALTER TABLE scheduler.duration_rules ADD COLUMN IF NOT EXISTS floor_minutes INTEGER NOT NULL DEFAULT 10",
    "ALTER TABLE scheduler.duration_rules ADD COLUMN IF NOT EXISTS ceiling_minutes INTEGER NOT NULL DEFAULT 50",
    "ALTER TABLE scheduler.duration_rules ADD COLUMN IF NOT EXISTS step_minutes INTEGER NOT NULL DEFAULT 5",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS base_duration_minutes",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_2_min_areas",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_2_max_areas",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_2_duration_minutes",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_3_min_areas",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_3_max_areas",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_3_duration_minutes",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_4_min_areas",
    "ALTER TABLE scheduler.duration_rules DROP COLUMN IF EXISTS tier_4_duration_minutes",

    # clinics.max_session_minutes era um segundo teto, aplicado so no engine
    # antigo e em desacordo com ceiling_minutes. O teto agora e um so.
    "ALTER TABLE scheduler.clinics DROP COLUMN IF EXISTS max_session_minutes",

    # -- Prontuario: historico por sessao -------------------------------------
    #
    # O tipo de pele decide qual dos dois protocolos alimenta a sugestao de
    # parametro. Marcado SO pela profissional, no painel: o bot nunca escreve
    # aqui e nenhuma tool dele expoe este campo. Ver protocolo_laser.
    "ALTER TABLE scheduler.patients ADD COLUMN IF NOT EXISTS skin_type VARCHAR(10)",
    "ALTER TABLE scheduler.patients DROP CONSTRAINT IF EXISTS patients_skin_type_check",
    """
    ALTER TABLE scheduler.patients ADD CONSTRAINT patients_skin_type_check
        CHECK (skin_type IS NULL OR skin_type IN ('BRANCA', 'NEGRA'))
    """,

    # Os parametros iniciais dos tres metodos, por tipo de pele. Sem clinic_id:
    # uma tabela so, decisao do Andre em 19/09/2026. `source` distingue o que
    # veio dos PDFs do que veio da clinica - a tabela e referencia clinica, e
    # quem ler daqui a um ano precisa saber a procedencia de cada numero.
    """
    CREATE TABLE IF NOT EXISTS scheduler.laser_protocol_parameters (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        skin_type VARCHAR(10) NOT NULL,
        method VARCHAR(20) NOT NULL,
        protocol_area_key VARCHAR(60) NOT NULL,
        protocol_area_name VARCHAR(120) NOT NULL,
        fluence_j NUMERIC(5,2) NOT NULL,
        energy_kj NUMERIC(5,2),
        stacks SMALLINT,
        passes SMALLINT,
        source VARCHAR(20) NOT NULL DEFAULT 'PDF',
        created_at TIMESTAMPTZ DEFAULT NOW(),
        UNIQUE (skin_type, method, protocol_area_key)
    )
    """,

    # A ligacao entre area vendida e area do protocolo. Tabela explicita, e nao
    # casamento de nome: em 16/09/2026 comparar nomes por aproximacao deixou
    # uma area inalcancavel e custou cinco perguntas repetidas a uma paciente.
    # Aqui o mesmo erro sugeriria a fluencia de OUTRA area. Uma area pode ter
    # DUAS linhas - a composta abre em duas aplicacoes.
    """
    CREATE TABLE IF NOT EXISTS scheduler.area_protocol_map (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        area_id UUID NOT NULL REFERENCES scheduler.areas(id) ON DELETE CASCADE,
        protocol_area_key VARCHAR(60) NOT NULL,
        display_order SMALLINT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        UNIQUE (area_id, protocol_area_key)
    )
    """,

    # O registro de uma sessao.
    """
    CREATE TABLE IF NOT EXISTS scheduler.patient_session_records (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        patient_id UUID NOT NULL REFERENCES scheduler.patients(id),
        appointment_id UUID REFERENCES scheduler.appointments(id),
        professional_id UUID REFERENCES scheduler.professionals(id),
        session_date DATE NOT NULL,
        tanned_skin BOOLEAN NOT NULL DEFAULT FALSE,
        skin_type_snapshot VARCHAR(10),
        notes TEXT,
        created_by_user_id UUID,
        deleted_at TIMESTAMPTZ,
        version INTEGER NOT NULL DEFAULT 1,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        updated_at TIMESTAMPTZ DEFAULT NOW()
    )
    """,

    # Uma linha por area aplicada. `area_name` e snapshot de texto e nunca e
    # nulo: renomear a area no catalogo NAO pode reescrever o passado, e e isso
    # que tambem permite digitar area fora do catalogo. Mesmo padrao de
    # appointment_service_areas.
    #
    # Colunas explicitas em vez de JSONB porque a pergunta que justifica a
    # tabela inteira - "qual fluencia usei nesta area" - tem de ser um WHERE.
    """
    CREATE TABLE IF NOT EXISTS scheduler.patient_session_applications (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        record_id UUID NOT NULL REFERENCES scheduler.patient_session_records(id) ON DELETE CASCADE,
        area_id UUID REFERENCES scheduler.areas(id),
        area_name VARCHAR(160) NOT NULL,
        -- PRD 052: area comercial de origem quando esta linha e parte de uma
        -- composta desmembrada ("Virilha Completa + anus" -> 3 linhas).
        source_area_name VARCHAR(160),
        protocol_area_key VARCHAR(60),
        method VARCHAR(20),
        fluence_j NUMERIC(5,2),
        energy_kj NUMERIC(5,2),
        stacks SMALLINT,
        passes SMALLINT,
        display_order SMALLINT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ DEFAULT NOW()
    )
    """,

    # A trilha. SEM foreign key em record_id, de proposito: ela tem de
    # sobreviver ao registro. Snapshot completo e nao diff - diff parece
    # economico e depois nao reconstitui nada sozinho.
    """
    CREATE TABLE IF NOT EXISTS scheduler.patient_session_record_audit (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        record_id UUID NOT NULL,
        clinic_id VARCHAR(100) NOT NULL,
        action VARCHAR(10) NOT NULL,
        snapshot JSONB NOT NULL,
        changed_by_name VARCHAR(255),
        changed_at TIMESTAMPTZ DEFAULT NOW()
    )
    """,

    """CREATE INDEX IF NOT EXISTS idx_session_records_patient
       ON scheduler.patient_session_records(patient_id, session_date DESC)
       WHERE deleted_at IS NULL""",
    """CREATE INDEX IF NOT EXISTS idx_session_records_appointment
       ON scheduler.patient_session_records(appointment_id)
       WHERE deleted_at IS NULL""",
    """CREATE INDEX IF NOT EXISTS idx_session_applications_record
       ON scheduler.patient_session_applications(record_id)""",
    # "qual fluencia usei nesta area" - a pergunta que justifica a tabela
    # separada, e que sem indice varre o historico inteiro da clinica.
    """CREATE INDEX IF NOT EXISTS idx_session_applications_area
       ON scheduler.patient_session_applications(area_id)""",
    """CREATE INDEX IF NOT EXISTS idx_session_audit_record
       ON scheduler.patient_session_record_audit(record_id, changed_at)""",
    """CREATE INDEX IF NOT EXISTS idx_area_protocol_map_area
       ON scheduler.area_protocol_map(area_id)""",

    # -- Acesso por papel ------------------------------------------------------
    #
    # Ate 21/09/2026 o login devolvia a SCHEDULER_API_KEY para todo mundo: uma
    # chave so, sem identidade, com acesso a tudo.
    #
    # O DEFAULT 'ADMIN' e deliberado: todo usuario que ja existe continua
    # exatamente como estava. Um default 'STAFF' trancaria o Andre para fora do
    # proprio painel no instante da migration.
    "ALTER TABLE scheduler.clinic_users ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'ADMIN'",
    "ALTER TABLE scheduler.clinic_users DROP CONSTRAINT IF EXISTS clinic_users_role_check",
    """
    ALTER TABLE scheduler.clinic_users ADD CONSTRAINT clinic_users_role_check
        CHECK (role IN ('ADMIN', 'STAFF'))
    """,

    # Ate onde o funcionario enxerga a agenda. Os dois controles convivem e o
    # mais restritivo vence: travar numa data nao pode ser afrouxado pelo
    # contador de dias, nem o contrario. NULL nos dois cai no padrao do codigo.
    "ALTER TABLE scheduler.clinic_users ADD COLUMN IF NOT EXISTS agenda_days_ahead SMALLINT",
    "ALTER TABLE scheduler.clinic_users ADD COLUMN IF NOT EXISTS agenda_visible_until DATE",
    "ALTER TABLE scheduler.clinic_users DROP CONSTRAINT IF EXISTS clinic_users_days_ahead_check",
    """
    ALTER TABLE scheduler.clinic_users ADD CONSTRAINT clinic_users_days_ahead_check
        CHECK (agenda_days_ahead IS NULL
               OR (agenda_days_ahead >= 0 AND agenda_days_ahead <= 365))
    """,

    # A sessao de quem NAO usa a chave mestra. Guarda o hash, nunca o token:
    # vazamento desta tabela nao pode virar sessao valida.
    #
    # Em banco, e nao JWT assinado, porque revogar e o ponto: funcionario que
    # sai da clinica tem de perder o acesso no mesmo minuto, e nao quando o
    # token expirar sozinho.
    """
    CREATE TABLE IF NOT EXISTS scheduler.user_sessions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES scheduler.clinic_users(id) ON DELETE CASCADE,
        token_hash CHAR(64) NOT NULL UNIQUE,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        last_used_at TIMESTAMPTZ
    )
    """,
    """CREATE INDEX IF NOT EXISTS idx_user_sessions_hash
       ON scheduler.user_sessions(token_hash)""",
    """CREATE INDEX IF NOT EXISTS idx_user_sessions_user
       ON scheduler.user_sessions(user_id)""",

    # Dois interruptores por pessoa, decisao do Andre em 21/09/2026: nem toda
    # recepcao e igual, e a clinica que cobra no balcao precisa de uma coisa
    # que a que so agenda nao precisa.
    #
    # Os DEFAULTs reproduzem o comportamento que ja estava no ar, para ligar a
    # coluna nao mudar nada para quem ja existe: preco escondido, lista de
    # pacientes visivel. Sao ignorados para ADMIN, que enxerga tudo.
    "ALTER TABLE scheduler.clinic_users ADD COLUMN IF NOT EXISTS can_see_prices BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE scheduler.clinic_users ADD COLUMN IF NOT EXISTS can_see_patient_list BOOLEAN NOT NULL DEFAULT TRUE",

    # -- Retratacao de conversao offline ---------------------------------------
    #
    # A conversao passa a subir quando a pessoa AGENDA, e nao quando comparece
    # (decisao do Andre em 27/09/2026): o sinal chega semanas antes e o Google
    # aprende mais rapido.
    #
    # O preco disso e que cancelamento vira conversao errada. Medido na
    # Essencia: 5 das 12 conversoes estavam CANCELLED - 42%. Sem retratar, o
    # algoritmo aprenderia a buscar quem cancela.
    #
    # `retracted_at` marca o que ja foi desfeito no Google. NULL = nunca
    # retratado; nao e o mesmo que "nao precisa".
    "ALTER TABLE scheduler.lead_conversions ADD COLUMN IF NOT EXISTS retracted_at TIMESTAMPTZ",

    # So ha o que retratar quando a conversao CHEGOU a subir. O indice serve a
    # pergunta que a Lambda faz toda semana: "o que subiu e depois caiu?"
    """CREATE INDEX IF NOT EXISTS idx_lead_conversions_a_retratar
       ON scheduler.lead_conversions (clinic_id)
       WHERE uploaded_at IS NOT NULL AND retracted_at IS NULL""",

    # -- Falta do paciente (NO_SHOW) ------------------------------------------
    #
    # A conversao offline e uma COMPRA, e compra precisa que a pessoa tenha
    # COMPARECIDO. Ate aqui o sistema nao registrava isso: so havia CONFIRMED e
    # CANCELLED, e 604 dos 618 CONFIRMED tinham data passada e ficavam assim
    # para sempre - um no-show era indistinguivel de uma sessao realizada.
    #
    # A coluna NAO tinha constraint nenhuma (conferido em prod: so as chaves
    # estrangeira e primaria). Ou seja o banco ja aceitava qualquer string, e o
    # handler escrevia o status cru. Um typo como "NOSHOW" era gravado em
    # silencio e tirava o agendamento das DUAS queries do uploader: nao elegivel
    # (`= CONFIRMED`) e sem valor zerado (`= CANCELLED`). A conversao ficava
    # orfa - viva no Google e invisivel aqui.
    #
    # `status IS NULL OR` segue o padrao de `patients_skin_type_check`: a coluna
    # e nullable, e uma CHECK que proibisse NULL reprovaria linha que o default
    # nunca preencheu.
    "ALTER TABLE scheduler.appointments "
    "DROP CONSTRAINT IF EXISTS appointments_status_check",

    """DO $$ BEGIN
       IF NOT EXISTS (SELECT 1 FROM pg_constraint
                      WHERE conname = 'appointments_status_check') THEN
         ALTER TABLE scheduler.appointments
           ADD CONSTRAINT appointments_status_check
           CHECK (status IS NULL OR status IN ('CONFIRMED', 'CANCELLED', 'NO_SHOW'));
       END IF;
       END $$""",

    # -- Reagendamento nao e status (PRD 035) ---------------------------------
    #
    # Um terco dos CANCELLED de prod (37 de 117 em 60 dias, medido em
    # 01/11/2026) eram pessoas que remarcaram: o site so tinha "cancelar", e a
    # recepcao cancela e recria. O relatorio contava tudo como cancelamento.
    #
    # Nao existe um quarto status RESCHEDULED de proposito. `status` governa
    # motor de horarios, lembretes e uploader de conversao, e todos leem
    # `= 'CONFIRMED'` / `= 'CANCELLED'`; um valor novo exigiria reauditar cada
    # um. O vinculo fica numa coluna do registro ANTIGO, apontando para o que o
    # substituiu. Quem precisa distinguir usa src/services/reagendamento.py:
    # reagendado = CANCELLED com vinculo; cancelado = CANCELLED sem vinculo.
    "ALTER TABLE scheduler.appointments "
    "ADD COLUMN IF NOT EXISTS rescheduled_to_id UUID REFERENCES scheduler.appointments(id)",
    "CREATE INDEX IF NOT EXISTS idx_appointments_rescheduled_to "
    "ON scheduler.appointments(rescheduled_to_id) WHERE rescheduled_to_id IS NOT NULL",

    # -- Segunda conversion action: "Agendou pelo WhatsApp" (PRD 017) ---------
    #
    # Um evento otimiza, o outro mede. A action de COMPRA conta so quem
    # confirmou e cuja sessao passou; esta conta TODO agendamento vindo de
    # anuncio - confirmado, cancelado ou falta -, porque quem marcou e desmarcou
    # agendou de verdade: o lead era qualificado.
    #
    # Por que duas colunas e nao uma tabela `clinic_conversion_actions`: ha dois
    # eventos, e o segundo acabou de ser decidido. Tabela normalizada e o que
    # fazer SE aparecer um terceiro.
    #
    # Divida nomeada: `uploaded_at` sem qualificador passa a significar "compra
    # enviada", por acidente historico. Renomear exige mexer no uploader e no
    # `resumo_de_conversoes` do PR #74 ao mesmo tempo, em producao.
    "ALTER TABLE scheduler.clinics "
    "ADD COLUMN IF NOT EXISTS booking_conversion_action_id VARCHAR(30)",

    "ALTER TABLE scheduler.lead_conversions "
    "ADD COLUMN IF NOT EXISTS booking_uploaded_at TIMESTAMPTZ",

    # Espelha o idx_lead_conversions_a_retratar e serve a pergunta que a Lambda
    # faz todo mes: "que agendamento ainda nao subiu?"
    """CREATE INDEX IF NOT EXISTS idx_lead_conversions_agendamento_a_subir
       ON scheduler.lead_conversions (clinic_id)
       WHERE booking_uploaded_at IS NULL""",

    # -- Domínio customizado do booking-site (ver vercel_domain_service.py) ---
    #
    # NULL-distinct no Postgres: duas clínicas sem domínio não colidem no
    # índice único, só colidiriam se as duas tentassem o MESMO domínio - que é
    # exatamente o que a constraint tem que impedir.
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS custom_domain VARCHAR(255)",
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_clinics_custom_domain
       ON scheduler.clinics(custom_domain) WHERE custom_domain IS NOT NULL""",

    # -- Lembrete de sessao (PRD 027) ------------------------------------------
    #
    # `lembrete_*` e o rastro do envio por agendamento (idempotencia e estado
    # para o popover). `confirmado_*` e a resposta da pessoa ou da equipe.
    # Confirmacao NAO e status: `status` governa motor de horarios, conversao e
    # agenda, e um quarto valor exigiria revisar tudo isso.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS lembrete_enviado_em TIMESTAMPTZ",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS lembrete_status VARCHAR(16)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS lembrete_erro VARCHAR(120)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS confirmado_em TIMESTAMPTZ",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS confirmado_por VARCHAR(16)",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_appointments_lembrete_status') THEN
            ALTER TABLE scheduler.appointments ADD CONSTRAINT chk_appointments_lembrete_status CHECK (
                lembrete_status IS NULL OR lembrete_status IN ('ENFILEIRADO','ADIADO','ENVIADO','FALHOU'));
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_appointments_confirmado_por') THEN
            ALTER TABLE scheduler.appointments ADD CONSTRAINT chk_appointments_confirmado_por CHECK (
                confirmado_por IS NULL OR confirmado_por IN ('PACIENTE','EQUIPE'));
        END IF;
    END $$
    """,
    # Serve a selecao do lote: "que agendamento deste dia ainda nao foi lembrado?"
    """CREATE INDEX IF NOT EXISTS idx_appointments_sem_lembrete
       ON scheduler.appointments (clinic_id, appointment_date)
       WHERE lembrete_enviado_em IS NULL""",

    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS lembrete_automatico BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS lembrete_antecedencia_horas INTEGER NOT NULL DEFAULT 24",
    # -- Check-in de autoatendimento com pagamento (PRD 026) -----------------
    #
    # `checked_in_at`: a paciente confirmou no iPad que chegou. Separado do
    # pagamento de propósito - ela pode confirmar e pagar na recepção.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS checked_in_at TIMESTAMPTZ",

    # Uma linha por tentativa de cobrança. Trocar de método cria outra linha e
    # cancela a anterior; o histórico fica, porque é ele que explica o caixa.
    """CREATE TABLE IF NOT EXISTS scheduler.appointment_payments (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        appointment_id UUID NOT NULL REFERENCES scheduler.appointments(id),
        method VARCHAR(20) NOT NULL
            CHECK (method IN ('PIX', 'CREDIT_CARD', 'DEBIT_CARD', 'CASH', 'LINK')),
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        status VARCHAR(20) NOT NULL DEFAULT 'PENDING'
            CHECK (status IN ('PENDING', 'AWAITING_CASH', 'PAID', 'CANCELLED', 'FAILED', 'REFUNDED')),
        provider VARCHAR(20) NOT NULL CHECK (provider IN ('asaas', 'simulado')),
        provider_payment_id VARCHAR(100),
        invoice_url TEXT,
        pix_payload TEXT,
        payer_name VARCHAR(255),
        payer_cpf VARCHAR(11),
        paid_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        updated_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    # No máximo um pagamento vivo por agendamento: duas abas (ou dois toques)
    # não geram duas cobranças. Cancelado/falho não conta, para poder tentar
    # de novo.
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_appointment_payments_ativo
       ON scheduler.appointment_payments (appointment_id)
       WHERE status IN ('PENDING', 'AWAITING_CASH', 'PAID')""",
    """CREATE INDEX IF NOT EXISTS idx_appointment_payments_provider
       ON scheduler.appointment_payments (provider, provider_payment_id)""",

    # O Asaas entrega webhook "pelo menos uma vez": o id do evento descarta
    # a repetição.
    """CREATE TABLE IF NOT EXISTS scheduler.payment_webhook_events (
        event_id VARCHAR(100) PRIMARY KEY,
        provider VARCHAR(20) NOT NULL,
        event VARCHAR(50),
        provider_payment_id VARCHAR(100),
        received_at TIMESTAMPTZ DEFAULT NOW()
    )""",

    # PRD 029: link de cobrança pelo WhatsApp. A paciente escolhe na fatura
    # (Pix, cartão ou boleto); o nosso registro guarda que foi por link.
    # Drop + add: idempotente e corrige bancos criados antes do LINK.
    """DO $$ BEGIN
        ALTER TABLE scheduler.appointment_payments
            DROP CONSTRAINT IF EXISTS appointment_payments_method_check;
        ALTER TABLE scheduler.appointment_payments
            ADD CONSTRAINT appointment_payments_method_check
            CHECK (method IN ('PIX', 'CREDIT_CARD', 'DEBIT_CARD', 'CASH', 'LINK'));
    END $$""",

    # -- Termo de consentimento assinado no check-in (PRD 036) ---------------
    #
    # Quem assina como responsável técnica e a cidade do documento. A FK vem
    # num DO porque ADD COLUMN IF NOT EXISTS não aceita REFERENCES de forma
    # idempotente quando a coluna já existe.
    "ALTER TABLE scheduler.professionals ADD COLUMN IF NOT EXISTS registro_conselho VARCHAR(60)",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS responsible_professional_id UUID",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS cidade VARCHAR(120)",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS default_professional_id UUID",
    """DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'clinics_default_professional_fk') THEN
            ALTER TABLE scheduler.clinics
                ADD CONSTRAINT clinics_default_professional_fk
                FOREIGN KEY (default_professional_id) REFERENCES scheduler.professionals(id);
        END IF;
    END $$""",
    """DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'clinics_responsible_professional_fk') THEN
            ALTER TABLE scheduler.clinics
                ADD CONSTRAINT clinics_responsible_professional_fk
                FOREIGN KEY (responsible_professional_id) REFERENCES scheduler.professionals(id);
        END IF;
    END $$""",

    # Dispensa por sessão. O motivo não tem CHECK no banco de propósito: o
    # enum vive em src/services/consentimento.py, para acrescentar motivo sem
    # migration.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS consent_waived_at TIMESTAMPTZ",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS consent_waived_by VARCHAR(120)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS consent_waived_reason VARCHAR(20)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS consent_waived_note VARCHAR(200)",
    # PRD 048: quando a recepcao mandou o link dos documentos pelo WhatsApp.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS consent_link_sent_at TIMESTAMPTZ",
    # PRD 050: desconto em reais. NULL = percentual (tudo que ja existia).
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS discount_cents INTEGER",
    # PRD 052: origem comercial da parte de uma composta no registro de sessao.
    "ALTER TABLE scheduler.patient_session_applications ADD COLUMN IF NOT EXISTS source_area_name VARCHAR(160)",

    # PRD 054: remarcacao com registro novo e desfecho sobreposto pelo painel.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS rescheduled_from_id UUID REFERENCES scheduler.appointments(id)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS outcome_overridden_by VARCHAR(100)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS outcome_reason VARCHAR(200)",
    # PRD 056: segunda sessao no mesmo mes autorizada por ADMIN, com motivo.
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS second_in_month_by VARCHAR(100)",
    "ALTER TABLE scheduler.appointments ADD COLUMN IF NOT EXISTS second_in_month_reason VARCHAR(200)",
    """DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'appointments_discount_cents_positivo'
        ) THEN
            ALTER TABLE scheduler.appointments
                ADD CONSTRAINT appointments_discount_cents_positivo
                CHECK (discount_cents IS NULL OR discount_cents > 0);
        END IF;
    END $$;""",

    # Responsável legal de paciente menor: anexo do termo, não cadastro. Um
    # por paciente; o CPF fica em 11 dígitos normalizados (patients.cpf é
    # livre, com 14).
    """CREATE TABLE IF NOT EXISTS scheduler.patient_guardians (
        patient_id UUID PRIMARY KEY REFERENCES scheduler.patients(id),
        name VARCHAR(255) NOT NULL,
        cpf VARCHAR(11) NOT NULL,
        birth_date DATE NOT NULL,
        phone VARCHAR(20) NOT NULL,
        email VARCHAR(255) NOT NULL,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        updated_at TIMESTAMPTZ DEFAULT NOW()
    )""",

    # Uma linha por tentativa de termo. Os snapshots são o que foi ao
    # documento; o cadastro em patients pode divergir e não é reescrito.
    """CREATE TABLE IF NOT EXISTS scheduler.patient_consents (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        patient_id UUID NOT NULL REFERENCES scheduler.patients(id),
        appointment_id UUID REFERENCES scheduler.appointments(id),
        term_version VARCHAR(20) NOT NULL,
        -- FILLING = respondendo a anamnese, sem envelope ainda (PRD 038);
        -- REVOKED = a profissional pediu nova assinatura.
        status VARCHAR(12) NOT NULL
            CHECK (status IN ('FILLING', 'SIGNING', 'SIGNED', 'CANCELLED', 'EXPIRED', 'PAPER', 'REVOKED')),
        signer_kind VARCHAR(10) NOT NULL CHECK (signer_kind IN ('PATIENT', 'GUARDIAN')),
        signer_name VARCHAR(255),
        signer_cpf VARCHAR(11),
        signer_birth_date DATE,
        signer_phone VARCHAR(20),
        signer_email VARCHAR(255),
        patient_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
        image_authorized BOOLEAN,
        responsible_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
        provider VARCHAR(20),
        provider_envelope_id VARCHAR(80),
        provider_document_id VARCHAR(80),
        provider_signer_id VARCHAR(80),
        pdf_s3_key VARCHAR(300),
        pdf_sha256 CHAR(64),
        audit_s3_key VARCHAR(300),
        signed_at TIMESTAMPTZ,
        paper_signed_at DATE,
        paper_registered_by VARCHAR(120),
        -- Respostas da anamnese por chave (PRD 038); NULL nas linhas da
        -- versão 2026-11, que era só o termo.
        answers JSONB,
        revoked_at TIMESTAMPTZ,
        revoked_by VARCHAR(120),
        created_at TIMESTAMPTZ DEFAULT NOW(),
        updated_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    # Um termo vigente (assinado ou em papel) por paciente, clínica e versão;
    # e um só "em andamento" (respondendo ou assinando) por vez, para dois
    # toques não abrirem dois envelopes.
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_consents_vigente
       ON scheduler.patient_consents (clinic_id, patient_id, term_version)
       WHERE status IN ('SIGNED', 'PAPER')""",
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_consents_em_andamento
       ON scheduler.patient_consents (clinic_id, patient_id)
       WHERE status IN ('FILLING', 'SIGNING')""",
    # PRD 038: a ficha de anamnese entra no mesmo documento.
    "ALTER TABLE scheduler.patient_consents ADD COLUMN IF NOT EXISTS answers JSONB",
    "ALTER TABLE scheduler.patient_consents ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ",
    "ALTER TABLE scheduler.patient_consents ADD COLUMN IF NOT EXISTS revoked_by VARCHAR(120)",
    """DO $$ BEGIN
        ALTER TABLE scheduler.patient_consents DROP CONSTRAINT IF EXISTS patient_consents_status_check;
        ALTER TABLE scheduler.patient_consents ADD CONSTRAINT patient_consents_status_check
            CHECK (status IN ('FILLING', 'SIGNING', 'SIGNED', 'CANCELLED', 'EXPIRED', 'PAPER', 'REVOKED'));
    END $$""",
    "DROP INDEX IF EXISTS scheduler.uq_patient_consents_assinando",
    """CREATE INDEX IF NOT EXISTS idx_patient_consents_provider_doc
       ON scheduler.patient_consents (provider_document_id)""",

    # A ClickSign entrega webhook "pelo menos uma vez".
    """CREATE TABLE IF NOT EXISTS scheduler.consent_webhook_events (
        event_id VARCHAR(120) PRIMARY KEY,
        provider VARCHAR(20) NOT NULL,
        event VARCHAR(60) NOT NULL,
        provider_document_id VARCHAR(80),
        payload JSONB,
        received_at TIMESTAMPTZ DEFAULT NOW()
    )""",

    # PRD 039: o bot calado para UM contato, sem prazo. Nada e apagado -
    # silenciar, reativar e silenciar de novo deixa tres linhas, e a auditoria
    # (quem, quando, por que) e metade do motivo da tabela existir.
    """CREATE TABLE IF NOT EXISTS scheduler.contatos_silenciados (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        phone VARCHAR(20) NOT NULL,
        motivo TEXT NOT NULL,
        silenciado_por VARCHAR(120) NOT NULL,
        silenciado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        reativado_por VARCHAR(120),
        reativado_em TIMESTAMPTZ
    )""",
    # Um silencio VIVO por contato; os reativados nao contam. Mesmo padrao do
    # uq_patient_consents_em_andamento (PRD 036).
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_contatos_silenciados_ativo
       ON scheduler.contatos_silenciados (clinic_id, phone)
       WHERE reativado_em IS NULL""",
    # A lista do painel pergunta "quais numeros estao mudos nesta clinica?" a
    # cada carregamento.
    """CREATE INDEX IF NOT EXISTS idx_contatos_silenciados_clinica
       ON scheduler.contatos_silenciados (clinic_id)
       WHERE reativado_em IS NULL""",

    # -- PRD 057: CRM de leads ---------------------------------------------
    #
    # O estagio e um RETRATO noturno gravado no lead, recalculado pela Lambda
    # ClassificaLeads. Nao confundir com `conversation_status`, que a listagem
    # calcula na hora e diz QUEM conduz a conversa agora; o estagio diz EM QUE
    # PE a conversa esta. `ultima_mensagem_*` sao parte do mesmo retrato.
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS stage VARCHAR(32)",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS stage_reason VARCHAR(120)",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS stage_source VARCHAR(16)",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS stage_updated_at TIMESTAMPTZ",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS triagem_feita_em TIMESTAMPTZ",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS desfecho_tentado_em TIMESTAMPTZ",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS ultima_mensagem_em TIMESTAMPTZ",
    "ALTER TABLE scheduler.leads ADD COLUMN IF NOT EXISTS ultima_mensagem_de VARCHAR(4)",
    """DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_leads_stage') THEN
            ALTER TABLE scheduler.leads ADD CONSTRAINT chk_leads_stage CHECK (stage IS NULL OR stage IN (
                'SEM_CONVERSA','INICIADA_SEM_RESPOSTA','EM_ANDAMENTO','AGUARDANDO_NOS','SUMIU',
                'NAO_AGENDOU','CANCELOU','FALTOU','AGENDOU','NAO_E_LEAD'));
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_leads_stage_source') THEN
            ALTER TABLE scheduler.leads ADD CONSTRAINT chk_leads_stage_source CHECK (
                stage_source IS NULL OR stage_source IN ('REGRA','MODELO','MANUAL','HISTORICO'));
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_leads_ultima_mensagem_de') THEN
            ALTER TABLE scheduler.leads ADD CONSTRAINT chk_leads_ultima_mensagem_de CHECK (
                ultima_mensagem_de IS NULL OR ultima_mensagem_de IN ('LEAD','NOS'));
        END IF;
    END $$""",
    "CREATE INDEX IF NOT EXISTS idx_leads_clinic_stage ON scheduler.leads(clinic_id, stage)",
    "ALTER TABLE scheduler.clinics ADD COLUMN IF NOT EXISTS crm_dias_parado INTEGER NOT NULL DEFAULT 7",
    # Append-only. Nenhum endpoint le daqui nesta entrega: existe para que o
    # funil e a taxa de erro do classificador tenham historico desde o dia 1.
    """CREATE TABLE IF NOT EXISTS scheduler.lead_stage_events (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        lead_id UUID NOT NULL REFERENCES scheduler.leads(id),
        de VARCHAR(32),
        para VARCHAR(32) NOT NULL,
        fonte VARCHAR(16) NOT NULL,
        motivo VARCHAR(120),
        usuario_id UUID,
        criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_lead_stage_events_lead ON scheduler.lead_stage_events(lead_id, criado_em)",

    # -- PRD 071: disparo da agenda pelo sistema ----------------------------
    #
    # O disparo e um registro: quem foi escolhido, com que texto e datas, e o
    # que aconteceu com cada pessoa. Antes eram mensagens avulsas, e saber
    # "quem ficou de fora do disparo de 27/11" exigia cruzar dois bancos a mao.
    # Os contadores nao sao colunas: saem de COUNT(*) FILTER sobre os
    # destinatarios, para nunca divergirem.
    """CREATE TABLE IF NOT EXISTS scheduler.disparos (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
        criado_por VARCHAR(255),
        texto TEXT NOT NULL,
        datas TEXT[] NOT NULL DEFAULT '{}',
        bot_conduz BOOLEAN NOT NULL DEFAULT TRUE,
        criterios JSONB NOT NULL DEFAULT '{}',
        status VARCHAR(20) NOT NULL DEFAULT 'ENVIANDO'
            CHECK (status IN ('ENVIANDO', 'PAUSADO', 'CONCLUIDO', 'CANCELADO')),
        motivo_da_pausa TEXT,
        total INTEGER NOT NULL DEFAULT 0,
        criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        concluido_em TIMESTAMPTZ
    )""",
    "CREATE INDEX IF NOT EXISTS idx_disparos_clinica ON scheduler.disparos(clinic_id, criado_em DESC)",
    # ENVIANDO e o estado intermediario entre reivindicar e enviar: protege
    # duas rodadas sobrepostas de mandar para a mesma pessoa.
    """CREATE TABLE IF NOT EXISTS scheduler.disparo_destinatarios (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        disparo_id UUID NOT NULL REFERENCES scheduler.disparos(id) ON DELETE CASCADE,
        patient_id UUID NOT NULL REFERENCES scheduler.patients(id),
        phone VARCHAR(20) NOT NULL,
        nome VARCHAR(255),
        origem VARCHAR(10) NOT NULL DEFAULT 'filtro' CHECK (origem IN ('filtro', 'manual', 'selecao')),
        status VARCHAR(12) NOT NULL DEFAULT 'PENDENTE'
            CHECK (status IN ('PENDENTE', 'ENVIANDO', 'ENVIADO', 'FALHOU', 'PULADO')),
        motivo TEXT,
        message_id UUID,
        provider_message_id VARCHAR(100),
        reivindicado_em TIMESTAMPTZ,
        enviado_em TIMESTAMPTZ,
        entrega VARCHAR(16) CHECK (entrega IN ('ENTREGUE', 'LIDA', 'SEM_CONFIRMACAO')),
        entrega_em TIMESTAMPTZ,
        UNIQUE (disparo_id, patient_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_disparo_dest_status ON scheduler.disparo_destinatarios(disparo_id, status)",
]


# O protocolo e o mapa vivem em src/services/protocolo_laser.py, que e a fonte
# unica lida pelo app e conferida pelos testes. Semear a partir de la evita a
# copia que diverge em silencio - e numero de laser divergindo em silencio e
# exatamente o que nao pode acontecer.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from src.services.protocolo_laser import MAPA_DE_AREAS, PROTOCOLO  # noqa: E402


def _seed_do_protocolo():
    """Todas as linhas do protocolo, num INSERT. Idempotente e corretivo.

    ON CONFLICT DO UPDATE e nao DO NOTHING: se um valor for corrigido no
    modulo, rodar o setup tem de propagar a correcao. Valor de laser errado
    parado no banco e pior que qualquer duplicacao de escrita.
    """
    valores, params = [], []
    for pele, metodo, chave, nome, fluencia, energia, stacks, passadas, origem in PROTOCOLO:
        valores.append("(%s, %s, %s, %s, %s, %s, %s, %s, %s)")
        params += [pele, metodo, chave, nome, fluencia, energia, stacks, passadas, origem]
    sql = (
        "INSERT INTO scheduler.laser_protocol_parameters "
        "(skin_type, method, protocol_area_key, protocol_area_name, "
        " fluence_j, energy_kj, stacks, passes, source) VALUES "
        + ", ".join(valores) +
        " ON CONFLICT (skin_type, method, protocol_area_key) DO UPDATE SET"
        "   protocol_area_name = EXCLUDED.protocol_area_name,"
        "   fluence_j = EXCLUDED.fluence_j,"
        "   energy_kj = EXCLUDED.energy_kj,"
        "   stacks = EXCLUDED.stacks,"
        "   passes = EXCLUDED.passes,"
        "   source = EXCLUDED.source"
    )
    return sql, tuple(params)


def _seed_do_mapa():
    """Liga area do catalogo a chave do protocolo, por NOME EXATO.

    Casamento exato aqui e so aqui, porque e seed conferido contra o catalogo
    real por tests/unit/test_mapa_de_areas.py. Area renomeada no painel deixa
    de casar, e quem avisa e aquele teste - nao o silencio.

    A ordem e do codigo: ligacao que ja existe recebe a display_order atual.
    Sem isso, chave inserida no meio de uma composta (PRD 052) ficava no fim.
    """
    valores, params = [], []
    for nome, chaves in MAPA_DE_AREAS.items():
        for ordem, chave in enumerate(chaves):
            valores.append("(%s, %s, %s)")
            params += [nome, chave, ordem]
    sql = (
        "INSERT INTO scheduler.area_protocol_map (area_id, protocol_area_key, display_order) "
        "SELECT a.id, m.chave, m.ordem FROM (VALUES "
        + ", ".join(valores) +
        ") AS m(area_name, chave, ordem) "
        "JOIN scheduler.areas a ON a.name = m.area_name "
        "ON CONFLICT (area_id, protocol_area_key) DO UPDATE SET display_order = EXCLUDED.display_order"
    )
    return sql, tuple(params)


def main():
    print("RDS HOST = ", os.environ.get("RDS_HOST"))
    conn = psycopg2.connect(
        host=os.environ.get("RDS_HOST"),
        port=int(os.environ.get("RDS_PORT", "5432")),
        dbname=os.environ.get("RDS_DATABASE"),
        user=os.environ.get("RDS_USERNAME"),
        password=os.environ.get("RDS_PASSWORD"),
    )

    cursor = conn.cursor()

    for i, sql in enumerate(SQL_STATEMENTS):
        try:
            cursor.execute(sql)
            conn.commit()
            label = sql.strip().split('\n')[0][:80]
            print(f"[{i+1}/{len(SQL_STATEMENTS)}] OK: {label}")
        except Exception as e:
            conn.rollback()
            label = sql.strip().split('\n')[0][:80]
            print(f"[{i+1}/{len(SQL_STATEMENTS)}] ERRO: {label} -> {e}")

    # Seeds parametrizados, depois de as tabelas existirem.
    for rotulo, (sql, params) in (
        ("protocolo do laser", _seed_do_protocolo()),
        ("mapa de areas", _seed_do_mapa()),
    ):
        try:
            cursor.execute(sql, params)
            conn.commit()
            print("[seed] OK: " + rotulo + " (" + str(cursor.rowcount) + " linhas)")
        except Exception as e:
            conn.rollback()
            print("[seed] ERRO: " + rotulo + " -> " + str(e))

    cursor.close()
    conn.close()
    print("\nSetup concluído.")


if __name__ == "__main__":
    main()
