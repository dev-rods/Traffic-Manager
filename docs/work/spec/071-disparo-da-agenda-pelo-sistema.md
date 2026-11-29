# Spec - 071 Disparo da agenda pelo sistema: elegíveis, lotes e rastro

> Gerado na fase **Spec**. Use como input para a fase Code (implementação).

- **PRD de origem:** `prd/071-disparo-da-agenda-pelo-sistema.md` (decisões da seção 7 já aplicadas)

---

## 1. Resumo

O disparo passa a ser um registro no Postgres (`disparos` e
`disparo_destinatarios`), criado pelo painel a partir de uma prévia editável
que o backend calcula, e entregue por uma Lambda em cron de 2 minutos, 25
mensagens por rodada com pausa de 2 a 4 s, fora da janela de silêncio da
clínica. O que o `/send` faz depois de enviar (last_message_at, destrava,
campanha) sai do handler para um serviço que o processador também chama.

---

## 2. Banco (`setup_database.py`, em `TABLES` e em `MIGRATIONS`, idempotente)

```sql
CREATE TABLE IF NOT EXISTS scheduler.disparos (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    clinic_id VARCHAR(100) NOT NULL REFERENCES scheduler.clinics(clinic_id),
    criado_por VARCHAR(255),                 -- Identidade.nome ou 'chave mestra'
    texto TEXT NOT NULL,                     -- com {nome}; {datas} já aplicado
    datas TEXT[] NOT NULL DEFAULT '{}',      -- datas da campanha do bot
    bot_conduz BOOLEAN NOT NULL DEFAULT TRUE,
    criterios JSONB NOT NULL DEFAULT '{}',   -- os filtros da prévia, para auditoria
    status VARCHAR(20) NOT NULL DEFAULT 'ENVIANDO'
        CHECK (status IN ('ENVIANDO','PAUSADO','CONCLUIDO','CANCELADO')),
    motivo_da_pausa TEXT,
    total INTEGER NOT NULL DEFAULT 0,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    concluido_em TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_disparos_clinica ON scheduler.disparos(clinic_id, criado_em DESC);

CREATE TABLE IF NOT EXISTS scheduler.disparo_destinatarios (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    disparo_id UUID NOT NULL REFERENCES scheduler.disparos(id) ON DELETE CASCADE,
    patient_id UUID NOT NULL REFERENCES scheduler.patients(id),
    phone VARCHAR(20) NOT NULL,
    nome VARCHAR(255),
    origem VARCHAR(10) NOT NULL DEFAULT 'filtro' CHECK (origem IN ('filtro','manual','selecao')),
    status VARCHAR(12) NOT NULL DEFAULT 'PENDENTE'
        CHECK (status IN ('PENDENTE','ENVIANDO','ENVIADO','FALHOU','PULADO')),
    motivo TEXT,
    message_id UUID,
    provider_message_id VARCHAR(100),
    enviado_em TIMESTAMPTZ,
    entrega VARCHAR(16) CHECK (entrega IN ('ENTREGUE','LIDA','SEM_CONFIRMACAO')),
    entrega_em TIMESTAMPTZ,
    UNIQUE (disparo_id, patient_id)
);
CREATE INDEX IF NOT EXISTS idx_disparo_dest_pendentes
    ON scheduler.disparo_destinatarios(disparo_id, status);
```

Os contadores (enviados, falhas, pulados) não são colunas: são `COUNT(*)
FILTER` sobre os destinatários, para nunca divergirem. `AGENDADO` do PRD saiu:
o disparo nasce `ENVIANDO` porque a criação já acorda o processador.

---

## 3. Backend

### 3.1 `src/services/envio_com_campanha.py` (criar)

Extraído do `/send`, sem mudar comportamento:

```python
def depois_do_envio(db, tabela_sessoes, clinic, phone, sessao, destrava, campanha_pedida) -> Optional[dict]:
    """last_message_at, destrava (atendimento_humano/cooldown) e abre a campanha.
    Devolve a campanha aberta ou None. Nunca levanta: loga e segue, como hoje."""
```

`send/handler.py` passa a chamar essa função no lugar do bloco entre "Update
last_message_at" e `campanha_aberta`. Os testes `test_send_abre_campanha.py`
continuam verdes sem mudança (o mock de `abre_campanha` passa a ser no módulo
novo; ajustar o patch).

