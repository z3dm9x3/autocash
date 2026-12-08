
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

### 2026-12-08 02:28 — сценарии how2dop_variants, how2dop_trouble, mixed, deposit_problem

- ❌ how2dop_variants: «ок спасибо»: нет ['as1.BYE'], пришло ['as1.ASK-TOPIC']
- ✅ how2dop_trouble: «/asd restart» → —; «Можно через вас пополнить депозит» → as1.HOW2DOP-INSTR, as1.MORE; «не получается» → as1.HELP
- ✅ mixed: «/asd restart» → —; «хочу пополнить и вывести, бонус не пришёл» → —
- ✅ deposit_problem: «/asd restart» → —; «Как долго пополнение? депозит не пришёл» → as1.DOP-ASK-RECEIPT

Итог: 3 из 4

### 2026-12-08 02:47 — сценарии how2dop_variants, how2dop_thanks

- ❌ how2dop_variants: «/asd restart»: нет ['as1.debug'], пришло []
- ❌ how2dop_thanks: «/asd restart»: нет ['as1.debug'], пришло []

Итог: 0 из 2

### 2026-12-08 02:48 — сценарии how2dop_variants, how2dop_thanks

- ✅ how2dop_variants: «/asd restart» → —; «Сейчас можно пополнить етот телеграм рабочий да» → as1.HOW2DOP-INSTR, as1.MORE; «ок спасибо» → as1.BYE
- ✅ how2dop_thanks: «/asd restart» → —; «Здравствуйте, как можно пополнить счет?» → as1.HOW2DOP-INSTR, as1.MORE; «нет, спасибо» → as1.BYE

Итог: 2 из 2

### Итерация 1 (2026-12-08 ~03:30 МСК) — итог
- run.log: ошибок нет; зависших обращений (open без ожиданий) нет.
- ⚠️ 02:12 FloodWait 29 с у Dmitry на отправке: прогоны шли 20–25 отправок/мин (трасса /asd, ответы, «прочитано»). Предохранитель OBX снизил лимиты Dmitry вдвое (держится до `/obx reset` вручную). Меры: `/asd trace off`, паузы между шагами (`PAUSE_S`), сейчас ≤ 13 отправок/мин, повторов FloodWait нет.
- ❌→✅ «ок спасибо» не считался закрывающим ответом (в справочнике только «ок» и «спасибо» по отдельности): на доп. вопрос был бы новым вопросом, после закрытия — «Какой у вас вопрос?». Исправлено: ответ «done», если каждое слово — закрывающее (`Directory.is_done`); новое обращение из одних благодарностей закрывается молча (`thanks`, `008_as1_thanks.sql`, D-AS-36). Тест добавлен, 38/38.
- Инфраструктура: первые ~1–2 мин после перезапуска Alex отправляет медленно — первый шаг сценариев ждёт 90 с.
- Живые сценарии итерации: how2dop_variants ✅, how2dop_trouble ✅, mixed ✅, deposit_problem ✅, how2dop_thanks ✅.

### 2026-12-08 03:12 — сценарии how2dop_thanks, how2dop_trouble, how2dop_yes, new_question, how2ww, ww_unknown_code, no_topic, how2dop_variants, mixed, deposit_problem

- ✅ how2dop_thanks: «/asd restart» → —; «Здравствуйте, как можно пополнить счет?» → as1.HOW2DOP-INSTR, as1.MORE; «нет, спасибо» → as1.BYE
- ✅ how2dop_trouble: «/asd restart» → —; «Можно через вас пополнить депозит» → as1.HOW2DOP-INSTR, as1.MORE; «не получается» → as1.HELP
- ✅ how2dop_yes: «/asd restart» → —; «хочу сделать депозит, как?» → as1.HOW2DOP-INSTR, as1.MORE; «да» → as1.HELP
- ✅ new_question: «/asd restart» → —; «Расскажите как мне пополнять» → as1.HOW2DOP-INSTR, as1.MORE; «а где мой вывод?» → as1.WW-ASK-CODE
- ✅ how2ww: «/asd restart» → —; «Хочу вывести деньги, как?» → as1.HOW2WW-INSTR, as1.MORE; «спасибо» → as1.BYE
- ✅ ww_unknown_code: «/asd restart» → —; «где мой вывод» → as1.WW-ASK-CODE; «Zq9x» → —
- ✅ no_topic: «/asd restart» → —; «Здравствуйте» → as1.ASK-TOPIC; «как пополнить?» → as1.HOW2DOP-INSTR, as1.MORE
- ✅ how2dop_variants: «/asd restart» → —; «Сейчас можно пополнить етот телеграм рабочий да» → as1.HOW2DOP-INSTR, as1.MORE; «ок спасибо» → as1.BYE
- ✅ mixed: «/asd restart» → —; «хочу пополнить и вывести, бонус не пришёл» → —
- ✅ deposit_problem: «/asd restart» → —; «Как долго пополнение? депозит не пришёл» → as1.DOP-ASK-RECEIPT

