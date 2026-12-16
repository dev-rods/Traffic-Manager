# PRD - 073 Código de assinatura por e-mail para celular de fora do Brasil

> Gerado na fase **Research**. Use como input para a fase Spec.

---

## 1. Objetivo

Quem assina o termo de consentimento com celular de fora do Brasil recebe o
código da ClickSign por e-mail, não pelo WhatsApp. A escolha é automática, a
partir do número de quem assina (paciente ou responsável), e a tela do
check-in diz onde o código vai chegar. Celular brasileiro segue exatamente
como hoje.

---

## 2. Contexto

Desde o PRD 036 o termo exige duas evidências na ClickSign: código pelo
WhatsApp (`whatsapp`) e assinatura desenhada (`handwritten`). O PRD 067
abriu todos os campos de celular para números estrangeiros, e o lembrete
registrado em 27/11 era conferir se a ClickSign entregava o código a esses
números. Resposta do suporte deles (15/12/2026): não entregam código a
número internacional, nem por WhatsApp nem por SMS; entregam por e-mail.

Hoje o provedor manda `phone_number` com o número estrangeiro cru (só tira o
55 de brasileiro) e pede `whatsapp`: a paciente chega ao widget e o código
nunca vem. O e-mail já é obrigatório na tela de dados e já vai no signatário
desde o 036, então a mudança é escolher a evidência certa por pessoa.

Restrição que molda a solução: evidências na ClickSign são cumulativas. Pedir
`whatsapp` e `email` no mesmo envelope obriga a digitar dois códigos. Não há
"um ou outro", e a API v3 não tem evidência `api` (lista conferida em
15/12/2026: email, sms, whatsapp, pix, icp_brasil, handwritten, selfie,
official_document, address_proof, liveness, facial_biometrics,
identity_biometrics, auto_signature, presential, embedded_signature,
biometric, documentscopy, registro_civil). Portanto: um canal por signatário,
escolhido pelo número.

Sondado no sandbox em 15/12/2026 (envelope `7b96ea6e`, dados fictícios):
signatário sem `phone_number` é aceito (volta `null`), requisitos `email` +
`handwritten` são aceitos, o envelope ativa e o widget embedded renderiza
com "Assinar".

---

## 3. Escopo

### Dentro do escopo
- Regra única `canal_do_codigo(telefone)`: brasileiro (55 + DDD + número
  válido) = `whatsapp`; qualquer outro = `email`. Vive em
  `signature_provider.py`, ao lado do vocabulário do termo, e é a mesma
  função que o provedor e o serviço usam.
- Provedor ClickSign: evidência conforme o canal; `phone_number` só vai
  quando o canal é `whatsapp`. `handwritten` continua nos dois casos.
- Resposta do termo para a tela (`_para_tela`) ganha `codeChannel`
  (`whatsapp` | `email`), derivado do `signer_phone` gravado.
- Check-in (iPad e link de documentos): a tela de dados avisa, abaixo do
  e-mail, que o código de assinatura chega nele quando o celular de quem
  assina é de fora; a tela de assinar fala em e-mail ou WhatsApp conforme o
  `codeChannel`. Responsável de menor segue a regra pelo próprio celular.
- Testes unitários do provedor e do serviço; testes das telas do check-in.
- Registro em `tests/integration/036-termo-de-consentimento.md`.

### Fora do escopo
- Fallback "não recebi, mandar por e-mail" para brasileira (exige envelope
  novo, tela e rota). Fica para quando houver caso real.
- Mudar o OTP de entrada do check-in (é nosso, pela z-api, já aceita
  qualquer DDI).
- Painel administrativo e bot.

---

## 4. Áreas / arquivos impactados

| Caminho | Tipo | Descrição |
|---------|------|-----------|
| `scheduler/src/providers/signature_provider.py` | modificar | `WHATSAPP`, `EMAIL`, `canal_do_codigo()` |
| `scheduler/src/providers/clicksign_provider.py` | modificar | evidência pelo canal; `phone_number` só no `whatsapp` |
| `scheduler/src/services/consentimento.py` | modificar | `codeChannel` em `_para_tela` |
| `scheduler/tests/unit/test_clicksign_provider.py` | modificar | casos brasileiro x estrangeiro |
| `scheduler/tests/unit/test_consentimento.py` | modificar | `codeChannel` na resposta |
| `checkin/src/types/index.ts` | modificar | `Consent.codeChannel` |
| `checkin/src/steps/ConsentDataStep.tsx` | modificar | dica do e-mail e do celular pelo país |
| `checkin/src/steps/ConsentSignStep.tsx` | modificar | textos pelo canal |
| `checkin/src/pages/CheckinPage.test.tsx`, `DocumentosPage.test.tsx` | modificar | casos com `codeChannel: 'email'` |
| `scheduler/tests/integration/036-termo-de-consentimento.md` | modificar | achados da sonda e caso novo |

---

## 5. Dependências e riscos

- **Dependências:** ClickSign API v3 (sandbox em dev, produção em prod);
  nenhuma variável nova, nenhuma migration.
- **Riscos:** e-mail da ClickSign cair em spam ou demorar: a tela manda
  conferir a caixa de entrada e o spam. Pessoa com celular estrangeiro e
  e-mail errado não assina: o e-mail já é validado no formato e a dica pede
  para conferir. Fora disso, brasileiro não muda em nada.

---

## 6. Critérios de aceite

- [ ] Signatário brasileiro: payload à ClickSign idêntico ao de hoje
      (`phone_number` sem 55, `whatsapp` + `handwritten`).
- [ ] Signatário com DDI estrangeiro: sem `phone_number`, `email` +
      `handwritten`; `codeChannel = "email"` na resposta do termo.
- [ ] Menor com responsável estrangeiro: canal pelo celular do responsável.
- [ ] Tela de dados: com celular de fora, o e-mail mostra "O código de
      assinatura chega neste e-mail"; o celular do responsável estrangeiro
      não promete WhatsApp.
- [ ] Tela de assinar: texto fala do canal certo nos modos iPad e remoto.
- [ ] Sandbox: termo criado pelo fluxo real com número estrangeiro fictício,
      widget abre e pede código por e-mail.
- [ ] `pytest` do scheduler e `npm run build && npm run test` do checkin
      verdes antes do commit.

---

## 7. Referências

- PRD 036 (`docs/work/prd/036-termo-de-consentimento.md`), decisão 2.
- PRD 067 (seletor de país em todos os campos de celular).
- `scheduler/tests/integration/036-termo-de-consentimento.md` (achados do sandbox).
- ClickSign, "Criar requisito" (lista de `auth`).

---

## Status (preencher após conclusão)

- 15/12/2026: PRD e Spec escritos; sonda no sandbox aprovada; implementação na branch `feat/073-codigo-por-email-para-celular-estrangeiro`.
- 16/12/2026: PR #294 mergeado. Dev: scheduler layer 236, checkin-dev publicado, E2E pelo backend real com paciente fictícia dos EUA (termo `codeChannel: email`, widget com `federal_data, agree, handwritten, email`), dados de teste removidos. Prod: scheduler layer 189 (452/500), checkin-prod publicado e bundle conferido em `documentos.nobrelaser.com.br`. **EM PROD.**