### 3.2 `src/services/disparo_da_agenda.py` (criar)

```python
LOTE_POR_RODADA = 25          # decisão 3; 2 min de cron, 2 a 4 s de pausa
PAUSA_ENTRE_MENSAGENS = (2, 4)
FALHAS_SEGUIDAS_PARA_PAUSAR = 3
PRAZO_DA_ENTREGA_MIN = 30

@dataclass
class Criterios:
    dias_sem_mensagem: int = 7
    incluir_com_sessao_futura: bool = False
    so_quem_ja_fez_sessao: bool = False
    ultima_visita_ate: Optional[str] = None   # YYYY-MM-DD

def previa(db, clinic_id, criterios) -> dict
```

`previa` roda UMA consulta sobre `patients p` (ativas) com `LEFT JOIN
LATERAL` para `proxima` (MIN appointment_date >= HOJE_SQL, CONFIRMED),
`ultima` (MAX appointment_date < hoje, status != CANCELLED), `silenciada`
(EXISTS em `contatos_silenciados` sem `reativado_em`) e classifica em Python
com `phone.normalize_phone` para o telefone:

| Motivo | Regra | Entra na lista quando |
|---|---|---|
| `telefone_invalido` | `normalize_phone` falha ou não tem 12/13 dígitos com 55, nem `+` | nunca |
| `silenciado` | silenciada | nunca |
| `com_sessao_futura` | `proxima` não nula | `incluir_com_sessao_futura` |
| `mensagem_recente` | `last_message_at >= NOW() - dias` | nunca (mudar os dias é a forma de incluir) |
| `sem_sessao` | `ultima` nula | não, se `so_quem_ja_fez_sessao` |
| `visita_recente` | `ultima > ultima_visita_ate` | não, se o filtro estiver preenchido |

Devolve `{"aptas": [...], "excluidas": {"motivo": [...]}, "totais": {...}}`,
cada pessoa com `id, name, phone, ultima, proxima`.

```python
def cria(db, clinic_id, identidade, texto, datas, bot_conduz, criterios, destinatarios) -> dict
```
`destinatarios` é a lista final que a tela mandou (`{patient_id, origem}`),
revalidada no servidor: silenciada e telefone inválido são recusados com 400
mesmo que a tela os tenha mandado. Grava o disparo e os destinatários numa
transação (`execute_write` com `BEGIN ... COMMIT` ou as duas escritas em
sequência com `ON CONFLICT DO NOTHING` na segunda) e acorda o processador.

```python
def reivindica_lote(db, disparo_id, n) -> list
```
```sql
UPDATE scheduler.disparo_destinatarios SET status = 'ENVIANDO'
 WHERE id IN (SELECT id FROM scheduler.disparo_destinatarios
               WHERE disparo_id = %s AND status = 'PENDENTE'
               ORDER BY nome LIMIT %s FOR UPDATE SKIP LOCKED)
RETURNING *
```
`ENVIANDO` é o estado intermediário que protege de duas rodadas sobrepostas.
Um destinatário `ENVIANDO` com mais de 10 minutos é devolvido a `PENDENTE`
no começo de cada rodada (a Lambda morreu no meio).

```python
def envia_um(dest, disparo, clinic, deps, agora) -> str   # "enviado" | "pulado" | "falhou"
```
1. Reconfere: agendou (`proxima` não nula e `incluir_com_sessao_futura`
   falso) vira `PULADO/agendou`; silenciada vira `PULADO/silenciado`.
2. `motivo_para_nao_iniciar(clinic, sessao, agora)`: `bot_da_clinica_pausado`
   devolve o destinatário a `PENDENTE` e pausa o disparo (`motivo_da_pausa`);
   `janela_de_silencio` não acontece aqui (a rodada já conferiu); humano e
   cooldown destravam depois.
3. Texto: `disparo.texto` com `{nome}` trocado pelo primeiro nome (a mesma
   regra do modal: `name.split(" ")[0]` ou "Ola").
4. `tracker.track_outbound` QUEUED com `metadata={"disparo_id", "patient_id",
   "template": "disparo"}`; `provider.send_text`; SENT ou FAILED (o tracker
   corrigido em 28/11 grava uma linha só).
