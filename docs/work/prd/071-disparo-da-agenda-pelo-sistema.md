# PRD - 071 Disparo da agenda pelo sistema: elegíveis, lotes e rastro

> Gerado na fase **Research**. Use como input para a fase Spec.

---

## 1. Objetivo

O lembrete de agenda aberta (o disparo mensal "AGENDA DE DEZEMBRO ABERTA")
deixa de depender de a recepção selecionar pessoas na lista de pacientes. O
sistema passa a saber quem está apto a receber, a recepção confere a lista e
o texto e aprova, e o próprio sistema envia em lotes pequenos, dentro do
horário da clínica, com um registro por pessoa que diz se recebeu, se foi
entregue e, quando não recebeu, por quê.

Critério de aptidão, pedido do André em 28/11: paciente cadastrada, sem sessão
futura e sem mensagem enviada pela clínica nos últimos 7 dias.

---

## 2. Contexto

### 2.1 O fluxo de hoje

O disparo é a ação "Enviar WhatsApp" da lista de pacientes:

1. A recepção combina filtros ("Próxima visita: sem", "Última mensagem"),
   marca pessoas página a página (a seleção sobrevive à troca de página, mas
   "selecionar tudo" só marca a página aberta, 25 a 100 por vez).
2. O modal monta o texto com as datas e manda **do navegador**, uma chamada
   `POST /send` por pessoa, em sequência e sem pausa entre elas.
3. Cada envio grava QUEUED e SENT no MessageEvents e atualiza
   `patients.last_message_at`.
4. O navegador consulta por 60 segundos quais mensagens foram entregues e
   mostra um resumo que se perde ao fechar o modal.

### 2.2 O que a revisão de 28/11 encontrou (só leitura)

**O filtro não expressa o critério.** "Última mensagem" oferece "últimos 7,
15, 30, 60 dias" e "nunca contatado". Não existe "sem mensagem nos últimos 7
dias", que é o critério do disparo. A recepção precisa selecionar quem não tem
sessão futura e tirar à mão quem recebeu há pouco.

**A lista muda enquanto se seleciona.** A listagem é por página com OFFSET
sobre `ORDER BY created_at DESC, id DESC`. Com um filtro de "última mensagem"
ligado, cada envio altera `last_message_at` e tira a pessoa do conjunto, e as
páginas seguintes deslocam. A consulta também é refeita quando a janela do
navegador recupera o foco (padrão do TanStack Query, sem `staleTime` nesta
tela). Resultado: pessoas somem da lista sem aviso. Em 27/11 (Essência):

| Situação | Quantidade |
|---|---|
| Cadastradas | 367 |
| Receberam | 297 |
| Não receberam, com sessão futura (correto) | 54 |
| Não receberam e estavam aptas (9 com sessão passada, 7 sem sessão) | 16 |
| Telefone inválido (14 dígitos) | 1 |
| Receberam sem confirmação de entrega | 14 |

As 16 pessoas aptas ficaram de fora em silêncio.

**O envio não tem ritmo nem trava.** 297 mensagens saíram em 17 minutos, cerca
de 17 por minuto, do navegador, sem intervalo e sem limite. O z-api é um
provedor não oficial e a linha é a mesma da recepção: um bloqueio derruba a
operação inteira. A fila de abordagem a leads (`OutboundProcessor`) já se
protege com 1 envio por clínica a cada 10 minutos; o disparo em lote não tem
nenhuma proteção. Fechar a aba no meio interrompe o envio e não fica registro
de quem faltou.

**O rastro perdia o vínculo com a paciente.** QUEUED e SENT eram gravados cada
um na chave do próprio instante; no mesmo segundo o SENT, sem metadata,
apagava o QUEUED e com ele `patient_id` e `template`. Foi o que fez a
conferência de 27/11 contar 174 quando eram 297. **Corrigido em 28/11
(PR do `MessageTracker`, mesma rodada deste PRD):** uma mensagem, uma linha,
metadata somado. Este PRD parte dessa correção.

**Não existe o "disparo" como coisa.** Há mensagens avulsas com um `template`
no metadata. Não há como perguntar ao sistema "quem ficou de fora do disparo
de 27/11" sem cruzar DynamoDB e Postgres à mão, como foi feito.

### 2.3 O que já existe e serve de base

- `porta_do_disparo.motivo_para_nao_iniciar` e a abertura da campanha na
  sessão (`session_store.abre_campanha`), hoje dentro do handler do `/send`.
- `business_hours` (`is_open`, `em_silencio`, `next_opening`).
- `lembrete_da_agenda` e `ReminderProcessor` (PRD 027): o padrão de "selecionar,
  enfileirar, entregar em cron, marcar no banco" que este PRD segue.
- `CampanhaDoBot` e `mensagemDoDisparo` no painel: a escolha das datas e o
  texto com `{nome}` e `{datas}`.
