# Spec - 073 Código de assinatura por e-mail para celular de fora do Brasil

> Gerado na fase **Spec**. Use como input para a fase Code (implementação).

- **PRD de origem:** `prd/073-codigo-de-assinatura-por-email-para-celular-estrangeiro.md`

---

## 1. Resumo

Uma função decide o canal do código pelo número de quem assina. O provedor
ClickSign usa o canal para montar o signatário e os requisitos; o serviço
devolve o canal à tela; o check-in ajusta dicas e textos. Sem migration, sem
variável nova, sem rota nova.

---

## 2. Arquivos a criar

Nenhum.

---

## 3. Arquivos a modificar

| Arquivo | Alterações |
|---------|------------|
| `scheduler/src/providers/signature_provider.py` | constantes `WHATSAPP = "whatsapp"`, `EMAIL = "email"`; `canal_do_codigo(telefone) -> str` |
| `scheduler/src/providers/clicksign_provider.py` | `REQUISITOS_DE_EVIDENCIA` vira `evidencias(canal)`; `cria_termo` omite `phone_number` fora do `whatsapp`; docstring |
| `scheduler/src/services/consentimento.py` | `_para_tela` adiciona `"codeChannel": canal_do_codigo(row.get("signer_phone"))` |
| `scheduler/tests/unit/test_clicksign_provider.py` | caso estrangeiro (sem `phone_number`, `email`); caso brasileiro inalterado |
| `scheduler/tests/unit/test_consentimento.py` | `codeChannel` em `inicia` para paciente BR e responsável estrangeiro |
| `checkin/src/types/index.ts` | `export type CodeChannel = 'whatsapp' \| 'email'`; `Consent.codeChannel: CodeChannel` |
| `checkin/src/utils/ddi.ts` | `canalDoCodigo(telefone)`: espelho da regra do backend para a tela de dados (antes do termo existir) |
| `checkin/src/steps/ConsentDataStep.tsx` | dica do e-mail da paciente pelo `prefill.phone`; dica do celular e do e-mail do responsável pelo `guardianDdi` |
| `checkin/src/steps/ConsentSignStep.tsx` | textos por `consent.codeChannel` (iPad e remoto) |
| `checkin/src/pages/CheckinPage.test.tsx` | `codeChannel` no fixture; caso "estrangeira assina com código por e-mail" |
| `checkin/src/pages/DocumentosPage.test.tsx` | idem no fixture; caso do texto da tela de assinar |
| `scheduler/tests/integration/036-termo-de-consentimento.md` | seção "Celular de fora do Brasil (PRD 073)" com os achados da sonda |

---

## 4. Arquivos a remover

Nenhum.

---

## 5. Ordem de implementação sugerida

1. `signature_provider.py`: regra e constantes, com teste.
2. `clicksign_provider.py` + testes do provedor.
3. `consentimento.py` + testes do serviço. `pytest scheduler/tests/unit`.
4. Checkin: tipos, `ddi.ts`, telas, testes. `npm run build && npm run test`.
5. Sonda no sandbox pelo provedor real com número estrangeiro fictício
   (script no scratchpad, sem deploy).
6. Doc de integração, commit, PR.

---

## 6. Detalhes por arquivo

### `scheduler/src/providers/signature_provider.py`

- **Modificar**
- `WHATSAPP = "whatsapp"`, `EMAIL = "email"` (nomes iguais aos `auth` da
  ClickSign e ao `codeChannel` da tela).
- `canal_do_codigo(telefone: Optional[str]) -> str`: `WHATSAPP` se
  `is_valid_br_phone(telefone)`, senão `EMAIL`. Vazio também é `EMAIL`
  (não há para onde mandar WhatsApp). Docstring explica a restrição da
  ClickSign e a data.

### `scheduler/src/providers/clicksign_provider.py`

- **Modificar**
- `REQUISITOS_DE_EVIDENCIA` sai; entra `def evidencias(canal) -> tuple`:
  `(canal, "handwritten")`.
- Em `cria_termo`: `canal = canal_do_codigo(signatario.telefone)`;
  atributos do signatário sem `phone_number` quando `canal != WHATSAPP`;
  laço de requisitos sobre `evidencias(canal)`.
- Docstring do módulo: passo 3 e 4 citam o canal; decisão registrada com a
  data da sonda.

### `scheduler/src/services/consentimento.py`

- **Modificar**
- Import `canal_do_codigo`.
- `_para_tela`: `"codeChannel": canal_do_codigo(row.get("signer_phone"))`.
  `signer_phone` já é o telefone de quem assina (responsável quando menor).

### `checkin/src/utils/ddi.ts`

- **Modificar**
- `canalDoCodigo(gravado): 'whatsapp' | 'email'`: usa `paisDoNumero`;
  `BRASIL` = whatsapp, resto = email. Comentário remete ao PRD 073 e avisa
  que a regra de verdade é a do backend (esta só escolhe a dica antes do
  termo existir).

### `checkin/src/steps/ConsentDataStep.tsx`

- **Modificar**
- `const canalDaPaciente = canalDoCodigo(prefill.phone)`.
- Hint do e-mail da paciente: whatsapp mantém "Você recebe a cópia assinada
  por e-mail."; email vira "O código de assinatura chega neste e-mail.
  Confira antes de seguir." (a cópia assinada também vai, não precisa dizer
  duas vezes).
- Responsável: hint do celular passa a depender de `guardianDdi`: Brasil
  "O código de assinatura chega neste WhatsApp."; fora "Fora do Brasil o
  código vai por e-mail."; hint do e-mail do responsável fora do Brasil "O
  código de assinatura chega neste e-mail."

### `checkin/src/steps/ConsentSignStep.tsx`

- **Modificar**
- `const porEmail = created.codeChannel === 'email'` e um `canal` textual
  ("e-mail" | "WhatsApp"). Os três textos trocam "WhatsApp" pelo canal; no
  e-mail acrescenta "Veja também o spam.".
- Comentário do componente atualizado.

### Testes

- Provedor: `test_estrangeiro_recebe_codigo_por_email` (telefone
  `12025550147` normalizado sem +; sem `phone_number`; requisitos `email`
  e `handwritten`); o teste brasileiro existente continua afirmando
  `phone_number == "11999990000"` e `whatsapp`.
- Serviço: `inicia` devolve `codeChannel == "whatsapp"` para paciente BR;
  menor com responsável `+351912345678` devolve `"email"`.
- Checkin: fixtures `consent()` ganham `codeChannel: 'whatsapp'`; caso novo
  com `codeChannel: 'email'` confere o texto "código que chega no seu
  e-mail"; caso na tela de dados com `phone: '12025550147'` confere a dica.

---

## 7. Convenções a respeitar

- Nomes e telefones fictícios (BR 11999990000, EUA 2025550147, PT 912345678).
- Logs sem número inteiro.
- Sem travessão.
- Sem deploy antes de autorização explícita: sandbox pelo script, dev e prod depois.