5. Sucesso: `ENVIADO`, `message_id`, `provider_message_id`, `enviado_em`;
   `envio_com_campanha.depois_do_envio` com a campanha de `disparo.datas`
   quando `bot_conduz`. Falha: `FALHOU` com o erro em `motivo`.

```python
def confere_entregas(db, tabela_eventos, clinic_id, disparo_id, agora) -> None
```
Para os `ENVIADO` sem `entrega` com `enviado_em` entre 1 e 30 minutos atrás,
a consulta do GSI `clinicId-statusTimestamp-index` por status entregue
(`RECEIVED`, `READ`, `READ_BY_ME`, `PLAYED`), a mesma de
`message/delivery_status.py`, extraída para uma função que os dois usam.
`READ`/`READ_BY_ME`/`PLAYED` gravam `LIDA`; `RECEIVED` grava `ENTREGUE`;
passados 30 minutos sem nada, `SEM_CONFIRMACAO`.

```python
def fecha_se_acabou(db, disparo_id) -> None   # sem PENDENTE nem ENVIANDO: CONCLUIDO
```

### 3.3 `src/functions/disparo/processor.py` (criar)

Cron `rate(2 minutes)`, `timeout: 300`, também invocado pela criação
(`InvocationType="Event"`, como `lembretes_do_dia._acorda_processador`).

Por rodada: devolve `ENVIANDO` velhos a `PENDENTE`; para cada clínica com
disparo `ENVIANDO`: se `em_silencio(clinic, agora)`, só `confere_entregas`;
senão `reivindica_lote(LOTE_POR_RODADA)` **por clínica** (dois disparos da
mesma clínica dividem o lote, o limite é da linha), `envia_um` com
`time.sleep(random.uniform(*PAUSA_ENTRE_MENSAGENS))` entre eles, contando
falhas seguidas do provedor; na terceira, pausa o disparo, publica a métrica
EMF `DisparoPausado` (namespace `ClinicScheduler/Disparo`, dimensão `Stage`,
o mesmo `_metrica` do `anthropic_service`, movido para `src/services/metrica.py`)
e para a rodada. Ao fim, `confere_entregas` e `fecha_se_acabou`. Log
`[DisparoProcessor] {clinic} disparo={id} enviados=.. pulados=.. falhas=..`.

### 3.4 `src/functions/disparo/api.py` (criar), uma Lambda `Disparos`

| Rota | Permissão | Faz |
|---|---|---|
| `GET clinics/{clinicId}/disparos/elegiveis?dias=7&com_sessao_futura=0&so_com_sessao=0&ultima_visita_ate=` | `pacientes.ler` | `previa` |
| `GET clinics/{clinicId}/disparos/buscar?q=` | `pacientes.ler` | até 10 pacientes ativas por nome ou telefone, com os motivos de exclusão que tiverem (para a busca da prévia) |
| `POST clinics/{clinicId}/disparos` | `pacientes.escrever` | `cria`; body `{texto, datas, botConduz, criterios, destinatarios:[{patientId, origem}]}`; 400 se vazio, sem texto, ou com silenciada/telefone inválido |
| `GET clinics/{clinicId}/disparos` | `pacientes.ler` | lista com contadores e `retoma_em` (fim do silêncio) quando em silêncio |
| `GET clinics/{clinicId}/disparos/{id}` | `pacientes.ler` | cabeçalho, contadores e destinatários (status, motivo, entrega); `?formato=csv` devolve `text/csv` (nome, telefone, status, motivo, entrega) |
| `PATCH clinics/{clinicId}/disparos/{id}` | `pacientes.escrever` | `{acao: "pausar" | "retomar" | "cancelar"}`; cancelar marca os `PENDENTE` como `PULADO/cancelado`; retomar acorda o processador |

O roteamento interno é por `event["httpMethod"]` e `event["resource"]`, como
outras Lambdas com várias rotas do projeto (`attendant/handler.py`).
`para_o_staff` não se aplica (não há preço).

### 3.5 `sls/functions/disparo/interface.yml` (criar) e `serverless.yml`

- `Disparos`: `timeout: 30`, 6 eventos http, IAM: `lambda:InvokeFunction` no
  processador, logs. RDS vem por env, sem IAM.