Итог: 10 из 10

### Итерация 2 (2026-12-08 ~04:15 МСК) — итог
- run.log: ошибок и FloodWait нет; зависших обращений нет; тестовые сообщения — только в диалоге Alex ↔ Dmitry.
- Все 10 живых сценариев ✅: HOW2DOP (4 формулировки), доп. вопрос «нет, спасибо» / «ок спасибо» / «не получается» / «да», новый вопрос после доп. вопроса (→ WW-ASK-CODE), HOW2WW, неизвестный код вывода, без темы → «Какой у вас вопрос?» → HOW2DOP, смешанные темы → оператор, проблема депозита → запрос чека.
- Пик отправок Dmitry — 19/мин (порог FloodWait был ~22–25): пауза между шагами увеличена до 15 с.
- Распознавание на реальных фразах (офлайн): HOW2DOP 20/20 вопросов, 0/17 ложных; HOW2WW 11/11, 0/16 ложных.
- Не проверено вживую: DOP<30 / DOP>30 / WW<48 / WW>48 на заявках — нет группы asdebug (реальные кассы не трогаем); покрыто автотестами.

### 2026-12-08 03:57 — сценарии how2dop_thanks, how2dop_trouble, how2dop_yes, how2dop_variants, new_question

- ✅ how2dop_thanks: «/asd restart» → —; «Здравствуйте, как можно пополнить счет?» → as1.HOW2DOP-INSTR, as1.MORE; «нет, спасибо» → as1.BYE
- ✅ how2dop_trouble: «/asd restart» → —; «Можно через вас пополнить депозит» → as1.HOW2DOP-INSTR, as1.MORE; «не получается» → as1.HELP
- ✅ how2dop_yes: «/asd restart» → —; «хочу сделать депозит, как?» → as1.HOW2DOP-INSTR, as1.MORE; «да» → as1.HELP
- ✅ how2dop_variants: «/asd restart» → —; «Сейчас можно пополнить етот телеграм рабочий да» → as1.HOW2DOP-INSTR, as1.MORE; «ок спасибо» → as1.BYE
- ✅ new_question: «/asd restart» → —; «Расскажите как мне пополнять» → as1.HOW2DOP-INSTR, as1.MORE; «а где мой вывод?» → as1.WW-ASK-CODE

Итог: 5 из 5

### Итерация 3 (2026-12-08 ~05:00 МСК) — итог
- run.log: ошибок и FloodWait нет; зависших обращений нет.
- HOW2DOP и доп. вопрос — 5/5 ✅. Нагрузка Dmitry с паузой 15 с — в норме.
- Сводка ночи: живых прогонов сценариев 42, из них 8 ❌ — 7 из-за медленного старта Alex после перезапуска (шаг /asd не уложился в 30 с, исправлено ожиданием 90 с) и 1 настоящая ошибка («ок спасибо», D-AS-36, исправлена). После исправлений — все сценарии ✅.

### Группа asdebug (-5398854505), 2026-12-08 ~10:00–10:30 МСК
- Карточки публикует Dmitry приводом; отладка теперь читает и карточки привода (свои исходящие Autocash в messages не хранит).
- ✅ DOP<30: «депозит не пришёл, Заявка #9100001» → найдено по номеру → lt30 → фактаж → доп. вопрос → закрыто тишиной.
- ✅ Слежение: в чек + 30 мин (10:25) новое обращение #44, тип DOP>30 → «Направляю вашу заявку на ускорение…», пуш 1 ответом на карточку в asdebug.
- ✅ «✅ Депозит принят #9100001» → DOP>30-DONE «Ваш депозит успешно зачислен, спасибо за ожидание» → доп. вопрос.
- Замечание: в пуше нет MelID у тестовой карточки (нет строки в orders_deposits, у Alex нет MelID) — у настоящих заявок MelID берётся из orders.