- Alarme por e-mail do PRD 068 (métrica EMF + SNS): o mesmo caminho avisa
  quando um disparo é pausado por falhas.

---

## 3. Escopo

### Dentro do escopo

**Elegibilidade no backend (fonte única).** Uma consulta SQL, em um módulo
`disparo_da_agenda.elegiveis(db, clinic_id, criterios)`, devolve quem recebe e
quem fica de fora com o motivo:

| Fica de fora | Motivo gravado |
|---|---|
| `deleted_at IS NOT NULL` | não entra na lista |
| telefone que não normaliza (não é `55` + 10/11 dígitos nem `+DDI`) | `telefone_invalido` |
| sessão `CONFIRMED` com `appointment_date >= hoje` | `com_sessao_futura` |
| `last_message_at >= agora - N dias` (N padrão 7, editável no disparo) | `mensagem_recente` |
| em `contatos_silenciados` sem `reativado_em` | `silenciado` |

Filtro opcional, desligado por padrão: "só quem já fez sessão" (tem
`appointment` passado não cancelado). O André separou esses dois grupos na
conferência de 27/11; a tela mostra os dois totais para ele decidir.

**O disparo como registro.** Duas tabelas novas no Postgres:

- `scheduler.disparos`: id, clinic_id, criado_por, texto (com `{nome}`),
  datas (TEXT[]), bot_conduz, criterios (JSONB), status (`AGENDADO`,
  `ENVIANDO`, `PAUSADO`, `CONCLUIDO`, `CANCELADO`), motivo_da_pausa, total,
  enviados, falhas, pulados, criado_em, iniciado_em, concluido_em.
- `scheduler.disparo_destinatarios`: disparo_id, patient_id, phone, nome,
  status (`PENDENTE`, `ENVIADO`, `FALHOU`, `PULADO`), motivo, message_id,
  provider_message_id, enviado_em, entrega (`ENTREGUE`, `LIDA`,
  `SEM_CONFIRMACAO`, NULL), entrega_em. UNIQUE (disparo_id, patient_id).

A lista de destinatários é congelada na criação. O que mudar depois (alguém
agendou) é decidido no momento do envio, por pessoa, e registrado como
`PULADO` com motivo.

**Envio em lotes pelo sistema.** Lambda `DisparoProcessor` em cron a cada 2
minutos:

1. Para cada disparo `ENVIANDO`, confere a janela de silêncio da clínica
   (`em_silencio`, decisão 4); dentro dela não envia e a tela mostra "retoma
   às HH:MM" (`fim_do_silencio`). O horário comercial não entra.
2. Reivindica até `LOTE_POR_RODADA` destinatários `PENDENTE` com um só
   `UPDATE ... WHERE status = 'PENDENTE' ... RETURNING` (atômico: duas rodadas
   sobrepostas nunca mandam para a mesma pessoa).
3. Para cada um, reconfere a elegibilidade (agendou nesse meio tempo, foi
   silenciada) e a porta do disparo: `bot_da_clinica_pausado` pausa o disparo
   inteiro; `atendimento_humano` e `cooldown` destravam depois do envio, como
   o `/send` faz hoje.
4. Envia com pausa aleatória de 4 a 8 segundos entre mensagens, grava
   `ENVIADO` com `provider_message_id`, atualiza `last_message_at`, abre a
   campanha na sessão (as mesmas rotinas do `/send`, extraídas para um
   serviço que os dois chamam).
5. Confere entregas dos `ENVIADO` de rodadas anteriores pelo GSI de status
   (a lógica de `delivery_status.py`); sem confirmação em 30 minutos vira
   `SEM_CONFIRMACAO`.
6. Trava de segurança: 3 falhas seguidas do provedor na mesma rodada pausam o
   disparo (`PAUSADO`, motivo) e publicam a métrica `DisparoPausado`, com
   alarme por e-mail no tópico SNS do PRD 068.
7. Sem `PENDENTE`, marca `CONCLUIDO`.

Ritmo (decisão 3): `LOTE_POR_RODADA = 25` a cada 2 minutos, com pausa de 2 a
4 segundos entre mensagens (25 mensagens em cerca de 75 s; o processador tem
300 s). São 750 por hora; a base da Essência (~300 aptas) sai em cerca de 25
minutos. Em 27/11 saíram 17 por minuto sem bloqueio, e 12,5 por minuto fica
abaixo disso. Nem o WhatsApp nem o z-api publicam o limite; o valor é uma
constante comentada, trocada num lugar só. A criação do disparo invoca o
processador na hora (como o botão de lembrete do PRD 027), para o primeiro
lote não esperar o cron.

**Painel.** Página "Disparos" no menu, ao lado de Pacientes:

- Lista dos disparos da clínica com status, progresso (enviados / total,
  falhas, pulados), início, previsão de término.