- `DisparoProcessor`: `timeout: 300`, `memorySize: 512`, `schedule:
  rate(2 minutes)`, IAM: `message-events` (PutItem, Query e o índice),
  `conversation-sessions` (GetItem, PutItem, UpdateItem), logs.
- `serverless.yml`: inclui o arquivo, env
  `DISPARO_PROCESSOR_FUNCTION_NAME: ${self:service}-${self:custom.stage}-DisparoProcessor`,
  e `sls/resources/alarmes/disparo.yml`.
- `sls/resources/alarmes/disparo.yml`: `DisparoPausadoAlarm` sobre
  `ClinicScheduler/Disparo` / `DisparoPausado`, `Sum >= 1` em 300 s,
  `notBreaching`, ação no tópico `AlertaAnthropicTopic` (`Ref`), descrição:
  "Um disparo de agenda foi pausado por falhas seguidas do z-api. Abra
  Disparos no painel: se o WhatsApp da clínica caiu, reconecte e retome; se
  foi o número bloqueado, não retome."
- Recursos novos: Lambda da API (função, role, log group, 6 métodos, 4
  recursos de caminho, 6 permissões: ~20), processador (função, role, log
  group, regra, permissão: 5), alarme (1). Prod 434 → ~460.
  `test_limite_de_recursos.LIMITE_DE_FUNCOES` remedido depois do deploy de
  dev.

### 3.6 Testes (`tests/unit/`)

| Arquivo | Prova |
|---|---|
| `test_disparo_previa.py` | banco falso com 8 pacientes cobrindo cada motivo; cada filtro muda a lista e os totais; soma de aptas + excluídas = ativas |
| `test_disparo_cria.py` | grava disparo e destinatários; recusa silenciada e telefone inválido com 400; acorda o processador; `origem` gravada |
| `test_disparo_processor.py` | `envia_um` para cada desfecho (enviado com campanha aberta, pulado por agendou, pulado por silenciado, falhou, bot pausado pausa o disparo e devolve a `PENDENTE`); rodada em silêncio só confere entregas; 3 falhas seguidas pausam e emitem a métrica; `sleep` dublado e chamado entre mensagens com valor no intervalo; `ENVIANDO` velho volta a `PENDENTE`; `fecha_se_acabou` |
| `test_disparo_reivindica.py` | duas reivindicações sobre o mesmo conjunto não devolvem o mesmo id (banco falso que honra `status = 'PENDENTE'` no UPDATE) |
| `test_disparo_entregas.py` | GSI falso: RECEIVED vira ENTREGUE, READ vira LIDA, 31 minutos sem nada vira SEM_CONFIRMACAO; a mesma função continua servindo `delivery_status` |
| `test_send_abre_campanha.py` | ajustar o patch de `abre_campanha` para `envio_com_campanha` |
| `test_limite_de_recursos.py` | número novo |

Nenhum nome ou telefone real: `11999990000`, `11987654321`, nomes inventados.

---

## 4. Painel (`frontend/`)

### 4.1 Tipos e serviço

`types/disparo.ts`: `Disparo`, `DestinatarioDoDisparo`, `PreviaDoDisparo`,
`CriteriosDoDisparo`. `services/disparos.service.ts`: `previa`, `buscar`,
`criar`, `listar`, `detalhe`, `csv` (blob), `acao`. `hooks/useDisparos.ts`:
`usePreviaDoDisparo(criterios)` (`keepPreviousData`), `useDisparos()`
(`refetchInterval: 15_000` enquanto algum `ENVIANDO`), `useDisparo(id)`
(idem), mutações `useCriarDisparo`, `useAcaoDoDisparo`, invalidando
`['disparos']`.

### 4.2 Páginas e rotas

- `router.tsx`: `disparos` → `DisparosPage`; `disparos/:disparoId` →
  `DisparoPage`. `lib/permissoes.ts`: `/disparos` segue a regra de
  `/pacientes` (`see_patient_list`). `AppLayout.tsx`: item "Disparos" no
  grupo WhatsApp, abaixo de "Bot".
- `pages/disparos/DisparosPage.tsx`: lista (status com selo, enviados/total,
  falhas, pulados, criado em, "retoma às HH:MM" quando em silêncio), botão
  "Novo disparo". Quatro estados.
