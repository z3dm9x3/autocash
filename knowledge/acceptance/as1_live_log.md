
### 2026-12-08 01:50 — сценарии how2dop_thanks, how2dop_trouble, how2dop_yes, new_question, no_topic, deposit_problem

- ✅ how2dop_thanks: «/asd restart» → —; «Здравствуйте, как можно пополнить счет?» → as1.HOW2DOP-INSTR, as1.MORE; «нет, спасибо» → as1.BYE
- ✅ how2dop_trouble: «/asd restart» → —; «Можно через вас пополнить депозит» → as1.HOW2DOP-INSTR, as1.MORE; «не получается» → as1.HELP
- ✅ how2dop_yes: «/asd restart» → —; «хочу сделать депозит, как?» → as1.HOW2DOP-INSTR, as1.MORE; «да» → as1.HELP
- ✅ new_question: «/asd restart» → —; «Расскажите как мне пополнять» → as1.HOW2DOP-INSTR, as1.MORE; «а где мой вывод?» → —
- ✅ no_topic: «/asd restart» → —; «Здравствуйте» → as1.ASK-TOPIC; «как пополнить?» → as1.HOW2DOP-INSTR, as1.MORE
- ✅ deposit_problem: «/asd restart» → —; «Как долго пополнение? депозит не пришёл» → as1.DOP-ASK-RECEIPT

Итог: 6 из 6

### 2026-12-08 02:03 — сценарии how2dop_thanks, how2dop_trouble, how2dop_yes, new_question, how2ww, ww_unknown_code, no_topic, deposit_problem

- ❌ how2dop_thanks: «/asd restart»: нет ['as1.debug'], пришло []
- ❌ how2dop_trouble: «/asd restart»: нет ['as1.debug'], пришло []
- ❌ how2dop_yes: «/asd restart»: нет ['as1.debug'], пришло []
- ❌ new_question: «/asd restart»: нет ['as1.debug'], пришло []
- ✅ how2ww: «/asd restart» → —; «Хочу вывести деньги, как?» → as1.HOW2WW-INSTR, as1.MORE; «спасибо» → as1.BYE
- ✅ ww_unknown_code: «/asd restart» → —; «где мой вывод» → as1.WW-ASK-CODE; «Zq9x» → —
- ✅ no_topic: «/asd restart» → —; «Здравствуйте» → as1.ASK-TOPIC; «как пополнить?» → as1.HOW2DOP-INSTR, as1.MORE
- ✅ deposit_problem: «/asd restart» → —; «Как долго пополнение? депозит не пришёл» → as1.DOP-ASK-RECEIPT

Итог: 4 из 8

### 2026-12-08 02:08 — сценарии how2dop_thanks, how2dop_trouble, how2dop_yes, new_question

- ✅ how2dop_thanks: «/asd restart» → —; «Здравствуйте, как можно пополнить счет?» → as1.HOW2DOP-INSTR, as1.MORE; «нет, спасибо» → as1.BYE
- ✅ how2dop_trouble: «/asd restart» → —; «Можно через вас пополнить депозит» → as1.HOW2DOP-INSTR, as1.MORE; «не получается» → as1.HELP
- ✅ how2dop_yes: «/asd restart» → —; «хочу сделать депозит, как?» → as1.HOW2DOP-INSTR, as1.MORE; «да» → as1.HELP
- ✅ new_question: «/asd restart» → —; «Расскажите как мне пополнять» → as1.HOW2DOP-INSTR, as1.MORE; «а где мой вывод?» → as1.WW-ASK-CODE

Итог: 4 из 4