- "Novo disparo" (decisão 1): filtros editáveis (dias sem mensagem, padrão
  7; incluir quem tem sessão futura, padrão não; só quem já fez sessão,
  padrão não; última visita até, opcional), prévia recalculada a cada mudança
  com os totais (aptas, com sessão futura, mensagem recente, silenciadas,
  telefone inválido), lista das aptas com "remover" por pessoa e busca para
  acrescentar qualquer paciente ativa (silenciada e telefone inválido nunca
  entram); `CampanhaDoBot` (datas e "o bot conduz"); texto com `{nome}` e
  `{datas}` a partir de `batch_message_template`; botão "Agendar disparo".
- Detalhe do disparo: barra de progresso com atualização a cada 15 segundos,
  "Pausar", "Retomar", "Cancelar" (só os `PENDENTE` deixam de sair), tabela
  por pessoa com status, motivo e entrega, filtro "não receberam" e exportar
  CSV.
- A ação "Enviar WhatsApp" da seleção na lista de pacientes passa a criar um
  disparo com lista fixa (os selecionados), pelo mesmo motor. Nada mais sai
  do navegador em sequência.

**API.** Uma Lambda `Disparos` com as rotas `GET
clinics/{clinicId}/disparos/elegiveis`, `POST clinics/{clinicId}/disparos`,
`GET clinics/{clinicId}/disparos`, `GET clinics/{clinicId}/disparos/{id}` e
`PATCH clinics/{clinicId}/disparos/{id}` (pausar, retomar, cancelar).
Permissões: `pacientes.ler` para ver, `pacientes.escrever` para criar e
mudar.

### Fora do escopo

- Lembrete de sessão (PRD 027): continua como está.
- Disparo para leads do CRM (PRD 057): o modal de leads continua com o
  caminho atual; migrar para o motor novo é PRD próprio.
- Templates oficiais da Meta ou troca de provedor.
- Mensagens pelo celular da recepção: não atualizam `last_message_at` e não
  contam como "mensagem enviada" (ver decisão 2).
- Variação automática do texto entre destinatários (anti-spam): fica como
  ideia; o `{nome}` já diferencia cada mensagem.

---

## 4. Áreas / arquivos impactados

| Caminho | Tipo | Descrição |
|---|---|---|
| `scheduler/src/services/disparo_da_agenda.py` | criar | elegibilidade (SQL), criação do disparo, reivindicação do lote, envio de um destinatário |
| `scheduler/src/services/envio_com_campanha.py` | criar | o que o `/send` faz depois de enviar (last_message_at, destrava, abre campanha), extraído para o processador e o `/send` chamarem |
| `scheduler/src/functions/send/handler.py` | modificar | passa a chamar `envio_com_campanha` |
| `scheduler/src/functions/disparo/api.py` | criar | as cinco rotas |
| `scheduler/src/functions/disparo/processor.py` | criar | cron de 5 minutos e invocação pela criação |
| `scheduler/sls/functions/disparo/interface.yml` | criar | as duas Lambdas, IAM (RDS por SSM, MessageEvents, sessões, invoke do processador) |
| `scheduler/sls/resources/alarmes/disparo.yml` | criar | alarme `DisparoPausado` no tópico do PRD 068 |
| `scheduler/serverless.yml` | modificar | inclui os arquivos acima |
| `scheduler/src/scripts/setup_database.py` | modificar | tabelas `disparos` e `disparo_destinatarios` em `TABLES` e em `MIGRATIONS` (idempotentes) |
| `scheduler/tests/unit/test_disparo_da_agenda*.py` | criar | elegibilidade com banco falso, reivindicação sem duplicar, porta, pausa por falhas, horário, conferência de entrega |
| `scheduler/tests/unit/test_limite_de_recursos.py` | modificar | `LIMITE_DE_FUNCOES` remedido |
| `frontend/src/pages/disparos/*` | criar | página, modal de criação, detalhe, CSV |
| `frontend/src/services/disparos.service.ts`, `hooks/useDisparos.ts`, `types/` | criar | tipos e consultas |
| `frontend/src/pages/pacientes/PacientesPage.tsx`, `BatchMessageModal.tsx` | modificar | a seleção cria um disparo de lista fixa |
| `frontend/src/layouts/AppLayout.tsx` | modificar | item "Disparos" no menu |

---

## 5. Dependências e riscos

- **CloudFormation.** Prod está em 434 de 500 (medido em 28/11). Estimativa
  do PRD: Lambda da API com 5 rotas (cerca de 18 recursos), processador com
  cron (cerca de 5), alarme (1): prod vai a cerca de 458. Cabe, e o teste
  `test_limite_de_recursos` prende o número novo.