- `pages/disparos/components/NovoDisparoModal.tsx`: três blocos.
  1. **Quem recebe:** filtros (número "dias sem mensagem", três caixas
     "incluir quem tem sessão futura", "só quem já fez sessão", campo
     "última visita até"); totais em chips (aptas, com sessão futura,
     mensagem recente, silenciadas, telefone inválido); lista das aptas com
     "remover"; busca "Acrescentar paciente" (`buscar`), que mostra o motivo
     de exclusão e só habilita quem pode entrar. Removidas e acrescentadas
     são estado local; o POST manda a lista final com `origem`.
  2. **Bot:** `CampanhaDoBot` como hoje.
  3. **Mensagem:** `mensagemDoDisparo(clinic.batch_message_template, datas)`
     editável, prévia com o primeiro nome da primeira apta.
  Botão "Agendar disparo para N pessoas"; ao criar, navega para o detalhe.
- `pages/disparos/DisparoPage.tsx`: cabeçalho (status, texto, datas,
  criado por, criado em), barra de progresso, ações "Pausar" / "Retomar" /
  "Cancelar" com `Confirmacao` inline (PRD 053), tabela por pessoa (nome,
  telefone formatado, status, motivo legível, entrega) com filtro "Todos /
  Não receberam / Sem confirmação", botão "Exportar CSV".
- Motivos legíveis em `lib/motivosDoDisparo.ts` (fonte única, com o mapa
  `MOTIVOS` de `useMessages.ts` reaproveitado para os da porta).

### 4.3 Seleção na lista de pacientes (decisão 5)

`PacientesPage`: "Enviar WhatsApp" dos selecionados abre
`NovoDisparoModal` em modo "lista fixa" (sem bloco de filtros; a lista são os
selecionados, `origem: "selecao"`; silenciadas aparecem desabilitadas com o
motivo). `BatchMessageModal` e `useSendBatchMessages` ficam só para o CRM de
leads (PRD 057) e ganham um comentário dizendo isso. `CampanhaDoBot` e
`mensagemDoDisparo` são compartilhados.

### 4.4 Testes (vitest)

`NovoDisparoModal.test.tsx` (filtros refazem a prévia; remover e acrescentar
mudam a lista enviada; silenciada não entra; modo lista fixa), `DisparoPage.test.tsx`
(progresso, filtro "não receberam", ações com confirmação), `permissoes.test.ts`
(`/disparos` segue `/pacientes`), `motivosDoDisparo.test.ts`.

---

## 5. Ordem de implementação

1. Migration + `envio_com_campanha` + ajuste do `/send` (sem mudança de
   comportamento; pytest verde).
2. `disparo_da_agenda` (previa, cria, reivindica, envia_um, entregas) com os
   testes.
3. Processador, API, `interface.yml`, alarme, `metrica.py`.
4. Deploy dev; migration em dev; `LIMITE_DE_FUNCOES`; curl das seis rotas
   (prévia da clínica de dev, criar disparo de lista fixa com o número do
   André, acompanhar, CSV, pausar/retomar/cancelar).
5. Painel: tipos, serviço, hooks, páginas, seleção em lista fixa, testes,
   lint, build; preview da Vercel apontando para dev.
6. PR; depois, com autorização, prod: migration, deploy do scheduler, painel
   pela Vercel; prévia da Essência em prod só leitura e comparação com a
   conferência de 27/11.

---

## 6. Verificação em dev (ponta a ponta, só com o número do André)

1. `GET .../disparos/elegiveis` com os padrões: totais fecham com as ativas.
2. Criar disparo de lista fixa com uma pessoa (o André) e `botConduz` ligado.
3. Em até 2 minutos: mensagem recebida; `GET .../disparos/{id}` mostra
   `ENVIADO`, depois `ENTREGUE`/`LIDA`; sessão com campanha aberta; o bot
   responde à resposta do André.
4. Criar um segundo disparo e pausar antes da rodada: nada sai; retomar: sai.
5. Dentro da janela de silêncio (ou com `janela_de_silencio` da clínica de
   dev estendida para o momento): `retoma_em` aparece e nada sai.
6. CSV baixa com as colunas combinadas.