- **Bloqueio do número.** Mitigado por lote pequeno, pausa aleatória, só em
  horário comercial, pausa automática em falhas seguidas e alarme. O valor do
  lote é a decisão 3.
- **Duplicidade.** O `UPDATE ... RETURNING` atômico e a UNIQUE por
  (disparo, paciente) impedem duas mensagens para a mesma pessoa no mesmo
  disparo. Entre disparos diferentes vale o critério `mensagem_recente`.
- **`last_message_at` só conhece o painel.** Mensagens do bot, do lembrete e
  do celular não o atualizam. O critério "sem mensagem há 7 dias" significa
  "sem disparo nem mensagem manual pelo painel há 7 dias" (decisão 2).
- **Fora do horário comercial** (decisão 4): quem responde de noite cai no
  bot, se a campanha estiver ativa, ou espera a recepção. A janela de
  silêncio (22h59 às 4h59 por padrão) continua valendo.
- **Migration em prod** com duas tabelas novas: idempotente, sem tocar nas
  existentes.
- **Dev manda WhatsApp de verdade.** O teste de ponta a ponta em dev usa só o
  número do André como destinatário (disparo de lista fixa com uma pessoa).

---

## 6. Critérios de aceite

- [ ] `GET .../disparos/elegiveis` da Essência em prod (leitura) devolve as
      aptas e os excluídos por motivo, e a soma bate com o total de
      cadastradas ativas.
- [ ] Criar um disparo congela a lista; quem agenda depois sai como `PULADO`
      com motivo `agendou`, e isso aparece na tela.
- [ ] Duas execuções simultâneas do processador não enviam duas vezes para a
      mesma pessoa (teste com banco falso que simula a corrida).
- [ ] Nenhum envio dentro da janela de silêncio; a tela diz quando retoma.
- [ ] Mudar um filtro na prévia recalcula totais e lista; acrescentar uma
      pessoa pela busca a põe na lista com motivo `manual`.
- [ ] Três falhas seguidas do provedor pausam o disparo e chega o e-mail.
- [ ] Ao fim, "não receberam" lista cada pessoa com o motivo, e o CSV sai com
      nome, telefone, status, motivo e entrega.
- [ ] A seleção na lista de pacientes cria um disparo de lista fixa e nada
      mais sai do navegador em sequência.
- [ ] pytest, vitest e lint verdes; migration aplicada em dev; disparo de
      lista fixa com o número do André em dev, com entrega confirmada.

---

## 7. Decisões (respondidas pelo André em 28/11/2026)

| # | Pergunta | Decisão |
|---|---|---|
| 1 | Prévia editável ou só conferência? | **Editável**, inclusive os filtros: a recepção muda dias sem mensagem, inclui ou não quem tem sessão futura, "só quem já fez sessão", "última visita até"; remove pessoas e acrescenta pela busca. Silenciada e telefone inválido nunca entram. |
| 2 | O que conta como "mensagem enviada"? | `last_message_at`, atualizado pelo disparo e pelo `/send` manual. Bot, lembrete e celular não contam. |
| 3 | Ritmo | **25 a cada 2 minutos** (750 por hora), pausa de 2 a 4 s entre mensagens, processador com 300 s. |
| 4 | Horário | **Qualquer hora fora da janela de silêncio.** O horário comercial não limita o disparo. |
| 5 | Seleção manual na lista de pacientes | Vira disparo de lista fixa pelo mesmo motor. Nada sai do navegador em sequência. |
| 6 | Nobre | **Ligada desde o início.** O motor serve às duas clínicas. |

---

## 8. Referências

- PRD 027 (lembrete de sessão: seleção, fila e entrega em cron).
- PRD 039 (silêncio por contato), PRD 057 (CRM, destinatários do modal).
- PRD 068 (métrica EMF e alarme por e-mail).
- `scheduler/src/functions/outbound/processor.py` (limite por clínica como
  proteção da linha).
- `scheduler/src/scripts/audit_batch_coverage.py` (a conferência manual que
  este PRD torna desnecessária).
- Conferência de 27/11/2026 (Essência), feita em 28/11, só leitura.

---

## Status (preencher após conclusão)

- [x] Pendente
- [x] Spec gerada: `spec/071-disparo-da-agenda-pelo-sistema.md`
- [x] Implementado em: 2026-11-28, em DEV (scheduler layer 235, migration aplicada; disparo de lista fixa com o cadastro do André saiu em menos de 10 s e fechou CONCLUIDO). Prod: 2026-11-29, layer 188, migration aplicada, stack em 452/500; processador rodando a cada 2 min sem disparo aberto; prévia da Essência 13 aptas de 367 (296 com mensagem recente, 54 com sessão futura, 2 silenciadas, 2 telefone inválido), Nobre 23 de 23. Painel sobe pela Vercel no merge do PR #293.
- [x] Registrado em `TASKS_LOG.md`
